"""Synthetic topic routing checks. No model, CRM connection or conversation data."""
import pytest
from knowledge.knowledge_base import KnowledgeBase


QUESTIONS = {
    "pricing": [
        "How much is it?", "What's the monthly fee?", "What does setup cost?",
        "Can I get a quote?", "Why do you charge a retainer?", "What are your rates?",
        "How does pricing work?", "Is this a subscription?",
    ],
    "competitors": [
        "How are you different?", "Compare to Smith.ai", "Why not Fiverr?",
        "Why not Upwork?", "What about Podium?",
    ],
    "case_studies": [
        "Any examples?", "Do you have proof?", "Can we see your portfolio?",
        "Any past clients?", "What results have you seen?", "Case studies please",
    ],
    "integrations": [
        "We use Zoho", "Does it work with HubSpot?", "Can you sync contacts?",
        "Can you connect to Salesforce?", "Does it support WhatsApp?",
        "Can you use our calendar?", "What CRM tools work?",
    ],
    "process": [
        "How do you train it?", "What happens after we sign?", "Explain onboarding",
        "What are the implementation steps?", "Describe your process",
    ],
    "objections": [
        "Too expensive", "We already have staff", "I'm not interested",
        "This feels like a sales trap", "I need to think about it",
    ],
    "services": [
        "What services do you offer?", "Can you handle missed calls?",
        "We lose inquiries after hours", "Can you qualify leads?",
        "I need a voice receptionist", "Can you automate support tickets?",
    ],
    "faq": [
        "Who owns the finished product?", "How long does it take?",
        "What is the timeline?", "What about support after deployment?",
        "Can this be updated later?",
    ],
    "company": ["Who is Kaivix?", "Tell me about your company", "Tell me about your team"],
}


@pytest.fixture(scope="module")
def kb():
    return KnowledgeBase()


@pytest.mark.parametrize("topic,query", [(k, q) for k, qs in QUESTIONS.items() for q in qs])
def test_primary_topic(kb, topic, query):
    assert kb.focused_context(query, 1) == kb.documents[topic]


@pytest.mark.parametrize("topic,query", [
    ("pricing", "Is there a recurring payment?"),
    ("competitors", "We already have a live answering service. What would change?"),
    ("case_studies", "Have you done this for another clinic?"),
    ("integrations", "Will it work with our existing tools?"),
    ("process", "What do you need from me to set it up?"),
    ("objections", "That sounds pricey."),
    ("services", "Who picks up when the office is closed?"),
    ("faq", "Can we make changes after launch?"),
    ("company", "Where is your business based?"),
    ("pricing", "Can I pay once and skip the ongoing plan?"),
    ("pricing", "Is there a setup charge on top of the subscription?"),
    ("competitors", "How does it compare with hiring a freelancer?"),
    ("case_studies", "Can I hear from a past customer?"),
    ("integrations", "Can you add leads to our Pipedrive account?"),
    ("process", "What steps do we take after we agree?"),
    ("objections", "I am worried about giving you my email."),
    ("services", "Do you answer calls on weekends?"),
    ("faq", "Can we update our policies later?"),
    ("company", "Where are you located?"),
    ("pricing", "How much does maintenance run per year?"),
])
def test_topic_paraphrases(kb, topic, query):
    assert kb.focused_context(query, 1) == kb.documents[topic]


def test_no_filler_or_cross_business_hints(kb, monkeypatch):
    assert kb.focused_context("how are you") == ""
    assert kb.focused_context("costume") == ""
    combined = kb.focused_context("monthly price and Zoho integration")
    assert all(kb.documents[name] in combined for name in ("pricing", "integrations"))
    from types import SimpleNamespace
    monkeypatch.setattr(kb, "business_config", SimpleNamespace(knowledge=SimpleNamespace(namespace="other")))
    assert kb.focused_context("how much") == kb.get_relevant_context("how much", 2)
