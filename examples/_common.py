"""Shared setup for the examples: reads INTELLIGN_API_KEY / INTELLIGN_BASE_URL."""
import os
import sys


def get_config() -> tuple[str, str]:
    api_key = os.environ.get("INTELLIGN_API_KEY")
    base_url = os.environ.get("INTELLIGN_BASE_URL", "http://localhost:8000")
    if not api_key:
        sys.exit(
            "Set INTELLIGN_API_KEY (and optionally INTELLIGN_BASE_URL) first:\n"
            "  export INTELLIGN_API_KEY=ik_live_...\n"
            "  export INTELLIGN_BASE_URL=http://localhost:8000"
        )
    return api_key, base_url
