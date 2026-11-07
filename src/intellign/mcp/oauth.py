"""OAuth for the hosted MCP server, so clients that cannot send headers can still connect.

Claude (web and desktop) custom connectors cannot attach an `Authorization: Bearer ik_...` header; they speak the
MCP authorization flow (OAuth 2.1 with dynamic client registration and PKCE). This module is that flow, with one
twist: there is no separate account to sign in to. The authorize step shows a page where the person pastes their
Intellign API key once; the key is checked against the API and then travels inside encrypted, expiring tokens.

Nothing is stored server-side except dynamic client registrations (in memory). Every code and token is a Fernet
blob sealed with INTELLIGN_MCP_SECRET, so any replica can read it and a restart does not sign anyone out. A client
whose registration was lost in a restart is recognised again when it redirects to a known callback.

Clients that already send `Bearer ik_...` (Claude Code, scripts) are accepted as they are.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
from html import escape
from typing import Any
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

logger = logging.getLogger(__name__)

CODE_TTL_S = 600                       # an authorization code lives ten minutes
PENDING_TTL_S = 1800                   # the key-paste page stays valid half an hour
ACCESS_TTL_S = 7 * 24 * 3600           # access tokens a week, then refreshed silently
REFRESH_TTL_S = 365 * 24 * 3600        # refresh tokens a year (revoking the API key ends access anyway)

# Callbacks a client may use even if its registration was lost (Claude web and desktop).
DEFAULT_CALLBACKS = ("https://claude.ai/api/mcp/auth_callback", "https://claude.com/api/mcp/auth_callback")


def _fernet(secret: str | None) -> Fernet:
    if not secret:
        logger.warning("INTELLIGN_MCP_SECRET is not set: connections made through the sign-in page will need to "
                       "reconnect after every restart. Set it to a long random string and keep it.")
        secret = secrets.token_urlsafe(48)
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def _known_callback(uri: str, extra: tuple[str, ...]) -> bool:
    if uri in DEFAULT_CALLBACKS or uri in extra:
        return True
    p = urlparse(uri)
    return p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1")


class KeyBridge:
    """An OAuthAuthorizationServerProvider whose 'sign-in' is pasting an Intellign API key."""

    def __init__(self, base_url: str, secret: str | None = None, *, check_key=None,
                 extra_callbacks: tuple[str, ...] = ()):
        self.base = base_url.rstrip("/")
        self._f = _fernet(secret)
        self._clients: dict[str, OAuthClientInformationFull] = {}
        self._check_key = check_key            # async (api_key) -> str | None error message
        self._extra = tuple(extra_callbacks)

    # -- sealing ---------------------------------------------------------------------------------------------
    def seal(self, kind: str, **data: Any) -> str:
        return self._f.encrypt(json.dumps({"t": kind, **data}, separators=(",", ":")).encode()).decode()

    def open(self, kind: str, blob: str, ttl: int) -> dict[str, Any] | None:
        try:
            data = json.loads(self._f.decrypt(blob.encode(), ttl=ttl))
        except (InvalidToken, ValueError, TypeError):
            return None
        return data if isinstance(data, dict) and data.get("t") == kind else None

    def api_key_for(self, token: str) -> str | None:
        """The Intellign API key behind a bearer token: an `ik_` key as it is, or one of our access tokens."""
        if token.startswith("ik_"):
            return token
        data = self.open("access", token, ACCESS_TTL_S)
        return data.get("k") if data else None

    # -- clients ---------------------------------------------------------------------------------------------
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        client = self._clients.get(client_id)
        if client is not None:
            return client
        # Lost in a restart (or registered with another replica): a public client limited to known callbacks.
        if not client_id or len(client_id) > 200:
            return None
        return OAuthClientInformationFull(
            client_id=client_id, redirect_uris=list(DEFAULT_CALLBACKS + self._extra),
            token_endpoint_auth_method="none", grant_types=["authorization_code", "refresh_token"],
            response_types=["code"])

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if len(self._clients) > 5000:
            self._clients.clear()
        self._clients[client_info.client_id] = client_info

    # -- authorize: send the person to the key page ----------------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if client.client_id not in self._clients and not _known_callback(str(params.redirect_uri), self._extra):
            raise AuthorizeError("unauthorized_client", "Unknown client; register again.")
        pending = self.seal("pending", c=client.client_id, r=str(params.redirect_uri),
                            e=params.redirect_uri_provided_explicitly, s=params.state, ch=params.code_challenge,
                            sc=params.scopes or [], rs=params.resource, n=client.client_name or "")
        return f"{self.base}/connect?req={pending}"

    def page(self, req: str, error: str = "") -> str | None:
        data = self.open("pending", req, PENDING_TTL_S)
        if data is None:
            return None
        who = data.get("n") or urlparse(data["r"]).hostname or "your assistant"
        return CONNECT_PAGE.format(who=escape(who), req=escape(req),
                                   error=f'<p class="err">{escape(error)}</p>' if error else "")

    async def complete(self, req: str, api_key: str) -> tuple[str | None, str]:
        """The key form was sent: returns (redirect URL, "") or (None, error message)."""
        data = self.open("pending", req, PENDING_TTL_S)
        if data is None:
            return None, "This sign-in link has expired. Start connecting again from your assistant."
        api_key = (api_key or "").strip()
        if not api_key.startswith("ik_") or len(api_key) < 12:
            return None, "That does not look like an Intellign API key (they start with ik_)."
        if self._check_key is not None:
            problem = await self._check_key(api_key)
            if problem:
                return None, problem
        code = self.seal("code", c=data["c"], r=data["r"], e=data["e"], ch=data["ch"], sc=data["sc"],
                         rs=data.get("rs"), k=api_key, x=time.time() + CODE_TTL_S)
        return construct_redirect_uri(data["r"], code=code, state=data.get("s")), ""

    # -- codes and tokens ------------------------------------------------------------------------------------
    async def load_authorization_code(self, client: OAuthClientInformationFull,
                                      authorization_code: str) -> AuthorizationCode | None:
        d = self.open("code", authorization_code, CODE_TTL_S)
        if d is None or d["c"] != client.client_id:
            return None
        return AuthorizationCode(code=authorization_code, scopes=d["sc"], expires_at=d["x"], client_id=d["c"],
                                 code_challenge=d["ch"], redirect_uri=d["r"], redirect_uri_provided_explicitly=d["e"],
                                 resource=d.get("rs"))

    def _tokens(self, client_id: str, api_key: str, scopes: list[str], resource: str | None) -> OAuthToken:
        access = self.seal("access", c=client_id, k=api_key, sc=scopes, rs=resource)
        refresh = self.seal("refresh", c=client_id, k=api_key, sc=scopes, rs=resource)
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL_S,
                          scope=" ".join(scopes) or None, refresh_token=refresh)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull,
                                          authorization_code: AuthorizationCode) -> OAuthToken:
        d = self.open("code", authorization_code.code, CODE_TTL_S)
        if d is None:
            raise TokenError("invalid_grant", "authorization code expired or invalid")
        return self._tokens(client.client_id, d["k"], d["sc"], d.get("rs"))

    async def load_refresh_token(self, client: OAuthClientInformationFull,
                                 refresh_token: str) -> RefreshToken | None:
        d = self.open("refresh", refresh_token, REFRESH_TTL_S)
        if d is None or d["c"] != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=d["c"], scopes=d["sc"], resource=d.get("rs"))

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken,
                                     scopes: list[str]) -> OAuthToken:
        d = self.open("refresh", refresh_token.token, REFRESH_TTL_S)
        if d is None:
            raise TokenError("invalid_grant", "refresh token expired or invalid")
        return self._tokens(client.client_id, d["k"], scopes or d["sc"], d.get("rs"))

    async def load_access_token(self, token: str) -> AccessToken | None:
        if token.startswith("ik_"):
            return AccessToken(token=token, client_id="api-key", scopes=[])
        d = self.open("access", token, ACCESS_TTL_S)
        if d is None:
            return None
        return AccessToken(token=token, client_id=d["c"], scopes=d["sc"], resource=d.get("rs"))

    async def revoke_token(self, token) -> None:
        return None  # tokens are sealed, not stored; revoking the API key in Intellign ends access


CONNECT_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connect to Intellign</title><link rel="icon" href="/favicon.ico" sizes="any">
<meta name="referrer" content="no-referrer">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Instrument+Serif&family=Inter+Tight:wght@400;600&family=JetBrains+Mono:wght@500&display=swap">
<style>
 body {{ margin:0; background:#F4EFE7; color:#14110F; font:400 16px/1.6 "Inter Tight", system-ui, sans-serif; }}
 main {{ max-width:520px; margin:0 auto; padding:64px 24px; }}
 h1 {{ font:400 42px/1.1 "Instrument Serif", Georgia, serif; margin:0 0 12px; }}
 label {{ display:block; font:500 12px/1 "JetBrains Mono", monospace; letter-spacing:.12em; text-transform:uppercase;
         color:#5C1427; margin:28px 0 8px; }}
 input {{ width:100%; box-sizing:border-box; padding:12px 14px; border:1px solid #D9CFBF; background:#fff;
         font:500 14px "JetBrains Mono", monospace; }}
 button {{ margin-top:16px; padding:12px 20px; border:0; background:#5C1427; color:#F4EFE7; font:600 15px "Inter Tight",
          sans-serif; cursor:pointer; }}
 .err {{ color:#9B1C1C; margin:16px 0 0; }}  .note {{ font-size:14px; opacity:.75; }}
 a {{ color:#5C1427; }}
</style></head><body><main>
<h1>Connect {who} to Intellign</h1>
<p>Paste an Intellign API key. Your assistant will act with that key's access; you can revoke it any time in
Settings, API keys.</p>
<form method="post" action="/connect">
 <input type="hidden" name="req" value="{req}">
 <label for="k">API key</label>
 <input id="k" name="api_key" type="password" autocomplete="off" placeholder="ik_live_…" required autofocus>
 {error}
 <button type="submit">Connect</button>
</form>
<p class="note">No key yet? Create one at <a href="https://app.intellign.ai/settings/keys">app.intellign.ai</a>
(a key with the <code>plans</code> scope works for every tool).</p>
</main></body></html>"""


def public_url() -> str:
    return os.environ.get("INTELLIGN_MCP_PUBLIC_URL", "https://mcp.intellign.ai").strip().rstrip("/")
