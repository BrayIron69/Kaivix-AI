"""Offline fixtures only. No live CRM operations."""
import os
from unittest.mock import Mock

import pytest
import requests

from crm import kaivix_zoho as z
from core_ai.conversation_engine import ConversationEngine
from core_ai.lead_profile import LeadProfile


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in z.SECRETS:
        monkeypatch.setenv(key, "test-only")
    monkeypatch.setenv("KAIVIX_ZOHO_ENABLED", "1")
    monkeypatch.setenv("KAIVIX_ZOHO_DC", "com")
    monkeypatch.setattr(z.requests, "post", Mock(side_effect=AssertionError("no network")))
    monkeypatch.setattr(z.requests, "get", Mock(side_effect=AssertionError("no network")))


def response(body, status=200):
    return Mock(status_code=status, json=Mock(return_value=body))


def mock_api(org_id=z.ORG_ID, outcome=None):
    z.requests.post.side_effect = [
        response({"access_token": "fake", "api_domain": "https://www.zohoapis.com"}),
        outcome or response({"data": [{"code": "SUCCESS", "details": {"id": "42"}}]}, 201),
    ]
    z.requests.get.side_effect = [response({"org": [{"id": org_id}]})]


def test_opt_in_check_only_creates_one_fictional_lead(monkeypatch):
    service = Mock()
    service.get_by_email.side_effect = [None, object()]
    monkeypatch.setattr("services.lead_service.LeadService", Mock(return_value=service))
    z._verify_pipeline()
    z._verify_pipeline()
    service.save.assert_called_once()
    assert service.save.call_args.args[0]["email"].endswith("@example.com")
    assert service.save.call_args.kwargs == {"business_id": "kaivix"}


def test_wrong_account_blocks_creation():
    mock_api("wrong")
    with pytest.raises(RuntimeError, match="outside Kaivix"):
        z.Client().create({"Phone": "5550100"})
    assert z.requests.post.call_count == 1


def test_post_only_new_leads_without_workflows_or_private_notes():
    mock_api()
    payload = z.fields(dict(name="Ada Test", company="Demo", email="a@example.com",
                            notes="private", conversation_id="private", phone="+12025550123"))
    assert z.Client().create(payload) == "sent"
    args, kw = z.requests.post.call_args
    assert args[0] == "https://www.zohoapis.com/crm/v8/Leads"
    assert kw["json"] == {"data": [payload], "trigger": []}
    assert payload["Last_Name"] == "Test" and payload["First_Name"] == "Ada"
    assert "private" not in str(payload)
    assert kw["allow_redirects"] is False


@pytest.mark.parametrize("status,state", [(400, "review"), (429, "pending"), (503, "review"), (401, "pending")])
def test_post_outcomes(status, state):
    mock_api(outcome=response({"data": [{"code": "DUPLICATE_DATA"}]}, status))
    assert z.Client().create({"Phone": "5550100"}) == state


def test_phone_callback_is_scoped_to_kaivix(monkeypatch):
    engine = Mock(business_id="kaivix")
    save = Mock()
    monkeypatch.setattr(z, "capture_phone", save)
    lead = LeadProfile(phone="+12025550123")
    ConversationEngine._sync_lead_to_crm(engine, "call-1", lead)
    data = z.fields(save.call_args.args[0])
    assert data["Phone"] == lead.phone and "Email" not in data
    assert data["Company"] == data["Last_Name"] == "Not provided"
    engine.business_id = "other"
    ConversationEngine._sync_lead_to_crm(engine, "call-2", lead)
    save.assert_called_once()


def test_no_cross_tenant_or_offline_export(monkeypatch):
    cur = Mock()
    sample = {"email": "test@example.com"}
    z.enqueue(cur, sample, "other", new=True)
    z.enqueue(cur, sample, "kaivix", new=False)
    z.enqueue(cur, {"phone": "???", "conversation_id": "t"}, "kaivix", new=True)
    monkeypatch.delenv("KAIVIX_ZOHO_ENABLED")
    z.enqueue(cur, sample, "kaivix", new=True)
    cur.execute.assert_not_called()


def test_missing_database_refuses_start(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        z._prepare()


def test_ambiguous_create_needs_review(monkeypatch):
    conn = Mock()
    conn.execute.return_value.fetchone.return_value = {"id": 42, "attempts": 1, "payload": {}}
    from contextlib import nullcontext
    monkeypatch.setattr(z.postgres, "get_connection", lambda: nullcontext(conn))
    client = Mock()
    client.create.side_effect = requests.Timeout()
    assert z.deliver_one(client)
    assert conn.execute.call_args.args[1] == ("review", "review", 42)
    client.create.assert_called_once()


def test_repeated_contact_enriches_only_pending_row():
    cur = Mock()
    z.enqueue(cur, {"phone": "2025550123", "conversation_id": "call"}, "kaivix", new=True)
    z.enqueue(cur, {"email": "a@example.com", "conversation_id": "call"}, "kaivix", new=False)
    insert, first, second = cur.execute.call_args_list
    assert "ON CONFLICT DO NOTHING" in insert.args[0]
    assert "state = 'pending'" in second.args[0]
    assert first.args[1][2] == second.args[1][2] == insert.args[1][0]


@pytest.mark.skipif(not os.getenv("KAIVIX_TEST_PG_DSN"), reason="needs local disposable Postgres")
def test_postgres_phone_correction_then_email(monkeypatch):
    from contextlib import nullcontext
    import psycopg
    from psycopg.rows import dict_row
    dsn = os.environ["KAIVIX_TEST_PG_DSN"]
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    assert params.get("host") in {"127.0.0.1", "::1"}
    assert "hostaddr" not in params and "service" not in params
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute("SET LOCAL search_path TO pg_temp")
        conn.execute("""CREATE TEMP TABLE kaivix_zoho_delivery (
            id bigserial PRIMARY KEY, thread_key text UNIQUE, email_key text UNIQUE,
            payload jsonb, state text DEFAULT 'pending', attempts int DEFAULT 0,
            due timestamptz DEFAULT now())""")
        monkeypatch.setattr(z.postgres, "get_connection", lambda: nullcontext(conn))
        cur = conn.cursor()
        for values in ({"phone": "2025550101"}, {"phone": "2025550102"},
                       {"email": "a@example.com"}, {"email": "a@example.com"}):
            z.enqueue(cur, dict(values, conversation_id="abc"), "kaivix", new=True)
        client = Mock()
        client.create.return_value = "sent"
        assert z.deliver_one(client)
        assert not z.deliver_one(client)
        record = client.create.call_args.args[0]
        assert record["Phone"] == "2025550102" and record["Email"] == "a@example.com"
        assert conn.execute("SELECT state,payload FROM kaivix_zoho_delivery").fetchall() == [
            {"state": "sent", "payload": None}]
