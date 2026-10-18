"""
Deterministic checks applied to every generated reply before it is stored
or returned.

The prompt tells the model not to invent prices, fake bookings, claim to be
human or read URLs aloud on a call; these guards are what make those rules
hold when the model ignores them. Each one either passes the response
through or replaces it wholesale.

A mixin rather than free functions because the guards read engine state
(business config, logger, lead lookups) through `self`; ConversationEngine
inherits it.
"""

import re
from typing import Optional
from urllib.parse import urlparse

from core_ai.booking_claim_guard import (
    claims_a_booking_happened,
    states_specific_availability,
)
from core_ai.conversation_plan import ConversationPlan
from core_ai.lead_profile import LeadProfile
from core_ai.pricing_guard import (
    PRICE_DEFLECTION_RESPONSE,
    amounts_stated_by,
    find_unapproved_figures,
)


class ResponseGuardsMixin:
    # ------------------------------------------------------------------
    # Invented pricing
    # ------------------------------------------------------------------

    def _guard_against_invented_price(self, conversation_id: str, response: str) -> str:
        """
        Replace any response quoting a dollar figure Bray is not allowed
        to say, and log loudly that it happened.

        Returns `response` unchanged when it is clean -- which is the
        overwhelmingly common case, so a normal pricing conversation
        (shape, not numbers, per pricing.md's policy) is untouched.

        The whole response is replaced rather than the figures redacted:
        removing the numbers leaves the sentence around them still
        asserting that a specific price exists, which is the same false
        claim with the digits filed off.

        Logged at error level with the offending figures because this
        firing means the model attempted to quote an invented price to a
        real visitor. It is caught, but it is not routine, and it is the
        only signal that would show the rate moving.
        """
        # Figures the VISITOR themselves used this conversation are not
        # invented prices -- repeating a budget back to the person who
        # just stated it is listening, not quoting. Without this, a
        # visitor saying "our budget is 20000 dollars" had Bray's entire
        # reply replaced by the deflection, twice in one real test
        # conversation. Read from stored history rather than only this
        # turn's message, so it still holds several turns later.
        visitor_stated = amounts_stated_by(self.memory.get_conversation(conversation_id))

        unapproved = find_unapproved_figures(response, visitor_stated=visitor_stated)
        if not unapproved:
            return response

        self.logger.error(
            f"[PricingGuard] Blocked an invented price before it reached the "
            f"visitor (conversation_id={conversation_id}, "
            f"business_id={self.business_id!r}): figures={unapproved}"
        )
        return PRICE_DEFLECTION_RESPONSE

    # ------------------------------------------------------------------
    # Garbled email confirmation
    # ------------------------------------------------------------------

    def _guard_against_fabricated_scheduling(
        self,
        conversation_id: str,
        response: str,
        plan: ConversationPlan,
        channel: str,
        lead: LeadProfile,
    ) -> str:
        """
        Deterministic backstop for ENGINE_RULES rule 11, covering the
        two scheduling fabrications seen in a real test conversation:
        offering time slots that no calendar ever returned, and claiming
        a booking succeeded when nothing was booked.

        The plan is the sole authority on both. plan.available_slots is
        set only by _maybe_attach_availability, from real free/busy
        windows; plan.booking_confirmation is set only by
        _maybe_resolve_booking, after create_event actually succeeded.
        Neither is ever set by PlanningEngine or by the model. So a
        response asserting either while the corresponding field is empty
        is, by construction, inventing it.

        Whole-response replacement, same reasoning as
        _guard_against_invented_price and _guard_against_spoken_url:
        deleting the invented time leaves the surrounding sentences
        still built around a meeting that was never arranged, and a
        half-corrected booking claim is worse than a clean, honest one.

        The booking claim is checked FIRST. A fabricated confirmation is
        the more damaging of the two -- a visitor who believes a demo is
        on the calendar will simply not turn up to one that does not
        exist -- and a response can easily do both at once.
        """
        has_real_slots = bool(getattr(plan, "available_slots", None))
        has_real_booking = bool(getattr(plan, "booking_confirmation", "") or "")

        if not has_real_booking and claims_a_booking_happened(response):
            self.logger.error(
                f"[BookingClaimGuard] Blocked a claimed booking that never "
                f"happened (conversation_id={conversation_id}, "
                f"business_id={self.business_id!r}): response={response!r}"
            )
            return self._honest_booking_fallback(conversation_id, channel, lead)

        # A confirmed booking legitimises stating its time, and by this
        # point available_slots has deliberately been cleared by
        # _maybe_resolve_booking -- so without this the confirmation turn
        # of the real, working flow would be flagged as invented
        # availability and replaced. Caught by
        # test_a_real_confirmed_booking_passes_through_untouched, not by
        # inspection.
        if has_real_booking:
            return response

        if not has_real_slots and states_specific_availability(response):
            self.logger.error(
                f"[BookingClaimGuard] Blocked invented availability -- no real "
                f"calendar slots were attached to this turn's plan "
                f"(conversation_id={conversation_id}, "
                f"business_id={self.business_id!r}): response={response!r}"
            )
            return self._honest_booking_fallback(conversation_id, channel, lead)

        return response

    def _honest_booking_fallback(
        self, conversation_id: str, channel: str, lead: LeadProfile
    ) -> str:
        """
        What to say instead of an invented time or an invented booking.

        Reuses _voice_booking_alternative for voice rather than defining
        a second spoken-safe fallback, so there stays exactly one
        definition of "the honest voice alternative" (see its
        docstring). Chat gets the real booking link, which is a genuine
        next step the visitor can act on -- the point is to replace a
        fabrication with something true and useful, not with a bare
        refusal.
        """
        if channel == "voice":
            return (
                "I can't put that in the calendar myself, so I don't want to "
                "say it's booked when it isn't. "
                + self._voice_booking_alternative(conversation_id, lead)
            )

        booking_link = self.business_config.persona.booking_link or ""
        return (
            "I don't want to say that's booked when I haven't actually got it "
            "on the calendar. You can pick a time that genuinely works here and "
            f"it'll be confirmed straight away: {booking_link}"
        )

    def _guard_against_garbled_email_confirmation(
        self, conversation_id: str, response: str, lead: LeadProfile
    ) -> str:
        """
        Replace a response that misstates the visitor's already-captured
        email, and log loudly that it happened.

        Built after a real call where a visitor gave their email
        correctly once ("It is oskar.m@yarbo.com"), then spelled it out
        letter by letter to confirm it ("O-S-C-A-R dot M at A-R-B-O dot
        com") -- EntityExtractor never overwrote the correctly stored
        value (its EMAIL_PATTERN requires a literal "@", which the
        spelled-out form never contains), but the model's own SPOKEN
        confirmation back to the visitor free-generated a garbled
        variant instead of quoting the real one: "Thanks for confirming
        oskar.m@. yorbo.com." Two separate bugs with two separate
        fixes -- this is the second one. A free-generated "read-back" is
        not a reliable quote of anything in its own context, the same
        class of failure _guard_against_invented_price and
        _guard_against_spoken_url already exist to catch for other facts
        the model must never approximate.

        A no-op unless BOTH: lead.email is already known (nothing to
        confirm against otherwise), and the response contains an "@" --
        the one reliable signal the model is attempting to state an
        email at all, so a normal turn that never mentions email is
        untouched. Requires an exact substring match against the real
        stored value; a close-but-wrong variant (dropped letter,
        different domain, a stray space) counts as "not confirmed" the
        same as a completely different address would -- the whole point
        is that nothing short of the real value passes.

        The whole response is replaced rather than the malformed
        fragment surgically edited: a garbled email does not reliably
        regex-match as a well-formed one (the real example above breaks
        EntityExtractor's own EMAIL_PATTERN on the stray space after
        "@."), so there is no reliable boundary to splice a correction
        into. A short, deterministic confirmation sentence containing
        the exact stored value is unambiguous where a partial edit would
        not be.
        """
        if not lead.email or "@" not in response:
            return response

        if lead.email in response:
            return response

        self.logger.error(
            f"[EmailConfirmationGuard] Blocked a garbled email confirmation "
            f"before it reached the visitor (conversation_id={conversation_id}, "
            f"business_id={self.business_id!r}): response={response!r} "
            f"stored_email={lead.email!r}"
        )
        return f"Just to confirm, I have your email as {lead.email}."

    # ------------------------------------------------------------------
    # AI identity disclosure
    # ------------------------------------------------------------------

    def _disclose_ai_identity(self) -> str:
        """
        The honest answer to "are you an AI?", owned by Python.

        Built from config (persona.ai_name, identity.business_name)
        rather than hardcoded, since this engine serves more than one
        business. Discloses first, in the opening clause, then keeps the
        conversation moving -- a real rep who gets asked this answers it
        straight and carries on, and a disclosure that kills the
        conversation would create pressure to weaken it later.
        """
        ai_name = self.business_config.persona.ai_name or "I"
        business_name = self.business_config.identity.business_name

        return (
            f"I'm an AI, not a human. I'm {ai_name}, the AI assistant for "
            f"{business_name}, and I can answer questions about what we build, "
            f"talk through your setup, and get a demo on the calendar. "
            f"What would be most useful?"
        )

    def _maybe_disclose_ai_identity(
        self, conversation_id: str, user_message: str
    ) -> Optional[str]:
        """
        Deterministic gate for "are you an AI?" in any phrasing.

        Returns Python-owned text when AIDisclosureDetector matches, or
        None when it doesn't (the normal pipeline runs as before, LLM
        included). Runs before the unbacked-action gate and before any
        classification or LLM work, because no downstream state can
        change what the honest answer is.

        Python owns this outright rather than instructing the model,
        for the same reason pricing_guard.py owns price deflection: a
        prompt rule is an instruction the model can decline, and this
        codebase has measured it declining comparable ones. The
        difference is the cost of a miss. An invented price is a quality
        bug; telling a prospect a bot is a human, in a sales context,
        after they asked directly, is the disclosure failure several US
        states legislate against (California's SB 1001 being the most
        cited). That cannot rest on a rule the model is free to weigh
        against "sound human and conversational".
        """
        if not self.ai_disclosure_detector.asks_whether_ai(user_message):
            return None

        return self._disclose_ai_identity()

    def _guard_against_false_humanity_claim(
        self, conversation_id: str, response: str
    ) -> str:
        """
        Replace any response claiming to be human, or attaching an
        invented surname to the assistant's name, with the honest
        disclosure. Logs loudly when it fires.

        A no-op for the overwhelming majority of turns. The whole
        response is replaced rather than the claim edited out, the same
        reasoning _guard_against_invented_price and
        _guard_against_spoken_url already document: removing the phrase
        leaves the surrounding sentences still built around it, and a
        half-corrected claim about what you are is worse than a clean,
        direct answer.
        """
        claims_human = self.ai_disclosure_detector.claims_to_be_human(response)
        claims_surname = self.ai_disclosure_detector.claims_invented_surname(response)

        if not claims_human and not claims_surname:
            return response

        self.logger.error(
            f"[AIDisclosureGuard] Blocked a response that misrepresented this "
            f"assistant as a person (conversation_id={conversation_id}, "
            f"business_id={self.business_id!r}, claims_human={claims_human}, "
            f"claims_invented_surname={claims_surname}): response={response!r}"
        )
        return self._disclose_ai_identity()

    def _guard_against_spoken_url(
        self, conversation_id: str, response: str, channel: str, lead: LeadProfile
    ) -> str:
        """
        Voice-only deterministic backstop: replace a response containing
        a URL with a spoken-safe alternative, and log loudly that it
        happened.

        A no-op for chat (returns `response` unchanged, immediately) and
        a no-op for a clean voice response -- which is the overwhelming
        majority of turns. This exists for the same reason
        _guard_against_invented_price does: PromptBuilder's BOOKING
        SYSTEM ERROR section (and ENGINE_RULES rules #11/#12's own
        "offer the Calendly link" fallback guidance, present on every
        turn) are instructions the model can decline, not guarantees,
        and this pipeline has already measured -- today, on pricing --
        that "never do X" is not reliably followed just because it is
        asked nicely. There is no reason to trust "never say a URL out
        loud" any more than "never invent a price" turned out to
        deserve.

        Matches ANY http(s)/www URL, plus this specific business's own
        configured booking_link even without a scheme (a model that
        drops the instruction might also paraphrase the link without
        "https://") -- not only the one prompt section this guard was
        built for. It runs on every voice response regardless of why a
        URL appears in it, so it also covers ENGINE_RULES' own baked-in
        Calendly reference and fallback guidance without needing to
        rewrite ENGINE_RULES itself.

        The whole response is replaced, same reasoning as
        _guard_against_invented_price: redacting just the URL would
        leave the surrounding sentence still telling the caller to go
        look at a link they cannot see. Reuses
        _voice_booking_alternative -- the same honest, real-capability
        substitute the fixed decline templates use -- so a caller who
        hits this guard gets something actually useful, not a bare
        refusal.
        """
        if channel != "voice":
            return response

        if not self._response_contains_a_url(response):
            return response

        self.logger.error(
            f"[VoiceURLGuard] Blocked a spoken URL before it reached the "
            f"caller (conversation_id={conversation_id}, "
            f"business_id={self.business_id!r}): response={response!r}"
        )
        return self._voice_booking_alternative(conversation_id, lead)

    # Matches any well-formed http(s)/www URL, regardless of domain --
    # broader than just this business's own booking_link, since the
    # guarantee needs to hold even if a future response mentions some
    # other link entirely (a case study, a competitor's site quoted back,
    # anything).
    _URL_PATTERN = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)

    def _response_contains_a_url(self, response: str) -> bool:
        """
        True if `response` contains anything a caller could not act on
        by ear -- a scheme-having URL, or this business's own configured
        booking_link even quoted without a scheme (host name alone,
        e.g. "calendly.com/...", is not naturally speakable either).
        """
        if self._URL_PATTERN.search(response):
            return True

        booking_link = self.business_config.persona.booking_link or ""
        if not booking_link:
            return False

        if booking_link in response:
            return True

        host = urlparse(booking_link).netloc
        return bool(host) and host in response
