import os
import threading
from typing import Callable, Optional

import utils.env  # noqa: F401

from core_ai.business_config import DEFAULT_BUSINESS_ID
from core_ai.conversation_engine import ConversationEngine
from utils.exceptions import ConversationNotAccessible, RateLimitExceeded
from utils.rate_limiter import RateLimiter


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


# Every turn re-sends history to the LLM, so an endless conversation is an
# endless bill. Far beyond any real sales chat.
DEFAULT_MAX_USER_MESSAGES_PER_CONVERSATION = 60
DEFAULT_CONVERSATION_RATE_PER_MINUTE = 20
DEFAULT_CLIENT_RATE_PER_MINUTE = 30

CONVERSATION_LIMIT_MESSAGE = (
    "This conversation has reached its length limit. Please start a new "
    "chat, or email brayiron@kaivixlab.com and we'll pick it up from there."
)
RATE_LIMIT_MESSAGE = "You're sending messages too quickly. Please wait a moment and try again."


class ChatService:
    """
    Service responsible for handling chat requests
    and delegating AI reasoning to the ConversationEngine.

    Holds one ConversationEngine per business_id, built on first use and
    reused afterwards. Previously this held exactly one engine, so a single
    running process could only ever serve one business.

    Nothing about isolation lives here. ConversationEngine already resolves
    its own BusinessConfig at construction, and every component below it
    (QualificationEngine, KnowledgeBase, CRM, LongTermMemory,
    ConversationMemory, calendar tokens) is already business_id-scoped --
    see docs/Decision_Log.md #011. This class only decides *which* engine a
    request reaches.
    """

    def __init__(
        self,
        engine_factory: Optional[Callable[..., ConversationEngine]] = None,
        max_user_messages_per_conversation: Optional[int] = None,
        conversation_rate_per_minute: Optional[int] = None,
        client_rate_per_minute: Optional[int] = None,
    ):
        """
        Parameters
        ----------
        engine_factory : callable, optional
            Builds an engine given business_id=... Defaults to
            ConversationEngine. Injectable so tests can supply doubles
            without constructing the real thing.
        max_user_messages_per_conversation, conversation_rate_per_minute,
        client_rate_per_minute : int, optional
            Abuse limits. Default to the CHAT_* environment variables, then
            to the module defaults. 0 disables a limit.
        """
        self._engines: dict[str, ConversationEngine] = {}
        self._engine_factory = engine_factory or ConversationEngine
        self._engines_lock = threading.Lock()

        self.max_user_messages_per_conversation = (
            max_user_messages_per_conversation
            if max_user_messages_per_conversation is not None
            else _env_int(
                "CHAT_MAX_MESSAGES_PER_CONVERSATION",
                DEFAULT_MAX_USER_MESSAGES_PER_CONVERSATION,
            )
        )
        self._conversation_limiter = RateLimiter(
            conversation_rate_per_minute
            if conversation_rate_per_minute is not None
            else _env_int(
                "CHAT_RATE_PER_CONVERSATION_PER_MINUTE",
                DEFAULT_CONVERSATION_RATE_PER_MINUTE,
            ),
            window_seconds=60,
        )
        self._client_limiter = RateLimiter(
            client_rate_per_minute
            if client_rate_per_minute is not None
            else _env_int("CHAT_RATE_PER_CLIENT_PER_MINUTE", DEFAULT_CLIENT_RATE_PER_MINUTE),
            window_seconds=60,
        )

    def check_client_rate(self, client_key: str) -> None:
        """
        Per-caller budget for the public, unauthenticated routes. Raises
        RateLimitExceeded when the caller is over it.
        """
        retry_after = self._client_limiter.hit(client_key)
        if retry_after is not None:
            raise RateLimitExceeded(RATE_LIMIT_MESSAGE, retry_after)

    def get_engine(self, business_id: str = DEFAULT_BUSINESS_ID) -> ConversationEngine:
        """
        Return this business's engine, constructing it on first request.

        Lazy on purpose: a business nobody has messaged costs nothing, and
        loading every configured business's knowledge base at startup would
        make process boot scale with the customer list.

        This does move config-error detection from import time to first
        request for a given business -- which also means one business's
        broken config can no longer stop the process serving everyone else.
        """
        engine = self._engines.get(business_id)
        if engine is not None:
            return engine

        # Routes run in a threadpool; without the lock two concurrent first
        # requests would each build (and load config for) their own engine.
        with self._engines_lock:
            engine = self._engines.get(business_id)
            if engine is None:
                engine = self._engine_factory(business_id=business_id)
                self._engines[business_id] = engine

        return engine

    @property
    def engine(self) -> ConversationEngine:
        """
        The default business's engine.

        Kept because this attribute was the entire public surface of this
        class before the cache existed, and callers/tests reach for it. It
        resolves to exactly what `self.engine` used to be.
        """
        return self.get_engine(DEFAULT_BUSINESS_ID)

    @property
    def cached_business_ids(self) -> list[str]:
        """Which businesses have an engine built, for tests and debugging."""
        return sorted(self._engines)

    def chat(
        self,
        conversation_id: str,
        message: str,
        business_id: str = DEFAULT_BUSINESS_ID,
        channel: str = "chat",
        visitor_id: str | None = None,
    ) -> str:
        """
        business_id defaults to DEFAULT_BUSINESS_ID, so the original
        two-argument call signature keeps working unchanged.

        channel defaults to "chat" for the same reason -- api/routers/
        chat.py never passes it, so the widget's traffic is byte-
        identical to before. api/routers/voice.py is the one caller that
        passes channel="voice", threaded straight through to
        ConversationEngine.process_message (see its docstring for what
        this actually changes).

        visitor_id, when the caller sends one, associates this
        conversation with the browser that started it, so the widget's
        Messages tab can list the visitor's own threads later. It is
        recorded here rather than inside ConversationEngine on purpose:
        the engine reasons about a conversation and has no concept of
        the browser behind it, and threading a visitor through it would
        mean touching all five of its memory write sites for something
        none of them use. This class is already the seam that decides
        which business a turn belongs to -- which visitor is the same
        kind of routing fact.

        It stays optional. The voice channel has no browser and sends
        nothing, older widget builds send nothing, and both keep working
        exactly as before -- they simply produce threads that no
        Messages tab lists.

        Ownership is enforced here too. A conversation is linked to a
        visitor only on its FIRST message; linking an existing, unowned
        conversation would let anyone who guessed its id claim it and then
        read the whole transcript through the Messages tab. Once owned, a
        conversation only accepts messages from its owner, so nobody else
        can inject turns into it.
        """
        engine = self.get_engine(business_id)
        memory = engine.memory

        owner = memory.get_visitor_id(conversation_id)
        if owner is not None and owner != visitor_id:
            raise ConversationNotAccessible()

        history = memory.get_conversation(conversation_id) or []

        if self.max_user_messages_per_conversation > 0:
            user_turns = sum(1 for turn in history if turn.get("role") == "user")
            if user_turns >= self.max_user_messages_per_conversation:
                raise RateLimitExceeded(CONVERSATION_LIMIT_MESSAGE, retry_after=3600)

        retry_after = self._conversation_limiter.hit(f"{business_id}:{conversation_id}")
        if retry_after is not None:
            raise RateLimitExceeded(RATE_LIMIT_MESSAGE, retry_after)

        if visitor_id and owner is None and not history:
            # Before the turn, so a conversation is listable even if the
            # engine raises partway through answering it -- the user's
            # message is already recorded by then.
            memory.link_visitor(conversation_id, visitor_id)

        return engine.process_message(
            conversation_id=conversation_id,
            user_message=message,
            channel=channel,
        )

    def list_conversations(
        self,
        visitor_id: str,
        business_id: str = DEFAULT_BUSINESS_ID,
        limit: int | None = None,
    ) -> list[dict]:
        """
        This visitor's past threads for this business, newest first.

        Routed through the same per-business engine as chat() so the
        thread list is read from exactly the store that business's
        messages were written to.
        """
        return self.get_engine(business_id).memory.list_conversations(
            visitor_id, limit
        )

    def get_conversation(
        self,
        conversation_id: str,
        visitor_id: str,
        business_id: str = DEFAULT_BUSINESS_ID,
    ) -> list[dict] | None:
        """
        One thread's messages, oldest first, for reopening it in the
        widget -- but only for the visitor the thread belongs to.

        Returns None when this visitor does not own the conversation, or
        when nothing owns it, so the caller can answer identically in
        both cases and never reveal which conversation ids exist.

        visitor_id is required rather than optional deliberately. Making
        it optional would leave a route that returns a transcript given
        only a conversation_id, and those ids are 'session_' +
        Math.random() -- an attacker enumerating them would be reading
        strangers' conversations. The check lives here, in the one place
        both the list and detail routes pass through, rather than in the
        router where a future second caller could forget it.
        """
        memory = self.get_engine(business_id).memory

        if not visitor_id or memory.get_visitor_id(conversation_id) != visitor_id:
            return None

        return memory.get_conversation(conversation_id)
