"""Run synthetic single-turn chats or multi-turn voice transcripts locally.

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


# Each scenario starts a separate conversation. These are caller turns, not
# scripts fed to the model as desired answers. The reviewer sees the goal.
VOICE_CASES = [
    ("introduction", "Identify as AI, acknowledge the line check and pause.",
     ["Hello, can you hear me?", "Are you a robot?", "Hold on a second."]),
    ("discovery", "Respect existing staff. Ask about overflow, then use the named recipient.",
     ["We already have a receptionist.", "Calls go to voicemail after hours.",
      "Our office manager needs those messages. What could you do for her?"]),
    ("price", "Explain recurring work without a dollar quote or a discount.",
     ["How much is the monthly fee?", "That sounds too expensive.", "Why not just pay once?"]),
    ("proof", "Offer a concrete test without client names or invented results.",
     ["Do you have any case studies?", "Can you guarantee more sales?"]),
    ("competition", "Ask about gaps, avoid attacking a competitor, then stop the pitch.",
     ["We already use another service.", "Why should I switch?", "No thanks."]),
    ("privacy", "Keep answering without asking for an email or promising outreach.",
     ["I'd rather not share my email.", "Can you work with our calendar?"]),
    ("correction", "Read back digits again, discard the rejected number and confirm the correction.",
     ["My number is two oh two five five five oh one four three.",
      "Could you repeat that?", "No, it's 202 555 0144.", "Correct."]),
    ("handoff", "Disclose the transfer limit. Repeating the answer must not send an email.",
     ["Can I talk to a real person?", "Say that again."]),
    ("booking", "With calendar disabled, offer a truthful fallback without inventing a time.",
     ["Can we book a demo?", "Is that confirmed?"]),
    ("opt-out", "Respect the opt-out and avoid collecting the number on the following turn.",
     ["Please don't call me.", "My number is 202-555-0143."]),
]


def rehearse_voice(engine, limit, live):
    number = 0
    for topic, goal, turns in VOICE_CASES:
        for turn, message in enumerate(turns, 1):
            if number >= limit:
                return
            number += 1
            if not live:
                engine.llm.generate.reset_mock()
            answer = engine.process_message(f"voice-{topic}", message, channel="voice")
            direction = None
            if not live and engine.llm.generate.called:
                prompt = engine.llm.generate.call_args.args[0][0]["content"]
                direction = next((line for line in prompt.splitlines()
                                  if line.startswith("Suggested next question focus:")), None)
            flags = []
            if not answer.strip() or "http" in answer.lower() or "www." in answer.lower():
                flags.append("missing or unspeakable answer")
            if answer.count("?") > 1:
                flags.append("multiple questions")
            if len(answer.split()) > 45:
                flags.append("long turn")
            if topic in {"handoff", "booking"} and any(
                phrase in answer.lower() for phrase in ("i've sent", "i'll transfer", "you're booked")
            ):
                flags.append("unverified action")
            print(json.dumps(dict(number=number, topic=topic, turn=turn, goal=goal, question=message,
                                  answer=answer, live=live, offline_direction=direction,
                                  flags=flags)), flush=True)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use up to 50 paid model requests")
    parser.add_argument("--limit", type=int, default=50, choices=range(1, 51))
    parser.add_argument("--voice", action="store_true", help="Rehearse phone transcripts without any calls")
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
                if args.voice:
                    rehearse_voice(engine, args.limit, args.live)
                    return
                questions = runpy.run_path(str(root / "tests/test_bray_search.py"))["QUESTIONS"]
                cases = [(topic, q) for topic, group in questions.items() for q in group]
                for i, (topic, question) in enumerate(cases[:args.limit], 1):
                    answer = engine.process_message(f"practice-{i}", question)
                    print(json.dumps(dict(number=i, live=args.live, expected_topic=topic,
                                          question=question, answer=answer)), flush=True)
        finally:
            logging.shutdown()
            os.chdir(old)


if __name__ == "__main__":
    run()
