"""Confirm a standalone US callback number using only the current call's turns."""
import re

from core_ai.voice_sales import asks_to_repeat


_DIGITS = dict(zip("zero one two three four five six seven eight nine".split(), "0123456789"))
_DIGITS["oh"] = "0"
_REPEAT = "Could you say your full callback number again, one digit at a time?"


def _candidate(text: str, *, bare: bool = False) -> str | None:
    """None means unrelated speech. Empty means a number needs clarification."""
    phrase = text.casefold().strip().rstrip(".!").replace("’", "'")
    if bare:
        phrase = re.sub(r"^no[, ]+(?:(?:it's|it is|i meant) )?", "", phrase)
    prefix = re.match(
        r"^(?:my (?:phone |callback |cell |mobile )?number is|you can reach me at|"
        r"(?:please )?call me (?:back )?at)\b[:, ]*", phrase
    )
    if not prefix and not bare:
        return None
    value = phrase[prefix.end():] if prefix else phrase
    tokens = re.sub(r"[(),.+\-]", " ", value).split()
    parts = [_DIGITS.get(token, token) for token in tokens]
    if not parts or not all(re.fullmatch("[0-9]+", part) for part in parts):
        return None
    digits = "".join(parts)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if not re.fullmatch(r"[2-9][0-9]{2}[2-9][0-9]{6}", digits):
        return ""
    return digits


def _readback(number: str) -> str:
    groups = (number[:3], number[3:6], number[6:])
    spoken = ", ".join(" ".join(group) for group in groups)
    return f"I heard {spoken}. Is that the right callback number?"


def callback_turn(history: list[dict]) -> tuple[str, str] | None:
    """Return a spoken reply and optional confirmed phone. Never trust a
    number from a model reply alone or interpret an unrelated yes as consent.
    """
    if not history or history[-1].get("role") != "user":
        return None
    current = history[-1]["content"]
    previous = history[-2] if len(history) >= 2 else {}
    prompt = previous.get("content") if previous.get("role") == "assistant" else ""
    bare = prompt == _REPEAT
    if (
        prompt and prompt.startswith("I heard ") and len(history) >= 3
        and history[-3].get("role") == "user"
    ):
        # A replay must be the exact same assistant message, immediately
        # preceded by an explicit repeat request. Never skip a topic change.
        index = len(history) - 3
        while (index >= 2 and asks_to_repeat(history[index]["content"])
               and history[index - 1].get("role") == "assistant"
               and history[index - 1].get("content") == prompt
               and history[index - 2].get("role") == "user"):
            index -= 2
        prior = _candidate(history[index]["content"], bare=True)
        if prior and prompt == _readback(prior):
            answer = current.casefold().strip().rstrip(".!").replace("’", "'")
            if answer in {"yes", "yes please", "yes, that's right", "correct", "that's right"}:
                return "Thanks for confirming your number.", "+1" + prior
            if answer in {"no", "nope", "that's wrong", "incorrect"}:
                return _REPEAT, ""
            bare = True

    number = _candidate(current, bare=bare)
    if number is None:
        return None
    return (_readback(number) if number else _REPEAT), ""
