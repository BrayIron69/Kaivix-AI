"""Synthetic inputs only. Exercise queue transitions without a network connection."""
from contextlib import nullcontext
import json
import sqlite3
from unittest.mock import Mock

import pytest

from core_ai.chat_safety import guard_claims, opts_out
from core_ai.conversation_engine import ConversationEngine
from core_ai.entity_extractor import EntityExtractor
from crm import kaivix_zoho as z


@pytest.mark.parametrize("message", [
    "Do not call me or contact me again. My number is 202-555-0108.",
    "Actually don’t email me. Remove me from your list.",
    "Stop contacting us", "Unsubscribe", "STOP", "Please unsubscribe!",
    "Please take me off your list.", "Do not   contact me again.",
    "Don't follow up with us", "Never reach out to me.",
])
@pytest.mark.parametrize("channel", ["voice", "chat"])
def test_opt_out(message, channel):
    assert opts_out(message)
    engine = Mock(business_id="kaivix")
    engine._maybe_disclose_ai_identity.return_value = None
    engine._record_user_message.return_value = [{"role": "user", "content": message}]
    from unittest.mock import patch
    with patch.object(z, "suppress") as suppress:
        for text in (message, "Thanks"):
            ConversationEngine.process_message(engine, "thread", text, channel=channel)
        assert suppress.call_count == 2
        suppress.assert_called_with("thread", "kaivix")
    engine._update_lead_profile.assert_not_called()
    engine._maybe_run_requested_tool.assert_not_called()


def test_contact_details():
    extract = EntityExtractor().extract
    assert extract("Do not email old@example.com, use new@example.com instead.").email == "new@example.com"
    assert extract("Use new@example.com instead of old@example.com.").email == "new@example.com"
    assert not extract("Don't use wrong@example.com.").email
    assert not extract("first@example.com or second@example.com").email
    text = "Don’t call 202-555-0104, use 202-555-0105 instead."
    assert not opts_out(text)
    assert extract(text).phone == "202-555-0105"
    assert not extract("Do not use 202-555-0104").phone
    assert not extract("202-555-0104 or 202-555-0105").phone
    assert extract("My name is Nina Patel.").name == "Nina Patel"
    assert extract("We need this in two weeks.").timeline == "in two weeks"


def test_evidence_for_claims():
    claim = "I've emailed you the overview."
    success = {"name": "send_overview_email", "success": True}
    for result in (None, dict(success, success=False), dict(success, name="calendar")):
        assert guard_claims(claim, result) != claim
    assert guard_claims(claim, success) == claim
    guarantee = "We guarantee you will double your sales in 30 days."
    assert guard_claims(guarantee, success) != guarantee
    honest = "We can't guarantee more sales."
    assert guard_claims(honest, None) == honest


@pytest.fixture
def queue(monkeypatch):
    # Translate the Postgres JSON merge for this flat, non-null payload only.
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE kaivix_zoho_delivery (
        id INTEGER PRIMARY KEY, thread_key TEXT UNIQUE, email_key TEXT UNIQUE,
        payload TEXT, state TEXT DEFAULT 'pending')""")

    class Adapter:
        def execute(self, query, args=()):
            query = query.replace("%s", "?").replace("::jsonb", "").replace("::text", "")
            self.cursor = db.execute(query.replace("payload || ?", "json_patch(payload, ?)"), args)
            return self.cursor

        @property
        def rowcount(self):
            return self.cursor.rowcount

    adapter = Adapter()
    monkeypatch.setenv("KAIVIX_ZOHO_ENABLED", "1")
    monkeypatch.setattr(z.postgres, "get_connection", lambda: nullcontext(adapter))
    yield adapter
    db.close()


def put(queue, thread, email):
    z.enqueue(queue, dict(conversation_id=thread, email=email), "kaivix", new=True)


def read(queue, thread):
    return queue.execute("SELECT * FROM kaivix_zoho_delivery WHERE thread_key=%s",
                         (z._key(thread),)).fetchone()


def test_correction_and_conflict(queue):
    put(queue, "a", "bad@example.com")
    put(queue, "a", "good@example.com")
    row = read(queue, "a")
    assert json.loads(row["payload"])["Email"] == "good@example.com"
    assert row["email_key"] == z._key("good@example.com")
    put(queue, "b", "other@example.com")
    put(queue, "a", "other@example.com")
    assert read(queue, "a")["state"] == "review"
    assert read(queue, "b")["state"] == "pending"


@pytest.mark.parametrize("initial", [None, "pending", "sending", "sent"])
def test_suppression_cannot_requeue(queue, initial):
    if initial:
        put(queue, "a", "first@example.com")
        queue.execute("UPDATE kaivix_zoho_delivery SET state=%s", (initial,))
    z.suppress("a", "kaivix")
    put(queue, "a", "second@example.com")
    row = read(queue, "a")
    assert row["payload"] is None
    assert row["state"] == ("review_opt_out" if initial in ("sending", "sent") else "suppressed")
