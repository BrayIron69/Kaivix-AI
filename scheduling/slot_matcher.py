import re
from typing import Optional

# Case-insensitive ordinal words, in 0-based-index order (i.e.
# _ORDINAL_WORDS[0] == "first" -> index 0). Only the ordinals that could
# plausibly apply to _MAX_RETURNED_SLOTS (3) worth of offered slots --
# there is never a 4th slot offered today, so no "fourth" etc.
_ORDINAL_WORDS = ["first", "second", "third"]

# Only an affirmative choice may cause a calendar write. Never search
# arbitrary sentences for digits, ordinals, dates or business quantities.
_CHOICE = re.compile(
    r"(?:(?:yes|ok(?:ay)?|sure|please)[, ]+)?"
    r"(?:(?:i'll take|i will take|i choose|i prefer|let's do|let's go with|"
    r"book(?: me for)?|go with|pick|confirm|schedule) )?"
    r"(?:the )?(?:(?:option|number|slot|choice) )?#? *"
    r"(?:(?P<ordinal>first|second|third)(?: one)?|(?P<number>[1-9]|one|two|three))"
    r"(?: (?:slot|option))?(?: (?:works(?: for me)?|is fine|sounds good|is good))?"
    r"(?:[, ]+(?:please|thanks|thank you))?[.!]*"
)


def match_offered_slot(user_message: str, offered_slots: list[str]) -> Optional[int]:
    """
    Resolve a visitor's reply to one of the slots most recently offered
    to them, by 0-based index into `offered_slots`.

    Accept a short selection by digit, spoken number or ordinal.

    Deliberately does NOT attempt fuzzy date/time text matching (e.g.
    trying to match "Tuesday" or "2pm" against the slot text itself) --
    ambiguity must return None, never a guess, since a wrong match here
    means booking the wrong real calendar event. Returns None if
    `offered_slots` is empty, or nothing in `user_message` is a clear,
    unambiguous match.
    """
    if not offered_slots or not user_message:
        return None

    message = " ".join(user_message.casefold().replace("’", "'").split())
    match = _CHOICE.fullmatch(message)
    if not match:
        return None
    choice = match["ordinal"] or match["number"]
    if choice.isdigit():
        index = int(choice) - 1
    elif choice in _ORDINAL_WORDS:
        index = _ORDINAL_WORDS.index(choice)
    else:
        index = ["one", "two", "three"].index(choice)
    return index if index < len(offered_slots) else None
