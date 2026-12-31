from pathlib import Path
from typing import Optional
import re


# Business-specific document hints. Match whole words so "costume" never
# triggers a price quote. Keep alternate business namespaces independent.
TOPICS = {
    "pricing": (r"price|prices|pricing|costs?|how much|fees?|retainer|subscriptions?|quote|monthly|rates?|charge"
                r"|recurring|pay (?:once|up front|upfront|per|every)|payments?|billing|invoices?|ongoing plan"),
    "competitors": r"compare|versus|vs|competitors?|different|smith\.ai|podium|fiverr|upwork|alternative",
    "case_studies": (r"case stud(?:y|ies)|examples?|proof|portfolio|results|previous work|built before|references|past clients"
                     r"|testimonials?|track record|(?:past|previous|former) (?:clients?|customers?)"
                     r"|(?:done|built|worked|helped) .{0,35}(?:before|another|other|similar)"),
    "integrations": (r"integrat\w*|connect\w*|sync|zoho|crm|salesforce|hubspot|whatsapp|calendar|pipedrive|zapier"
                     r"|compatible|(?:existing|current) (?:tools|software|systems?|stack)|work with (?:our|my) (?:tools|software)"),
    "process": (r"onboard\w*|process|after (?:we|i) (?:sign|agree)|project stages|implementation|training|train|steps|rollout"
                r"|need from (?:me|us)|set (?:it|this) up|getting (?:it|this) running"),
    "objections": (r"expensive|pricey|pricy|over budget|too (?:steep|much money)|already (?:have|use)|not interested"
                   r"|think about|sales trap|can't afford|reluctant|hesitant"
                   r"|(?:worried|concerned|uncomfortable|don't want).{0,38}(?:email|phone|number|contact details)"),
    "services": (r"voice|missed calls?|after hours|qualify|qualification|automate|automation|receptionist|services|chatbots?|support tickets"
                 r"|(?:office|business|shop) is closed|(?:answer|take|handle|miss) (?:our |my |incoming )?calls?|unanswered|overnight"),
    "faq": (r"how long|timeline|owns?|ownership|support after|after deployment|updated later|custom solutions|outside|started"
            r"|after (?:launch|go live|we go live)|(?:change|update|modify|expand).{0,25}later"),
    "company": r"who are you|about kaivix|about your company|your team|where are you|who is kaivix|where .{0,35}(?:based|located)",
}
COMPARISON = re.compile(r"\b(?:what (?:would |will )?change|switch|replace|better than)\b")
STOP_WORDS = frozenset("the for how are you your about does with and that this what can have our would could tell from any".split())


def terms(text):
    return {word for word in re.findall(r"\w+", text.casefold()) if len(word) > 2} - STOP_WORDS

from core_ai.business_config import (
    BusinessConfig,
    BusinessConfigRepository,
    DEFAULT_BUSINESS_ID,
)

# Shared, process-lifetime repository for the default (Kaivix) BusinessConfig
# used whenever a caller doesn't pass one explicitly (same pattern as
# core_ai/prompt_builder.py and core_ai/qualification_engine.py).
_default_business_config_repository = BusinessConfigRepository()


class KnowledgeBase:
    """
    Loads and serves a business's knowledge, namespaced by
    business_config.knowledge.namespace (config/businesses/<id>/knowledge.yaml).

    Version 1:
    - Loads all markdown files from knowledge/<namespace>/.
    - Keeps them in memory.
    - Returns the most relevant document using simple keyword matching.

    Future versions can replace the search logic with embeddings/vector
    retrieval without changing the ConversationEngine.
    """

    def __init__(self, business_config: Optional[BusinessConfig] = None):
        if business_config is None:
            business_config = _default_business_config_repository.load(DEFAULT_BUSINESS_ID)

        self.business_config = business_config
        self.documents = {}
        self._load_documents()
        self._terms = {name: terms(content) for name, content in self.documents.items()}

    def focused_context(self, query, max_documents=2):
        """Prefer a directly relevant Kaivix policy over broad word overlap."""
        if self.business_config.knowledge.namespace != "kaivix":
            return self.get_relevant_context(query, max_documents)
        text = " ".join(query.casefold().replace("’", "'").replace("-", " ").split())
        words = terms(text)
        ranked = []
        for name, content in self.documents.items():
            pattern = TOPICS.get(name)
            hint = bool(pattern and re.search(r"\b(?:" + pattern + r")\b", text))
            switching = name == "competitors" and "already" in words and bool(COMPARISON.search(text))
            overlap = len(words & self._terms[name])
            if switching or hint or overlap:
                ranked.append((2 if switching else int(hint), overlap, name, content))
        ranked.sort(reverse=True)
        return "\n\n".join(content for hint, score, name, content in ranked[:max_documents]
                           if hint or not ranked[0][0] or score >= 2)

    def _load_documents(self):
        knowledge_dir = Path(__file__).parent / self.business_config.knowledge.namespace

        for file in knowledge_dir.glob("*.md"):
            try:
                self.documents[file.stem] = file.read_text(
                    encoding="utf-8"
                )
            except Exception as e:
                print(f"Could not load {file.name}: {e}")

    def get_relevant_context(
        self,
        query: str,
        max_documents: int = 3,
    ) -> str:
        """
        Returns the most relevant knowledge for a query.

        This simple keyword search is temporary.
        Later it will be replaced with semantic retrieval.
        """

        if not self.documents:
            return ""

        query_words = {
            word
            for word in re.findall(
                r"\w+",
                query.lower(),
            )
            if len(word) > 2
        }

        scored_documents = []

        for name, content in self.documents.items():

            content_words = set(
                re.findall(
                    r"\w+",
                    content.lower(),
                )
            )

            score = len(
                query_words.intersection(content_words)
            )

            scored_documents.append(
                (
                    score,
                    name,
                    content,
                )
            )

        scored_documents.sort(
            reverse=True,
            key=lambda item: item[0],
        )

        relevant = [
            content
            for score, _, content in scored_documents[:max_documents]
            if score > 0
        ]

        if not relevant:
            return ""

        return "\n\n".join(relevant)
