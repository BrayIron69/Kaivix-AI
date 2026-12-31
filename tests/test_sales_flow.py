"""Synthetic Kaivix conversations. No provider access or customer data."""
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import pytest

from core_ai.conversation_engine import ConversationEngine
from core_ai.intents import Intent
from core_ai.planning_engine import PlanningEngine
from core_ai.sales_turn import sales_intent
from scheduling.slot_matcher import match_offered_slot


@pytest.fixture
def engine(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("KAIVIX_ZOHO_ENABLED", "0")
    monkeypatch.setattr("crm.database.DATABASE_NAME", str(tmp_path / "leads.db"))
    monkeypatch.setattr("memory.long_term_memory.SQLiteLongTermMemoryStore.DB_PATH", str(tmp_path / "ltm.db"))
    monkeypatch.setattr("memory.conversation_store.SQLiteConversationStore.DB_PATH", str(tmp_path / "conv.db"))
    with patch("core_ai.conversation_engine.get_llm_provider"), \
            patch("core_ai.conversation_engine.EmailProvider"), \
            patch("core_ai.conversation_engine.GoogleCalendarProvider"):
        bot = ConversationEngine()
        bot.llm.generate.return_value = "What is your name?"
        bot.offered_slot_store = Mock()
        bot.offered_slot_store.load.return_value = []
        cal = bot.calendar_provider
        cal.is_connected.return_value = True
        when = datetime(2030, 1, 7, 13, tzinfo=timezone.utc)
        cal.get_free_busy_windows.return_value = [
            (when + timedelta(hours=i), when + timedelta(hours=i+1)) for i in (0, 1)
        ]
        cal.format_slot.side_effect = lambda a, b: a.strftime("%H:%M UTC")
        cal.create_event.return_value = {"success": True}
        yield bot


def test_call_control_does_not_repeat_sales_actions(engine):
    def say(message):
        return engine.process_message("audio", message, channel="voice")

    assert "hear you" in say("Hello, can you hear me?")
    assert "take your time" in say("Just a second.")
    assert "AI" in say("Who am I talking to?")
    assert "AI" in say("Are you a robot?")
    with patch.object(engine, "_sync_lead_to_crm") as sync:
        number = say("My number is two oh two five five five oh one four three.")
        assert "2 0 2" in number
        assert say("Sorry, could you repeat that?") == number
        sync.assert_not_called()
        confirmation = say("Yes.")
        assert engine._get_lead("audio").phone == "+12025550143"
        assert say("Say that again.") == confirmation
        sync.assert_called_once()
    engine.llm.generate.assert_not_called()
    engine.calendar_provider.create_event.assert_not_called()
    engine.email_provider.send_email.assert_not_called()


def test_voice_transfer_request_is_not_permission_to_send_a_booking_email(engine):
    engine._get_lead("handoff").email = "practice@example.com"
    engine.email_provider.is_connected.return_value = True
    with patch.object(engine, "_sync_lead_to_crm"):
        reply = engine.process_message("handoff", "Can I talk to a real person?", channel="voice")
        assert "can't transfer" in reply
        assert "chat" not in reply and "http" not in reply
        assert reply == engine.process_message("handoff", "Repeat that.", channel="voice")
    engine.email_provider.send_email.assert_not_called()
    engine.calendar_provider.create_event.assert_not_called()


@pytest.mark.parametrize("message,coaching", [
    ("We already have a receptionist.", "Respect the existing team"),
    ("How much is the monthly fee?", "Separate one-time setup from recurring"),
    ("Why not just pay once?", "updating call routing"),
    ("Why should I switch?", "Compare one identical inquiry"),
    ("Our office manager needs those messages.", "Use the recipient"),
    ("Can you guarantee more sales?", "fictional inquiry"),
    ("Our calls go to voicemail after hours.", "who should receive"),
    ("This sounds too expensive.", "Never invent a price"),
])
def test_voice_coaching_is_specific_to_the_turn(engine, message, coaching):
    engine.process_message("voice", message, channel="voice")
    prompt = engine.llm.generate.call_args.args[0][0]["content"]
    assert coaching in prompt
    assert "Strategy: collect_missing_field:" not in prompt
    engine.process_message("chat", message)
    assert coaching not in engine.llm.generate.call_args.args[0][0]["content"]
    engine.calendar_provider.create_event.assert_not_called()
    engine.email_provider.send_email.assert_not_called()


def test_voice_email_preference_survives_a_followup_question(engine):
    engine.process_message("private", "I would rather not share my email.", channel="voice")
    engine.process_message("private", "What does setup cost?", channel="voice")
    prompt = engine.llm.generate.call_args.args[0][0]["content"]
    assert "without requesting contact details" in prompt
    assert "Separate one-time setup from recurring" in prompt
    engine.email_provider.send_email.assert_not_called()


def test_voice_repeat_options_then_decline_cannot_book(engine):
    def say(message):
        return engine.process_message("repeat", message, channel="voice")
    choices = say("Can we book a demo?")
    assert "Option 1" in choices
    assert say("Could you please say that again?") == choices
    engine.calendar_provider.get_free_busy_windows.assert_called_once()
    assert "Thanks" in say("No thanks.")
    say("2")
    engine.calendar_provider.create_event.assert_not_called()


@pytest.mark.parametrize("promise", [
    "I'll transfer you to the owner.", "Someone will call you back today.",
    "I\u2019m connecting you now.", "We'll have an agent call you this afternoon.",
])
def test_voice_does_not_promise_unavailable_handoffs(engine, promise):
    engine.llm.generate.return_value = promise
    reply = engine.process_message("handoff", "How does your service work?", channel="voice")
    assert "can't arrange a callback" in reply
    engine.email_provider.send_email.assert_not_called()


def test_typographic_apostrophe_opt_out_wins_over_voice_capture(engine):
    with patch("crm.kaivix_zoho.suppress") as hold, patch.object(engine, "_sync_lead_to_crm") as sync:
        engine.process_message("stop", "Please don\u2019t call me.", channel="voice")
        reply = engine.process_message("stop", "My number is 202 555 0104.", channel="voice")
        assert "stop collecting" in reply
        hold.assert_called_with("stop", "kaivix")
        sync.assert_not_called()


@pytest.mark.parametrize("channel", ["chat", "voice"])
def test_objection_then_book(engine, channel):
    def say(msg):
        return engine.process_message("demo", msg, channel=channel)

    say("This seems too expensive.")
    assert "acknowledge_and_reframe_objection" in engine.llm.generate.call_args.args[0][0]["content"]
    engine.calendar_provider.get_free_busy_windows.assert_not_called()
    engine._get_lead("demo").email = "test@example.com"
    response = say("That makes sense. Can we book a demo?")
    assert response.index("13:00 UTC") < response.index("14:00 UTC")
    assert ("Option 1," if channel == "voice" else "1.") in response
    engine.email_provider.send_email.assert_not_called()
    engine.calendar_provider.create_event.assert_not_called()
    say("I'll take option two please")
    engine.calendar_provider.create_event.assert_called_once()
    assert engine.calendar_provider.create_event.call_args.kwargs["start_time"].hour == 14
    assert "BOOKING CONFIRMED" in engine.llm.generate.call_args.args[0][0]["content"]


def test_first_turn_and_later_refusal(engine):
    assert "13:00" in engine.process_message("a", "Book a demo please")
    assert "Thanks" in engine.process_message("a", "No thanks")
    engine.process_message("a", "2")
    engine.calendar_provider.create_event.assert_not_called()
    engine.email_provider.send_email.assert_not_called()


def test_number_after_topic_change_never_books(engine):
    engine.process_message("topic", "Show me a demo")
    engine.llm.generate.return_value = "How many offices do you have?"
    engine.process_message("topic", "We have some questions about pricing.")
    engine.process_message("topic", "2")
    engine.calendar_provider.create_event.assert_not_called()


def test_sales_signal_needs_consent_before_times(engine):
    engine.llm.generate.return_value = "Would you like to see a demo?"
    engine.process_message("buy", "How do we get started?")
    prompt = engine.llm.generate.call_args.args[0][0]["content"]
    assert "offer_relevant_demo" in prompt
    assert "STILL NEED TO COLLECT" not in prompt
    engine.calendar_provider.get_free_busy_windows.assert_not_called()
    assert "13:00" in engine.process_message("buy", "Yes please")
    engine.calendar_provider.create_event.assert_not_called()


def test_missing_calendar_and_no_spoken_url(engine):
    engine.calendar_provider.is_connected.return_value = False
    assert "calendly.com" in engine.process_message("b", "I'd like a demo.")
    assert "http" not in engine.process_message("c", "Can I book a demo?", channel="voice")
    assert "haven't booked" in engine.process_message("c", "Is that confirmed?", channel="voice")
    engine.calendar_provider.create_event.assert_not_called()


@pytest.mark.parametrize("text", ["I am not interested", "No, thanks.", "I'm not interested!"])
def test_plain_refusal_ends_pitch(engine, text):
    reply = engine.process_message("decline", text)
    assert "Thanks for your time" in reply
    engine.llm.generate.assert_not_called()
    engine.calendar_provider.get_free_busy_windows.assert_not_called()
    engine.email_provider.send_email.assert_not_called()


@pytest.mark.parametrize("text,expected", [
    ("How do we start?", Intent.BUYING_SIGNAL),
    ("Does your AI book a meeting for each customer?", Intent.PRODUCT_QUESTION),
    ("We get a call every minute.", Intent.PRODUCT_QUESTION),
    ("Can our customers book a demo?", Intent.PRODUCT_QUESTION),
    ("I'd like a demo.", Intent.MEETING_REQUEST),
    ("Can you integrate Zoho?", Intent.PRODUCT_QUESTION),
    ("I already have a CRM, but let's schedule a demo", Intent.MEETING_REQUEST),
    ("No demo, how much does it cost?", Intent.GOODBYE),
    ("Not ready to book a call yet", Intent.GOODBYE),
])
def test_turn_routing(engine, text, expected):
    assert sales_intent(text, "", engine.decision_engine.detect_intent(text)) == expected


def test_yes_requires_a_real_invitation():
    assert sales_intent("Yes please", "Would you like a demo?", Intent.UNKNOWN) == Intent.MEETING_REQUEST
    assert sales_intent("Yes please", "Do you get missed calls?", Intent.UNKNOWN) == Intent.UNKNOWN


def test_recent_questions_are_skipped():
    planner = PlanningEngine()
    history = [{"role": "assistant", "content": text} for text in
               ("What is your name?", "Which company do you represent?", "What's your email?")]
    for missing, strategy in [
        (["name", "company", "email", "budget"], "collect_missing_field:budget"),
        (["name", "email"], "continue_discovery"),
    ]:
        plan = planner.plan("qualification", Intent.UNKNOWN, "qualification",
                            qualification={"missing": missing}, history=history, user_message="Maybe")
        assert plan.strategy == strategy


@pytest.mark.parametrize("message", [
    "Not the first one", "We have 2 offices", "1 or 2?", "We need 3 employees",
    "Can we discuss pricing first?", "Don't book option 1", "first or second",
    "2:00 pm", "Maybe 2", "1.5", "two one", "Why option 2?", "2 doesn't work",
])
def test_unrelated_numbers_and_ambiguous_choices(message):
    assert match_offered_slot(message, ["a", "b", "c"]) is None
