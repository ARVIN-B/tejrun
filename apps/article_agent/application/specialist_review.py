"""Bounded, role-specific advisory reviews for the production pipeline.

The coordinator deliberately does not turn an LLM into an authority: it asks
for small JSON opinions, validates them against domain contracts, and exposes
only actionable findings to the application-owned revision flow.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from typing import Any

from django.conf import settings

from apps.article_agent.application.context_builder import ContextBuilder
from apps.article_agent.application.services import TextGenerator
from apps.article_agent.application.word_budget import WordCounter
from apps.article_agent.domain import (
    ArticleMemory, ArticlePlan, ArticleReview, ResearchData, ReviewIssue,
    ReviewResult, SectionDraft, SectionPlan, SpecialistOpinion, StyleProfile,
)
from apps.article_agent.domain.serialization import (
    ContractValidationError, specialist_opinion_from_dict,
)


ROLE_PROMPTS: dict[str, str] = {
    "seo": """نقش: ویراستار SEO فارسی با تمرکز بر نیاز جست‌وجو و رضایت خواننده.
بررسی کن: آیا متن به قصد جست‌وجو و مخاطب مشخص پاسخ می‌دهد؛ عنوان و headingها دقیق و
غیراغراق‌آمیزند؛ هر بخش هدف جداگانه دارد؛ کلیدواژه‌ها طبیعی‌اند؛ مطلب ارزش مشخصی فراتر
از خلاصهٔ عمومی دارد؛ ادعاهای مهم منبع معتبر دارند؛ و متادیتا با متن سازگار است. تراکم
کلیدواژه یا تعداد کلمه را عامل رتبه فرض نکن. وعدهٔ رتبه، حجم جست‌وجو یا آمار بیرونیِ
بدون داده نساز. بودجهٔ کلمه را بخش دیگری می‌سنجد؛ بابت کوتاهی یا بلندای متن ایراد نساز.
عنوان بخش جداگانه در طرح آمده است و لازم نیست همان عبارت در بدنه تکرار شود. ایراد دقیق
و سود اصلاح برای خواننده را بنویس.""",
    "persian_editor": """نقش: ویراستار حرفه‌ای فارسی برای متن آموزشی و فنیِ روان.
بررسی کن: املا، نیم‌فاصله و نشانه‌گذاری؛ جملهٔ ترجمه‌زده یا AI-گونه؛ ابهام ضمیر؛
تکرار واژه یا ساختار؛ پیوستگی پاراگراف‌ها؛ تناسب لحن و طبیعی‌بودن نام برند. متن را
بی‌دلیل رسمی، کلیشه‌ای یا تبلیغاتی نکن؛ فقط اشکالِ دارای شاهد و راه‌حل کوتاه بده.""",
    "article_writer": """نقش: ویراستار محتوای فارسیِ تصمیم‌یار.
بررسی کن آیا هر بخش وعدهٔ heading و نیاز مخاطب را محقق می‌کند، مسیر خواننده روشن است،
توضیح و مثال و نتیجه ترتیب منطقی دارند، گذارها طبیعی‌اند و نتیجه‌گیری تکرار مکانیکی
نیست. ارزش تازه، محدودیت‌ها و مواردی را که به منبع یا تجربهٔ نویسنده نیاز دارند مشخص
کن. واقعیت، مثال واقعی یا تجربهٔ ادعاییِ خارج از context اضافه نکن؛ اگر ایراد واقعی
نیست finding نساز.""",
    "industrial_electrical": """نقش: بازبین فنی برق صنعتی با اولویت ایمنی و دقت اصطلاحات.
بررسی کن: کاربرد درست اصطلاحات، رابطهٔ علت و معلول، مرز کار تجهیزات، هشدار ایمنی و
ادعای راندمان/ظرفیت/استاندارد یا دستور عملیاتی. ادعای فنی تأییدنشده یا دستور خطرناک
را high یا critical کن و نیاز به منبع معتبر یا مهندس دارای صلاحیت را صریح بنویس.
استاندارد، عدد یا راهکار اجرایی از خودت نساز. اگر موضوع خارج از حوزه است applicable=false بده.""",
    "solar": """نقش: بازبین فنی سامانه‌های فتوولتائیک با اولویت ایمنی و کارکرد واقعی.
بررسی کن: تمایز پنل، اینورتر، باتری، سازه و حفاظت؛ اثر تابش، دما، سایه، جهت و طراحی؛
ادعاهای تولید یا صرفه‌جویی؛ محدودیت نصب و نگه‌داری؛ و هشدارهای برق. ادعای عددی یا
راهنمای نصب را بدون research معتبر تأیید نکن. مورد پرخطر را high/critical و نیازمند
بررسی انسانی بنویس. اگر موضوع فتوولتائیک نیست applicable=false بده.""",
}

_ROLES = tuple(ROLE_PROMPTS)
_APPLICATION_OWNED_REVIEW_TYPES = {
    # Word budgets and basic keyword coverage are deterministic checks already
    # owned by the pipeline; specialist language models often misstate them.
    "length_violation",
    "word_count",
    "word_count_violation",
    "word_budget",
    "keyword_absence",
}


class SpecialistReviewCoordinator:
    """Runs all enabled personas serially, with bounded context and output."""

    def __init__(self, llm: TextGenerator, context_builder: ContextBuilder) -> None:
        self.llm, self.context_builder = llm, context_builder

    @staticmethod
    def enabled_roles() -> tuple[str, ...]:
        configured = getattr(settings, "ARTICLE_AGENT_SPECIALIST_REVIEW_ROLES", _ROLES)
        return tuple(role for role in configured if role in ROLE_PROMPTS)

    async def review_section(
        self, plan: ArticlePlan, section: SectionPlan, draft: SectionDraft,
        memory: ArticleMemory, style: StyleProfile, research: ResearchData,
    ) -> list[SpecialistOpinion]:
        context = self.context_builder.build_review_context(
            plan, section, draft.content, memory, style,
            research=research,
            output_tokens=settings.ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_OUTPUT_TOKENS,
        )
        return await self._review_all("section", context, [f"section:{section.index}"], research)

    async def review_article(
        self, plan: ArticlePlan, memory: ArticleMemory, sections: list[SectionDraft],
        payload: dict[str, Any], research: ResearchData,
    ) -> list[SpecialistOpinion]:
        representation = {
            "task": "Review bounded article excerpts and available extras; do not infer missing prose.",
            "article": self.context_builder._article_metadata(plan),
            "sections": [
                {"unit_id": f"section:{item.section_index}", "heading": item.heading,
                 "opening": item.content[:500], "closing": item.content[-500:],
                 "words": WordCounter.count_text(item.content)}
                for item in sections
            ],
            "extras": {key: payload.get(key) for key in ("conclusion", "FAQ", "common_mistakes", "applications")},
            "memory": asdict(memory.normalized()), "research": asdict(research),
        }
        context = self.context_builder._bounded_json(
            representation,
            self.context_builder.limit_for_output_tokens(
                settings.ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_OUTPUT_TOKENS,
                self.context_builder.budgets.reviewer_context_limit,
            ),
        )
        return await self._review_all("article", context, [f"section:{item.section_index}" for item in sections], research)

    async def _review_all(
        self, scope: str, context: str, allowed_units: list[str], research: ResearchData,
    ) -> list[SpecialistOpinion]:
        opinions: list[SpecialistOpinion] = []
        for role in self.enabled_roles():
            prompt = self._prompt(role, scope, context, allowed_units, research)
            raw = await self.llm.generate(
                prompt, operation="specialist_review",
                output_tokens=settings.ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_OUTPUT_TOKENS,
                response_format=self._response_format(role, scope, allowed_units),
            )
            try:
                opinion = self._parse(raw, role, scope, allowed_units)
            except (ValueError, ContractValidationError, json.JSONDecodeError) as error:
                logging.getLogger(__name__).warning(
                    "Specialist review response rejected: role=%s scope=%s error=%s response_chars=%s",
                    role, scope, error, len(raw),
                )
                opinion = SpecialistOpinion(
                    role=role, scope=scope, applicable=False, score=0,
                    reason=f"invalid_provider_response:{error}",
                )
            opinions.append(opinion)
        return opinions

    @staticmethod
    def _response_format(
        role: str, scope: str, allowed_units: list[str]
    ) -> dict[str, Any]:
        """Ask OpenRouter for schema-constrained JSON, not JSON mode alone."""
        finding = {
            "type": "object",
            "properties": {
                "type": {"type": "string", "maxLength": 48},
                "severity": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "critical"],
                },
                "description": {"type": "string", "maxLength": 200},
                "affected_units": {
                    "type": "array",
                    "items": {"type": "string", "enum": allowed_units},
                    "maxItems": max(1, len(allowed_units)),
                },
                "recommendation": {"type": "string", "maxLength": 200},
            },
            "required": [
                "type", "severity", "description", "affected_units", "recommendation"
            ],
            "additionalProperties": False,
        }
        schema = {
            "type": "object",
            "properties": {
                "role": {"type": "string", "enum": [role]},
                "scope": {"type": "string", "enum": [scope]},
                "applicable": {"type": "boolean"},
                "score": {"type": "number", "minimum": 0, "maximum": 100},
                "reason": {"type": "string", "maxLength": 160},
                "strengths": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 120},
                    "maxItems": 2,
                },
                "required_fixes": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 160},
                    "maxItems": 3,
                },
                "findings": {
                    "type": "array",
                    "items": finding,
                    "maxItems": settings.ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_FINDINGS,
                },
            },
            "required": [
                "role", "scope", "applicable", "score", "reason", "strengths",
                "required_fixes", "findings",
            ],
            "additionalProperties": False,
        }
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "article_specialist_review",
                "strict": True,
                "schema": schema,
            },
        }

    @staticmethod
    def _prompt(role: str, scope: str, context: str, allowed_units: list[str], research: ResearchData) -> str:
        schema = {
            "role": role, "scope": scope, "applicable": True, "score": 8,
            "reason": "", "strengths": [], "required_fixes": [],
            "findings": [{"type": "", "severity": "low", "description": "", "affected_units": allowed_units[:1], "recommendation": ""}],
        }
        return (
            "تو بازبین مشورتی هستی، نه نویسندهٔ جایگزین و نه منبع حقیقت. فقط دادهٔ CONTEXT را "
            "ارزیابی کن؛ عدد، استاندارد، منبع یا ادعای تازه نساز. اگر موضوع در حوزه‌ات نیست، "
            "applicable=false و دلیل کوتاه بده. فقط ایرادهای مشخص و قابل اقدام را گزارش کن و متن "
            "را بازنویسی نکن. امتیاز کیفیت را از ۰ تا ۱۰ بده؛ صفر را فقط برای متن کاملاً نامرتبط بگذار. "
            "عنوان بخش در CONTEXT فراداده است و قرار نیست در draft تکرار شود. "
            "کوتاهی یا بلندی متن، نبودن زیرعنوان در بدنه، یا نبودن کلیدواژهٔ عیناً مطابق تیتر ایراد نیست؛ "
            "بودجه و ساختار را برنامه‌ریز بررسی می‌کند. FAQ و بخش‌های اختیاری را مطالبه نکن. finding حداکثر "
            f"{settings.ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_FINDINGS} مورد باشد؛ affected_units فقط یکی از {allowed_units!r}. "
            "هر description و recommendation کوتاه و حداکثر یک جمله باشد؛ فقط یافتهٔ ضروری را گزارش کن، "
            "مورد فرضی یا سلیقه‌ای نساز. خروجی باید دقیقاً با SCHEMA سازگار باشد؛ هیچ markdown یا متن بیرونی نده.\n\n"
            f"{ROLE_PROMPTS[role]}\n\nSCHEMA:\n{json.dumps(schema, ensure_ascii=False)}\n\n"
            f"RESEARCH_STATUS: {research.status}\nCONTEXT:\n{context}"
        )

    @staticmethod
    def _parse(raw: str, role: str, scope: str, allowed_units: list[str]) -> SpecialistOpinion:
        text = raw.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end < start:
            raise ValueError("missing_json_object")
        data = json.loads(text[start:end + 1])
        # Role and scope come from the coordinator call, not from model output.
        # Providers sometimes return a stale schema value even while reviewing
        # the requested persona; never let that value relabel the opinion.
        data["role"], data["scope"] = role, scope
        if not isinstance(data.get("applicable"), bool):
            raise ValueError("applicable_must_be_boolean")
        for finding in data.get("findings", []):
            units = finding.get("affected_units", [])
            if not isinstance(units, list) or any(unit not in allowed_units for unit in units):
                raise ValueError("invalid_affected_unit")
        if len(data.get("findings", [])) > settings.ARTICLE_AGENT_SPECIALIST_REVIEW_MAX_FINDINGS:
            raise ValueError("too_many_findings")
        provider_score = data.get("score")
        if (
            isinstance(provider_score, (int, float))
            and not isinstance(provider_score, bool)
            and 10 < provider_score <= 100
        ):
            # Some providers return the requested editorial score on a 0–100
            # scale even though the domain contract stores scores out of 10.
            data["score"] = provider_score / 10
        opinion = specialist_opinion_from_dict(data)
        opinion.findings = [
            finding
            for finding in opinion.findings
            if finding.type.strip().casefold().replace("-", "_")
            not in _APPLICATION_OWNED_REVIEW_TYPES
        ]
        return opinion


def merge_specialist_findings(
    base: ReviewResult | ArticleReview,
    opinions: list[SpecialistOpinion],
) -> ReviewResult | ArticleReview:
    """Merge expert findings into either a section or article review.

    ``ReviewResult`` stores findings as ``issues`` while ``ArticleReview`` uses
    ``findings``.  The application deliberately shares this merge operation for
    both review scopes, so selecting the collection explicitly prevents an
    article-level specialist review from failing after provider work has already
    completed.
    """
    issue_collection = base.issues if isinstance(base, ReviewResult) else base.findings
    seen = {
        (issue.type, issue.description.casefold()) for issue in issue_collection
    }
    for opinion in opinions:
        for issue in opinion.findings:
            key = (issue.type, issue.description.casefold())
            if key in seen:
                continue
            seen.add(key)
            issue_collection.append(issue)
            if issue.severity in {"high", "critical"}:
                base.required_fixes.append(issue.recommendation or issue.description)
    base.specialist_opinions = opinions
    if any(issue.severity in {"high", "critical"} for issue in issue_collection):
        base.passed = False
    return base
