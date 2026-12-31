"""Deterministic checks for explicit requests and unsupported claims."""
import re


def opts_out(message):
    text = message.casefold().replace("’", "'")
    return bool(re.search(
        r"\b(?:(?:do not|don't|never|stop|quit|please stop) "
        r"(?:call|calling|email|emailing|contact|contacting|text|texting|messaging) (?:me|us)"
        r"|remove me from (?:your|the) (?:mailing |email )?list"
        r"|no more (?:calls|emails|texts)|unsubscribe me)\b"
        r"|^\s*(?:unsubscribe|stop)[.! ]*$", text
    ))


def guard_claims(response, result):
    text = response.casefold().replace("’", "'")
    if re.search(r"\b(?:we|i|kaivix) (?:can |will )?(?:guarantee|promise)\b"
                 r"[^.!?]*\b(?:revenue|sales|leads|profit|conversions|roi)\b", text):
        return "I can't guarantee sales results. How many inquiries do you miss in a typical week?"
    verified = (isinstance(result, dict) and result.get("name") == "send_overview_email"
                and result.get("success") is True)
    if not verified and re.search(
        r"\b(?:i|we)(?:'ve| have)? (?:just |already )?(?:emailed|sent (?:you )?(?:an? |the |your )?(?:email|overview))\b"
        r"|\b(?:email|overview) (?:was|has been) sent\b", text
    ):
        return "I can't confirm an email was sent. Would you like the overview here?"
    return response
