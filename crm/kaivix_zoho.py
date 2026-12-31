"""Create-only Zoho delivery for new Kaivix inquiries. Never scan legacy leads."""
import asyncio
import hashlib
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager

import requests

from database import postgres

LOG = logging.getLogger(__name__)
ORG_ID = "7605727000000020005"  # Confirmed on Kaivix Lab's Zoho /org record.
SECRETS = ("KAIVIX_ZOHO_CLIENT_ID", "KAIVIX_ZOHO_CLIENT_SECRET", "KAIVIX_ZOHO_REFRESH_TOKEN")


def enabled(business_id):
    return business_id == "kaivix" and os.getenv("KAIVIX_ZOHO_ENABLED") == "1"


def _clean(value):
    return str(value or "").strip()


def fields(lead):
    """Only send contact data. No transcript, internal scoring, or credentials."""
    email = _clean(lead.get("email"))
    phone = _clean(lead.get("phone"))
    record = {}
    if len(email) <= 100 and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        record["Email"] = email
    if len(phone) <= 30 and re.fullmatch(r"\+?[\d ().-]+", phone) and 7 <= len(re.sub(r"\D", "", phone)) <= 15:
        record["Phone"] = phone
    if not record:
        return {}
    name = _clean(lead.get("name")).rsplit(None, 1)
    if len(name) == 2:
        record["First_Name"] = name[0][:40]
    record["Last_Name"] = name[-1][:80] if name else "Not provided"
    record["Company"] = (_clean(lead.get("company")) or _clean(lead.get("business")) or "Not provided")[:200]
    record["Description"] = "New Kaivix inquiry. Verify any missing details before follow-up."
    return record


def _key(value):
    return hashlib.sha256(value.encode()).hexdigest() if value else None


def suppress(conversation_id, business_id):
    """Block pending and future creates for this thread, even across restarts."""
    thread = _key(_clean(conversation_id))
    if not enabled(business_id) or not thread:
        return
    with postgres.get_connection() as conn:
        row = conn.execute("""
            INSERT INTO kaivix_zoho_delivery (thread_key, state, payload)
            VALUES (%s, 'suppressed', NULL)
            ON CONFLICT (thread_key) DO UPDATE SET payload = NULL,
                state = CASE WHEN kaivix_zoho_delivery.state IN ('pending', 'suppressed')
                             THEN 'suppressed' ELSE 'review_opt_out' END
            RETURNING id, state
        """, (thread,)).fetchone()
    if row["state"] == "review_opt_out":
        LOG.warning("Kaivix Zoho delivery %s needs manual opt-out review", row["id"])


def website_contact(cur, email, name, *, new, declined):
    """Only hold the matching form delivery. A public form cannot modify chat leads."""
    if not enabled("kaivix"):
        return
    address = email.casefold()
    thread = _key("website-inquiry:" + address)
    email_key = _key(address)
    if declined:
        # A typed email alone is not proof of identity. Flag for review,
        # never delete contacts or claim a completed CRM unsubscribe.
        cur.execute("""
            UPDATE kaivix_zoho_delivery SET state='review_opt_out'
            WHERE thread_key=%s AND email_key=%s AND state IN ('pending','sending','sent','review')
        """, (thread, email_key))
        return
    if new:
        data = fields({"email": email, "name": name})
        if "Email" not in data:
            raise ValueError("Unsupported contact address")
        data["Description"] = "Kaivix website inquiry. Check the dashboard notes before follow-up."
        cur.execute("""
            INSERT INTO kaivix_zoho_delivery (thread_key, email_key, payload)
            VALUES (%s, %s, %s::jsonb) ON CONFLICT DO NOTHING
        """, (thread, email_key, json.dumps(data)))


def enqueue(cur, lead, business_id, *, new):
    """Enqueue alongside a new insert, or enrich a still-pending conversation."""
    if not enabled(business_id):
        return
    data = fields(lead)
    if not data:
        return
    email = _key(data.get("Email", "").casefold())
    thread = _key(_clean(lead.get("conversation_id")))
    if not email and not thread:
        return
    if new:
        cur.execute("""
            INSERT INTO kaivix_zoho_delivery (thread_key, email_key, payload)
            VALUES (%s, %s, %s::jsonb) ON CONFLICT DO NOTHING
        """, (thread, email, json.dumps(data)))
    # A phone-only conversation can acquire an email without a second create.
    # Keep separate calls separate even when households share a phone.
    if thread:
        updates = {k: v for k, v in data.items() if v != "Not provided"}
        cur.execute("""
            UPDATE kaivix_zoho_delivery AS d
            SET payload = payload || %s::jsonb,
                email_key = coalesce(%s::text, email_key)
            WHERE thread_key = %s AND state = 'pending'
              AND NOT EXISTS (SELECT 1 FROM kaivix_zoho_delivery AS prior
                              WHERE prior.email_key = %s AND prior.id <> d.id)
        """, (json.dumps(updates), email, thread, email))
        if email and cur.rowcount == 0:
            # A conflicting address must not leave an obsolete address deliverable.
            cur.execute("""
                UPDATE kaivix_zoho_delivery SET state='review', payload=NULL
                WHERE thread_key=%s AND state='pending' AND email_key IS DISTINCT FROM %s
            """, (thread, email))


def capture_phone(lead, conversation_id, business_id):
    if not enabled(business_id) or not conversation_id or not _clean(lead.get("phone")):
        return
    with postgres.get_connection() as conn:
        enqueue(conn.cursor(), dict(lead, conversation_id=conversation_id), business_id, new=True)


class Client:
    """One worker per process. Verify the exact organization on every refresh."""
    def __init__(self):
        self.until = 0
        self.headers = {}
        self.base = ""

    def authenticate(self):
        if self.until > time.monotonic():
            return
        dc = os.getenv("KAIVIX_ZOHO_DC", "")
        if dc not in {"com", "eu", "in", "com.au", "jp", "sa"}:
            raise ValueError("Set the verified Zoho data center suffix")
        response = requests.post(
            f"https://accounts.zoho.{dc}/oauth/v2/token",
            data=dict(grant_type="refresh_token", client_id=os.environ[SECRETS[0]],
                      client_secret=os.environ[SECRETS[1]], refresh_token=os.environ[SECRETS[2]]),
            timeout=(4, 10), allow_redirects=False,
        )
        token = response.json()
        if response.status_code != 200 or not token.get("access_token") or token.get("api_domain") != f"https://www.zohoapis.{dc}":
            raise RuntimeError("Zoho credential or region check failed")
        base = token["api_domain"] + "/crm/v8"
        headers = {"Authorization": "Zoho-oauthtoken " + token["access_token"]}
        check = requests.get(base + "/org", headers=headers, timeout=(4, 10), allow_redirects=False)
        orgs = check.json().get("org", [])
        if check.status_code != 200 or len(orgs) != 1 or str(orgs[0].get("id")) != ORG_ID:
            raise RuntimeError("Refusing delivery outside Kaivix Lab")
        self.headers, self.base = headers, base
        self.until = time.monotonic() + max(0, min(int(token.get("expires_in", 3600)), 3600) - 120)

    def create(self, payload):
        self.authenticate()
        response = requests.post(
            self.base + "/Leads", headers=self.headers,
            json={"data": [payload], "trigger": []},
            timeout=(4, 12), allow_redirects=False,
        )
        if response.status_code in (401, 429):
            if response.status_code == 401:
                self.until = 0
            return "pending"
        if response.status_code in (200, 201):
            rows = response.json().get("data", [])
            if len(rows) == 1 and rows[0].get("code") == "SUCCESS" and rows[0].get("details", {}).get("id"):
                return "sent"
        # Duplicate, validation failure or ambiguous result: never update an
        # existing record and never automatically replay a possibly accepted POST.
        return "review"


def _prepare():
    if not postgres.is_configured() or not all(os.getenv(k, "").strip() for k in SECRETS):
        raise RuntimeError("Kaivix Zoho requires DATABASE_URL and dedicated OAuth settings")
    with postgres.get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS kaivix_zoho_delivery (
                id bigserial PRIMARY KEY, thread_key text UNIQUE, email_key text UNIQUE,
                payload jsonb, state text NOT NULL DEFAULT 'pending',
                attempts int NOT NULL DEFAULT 0,
                due timestamptz NOT NULL DEFAULT now() + interval '90 seconds'
            )
        """)


def deliver_one(client):
    with postgres.get_connection() as conn:
        # Commit the claim before network I/O. An interrupted write requires review.
        conn.execute("""UPDATE kaivix_zoho_delivery SET state='review'
                        WHERE state='sending' AND due < now() - interval '5 minutes'""")
        row = conn.execute("""
            UPDATE kaivix_zoho_delivery SET state='sending', attempts=attempts+1, due=now()
            WHERE id = (SELECT id FROM kaivix_zoho_delivery
                        WHERE state='pending' AND due <= now()
                        ORDER BY due LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING id, payload, attempts
        """).fetchone()
    if not row:
        return False
    try:
        state = client.create(row["payload"])
    except Exception:
        state = "review"
    if state == "pending" and row["attempts"] >= 3:
        state = "review"
    with postgres.get_connection() as conn:
        conn.execute("""
            UPDATE kaivix_zoho_delivery SET state=%s, due=now()+interval '5 minutes',
                payload=CASE WHEN %s='sent' THEN NULL ELSE payload END
            WHERE id=%s AND state='sending'
        """, (state, state, row["id"]))
    if state == "review":
        LOG.error("Kaivix Zoho delivery %s needs manual review", row["id"])
    return True


async def _worker(client, stop):
    while not stop.is_set():
        try:
            if await asyncio.to_thread(deliver_one, client):
                continue
        except Exception:
            LOG.error("Kaivix Zoho queue unavailable")
        try:
            await asyncio.wait_for(stop.wait(), timeout=10)
        except asyncio.TimeoutError:
            pass


def _verify_pipeline():
    """Optional one-record check. No public test endpoint or customer data."""
    from services.lead_service import LeadService

    email = "kaivix-check-20261228-2041@example.com"
    service = LeadService(crm_provider="postgres")
    if service.get_by_email(email, business_id="kaivix") is None:
        service.save({"email": email, "name": "Kaivix Test",
                      "company": "Kaivix Lab TEST - Do not contact",
                      "conversation_id": "kaivix-setup-check-20261228-2041"},
                     business_id="kaivix")


@asynccontextmanager
async def lifespan(app):
    if not enabled("kaivix"):
        yield
        return
    await asyncio.to_thread(_prepare)
    client = Client()
    await asyncio.to_thread(client.authenticate)
    if os.getenv("KAIVIX_ZOHO_CHECK") == "1":
        await asyncio.to_thread(_verify_pipeline)
    stop = asyncio.Event()
    task = asyncio.create_task(_worker(client, stop))
    try:
        yield
    finally:
        stop.set()
        await task
