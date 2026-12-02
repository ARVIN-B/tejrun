from __future__ import annotations

import logging

import httpx
from django.conf import settings
from django.db import transaction
from pgvector.django import CosineDistance

from apps.agents.models import Chatbot
from apps.social_media_chatbot.infrastructure.persistence.models import ChatbotKnowledgeChunk


logger = logging.getLogger(__name__)
EMBEDDING_DIMENSIONS = 384
EMBEDDING_BATCH_SIZE = 16
SOURCE_CONTEXT_TOP_K = 3
CRAWL_ERROR_MARKERS = (
    "یک خطای مهم در این وب سایت رخ داده است",
    "a critical error has occurred",
    "there has been a critical error on this website",
    "this site is experiencing technical difficulties",
)


class KnowledgeIndexError(RuntimeError):
    pass


def _embedding_service_request(method: str, path: str, *, payload=None):
    base_url = settings.SOCIAL_MEDIA_CHATBOT_EMBEDDING_BASE_URL.rstrip("/")
    if not base_url:
        raise KnowledgeIndexError("Local embedding service is not configured")
    try:
        with httpx.Client(timeout=httpx.Timeout(180, connect=3), trust_env=False) as client:
            response = client.request(method, f"{base_url}{path}", json=payload)
            response.raise_for_status()
            return response.json()
    except httpx.HTTPStatusError as exc:
        logger.warning("Local embedding service returned HTTP %s", exc.response.status_code)
        if exc.response.status_code >= 500 or exc.response.status_code == 429:
            raise KnowledgeIndexError("Embedding service request failed") from exc
        raise KnowledgeIndexError(
            f"Local embedding service rejected the request (HTTP {exc.response.status_code})"
        ) from exc
    except httpx.HTTPError as exc:
        logger.warning("Local embedding service request failed (%s)", type(exc).__name__)
        raise KnowledgeIndexError("Embedding service request failed") from exc


def _chunks(text: str):
    normalized = "\n".join(line.rstrip() for line in str(text).splitlines()).strip()
    if not normalized:
        return
    result = _embedding_service_request("POST", "/chunks", payload={"text": normalized})
    for content in result.get("chunks") or []:
        content = str(content).strip()
        if content:
            yield content


def _sources(site_pages: list[dict], file_content: str, filename: str):
    sources = []
    skipped_site_pages = 0
    for page in site_pages:
        content = str(page.get("markdown") or "").strip()
        normalized = " ".join(content.casefold().split())
        title = str(page.get("title") or page.get("url") or "Website page")[:500]
        is_error_page = (
            len(normalized) < 800
            and (
                any(marker in normalized for marker in CRAWL_ERROR_MARKERS)
                or title.casefold().strip() in {"وردپرس › خطا", "wordpress › error"}
            )
        )
        if not content or is_error_page:
            skipped_site_pages += 1
            continue
        sources.append({
            "source_type": ChatbotKnowledgeChunk.SOURCE_WEBSITE,
            "source_url": str(page.get("url") or ""),
            "source_title": title,
            "content": content,
        })
    if file_content.strip():
        sources.append({
            "source_type": ChatbotKnowledgeChunk.SOURCE_FILE,
            "source_url": "",
            "source_title": filename or "Uploaded knowledge file",
            "content": file_content,
        })
    return sources, skipped_site_pages


def _embed(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    vectors: list[list[float] | None] = [None] * len(texts)
    for offset in range(0, len(texts), EMBEDDING_BATCH_SIZE):
        batch = texts[offset : offset + EMBEDDING_BATCH_SIZE]
        result = _embedding_service_request("POST", "/embeddings", payload={"input": batch})
        items = result.get("data") or []
        if len(items) != len(batch):
            raise KnowledgeIndexError("Embedding service returned an unexpected result count")
        for item in items:
            index = int(item.get("index", 0)) + offset
            embedding = [float(value) for value in item.get("embedding", [])]
            if len(embedding) != EMBEDDING_DIMENSIONS:
                raise KnowledgeIndexError(
                    f"Embedding model must return {EMBEDDING_DIMENSIONS} dimensions"
                )
            if index < offset or index >= offset + len(batch):
                raise KnowledgeIndexError("Embedding service returned an invalid item index")
            vectors[index] = embedding
        completed = min(offset + len(batch), len(texts))
        if completed == len(texts) or completed % 256 == 0:
            logger.info("Embedded chatbot knowledge chunks %s/%s", completed, len(texts))
    if any(vector is None for vector in vectors):
        raise KnowledgeIndexError("Embedding service omitted one or more vectors")
    return [vector for vector in vectors if vector is not None]


def publish_knowledge_index(
    *,
    chatbot_id: int,
    generation: int,
    site_pages: list[dict],
    page_limit_reached: bool = False,
) -> bool:
    """Build a new bot-local revision and switch to it atomically after all vectors exist."""
    chatbot = Chatbot.objects.get(pk=chatbot_id)
    if chatbot.knowledge_generation != generation:
        return False
    sources, skipped_site_pages = _sources(
        site_pages,
        chatbot.knowledge_markdown,
        chatbot.knowledge_filename,
    )
    if site_pages and not any(
        source["source_type"] == ChatbotKnowledgeChunk.SOURCE_WEBSITE
        for source in sources
    ) and not chatbot.knowledge_markdown.strip():
        raise KnowledgeIndexError("Site crawl produced no usable page content")
    if skipped_site_pages:
        logger.warning(
            "Skipped %s empty/error crawl pages for chatbot id=%s",
            skipped_site_pages,
            chatbot_id,
        )
    pending = []
    embedding_inputs = []
    for source in sources:
        for content in _chunks(source["content"]):
            pending.append({**source, "content": content})
            embedding_inputs.append(content)
            if len(pending) > settings.SOCIAL_MEDIA_CHATBOT_MAX_RAG_CHUNKS:
                raise KnowledgeIndexError("Knowledge source exceeds the configured RAG chunk limit")

    vectors = _embed(embedding_inputs) if embedding_inputs else []
    if len(vectors) != len(pending):
        raise KnowledgeIndexError("Could not build a complete knowledge index")

    with transaction.atomic():
        current = Chatbot.objects.select_for_update().get(pk=chatbot_id)
        if current.knowledge_generation != generation:
            return False
        revision = current.knowledge_revision + 1
        ChatbotKnowledgeChunk.objects.filter(chatbot=current, revision=revision).delete()
        rows = [
            ChatbotKnowledgeChunk(
                chatbot=current,
                revision=revision,
                source_type=source["source_type"],
                source_url=source["source_url"],
                source_title=source["source_title"],
                content=source["content"],
                embedding=vector,
            )
            for source, vector in zip(pending, vectors)
        ]
        ChatbotKnowledgeChunk.objects.bulk_create(rows, batch_size=100)
        current.knowledge_revision = revision
        current.knowledge_status = Chatbot.KNOWLEDGE_READY
        current.knowledge_error = (
            "crawl_incomplete" if page_limit_reached or skipped_site_pages else ""
        )
        current.site_crawl_job_id = ""
        current.is_active = True
        current.save(update_fields=[
            "knowledge_revision",
            "knowledge_status",
            "knowledge_error",
            "site_crawl_job_id",
            "is_active",
            "updated_at",
        ])
        ChatbotKnowledgeChunk.objects.filter(chatbot=current).exclude(revision=revision).delete()
    return True


def retrieve_knowledge_context(chatbot_id: int, revision: int, query: str) -> list[dict]:
    if not revision or not query.strip():
        return []
    query_vector = _embed([query.strip()])[0]
    matches = list(ChatbotKnowledgeChunk.objects.filter(
        chatbot_id=chatbot_id,
        revision=revision,
    ).annotate(
        distance=CosineDistance("embedding", query_vector),
    ).order_by("distance")[: max(1, settings.SOCIAL_MEDIA_CHATBOT_RAG_TOP_K)])

    # A page may discuss the requested topic across several distant chunks
    # (for example, contact details followed by a contact FAQ). Once a page
    # matches, also retrieve its best-matching chunks so page-level evidence
    # is not lost just because only one of its chunks made global top-k.
    expanded = []
    seen_ids = set()
    seen_sources = set()
    for row in matches:
        if row.pk not in seen_ids:
            seen_ids.add(row.pk)
            expanded.append(row)
        source_key = (row.source_type, row.source_url, row.source_title)
        if source_key in seen_sources:
            continue
        seen_sources.add(source_key)
        same_source = ChatbotKnowledgeChunk.objects.filter(
            chatbot_id=chatbot_id,
            revision=revision,
            source_type=row.source_type,
            source_url=row.source_url,
            source_title=row.source_title,
        ).annotate(
            distance=CosineDistance("embedding", query_vector),
        ).order_by("distance")[:SOURCE_CONTEXT_TOP_K]
        for related in same_source:
            if related is not None and related.pk not in seen_ids:
                seen_ids.add(related.pk)
                expanded.append(related)

    return [
        {
            "title": row.source_title,
            "url": row.source_url,
            "content": row.content,
        }
        for row in expanded
    ]
