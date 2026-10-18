import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.main import app
from api.routers import calendar_oauth
from api.routers.chat import client_key
from core_ai.business_config import BusinessConfigError, validate_business_id
from core_ai.conversation_engine import MAX_PROMPT_HISTORY_MESSAGES, ConversationEngine
from crm.base_crm import BaseCRM
from memory.conversation_memory import ConversationMemory
from memory.conversation_store import SQLiteConversationStore
from services.chat_service import ChatService
from utils.exceptions import ConversationNotAccessible, RateLimitExceeded
from utils.rate_limiter import RateLimiter

ADMIN_ENV = {"ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "secret"}
VISITOR_A = "visitor-aaaaaaaaaaaaaaaa"
VISITOR_B = "visitor-bbbbbbbbbbbbbbbb"


class TestCalendarConnectRequiresAdmin(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_anonymous_caller_cannot_start_a_connect(self):
        with patch.dict(os.environ, ADMIN_ENV), patch.object(
            calendar_oauth.provider, "get_authorization_url"
        ) as get_url:
            response = self.client.get(
                "/oauth/google/connect",
                params={"business_id": "kaivix"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 401)
        get_url.assert_not_called()

    def test_admin_can_start_a_connect(self):
        with patch.dict(os.environ, ADMIN_ENV), patch.object(
            calendar_oauth.provider,
            "get_authorization_url",
            return_value="https://accounts.google.com/o/oauth2/auth?x=1",
        ):
            response = self.client.get(
                "/oauth/google/connect",
                params={"business_id": "kaivix"},
                auth=("admin", "secret"),
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 307)

    def test_path_like_business_id_is_rejected(self):
        with patch.dict(os.environ, ADMIN_ENV), patch.object(
            calendar_oauth.provider, "get_authorization_url"
        ) as get_url:
            response = self.client.get(
                "/oauth/google/connect",
                params={"business_id": "../../etc"},
                auth=("admin", "secret"),
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 400)
        get_url.assert_not_called()


class TestBusinessIdValidation(unittest.TestCase):
    def test_accepts_normal_ids(self):
        for business_id in ("kaivix", "test-business-b", "acme_2"):
            self.assertEqual(validate_business_id(business_id), business_id)

    def test_rejects_anything_that_could_leave_the_config_dir(self):
        for business_id in ("..", "../kaivix", "a/b", "a\\b", "", "x" * 65):
            with self.assertRaises(BusinessConfigError):
                validate_business_id(business_id)


class TestCrossSiteAdminPostIsRefused(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_foreign_origin_is_refused_before_anything_is_deleted(self):
        with patch.dict(os.environ, ADMIN_ENV), patch(
            "api.routers.admin.lead_service"
        ) as lead_service:
            response = self.client.post(
                "/admin/leads/someone@example.com/delete",
                auth=("admin", "secret"),
                headers={"Origin": "https://evil.example"},
                follow_redirects=False,
            )

        self.assertEqual(response.status_code, 403)
        lead_service.delete.assert_not_called()

    def test_same_origin_post_passes_the_guard(self):
        with patch.dict(os.environ, ADMIN_ENV), patch(
            "api.routers.admin.lead_service"
        ) as lead_service:
            lead_service.get_by_email.return_value = None
            response = self.client.post(
                "/admin/leads/someone@example.com/delete",
                auth=("admin", "secret"),
                headers={"Origin": "http://testserver"},
                follow_redirects=False,
            )

        # Reached the handler (which then 404s on the missing lead).
        self.assertEqual(response.status_code, 404)


class _StubEngine:
    def __init__(self, memory):
        self.memory = memory
        self.calls = []

    def process_message(self, conversation_id, user_message, channel="chat"):
        self.calls.append((conversation_id, user_message))
        self.memory.add_user_message(conversation_id, user_message)
        self.memory.add_assistant_message(conversation_id, "ok")
        return "ok"


class _ChatServiceTestCase(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.memory = ConversationMemory(
            business_id="kaivix", store=SQLiteConversationStore(db_path=self.db_path)
        )
        self.engine = _StubEngine(self.memory)

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def service(self, **limits):
        return ChatService(engine_factory=lambda business_id: self.engine, **limits)


class TestConversationOwnership(_ChatServiceTestCase):
    def test_first_message_links_the_conversation_to_its_visitor(self):
        self.service().chat("conv-1", "hi", visitor_id=VISITOR_A)
        self.assertEqual(self.memory.get_visitor_id("conv-1"), VISITOR_A)

    def test_an_existing_unowned_conversation_cannot_be_claimed(self):
        service = self.service()
        service.chat("conv-1", "hi")  # an old widget build: no visitor_id

        service.chat("conv-1", "let me in", visitor_id=VISITOR_B)

        self.assertIsNone(self.memory.get_visitor_id("conv-1"))
        self.assertIsNone(
            service.get_conversation("conv-1", visitor_id=VISITOR_B, business_id="kaivix")
        )

    def test_nobody_else_can_post_into_an_owned_conversation(self):
        service = self.service()
        service.chat("conv-1", "hi", visitor_id=VISITOR_A)

        for intruder in (VISITOR_B, None):
            with self.assertRaises(ConversationNotAccessible):
                service.chat("conv-1", "injected", visitor_id=intruder)

        self.assertEqual(len(self.engine.calls), 1)

    def test_owner_keeps_chatting(self):
        service = self.service()
        service.chat("conv-1", "hi", visitor_id=VISITOR_A)
        service.chat("conv-1", "still me", visitor_id=VISITOR_A)
        self.assertEqual(len(self.engine.calls), 2)


class TestChatLimits(_ChatServiceTestCase):
    def test_conversation_length_is_capped(self):
        service = self.service(
            max_user_messages_per_conversation=2, conversation_rate_per_minute=0
        )
        service.chat("conv-1", "one")
        service.chat("conv-1", "two")

        with self.assertRaises(RateLimitExceeded):
            service.chat("conv-1", "three")
        self.assertEqual(len(self.engine.calls), 2)

    def test_per_conversation_rate_is_enforced(self):
        service = self.service(
            max_user_messages_per_conversation=0, conversation_rate_per_minute=2
        )
        service.chat("conv-1", "one")
        service.chat("conv-1", "two")

        with self.assertRaises(RateLimitExceeded):
            service.chat("conv-1", "three")

    def test_per_client_rate_is_enforced(self):
        service = self.service(client_rate_per_minute=1)
        service.check_client_rate("1.2.3.4")
        with self.assertRaises(RateLimitExceeded):
            service.check_client_rate("1.2.3.4")
        service.check_client_rate("5.6.7.8")


class TestChatRouteRateLimit(unittest.TestCase):
    def test_public_chat_returns_429_once_a_client_is_over_budget(self):
        import api.routers.chat as chat_router_module

        engine = SimpleNamespace(
            memory=SimpleNamespace(
                get_visitor_id=lambda conversation_id: None,
                get_conversation=lambda conversation_id: [],
                link_visitor=lambda conversation_id, visitor_id: None,
            ),
            process_message=lambda **kwargs: "ok",
        )
        service = ChatService(
            engine_factory=lambda business_id: engine, client_rate_per_minute=1
        )
        original = chat_router_module.chat_service
        chat_router_module.chat_service = service
        self.addCleanup(setattr, chat_router_module, "chat_service", original)

        client = TestClient(app)
        body = {"conversation_id": "conv-1", "message": "hi"}

        self.assertEqual(client.post("/chat", json=body).status_code, 200)
        limited = client.post("/chat", json=body)
        self.assertEqual(limited.status_code, 429)
        self.assertIn("Retry-After", limited.headers)


class TestRateLimiter(unittest.TestCase):
    def test_window_slides(self):
        now = [0.0]
        limiter = RateLimiter(2, window_seconds=60, clock=lambda: now[0])

        self.assertIsNone(limiter.hit("k"))
        self.assertIsNone(limiter.hit("k"))
        self.assertAlmostEqual(limiter.hit("k"), 60.0)

        now[0] = 60.5
        self.assertIsNone(limiter.hit("k"))

    def test_zero_disables(self):
        limiter = RateLimiter(0, window_seconds=60)
        for _ in range(100):
            self.assertIsNone(limiter.hit("k"))


class TestClientKey(unittest.TestCase):
    def _request(self, forwarded=None, host="10.0.0.1"):
        headers = {"x-forwarded-for": forwarded} if forwarded else {}
        return SimpleNamespace(headers=headers, client=SimpleNamespace(host=host))

    def test_uses_the_entry_our_proxy_appended_not_the_spoofable_one(self):
        request = self._request("6.6.6.6, 203.0.113.9")
        with patch.dict(os.environ, {"TRUSTED_PROXY_HOPS": "1"}):
            self.assertEqual(client_key(request), "203.0.113.9")

    def test_falls_back_to_the_socket_address(self):
        with patch.dict(os.environ, {"TRUSTED_PROXY_HOPS": "1"}):
            self.assertEqual(client_key(self._request()), "10.0.0.1")
        with patch.dict(os.environ, {"TRUSTED_PROXY_HOPS": "0"}):
            self.assertEqual(client_key(self._request("1.1.1.1")), "10.0.0.1")


class TestCrmMergeAcrossConversations(unittest.TestCase):
    existing = {
        "name": "Real Owner",
        "phone": "555-0100",
        "budget": "",
        "conversation_id": "conv-owner",
    }

    def test_same_conversation_can_update_itself(self):
        merged = BaseCRM._merge(
            self.existing, {"name": "Real O. Owner", "conversation_id": "conv-owner"}
        )
        self.assertEqual(merged["name"], "Real O. Owner")

    def test_another_conversation_only_fills_gaps(self):
        merged = BaseCRM._merge(
            self.existing,
            {
                "name": "Impostor",
                "phone": "555-9999",
                "budget": "$10k",
                "conversation_id": "conv-other",
            },
        )
        self.assertEqual(merged["name"], "Real Owner")
        self.assertEqual(merged["phone"], "555-0100")
        self.assertEqual(merged["budget"], "$10k")
        self.assertEqual(merged["conversation_id"], "conv-owner")

    def test_admin_edit_without_a_conversation_overwrites(self):
        merged = BaseCRM._merge(self.existing, {"name": "Corrected"})
        self.assertEqual(merged["name"], "Corrected")


class TestPromptHistory(unittest.TestCase):
    def _build(self, history):
        return ConversationEngine._build_messages(None, "SYSTEM", history)

    def test_history_sent_to_the_llm_is_capped(self):
        history = []
        for index in range(100):
            history.append({"role": "user", "content": f"u{index}"})
            history.append({"role": "assistant", "content": f"a{index}"})

        messages = self._build(history)

        self.assertEqual(messages[0], {"role": "system", "content": "SYSTEM"})
        self.assertEqual(len(messages) - 1, MAX_PROMPT_HISTORY_MESSAGES)
        self.assertEqual(messages[-1]["content"], "a99")

    def test_a_turn_left_unanswered_by_an_llm_failure_is_merged(self):
        messages = self._build(
            [
                {"role": "user", "content": "first try"},
                {"role": "user", "content": "second try"},
            ]
        )
        self.assertEqual(
            messages[1:], [{"role": "user", "content": "first try\n\nsecond try"}]
        )


if __name__ == "__main__":
    unittest.main()
