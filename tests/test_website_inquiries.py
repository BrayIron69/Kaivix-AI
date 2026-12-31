"""Exercise the website transaction with synthetic data and no external services."""
import json
import os
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routers import website


class Cursor:
    def __init__(self, db):
        self.db = db

    def execute(self, query, args):
        sql = query.replace("%s", "?").replace("::jsonb", "").replace(" FOR UPDATE", "")
        self.result = self.db.execute(sql, args)
        self.rowcount = self.result.rowcount
        return self.result


class LocalDB(sqlite3.Connection):
    def cursor(self):
        return Cursor(self)


@pytest.fixture
def site(monkeypatch):
    db = sqlite3.connect(":memory:", factory=LocalDB, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE leads (id INTEGER PRIMARY KEY, business_id TEXT, email TEXT,
                            name TEXT, notes TEXT, UNIQUE(business_id,email));
        CREATE TABLE kaivix_zoho_delivery (thread_key TEXT UNIQUE, email_key TEXT UNIQUE,
            payload TEXT, state TEXT DEFAULT 'pending');
    """)
    monkeypatch.setenv("KAIVIX_ZOHO_ENABLED", "1")
    monkeypatch.setattr(website.postgres, "is_configured", lambda: True)
    monkeypatch.setattr(website.postgres, "get_connection", lambda: db)
    website._windows.clear()
    app = FastAPI()
    app.include_router(website.router)
    with TestClient(app, headers={"Origin": "https://www.kaivixlab.com"}) as client:
        yield client, db
    db.close()


def send(client, **fields):
    return client.post("/website/inquiries", json={"email": "Test@example.com", **fields})


def test_new_then_repeat(site):
    client, db = site
    for message in ("Demo", "Demo", "Pricing"):
        result = send(client, name="Ada Lee", message=message)
        assert result.status_code == 202 and result.json() == {"accepted": True}
    lead, = db.execute("SELECT * FROM leads")
    assert lead["business_id"] == "kaivix"
    assert lead["notes"].count("Demo") == 1 and "Pricing" in lead["notes"]
    row, = db.execute("SELECT * FROM kaivix_zoho_delivery")
    assert json.loads(row["payload"])["Email"] == "test@example.com"
    assert "Demo" not in row["payload"]


def test_legacy_and_opt_out(site):
    client, db = site
    db.execute("INSERT INTO leads VALUES (1,'kaivix','TEST@example.com','Original','Keep')")
    send(client, name="Changed", message="New inquiry")
    send(client, email="other@example.com", message="Do not call me")
    assert db.execute("SELECT count(*) FROM kaivix_zoho_delivery").fetchone()[0] == 0
    original = db.execute("SELECT * FROM leads WHERE id=1").fetchone()
    assert original["name"] == "Original" and original["notes"].startswith("Keep")


def test_failure_rolls_back(site, monkeypatch):
    client, db = site
    db.execute("DROP TABLE kaivix_zoho_delivery")
    assert send(client).status_code == 503
    assert db.execute("SELECT count(*) FROM leads").fetchone()[0] == 0
    monkeypatch.setenv("KAIVIX_ZOHO_ENABLED", "0")
    assert send(client).status_code == 503


@pytest.mark.parametrize("state", ["pending", "sending", "sent", "review"])
def test_repeat_opt_out_holds_only_matching_form_delivery(site, state):
    client, db = site
    assert send(client, message="Show me a demo").status_code == 202
    db.execute("UPDATE kaivix_zoho_delivery SET state=?", (state,))
    assert send(client, email="other@example.com").status_code == 202
    for msg in ("Take me off your list", "Take me off your list", "Thanks"):
        assert send(client, email="TEST@example.com", message=msg).status_code == 202
    rows = dict(db.execute("SELECT email_key, state FROM kaivix_zoho_delivery"))
    assert rows == {website.zoho._key("test@example.com"): "review_opt_out",
                    website.zoho._key("other@example.com"): "pending"}


def test_public_form_cannot_suppress_chat(site):
    client, db = site
    db.execute("INSERT INTO kaivix_zoho_delivery(thread_key,email_key) VALUES (?,?)",
               ("chat", website.zoho._key("test@example.com")))
    assert send(client, message="Don't contact me").status_code == 202
    assert db.execute("SELECT state FROM kaivix_zoho_delivery").fetchone()[0] == "pending"


@pytest.mark.skipif(not os.getenv("KAIVIX_TEST_PG_DSN"), reason="needs local disposable Postgres")
def test_form_delivery_postgres(monkeypatch):
    from contextlib import nullcontext
    import psycopg
    from psycopg.rows import dict_row

    dsn = os.environ["KAIVIX_TEST_PG_DSN"]
    params = psycopg.conninfo.conninfo_to_dict(dsn)
    if params.get("host") not in {"127.0.0.1", "::1"} or "hostaddr" in params or "service" in params:
        pytest.fail("Use a local disposable database")
    monkeypatch.setenv("KAIVIX_ZOHO_ENABLED", "1")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        conn.execute("SET LOCAL search_path TO pg_temp")
        conn.execute("""CREATE TEMP TABLE leads (id serial PRIMARY KEY, business_id text,
                      name text, email text, notes text, UNIQUE(business_id, email))""")
        conn.execute("""CREATE TEMP TABLE kaivix_zoho_delivery (
                      thread_key text UNIQUE, email_key text UNIQUE, payload jsonb,
                      state text DEFAULT 'pending')""")
        monkeypatch.setattr(website.postgres, "get_connection", lambda: nullcontext(conn))
        for message in ("Show me a demo", "Please take me off your list", "Thanks"):
            website._save(website.Inquiry(email="test@example.com", message=message))
        assert conn.execute("SELECT state FROM kaivix_zoho_delivery").fetchall() == [
            {"state": "review_opt_out"}]
        assert conn.execute("SELECT count(*) AS n FROM leads").fetchone()["n"] == 1


def test_validate_and_throttle(site):
    client, db = site
    for fields in ({"email": "bad"}, {"website": "spam"}, {"message": "a"*2001},
                   {"business_id": "other"}, {"status": "Closed"}):
        assert send(client, **fields).status_code == 422
    assert client.post("/website/inquiries", json={"email": "a@example.com"},
                       headers={"origin": "https://example.org"}).status_code == 403
    for _ in range(10):
        assert send(client).status_code == 202
    assert send(client).status_code == 429
