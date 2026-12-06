"""Load the supplied Tejrun content briefs as bounded, versioned prompt context."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings


_TOP_LEVEL_HEADING = re.compile(r"^(?P<number>[0-9۰-۹]+)\.\s+\S", re.MULTILINE)
_PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")
_RELEVANT_SECTIONS = {"1", "2", "3", "4", "5", "6", "10", "12", "14", "15"}
_TEJRAN_URL = re.compile(r"https://tejrun\.com/[^\s<>\])}]+")
_NOISY_REFERENCE = re.compile(r"(?:\u2060?￼|شرکت تجران\s*\+\d+)")


class TejrunBriefError(RuntimeError):
    """The checked-in Tejrun content briefs are unavailable or invalid."""


@dataclass(frozen=True, slots=True)
class TejrunInternalLink:
    title: str
    url: str

    def as_dict(self) -> dict[str, str]:
        return {"title": self.title, "url": self.url}


@dataclass(frozen=True, slots=True)
class TejrunBriefContext:
    text: str
    internal_links: tuple[TejrunInternalLink, ...]
    fingerprint: str

    @property
    def urls(self) -> frozenset[str]:
        return frozenset(item.url for item in self.internal_links)

    def link_map_text(self) -> str:
        return "\n".join(f"- {item.title}: {item.url}" for item in self.internal_links)


def _normalized_number(value: str) -> str:
    return value.translate(_PERSIAN_DIGITS).lstrip("0") or "0"


def _selected_brand_sections(text: str) -> str:
    matches = list(_TOP_LEVEL_HEADING.finditer(text))
    selected: list[str] = []
    for index, match in enumerate(matches):
        number = _normalized_number(match.group("number"))
        if number not in _RELEVANT_SECTIONS:
            continue
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        selected.append(text[match.start():end].strip())
    if not selected:
        raise TejrunBriefError("No recognized brand sections were found in briefs/1.md.")
    result = "\n\n".join(selected)
    # Contact details are volatile and must never leak from an old snapshot
    # into generated articles. Keep the durable brand and editorial context.
    lines = result.splitlines()
    filtered: list[str] = []
    skipping_contact_subsection = False
    for line in lines:
        if re.match(r"^[0-9۰-۹]+\.\s+", line):
            skipping_contact_subsection = False
        nested_heading = re.match(r"^([0-9۰-۹]+(?:\.[0-9۰-۹]+)+)\.\s+", line)
        if nested_heading:
            nested_number = nested_heading.group(1).translate(_PERSIAN_DIGITS)
            skipping_contact_subsection = nested_number == "1.5"
        if not skipping_contact_subsection:
            filtered.append(line)
    return "\n".join(filtered)


def _clean_reference_text(text: str) -> str:
    text = _NOISY_REFERENCE.sub("", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _internal_link_catalog(text: str) -> tuple[TejrunInternalLink, ...]:
    links: list[TejrunInternalLink] = []
    seen: set[str] = set()
    for line in text.splitlines():
        for match in _TEJRAN_URL.finditer(line):
            url = match.group(0).rstrip(".,;:،؛…!?\"'`*_|")
            if url in seen:
                continue
            seen.add(url)
            title = line[:match.start()].strip(" \t|*-_`\u200e\u200f")
            title = re.sub(r"[*_`]+", "", title).strip()
            if not title or len(title) > 120:
                title = "صفحهٔ مرتبط تجران"
            links.append(TejrunInternalLink(title=title, url=url))
    return tuple(links)


def load_tejrun_brief_context() -> TejrunBriefContext:
    """Read both supplied briefs and build a stable context for one job run.

    The full files are hashed so queued checkpoints become stale when the
    business or editorial brief changes. Only the sections relevant to article
    writing are sent to the model; unrelated project history and UI design
    guidance are kept out of the generation prompt.
    """
    briefs_dir = Path(settings.BASE_DIR) / "briefs"
    brand_path = briefs_dir / "1.md"
    article_path = briefs_dir / "2.md"
    try:
        brand_raw = brand_path.read_text(encoding="utf-8")
        article_raw = article_path.read_text(encoding="utf-8")
    except OSError as error:
        raise TejrunBriefError("Required Tejrun briefs/1.md and briefs/2.md could not be read.") from error
    if not brand_raw.strip() or not article_raw.strip():
        raise TejrunBriefError("Required Tejrun content briefs must not be empty.")

    relevant_brand_text = _clean_reference_text(_selected_brand_sections(brand_raw))
    article_spec = _clean_reference_text(article_raw)
    context_text = (
        "مرجع هویت برند و استاندارد محتوای تجران (برگزیده از briefs/1.md):\n"
        f"{relevant_brand_text}\n\n"
        "ساختار و اقلام پیشنهادی بریف مقاله (briefs/2.md):\n"
        f"{article_spec}"
    )
    digest = hashlib.sha256(
        brand_raw.encode("utf-8") + b"\0" + article_raw.encode("utf-8")
    ).hexdigest()
    return TejrunBriefContext(
        text=context_text,
        internal_links=_internal_link_catalog(brand_raw),
        fingerprint=digest,
    )

