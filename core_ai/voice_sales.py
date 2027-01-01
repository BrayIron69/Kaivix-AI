"""Call handling and turn-specific coaching for Bray on Kaivix's sales line."""
from dataclasses import replace
import re

from core_ai.intents import Intent
from core_ai.unbacked_action_detector import UnbackedActionCategory


NO_VOICE_TIMES = (
    "I don't have any times to offer right now. "
    "You can choose a demo time using Book a call on our website."
)


VOICE_DECLINES = {
    UnbackedActionCategory.HUMAN_HANDOFF: (
        "I can't transfer this call. You can speak with the team by choosing "
        "Book a call on the Kaivix Lab website."
    ),
    UnbackedActionCategory.OUT_OF_CHAT_MESSAGE: (
        "I can't send that from this call. I can talk you through it now if you'd like."
    ),
    UnbackedActionCategory.ALTERNATE_BOOKING_MECHANISM: (
        "I can't send those times that way. Would you like me to check demo times now?"
    ),
}


def _plain(message):
    return " ".join(message.lower().replace("\u2019", "'").split()).strip(" .?!,")


def guard_voice_promises(reply):
    """A saved lead is not a scheduled callback or an active transfer."""
    text = _plain(reply)
    if re.search(
        r"\b(?:(?:i|we)(?:'ll| will| can) (?:now )?(?:transfer|connect|put) you (?:to|with|through)"
        r"|i(?:'m| am) (?:transferring|connecting) you"
        r"|(?:i|we|someone|our team|an agent)(?:'ll| will) (?:give you a call|call you|ring you)"
        r"|(?:i|we)(?:'ll| will) have (?:someone|our team|an agent) call you)\b", text
    ):
        return ("I can't arrange a callback or transfer this call. "
                "You can choose Book a call on the Kaivix Lab website.")
    return reply


def asks_to_repeat(message):
    return bool(re.fullmatch(
        r"(?:sorry[, ]+)?(?:(?:could|can|would) you (?:please )?)?"
        r"(?:repeat (?:that|yourself)|say that again|repeat)(?:,? please)?", _plain(message)
    ))


def call_control(message, history):
    """Only handle standalone call controls. Never re-run an earlier action."""
    text = _plain(message)
    previous = history[-2] if len(history) >= 2 else {}
    if (previous.get("role") == "assistant" and previous.get("content") == NO_VOICE_TIMES
            and text in {"is that confirmed", "am i booked", "is it booked", "is that booked",
                         "did you book it", "so am i booked"}):
        return "No, I haven't booked a new time. You can choose one on our website."
    if text in {"can you hear me", "hello can you hear me", "hello, can you hear me",
                "are you there", "hello are you there", "hello, are you there"}:
        return "Yes, I can hear you. Go ahead."
    if text in {"hold on", "one second", "give me a second", "one moment", "hang on",
                "just a moment", "just a second", "hold on a second"}:
        return "Sure, take your time."
    if text in {"who is this", "who am i talking to", "who am i speaking with"}:
        return "I'm Bray, the AI assistant at Kaivix Lab."
    if text in {"human", "representative", "let me speak to an agent", "operator", "human please"}:
        return VOICE_DECLINES[UnbackedActionCategory.HUMAN_HANDOFF]
    if asks_to_repeat(message):
        if previous.get("role") == "assistant" and previous.get("content"):
            return previous["content"]
        return "I'm Bray, the AI assistant at Kaivix Lab. How can I help?"
    return None


def coach(plan, intent, message, history):
    """Change conversation guidance only. Keep bookings, actions and refusals intact."""
    if (intent in (Intent.MEETING_REQUEST, Intent.GOODBYE) or plan.tool_request
            or plan.booking_confirmation or plan.booking_failed or plan.available_slots):
        return plan

    text = _plain(message)
    declined_email = any(
        re.search(r"\b(?:no email|(?:don't want to|won't|rather not|prefer not to) "
                  r"(?:give|share|provide)(?: you)? (?:my |an )?e-?mail)\b", _plain(m["content"]))
        for m in history if m.get("role") == "user"
    )
    direction = ""
    if re.search(r"\b(?:guarantee|prove|case stud(?:y|ies)|how do i know|any results)\b", text):
        direction = (
            "Offer a test with a fictional inquiry and a corrected callback number. "
            "Explain how to check the final handoff. Keep client names private and "
            "make no claims about conversion rates, revenue or active deployments."
        )
    elif re.search(r"\b(?:pay once|one[ -]time payment|why (?:a |the )?retainer)\b", text):
        direction = (
            "Explain what happens after setup with one specific example, such as "
            "updating call routing when staff change. Do not invent a one-time plan "
            "or imply they must subscribe to get a quote."
        )
    elif re.search(r"\b(?:too expensive|too pricey|over budget|can't afford)\b", text):
        direction = (
            "Acknowledge the cost concern. Never invent a price or discount. "
            "Suggest testing one narrow task first. Do not repeat the pricing pitch."
        )
    elif intent == Intent.PRICING or re.search(r"\b(?:monthly fee|retainer)\b", text):
        direction = (
            "Answer the cost question first. Separate one-time setup from recurring "
            "hosting, monitoring and updates. Never invent a price or discount. "
            "If scope is unclear, ask which single task they need covered."
        )
    elif re.search(
        r"\b(?:nobody|no one|no agent) (?:answers?|picks? up|calls? back)\b"
        r"|\b(?:my agent|the agent|our agent|the broker) "
        r"(?:doesn't (?:answer|call back|pick up)|is unavailable)\b"
        r"|\b(?:unclaimed (?:calls|leads|inquiries)|missed callbacks?|who (?:owns|takes) the callback)\b",
        text,
    ):
        direction = (
            "Explain a possible backup for an unanswered inquiry. A named person can "
            "acknowledge the callback, then a backup can review it if it stays unclaimed. "
            "Ask who should be the backup only if unknown. This is a proposed workflow. "
            "Do not claim anyone has been notified or promise a callback."
        )
    elif re.search(r"\b(?:showing|tour) (?:confirmed|booked)|\bconfirm (?:a |the |my )?(?:showing|tour)\b", text):
        direction = (
            "Distinguish a requested viewing window from a confirmed appointment. "
            "Only the brokerage or its connected calendar can confirm a showing. "
            "Do not claim access to live listings, offer Kaivix demo slots or ask for contact details."
        )
    elif re.search(r"\b(?:why (?:should|would) (?:i|we) switch|what makes you different)\b", text):
        direction = (
            "Compare one identical inquiry using their current process and a demo. "
            "Suggest checking accuracy and delivery to the right person. "
            "Avoid claims about competitors or pressure to switch."
        )
    elif re.search(r"\b(?:already (?:have|use|pay|work with)|use (?:a receptionist|another service))\b", text):
        direction = (
            "Respect the existing team or provider. Explore one gap such as overflow, "
            "without assuming there is one. If they have explained the gap, build on it."
        )
    elif re.search(r"\b(?:needs? (?:those|the|these) (?:messages|leads|inquiries)|"
                   r"send (?:those|the|these) (?:messages|leads|inquiries) to)\b", text):
        direction = (
            "Use the recipient they just named. Give an example of what that person "
            "would receive, such as the reason for calling and a confirmed number. "
            "Ask which detail would help them act, only if unknown. Nothing has been sent."
        )
    elif re.search(r"\b(?:miss(?:ed|ing)? (?:our |some )?calls|after[ -]hours|voicemail|overflow|weekends?)\b", text):
        direction = (
            "Use the caller's example to describe one missed-call workflow. Find out "
            "who should receive the inquiry if unknown. If known, ask what information "
            "they need. Do not repeat a question they answered."
        )
    elif intent == Intent.OBJECTION:
        direction = (
            "Reflect their specific concern briefly. Offer one concrete way to test "
            "it. Let them decide whether to continue. Skip the contact questions."
        )
    elif plan.strategy.startswith("collect_missing_field:"):
        direction = (
            "Follow the caller's last point. Learn one missing part of their workflow "
            "before asking for personal details. Once the problem and desired outcome "
            "are clear, offer to demonstrate that specific handoff once."
        )

    if declined_email:
        direction = (direction or "Answer the caller's current question.") + (
            " They declined email. Continue on this call without requesting contact details."
        )
    if not direction:
        return plan
    strategy = plan.strategy
    if strategy.startswith("collect_missing_field:"):
        strategy = "understand_call_workflow"
    return replace(plan, strategy=strategy, next_question=direction)
