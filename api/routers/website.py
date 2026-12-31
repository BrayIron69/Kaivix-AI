"""Write-only website intake. Never expose the authenticated leads API."""
from collections import OrderedDict
import logging
from threading import Lock
from time import monotonic

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from core_ai.chat_safety import opts_out
from crm import kaivix_zoho as zoho
from database import postgres

router = APIRouter()
_sites = {"https://kaivixlab.com", "https://www.kaivixlab.com"}
_windows = OrderedDict()
_lock = Lock()


class Inquiry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(default="", max_length=120)
    email: EmailStr = Field(max_length=100)
    message: str = Field(default="", max_length=2000)
    website: str = Field(default="", max_length=0)


def _allow(host):
    # Bounded, per-process burst control. Do not consume client-supplied IP headers.
    with _lock:
        now = monotonic()
        start, count = _windows.pop(host, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        _windows[host] = (start, count + 1)
        if len(_windows) > 4096:
            _windows.popitem(last=False)
        return count < 10


def _save(inquiry):
    email = str(inquiry.email).lower()
    note = "Website inquiry\n" + (inquiry.message or "Contact requested")
    with postgres.get_connection() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO leads (business_id, name, email, notes)
            SELECT 'kaivix', %s, %s, %s
            WHERE NOT EXISTS (
                SELECT 1 FROM leads WHERE business_id='kaivix' AND lower(email)=%s
            )
            ON CONFLICT (business_id, email) DO NOTHING
        """, (inquiry.name, email, note, email))
        if cur.rowcount == 1:
            if not opts_out(inquiry.message):
                zoho.enqueue(cur, {"email": email, "name": inquiry.name}, "kaivix", new=True)
            return
        # Keep incoming text separate from trusted lead fields. A retry of
        # the last message must not create another note or another CRM lead.
        row = cur.execute("""
            SELECT id, notes FROM leads WHERE business_id='kaivix' AND lower(email)=%s
            ORDER BY id LIMIT 1 FOR UPDATE
        """, (email,)).fetchone()
        previous = row["notes"] or ""
        if previous == note or previous.endswith("\n\n" + note):
            return
        if len(previous) + len(note) > 50000:
            raise ValueError("Manual follow-up needed")
        cur.execute("UPDATE leads SET notes=%s WHERE id=%s AND business_id='kaivix'",
                    ((previous + "\n\n" if previous else "") + note, row["id"]))


@router.post("/website/inquiries", status_code=202)
def submit(inquiry: Inquiry, request: Request):
    if request.headers.get("origin") not in _sites:
        raise HTTPException(403, "Use the Kaivix website.")
    if not _allow(request.client.host if request.client else "unknown"):
        raise HTTPException(429, "Please try again later.")
    if not zoho.enabled("kaivix") or not postgres.is_configured():
        raise HTTPException(503, "Intake unavailable.")
    try:
        _save(inquiry)
    except Exception:
        logging.getLogger(__name__).error("Website inquiry transaction failed")
        raise HTTPException(503, "Intake unavailable.") from None
    return {"accepted": True}
