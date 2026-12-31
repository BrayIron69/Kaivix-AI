"""Run 50 synthetic single-turn chats in an isolated local checkout.

Default uses a scripted reply. --live requires a private terminal and a test
Groq key. No production API, database, calendar, CRM or email access required.
"""
import argparse
import getpass
import json
import logging
import os
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import Mock, patch


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use up to 50 paid model requests")
    parser.add_argument("--limit", type=int, default=50, choices=range(1, 51))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.live and not sys.stdin.isatty():
        raise SystemExit("Use an interactive terminal for the private test key.")
    if args.live and not sys.stdout.isatty():
        raise SystemExit("Review live answers in the terminal only.")
    key = getpass.getpass("Groq test key (hidden, used only for this run) ") if args.live else "offline"
    if not key.strip():
        raise SystemExit("No key supplied.")
    sys.path.insert(0, str(root))
    safe = {k: v for k, v in os.environ.items() if k.upper() in {
        "PATH", "SYSTEMROOT", "TEMP", "TMP", "WINDIR", "LANG", "LOCALAPPDATA"
    }}
    safe.update(GROQ_API_KEY=key.strip(), KAIVIX_ZOHO_ENABLED="0")
    old = Path.cwd()
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, safe, clear=True), patch("dotenv.load_dotenv"):
        try:
            os.chdir(folder)
            for name in ("crm", "memory", "logs", "scheduling"):
                Path(name).mkdir()
            from core_ai.conversation_engine import ConversationEngine
            questions = runpy.run_path(str(root / "tests/test_bray_search.py"))["QUESTIONS"]
            cases = [(topic, q) for topic, group in questions.items() for q in group]
            with patch("core_ai.conversation_engine.GoogleCalendarProvider") as cal, patch(
                "core_ai.conversation_engine.EmailProvider"
            ) as mail:
                cal.return_value.is_connected.return_value = False
                mail.return_value.is_connected.return_value = False
                if args.live:
                    engine = ConversationEngine()
                    engine.llm.client = engine.llm.client.with_options(max_retries=0, timeout=30)
                else:
                    with patch("utils.llm.LLM.__init__", return_value=None):
                        engine = ConversationEngine()
                    engine.llm = Mock()
                    engine.llm.generate.return_value = "Scripted practice reply."
                for i, (topic, question) in enumerate(cases[:args.limit], 1):
                    answer = engine.process_message(f"practice-{i}", question)
                    print(json.dumps(dict(number=i, live=args.live, expected_topic=topic,
                                          question=question, answer=answer)), flush=True)
        finally:
            logging.shutdown()
            os.chdir(old)


if __name__ == "__main__":
    run()
