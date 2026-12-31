"""Kaivix sales decisions from the current request, separate from lead history."""
import re

from core_ai.intents import Intent


def normalize(value):
    return " ".join(value.casefold().replace("’", "'").split())


_INVITE = re.compile(
    r"\b(?:would you like|want to|shall we|should we|can i|interested in)\b"
    r"[^.?!]{0,65}\b(?:demo|discovery call|meeting|available times|time slots)\b[^.?!]*\?"
)
_DEMO = re.compile(
    r"\b(?:book|arrange|schedule|set up|request|hop on|show me|"
    r"(?:can|could|may) (?:we|i) (?:have|get|see)|(?:i|we)'d like|would like|want|ready for|interested in)\s+(?:(?:me|us) )?"
    r"(?:(?:a|an|the|your|my|our) )?(?:(?:free|quick|live|product|short|discovery|video) )*"
    r"(?:demo|demonstration|meeting|consultation|call)\b"
    r"|\b(?:send|share|give|show) (?:me |us )?(?:the |your )?(?:booking link|calendly|available times|time slots)\b"
    r"|\b(?:when (?:are you|can we) (?:free|available|meet)|what times (?:are|do) you (?:have|available))\b"
    r"|^(?:demo|a demo|demo please|let's book|let's schedule|book it|booking link|can we talk|let's talk)[.?!]*$"
)
_HOLD = re.compile(
    r"\b(?:not interested|maybe later|not ready|no,? thanks|no thank you|not now|"
    r"no (?:demo|meeting|call)|(?:don't|do not|can't|cannot|not going to|not looking to|never)"
    r" (?:want (?:to )?)?(?:(?:a|any|the) )?(?:book|schedule|meet|call|demo|meeting)|"
    r"(?:cancel|reschedule|postpone) (?:the |my |our |a )?(?:demo|meeting|call|appointment))\b"
)
_FIELD_CUES = {
    "name": r"your (?:full |first )?name|who (?:am i|do i) (?:speak|talk)|what (?:can|should) i call you",
    "company": r"company|business|agency|organization|brokerage",
    "email": r"e-?mail|best address",
    "budget": r"budget|spend|invest|price range|set aside",
    "timeline": r"timeline|how soon|go live|when (?:do|would|are|can)|time frame|launch date",
}


def recently_asked(field, messages):
    pattern = _FIELD_CUES.get(field)
    return bool(pattern and any(
        "?" in line and re.search(r"\b(?:" + pattern + r")\b", normalize(line))
        for line in messages
    ))


def sales_intent(message, previous, detected):
    """Differentiate a request for our demo from a question about our product."""
    text = normalize(message)
    if _HOLD.search(text) or (
        (_INVITE.search(normalize(previous)) or "which demo time" in normalize(previous)
         or "which option works" in normalize(previous)) and re.fullmatch(r"no[.!]*", text)
    ):
        return Intent.GOODBYE
    if re.fullmatch(r"(?:yes|sure|ok(?:ay)?|sounds good|let's do it)(?:,? please)?[.!]*", text):
        if _INVITE.search(normalize(previous)):
            return Intent.MEETING_REQUEST
    if re.search(r"\b(?:can|does|will|could) (?:your |the |our )?(?:ai|bot|agent|system|assistant|bray|it)\b", text):
        return Intent.PRODUCT_QUESTION
    if _DEMO.search(text) and not re.search(
        r"\b(?:if|unless|before|not|how much|don't|do not|without|instead of|won't|can't|"
        r"customers?|patients?|visitors?|clients?)\b", text
    ):
        return Intent.MEETING_REQUEST
    if detected == Intent.OBJECTION or re.search(r"\b(?:too pricey|too costly|over budget)\b", text):
        return Intent.OBJECTION
    if detected == Intent.PRICING:
        return Intent.PRICING
    if re.search(r"\b(?:ready to (?:start|move forward|buy)|how do (?:we|i) (?:get started|start)|"
                 r"next steps?|let's do it|send (?:me|us) a proposal|when can we start)\b", text):
        return Intent.BUYING_SIGNAL
    if detected in (Intent.MEETING_REQUEST, Intent.BUYING_SIGNAL):
        return Intent.PRODUCT_QUESTION
    return detected
