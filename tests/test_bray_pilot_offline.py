"""Coaching checks without a phone, credentials or model traffic."""
from dataclasses import dataclass
import unittest

from core_ai.intents import Intent
from core_ai.voice_sales import coach


@dataclass
class Plan:
    strategy: str = "collect_missing_field:email"
    next_question: str = ""
    tool_request: bool = False
    booking_confirmation: bool = False
    booking_failed: bool = False
    available_slots: tuple = ()


class TestPilot(unittest.TestCase):
    def test_owner(self):
        for question in ("What if nobody picks up?", "What if my agent doesn't call back?",
                         "Who owns the callback?", "We have unclaimed leads."):
            result = coach(Plan(), Intent.INFORMATION, question, [])
            self.assertIn("backup", result.next_question)
            self.assertIn("Do not claim", result.next_question)
            self.assertEqual(result.strategy, "understand_call_workflow")

    def test_refusal_preserved(self):
        history = [{"role": "user", "content": "No email please."}]
        result = coach(Plan(), Intent.INFORMATION, "No one answers", history)
        self.assertIn("without requesting contact details", result.next_question)

    def test_covered_calls_do_not_trigger_the_backup_pitch(self):
        plan = Plan(strategy="answer")
        result = coach(plan, Intent.INFORMATION, "Our agent answers the phone", [])
        self.assertIs(result, plan)

    def test_tour(self):
        result = coach(Plan(), Intent.INFORMATION, "Is my tour confirmed?", [])
        self.assertIn("Only the brokerage", result.next_question)

    def test_existing_action_and_price(self):
        plan = Plan(booking_confirmation=True)
        self.assertIs(coach(plan, Intent.INFORMATION, "Nobody answers", []), plan)
        result = coach(Plan(), Intent.PRICING, "How much if nobody answers?", [])
        self.assertIn("Never invent a price", result.next_question)


if __name__ == "__main__":
    unittest.main()
