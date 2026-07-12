"""Webhooks: get notified when jobs finish instead of polling.

Covers: create_webhook, HMAC signature verification (the receiver side),
delivery log inspection.

This example starts a local HTTP listener, registers it as a webhook,
solves a small problem, and verifies the signed delivery.
Run: INTELLIGN_API_KEY=ik_... python examples/06_webhooks.py
"""
import hashlib
import hmac
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from _common import get_config

from intellign import Client, Problem

received: list[dict] = []


def verify_signature(secret: str, body: bytes, signature_header: str) -> bool:
    """How YOUR server should verify an Intellign webhook."""
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        received.append({
            "signature": self.headers.get("X-Intellign-Signature", ""),
            "event": self.headers.get("X-Intellign-Event", ""),
            "body": body,
        })
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):  # silence request logging
        pass


def main() -> None:
    api_key, base_url = get_config()

    server = HTTPServer(("127.0.0.1", 9099), Receiver)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    with Client(api_key=api_key, base_url=base_url) as client:
        hook = client.create_webhook("http://127.0.0.1:9099/intellign",
                                     events=["job.completed", "job.failed"])
        secret = hook["secret"]  # shown exactly once — store it securely
        print(f"webhook {hook['webhook_id']} registered")

        problem = (
            Problem.assignment()
            .entities(rows=[{"id": "r1", "skills": "a"}])
            .targets(rows=[{"id": "t1", "required_skills": "a"}])
            .maximize("skill_match", weight=50,
                      entity_column="skills", target_column="required_skills")
            .quality("fast")
        )
        client.submit(problem).wait(timeout=120)

        for _ in range(30):           # webhook fires right after completion
            if received:
                break
            time.sleep(1)

        assert received, "no webhook delivery received"
        delivery = received[0]
        ok = verify_signature(secret, delivery["body"], delivery["signature"])
        payload = json.loads(delivery["body"])
        print(f"event: {delivery['event']}  signature valid: {ok}")
        print(f"payload: {payload['data']}")

        print("\nserver-side delivery log:")
        for d in client.webhook_deliveries(hook["webhook_id"]):
            print(f"  attempt {d['attempt']}: status={d['status_code']} success={d['success']}")

        client.delete_webhook(hook["webhook_id"])

    server.shutdown()


if __name__ == "__main__":
    main()
