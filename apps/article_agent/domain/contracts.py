"""Stable domain contracts used by the article generation pipeline.

These dataclasses deliberately have no Django, Celery, or LLM-provider
dependencies. Persistence and provider-specific serialization belong to later
layers of the application.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal


DEFAULT_LANGUAGE = "fa"
DEFAULT_AUDIENCE = "general"
DEFAULT_TONE = "professional, natural, informative"
ArticleUnitType = Literal["section", "conclusion", "faq", "common_mistakes", "applications"]


def _non_empty(value: str, field_name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be empty.")
    return normalized


def _unique_strings(values: list[str]) -> list[str]:
    """Normalize, de-duplicate, and preserve the first occurrence."""
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        key = normalized.casefold()
        if normalized and key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def _required_strings(values: list[str], field_name: str) -> list[str]:
    """Normalize user-required ordered values without silently removing them."""
    normalized = [_non_empty(value, field_name) for value in values]
    if len({value.casefold() for value in normalized}) != len(normalized):
        raise ValueError(f"{field_name} must not contain duplicates.")
    return normalized


def _normalize_common_persian_compounds(value: str) -> str:
    """Correct a small set of unambiguous spelling/half-space variants."""
    value = re.sub(r"ثبنتنام", "ثبت‌نام", value)
    value = re.sub(r"ثبت[\u200c ]*نام", "ثبت‌نام", value)
    value = re.sub(r"هزینه[\u200c ]+ها", "هزینه‌ها", value)
    value = re.sub(r"جمع[\u200c ]+بندی", "جمع‌بندی", value)
    return value


@dataclass(slots=True)
class ArticleRequest:
    title: str
    word_count: int
    headings: list[str]
    keywords: list[str] = field(default_factory=list)
    language: str = DEFAULT_LANGUAGE
    audience: str = DEFAULT_AUDIENCE
    tone: str = DEFAULT_TONE
    purpose: str = "inform"
    brand_name: str = ""
    seo_intent: str = "informational"
    editorial_context: str = ""

    def __post_init__(self) -> None:
        self.language = _non_empty(self.language, "language")
        self.title = _non_empty(self.title, "title")
        if self.language.casefold().startswith("fa"):
            self.title = _normalize_common_persian_compounds(self.title)
        if self.word_count <= 0:
            raise ValueError("word_count must be greater than zero.")
        self.headings = _required_strings(self.headings, "headings")
        if self.language.casefold().startswith("fa"):
            self.headings = [
                _normalize_common_persian_compounds(item) for item in self.headings
            ]
            if len({item.casefold() for item in self.headings}) != len(self.headings):
                raise ValueError("headings must not contain duplicates after Persian normalization.")
        if not self.headings:
            raise ValueError("At least one heading is required.")
        self.keywords = _unique_strings(self.keywords)
        self.audience = _non_empty(self.audience, "audience")
        self.tone = _non_empty(self.tone, "tone")
        self.purpose = _non_empty(self.purpose, "purpose")
        self.brand_name = " ".join(self.brand_name.split())
        self.seo_intent = _non_empty(self.seo_intent, "seo_intent")
        self.editorial_context = self.editorial_context.strip()
        if len(self.brand_name) > 160:
            raise ValueError("brand_name must be 160 characters or fewer.")
        if len(self.audience) > 240:
            raise ValueError("audience must be 240 characters or fewer.")
        if len(self.editorial_context) > 6000:
            raise ValueError("editorial_context must be 6000 characters or fewer.")
        if self.seo_intent not in {
            "informational", "commercial", "transactional", "navigational"
        }:
            raise ValueError("seo_intent is invalid.")


@dataclass(slots=True)
class SectionPlan:
    index: int
    heading: str
    purpose: str
    key_points: list[str]
    target_words: int
    minimum_words: int
    maximum_words: int
    must_include: list[str] = field(default_factory=list)
    must_avoid: list[str] = field(default_factory=list)
    dependencies: list[int] = field(default_factory=list)
    research_requirements: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.index < 0:
            raise ValueError("index must be zero or greater.")
        self.heading = _non_empty(self.heading, "heading")
        self.purpose = _non_empty(self.purpose, "purpose")
        self.key_points = _unique_strings(self.key_points)
        if not self.key_points:
            raise ValueError("A section plan requires at least one key point.")
        if self.minimum_words <= 0:
            raise ValueError("minimum_words must be greater than zero.")
        if not self.minimum_words <= self.target_words <= self.maximum_words:
            raise ValueError("target_words must be within the section word range.")
        self.must_include = _unique_strings(self.must_include)
        self.must_avoid = _unique_strings(self.must_avoid)
        self.research_requirements = _unique_strings(self.research_requirements)
        self.keywords = _unique_strings(self.keywords)
        if any(dependency < 0 for dependency in self.dependencies):
            raise ValueError("dependencies cannot contain negative indexes.")


@dataclass(slots=True)
class ArticleAllocation:
    """A persisted word reservation for one required article unit."""

    unit_id: str
    unit_type: ArticleUnitType
    target_words: int
    minimum_words: int
    maximum_words: int
    priority: int
    generated_words: int = 0
    status: Literal["planned", "reserved", "accepted"] = "planned"

    def __post_init__(self) -> None:
        self.unit_id = _non_empty(self.unit_id, "unit_id")
        if self.unit_type not in {"section", "conclusion", "faq", "common_mistakes", "applications"}:
            raise ValueError("unit_type is invalid.")
        if self.minimum_words <= 0:
            raise ValueError("minimum_words must be greater than zero.")
        if not self.minimum_words <= self.target_words <= self.maximum_words:
            raise ValueError("target_words must be within the allocation word range.")
        if self.priority < 0 or self.generated_words < 0:
            raise ValueError("priority and generated_words must be zero or greater.")
        if self.status not in {"planned", "reserved", "accepted"}:
            raise ValueError("status is invalid.")


@dataclass(slots=True)
class ArticleBudget:
    """Full-article budget, validated before any prose generation begins."""

    total_words: int
    allocations: list[ArticleAllocation]
    reserved_words: int = 0
    consumed_words: int = 0

    def __post_init__(self) -> None:
        if self.total_words <= 0:
            raise ValueError("total_words must be greater than zero.")
        if not self.allocations:
            raise ValueError("An article budget requires allocations.")
        unit_ids = [allocation.unit_id for allocation in self.allocations]
        if len(unit_ids) != len(set(unit_ids)):
            raise ValueError("allocation unit_id values must be unique.")
        if sum(item.target_words for item in self.allocations) != self.total_words:
            raise ValueError("Allocation targets must equal total_words.")
        if sum(item.minimum_words for item in self.allocations) > self.total_words:
            raise ValueError("Allocation minimums exceed total_words.")
        if sum(item.maximum_words for item in self.allocations) < self.total_words:
            raise ValueError("Allocation maximums cannot satisfy total_words.")
        if self.reserved_words < 0 or self.consumed_words < 0:
            raise ValueError("reserved_words and consumed_words must be zero or greater.")
        if self.reserved_words > self.total_words or self.consumed_words > self.total_words:
            raise ValueError("reserved_words and consumed_words cannot exceed total_words.")

    @property
    def remaining_words(self) -> int:
        return self.total_words - self.consumed_words

    def allocation_for(self, unit_id: str) -> ArticleAllocation:
        for allocation in self.allocations:
            if allocation.unit_id == unit_id:
                return allocation
        raise KeyError(unit_id)


@dataclass(slots=True)
class ArticlePlan:
    title: str
    goal: str
    audience: str
    tone: str
    language: str
    primary_topic: str
    keywords: list[str]
    sections: list[SectionPlan]
    budget: ArticleBudget
    global_constraints: list[str] = field(default_factory=list)
    seo_intent: str = "informational"
    coverage_requirements: list[str] = field(default_factory=list)
    brand_name: str = ""
    editorial_context: str = ""

    def __post_init__(self) -> None:
        self.title = _non_empty(self.title, "title")
        self.goal = _non_empty(self.goal, "goal")
        self.audience = _non_empty(self.audience, "audience")
        self.tone = _non_empty(self.tone, "tone")
        self.language = _non_empty(self.language, "language")
        self.primary_topic = _non_empty(self.primary_topic, "primary_topic")
        if not self.sections:
            raise ValueError("An article plan requires at least one section.")
        expected_indexes = list(range(len(self.sections)))
        if [section.index for section in self.sections] != expected_indexes:
            raise ValueError("Section indexes must be sequential and start at zero.")
        section_allocations = [item for item in self.budget.allocations if item.unit_type == "section"]
        if len(section_allocations) != len(self.sections):
            raise ValueError("Budget must allocate every section.")
        for section in self.sections:
            allocation = self.budget.allocation_for(f"section:{section.index}")
            if (section.target_words, section.minimum_words, section.maximum_words) != (
                allocation.target_words, allocation.minimum_words, allocation.maximum_words,
            ):
                raise ValueError("Section plan budgets must match article budget allocations.")
        self.keywords = _unique_strings(self.keywords)
        self.global_constraints = _unique_strings(self.global_constraints)
        self.coverage_requirements = _unique_strings(self.coverage_requirements)
        self.seo_intent = _non_empty(self.seo_intent, "seo_intent")
        self.brand_name = " ".join(self.brand_name.split())
        self.editorial_context = self.editorial_context.strip()
        if len(self.brand_name) > 160:
            raise ValueError("brand_name must be 160 characters or fewer.")
        if len(self.editorial_context) > 6000:
            raise ValueError("editorial_context must be 6000 characters or fewer.")


@dataclass(slots=True)
class StyleProfile:
    language: str = DEFAULT_LANGUAGE
    tone: str = DEFAULT_TONE
    audience: str = DEFAULT_AUDIENCE
    sentence_variation: Literal["low", "medium", "high"] = "high"
    paragraph_variation: Literal["low", "medium", "high"] = "high"
    filler_tolerance: Literal["low", "medium", "high"] = "low"
    repetition_tolerance: Literal["low", "medium", "high"] = "low"
    avoid_generic_openings: bool = True
    avoid_generic_conclusions: bool = True
    avoid_unsupported_claims: bool = True


@dataclass(slots=True)
class ResearchData:
    facts: list[str] = field(default_factory=list)
    statistics: list[str] = field(default_factory=list)
    examples: list[str] = field(default_factory=list)
    claims: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    confidence: float | None = None
    mode: Literal["disabled", "optional", "required"] = "disabled"
    status: Literal["disabled", "available", "no_results", "unavailable"] = "disabled"
    provider: str = ""
    error: str = ""

    def __post_init__(self) -> None:
        if self.confidence is not None and not 0 <= self.confidence <= 1:
            raise ValueError("confidence must be between zero and one.")
        self.facts = _unique_strings(self.facts)
        self.statistics = _unique_strings(self.statistics)
        self.examples = _unique_strings(self.examples)
        self.claims = _unique_strings(self.claims)
        self.sources = _unique_strings(self.sources)
        if self.mode not in {"disabled", "optional", "required"}:
            raise ValueError("research mode is invalid.")
        if self.status not in {"disabled", "available", "no_results", "unavailable"}:
            raise ValueError("research status is invalid.")
        if self.status == "available" and not self.sources:
            raise ValueError("available research requires provenance sources.")
        if self.status == "disabled" and self.mode != "disabled":
            raise ValueError("only disabled research mode may use disabled status.")


@dataclass(slots=True)
class ArticleMemory:
    covered_topics: list[str] = field(default_factory=list)
    section_summaries: list[str] = field(default_factory=list)
    important_facts: list[str] = field(default_factory=list)
    claims_made: list[str] = field(default_factory=list)
    examples_used: list[str] = field(default_factory=list)
    terms_introduced: list[str] = field(default_factory=list)
    avoid_repeating: list[str] = field(default_factory=list)
    style_notes: list[str] = field(default_factory=list)
    open_threads: list[str] = field(default_factory=list)
    keyword_usage: list[str] = field(default_factory=list)
    unresolved_claims: list[str] = field(default_factory=list)
    research_notes: list[str] = field(default_factory=list)

    def normalized(self) -> ArticleMemory:
        """Return a normalized copy; budget enforcement belongs to MemoryUpdater."""
        return ArticleMemory(
            covered_topics=_unique_strings(self.covered_topics),
            section_summaries=_unique_strings(self.section_summaries),
            important_facts=_unique_strings(self.important_facts),
            claims_made=_unique_strings(self.claims_made),
            examples_used=_unique_strings(self.examples_used),
            terms_introduced=_unique_strings(self.terms_introduced),
            avoid_repeating=_unique_strings(self.avoid_repeating),
            style_notes=_unique_strings(self.style_notes),
            open_threads=_unique_strings(self.open_threads),
            keyword_usage=_unique_strings(self.keyword_usage),
            unresolved_claims=_unique_strings(self.unresolved_claims),
            research_notes=_unique_strings(self.research_notes),
        )


@dataclass(slots=True)
class SectionDraft:
    section_index: int
    heading: str
    content: str
    word_count: int = 0
    revision_number: int = 0

    def __post_init__(self) -> None:
        if self.section_index < 0:
            raise ValueError("section_index must be zero or greater.")
        self.heading = _non_empty(self.heading, "heading")
        self.content = _non_empty(self.content, "content")
        if self.revision_number < 0:
            raise ValueError("revision_number must be zero or greater.")
        self.word_count = len(self.content.split()) if self.word_count == 0 else self.word_count
        if self.word_count <= 0:
            raise ValueError("word_count must be greater than zero.")


@dataclass(slots=True)
class ReviewIssue:
    type: str
    severity: Literal["low", "medium", "high", "critical"]
    description: str
    affected_units: list[str] = field(default_factory=list)
    recommendation: str = ""

    def __post_init__(self) -> None:
        self.type = _non_empty(self.type, "type")
        self.description = _non_empty(self.description, "description")
        if self.severity not in {"low", "medium", "high", "critical"}:
            raise ValueError("severity is invalid.")
        self.affected_units = _unique_strings(self.affected_units)
        self.recommendation = self.recommendation.strip()


@dataclass(slots=True)
class ReviewResult:
    passed: bool
    score: float
    issues: list[ReviewIssue] = field(default_factory=list)
    strengths: list[str] = field(default_factory=list)
    required_fixes: list[str] = field(default_factory=list)
    specialist_opinions: list["SpecialistOpinion"] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not 0 <= self.score <= 10:
            raise ValueError("score must be between zero and ten.")
        self.strengths = _unique_strings(self.strengths)
        self.required_fixes = _unique_strings(self.required_fixes)


@dataclass(slots=True)
class ArticleReview:
    passed: bool
    score: float
    findings: list[ReviewIssue] = field(default_factory=list)
    section_scores: dict[int, float] = field(default_factory=dict)
    required_fixes: list[str] = field(default_factory=list)
    specialist_opinions: list["SpecialistOpinion"] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not 0 <= self.score <= 10:
            raise ValueError("score must be between zero and ten.")
        if any(index < 0 or not 0 <= score <= 10 for index, score in self.section_scores.items()):
            raise ValueError("section_scores must use non-negative indexes and scores from zero to ten.")
        self.required_fixes = _unique_strings(self.required_fixes)


@dataclass(slots=True)
class QualityReport:
    passed: bool
    target_word_count: int
    actual_word_count: int
    tolerance: float
    checks: dict[str, bool] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    allocated_word_count: int = 0
    unit_accounting: dict[str, dict[str, int | str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.target_word_count <= 0 or self.actual_word_count < 0:
            raise ValueError("Word counts must be valid.")
        if not 0 <= self.tolerance <= 1:
            raise ValueError("tolerance must be between zero and one.")
        self.warnings = _unique_strings(self.warnings)
        if self.allocated_word_count < 0:
            raise ValueError("allocated_word_count must be zero or greater.")

    @property
    def relative_word_difference(self) -> float:
        return abs(self.target_word_count - self.actual_word_count) / self.target_word_count

    @property
    def word_delta(self) -> int:
        return self.actual_word_count - self.target_word_count


SpecialistRole = Literal[
    "seo", "persian_editor", "article_writer", "industrial_electrical", "solar"
]
SpecialistScope = Literal["section", "article"]


@dataclass(slots=True)
class SpecialistOpinion:
    """A bounded, validated advisory opinion from one review persona."""

    role: SpecialistRole
    scope: SpecialistScope
    applicable: bool
    score: float
    findings: list[ReviewIssue] = field(default_factory=list)
    strengths: list[str] = field(default_factory=list)
    required_fixes: list[str] = field(default_factory=list)
    reason: str = ""

    def __post_init__(self) -> None:
        if self.role not in {"seo", "persian_editor", "article_writer", "industrial_electrical", "solar"}:
            raise ValueError("specialist role is invalid.")
        if self.scope not in {"section", "article"}:
            raise ValueError("specialist scope is invalid.")
        if not isinstance(self.applicable, bool):
            raise ValueError("specialist applicable must be a boolean.")
        if not 0 <= self.score <= 10:
            raise ValueError("specialist score must be between zero and ten.")
        self.strengths = _unique_strings(self.strengths)
        self.required_fixes = _unique_strings(self.required_fixes)
        self.reason = self.reason.strip()[:500]


@dataclass(slots=True)
class FinalArticle:
    title: str
    sections: list[SectionDraft]
    conclusion: str = ""
    faq: list[tuple[str, str]] = field(default_factory=list)
    common_mistakes: str = ""
    applications: str = ""
    quality_report: QualityReport | None = None

    def __post_init__(self) -> None:
        self.title = _non_empty(self.title, "title")
        if not self.sections:
            raise ValueError("A final article requires at least one section.")
