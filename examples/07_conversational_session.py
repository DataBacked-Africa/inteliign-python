"""Conversational sessions: drive the guided chat flow programmatically,
then export the resulting problem as a reusable structured spec.

Covers: create_session, send_message, session_state, export_session.
NOTE: each message is a full LLM turn — expect a few seconds per call.
Run: INTELLIGN_API_KEY=ik_... python examples/07_conversational_session.py
"""
from _common import get_config

from intellign import Client


def main() -> None:
    api_key, base_url = get_config()

    with Client(api_key=api_key, base_url=base_url, timeout=120.0) as client:
        session_id = client.create_session()
        print(f"session {session_id}")

        turns = [
            "I need to assign 4 warehouse workers to 2 stations based on their skills.",
            "Generate a small sample dataset for me.",
        ]
        for message in turns:
            print(f"\n> {message}")
            reply = client.send_message(session_id, message)
            print(f"< [{reply['phase']}] {reply['reply'][:300]}")
            if reply["suggested_responses"]:
                print(f"  suggestions: {reply['suggested_responses'][:3]}")
            if reply["is_complete"]:
                break

        state = client.session_state(session_id)
        print(f"\nsession phase: {state.get('phase')}")

        # Once the session has finalized data, lift it into a structured spec:
        try:
            spec, warnings = client.export_session(session_id)
            print(f"\nexported spec: {spec.problem_type}, "
                  f"{len(spec.objectives)} objectives, {len(warnings)} warnings")
            for w in warnings:
                print(f"  warning: {w}")
        except Exception as exc:
            print(f"\nexport not ready yet ({exc}) — finish the chat flow first")


if __name__ == "__main__":
    main()
