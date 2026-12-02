# Social Media Website RAG Integration

## Backup and boundaries

- Business Discovery source snapshot: `/tmp/business-discovery-pre-site-rag-20261201.tar.gz`
- Social Media Chatbot source snapshot: `/tmp/social-media-chatbot-pre-site-rag-20261201.tar.gz`
- Protected app env snapshot: `/tmp/social-media-chatbot-env-pre-site-rag-20261201`
- The pre-existing Tejrun edit in `apps/article_agent/templates/article_agent/create_article.html` is unrelated and must remain untouched.
- Business Discovery keeps its existing discovery API and result schema. New site crawls use an additive request type on its existing durable job queue so the `info` jobs and bot-site jobs are serialized together.

## Intended flow

```text
Create bot
  ├─ no website + no file → save ready and activate
  ├─ file only → save inactive → vectorize file → atomically publish bot index → activate
  └─ website (optionally with file) → save inactive in queue
       → request a bot-scoped full-site crawl from Business Discovery
       → wait asynchronously while the shared FIFO worker crawls
       → vectorize crawl pages and file under this bot's namespace
       → atomically swap this bot's index → activate and show ready status

Disable / enable → change runtime state only; no crawl or reindex
Refresh → suspend the selected bot → enqueue a new crawl
        → build a replacement revision without deleting the old one
        → atomically switch revisions on success → activate
        → on failure retain the old index and report the error; keep the bot suspended
```

Each bot owns independent prompt/configuration and knowledge chunks. Business Discovery requests have stable request IDs and return only their own pages. Crawl execution shares the existing serialized queue and Firecrawl limit. The current bot's old index remains until a complete new revision is ready.

## Task board

- [x] T0 — Snapshot both project sources and record existing local changes.
- [x] T1 — Trace bot creation, runtime, existing website fetch, file upload, and Business Discovery queue.
- [x] T2 — Add a durable, idempotent site-crawl job type and status/result API to Business Discovery; serialize with current discovery jobs.
- [x] T3 — Add per-bot knowledge state and vector chunks with additive migrations.
- [x] T4 — Add app-scoped Business Discovery and embedding configuration; implement queued creation, API-linked polling and cancellation, upload indexing, retries, page-limit warnings, and activation.
- [x] T5 — Replace per-message website fetch with bot-scoped vector retrieval in the model prompt; keep a legacy fallback until existing bots are refreshed.
- [x] T6 — Add owner-only refresh action and management status; keep toggle operations independent of crawling.
- [x] T7 — Finish the manual compatibility/deployment review and prepare the live Tejrun host. Joint end-to-end testing remains.

## Implemented API contract

- `POST /v1/site-crawls`: accepts `request_id`, `bot_id`, and `url`; is idempotent per request ID; returns `202` with `job_id` and status/result URLs.
- `GET /v1/site-crawls/{job_id}`: returns `queued`, `running`, `completed`, or `failed`, plus request/bot IDs and page count.
- `GET /v1/site-crawls/{job_id}/result`: returns pages only when completed; each has URL, title, description, and Markdown text.
- The returned `stop_url` uses the shared `/v1/jobs/{job_id}/stop` route, not the `/v1/site-crawls/` path family; validate it as a same-origin job-stop link.
- Existing `/v1/discover`, stop/decision, events, status, and result contracts remain intact.

## Runtime configuration

The Social Media app's ignored `.env.social_media_chatbot` points at the local Business Discovery origin and has its app API key configured. Its pre-change copies are backed up above. The RAG top-k and chunk-limit settings are explicit in the app env file. Embeddings use the pinned `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` snapshot through the loopback-only quantized ONNX service and return 384-dimensional vectors; no embedding API key is required. The model runtime is isolated from Django and capped at 550 MiB high memory / 650 MiB maximum. `pgvector==0.5.1` is installed in the app virtualenv, PostgreSQL has vector extension 0.8.1, and migrations `agents.0002`, `social_media_chatbot.0002`, and `social_media_chatbot.0003_local_embedding_384` have been applied after a full database backup.

## Limits and failure handling

- Crawl page/depth/time limits are explicit configuration (defaults: 500 pages, depth 8, four hours). A request is considered complete only when Firecrawl finishes without a partial-crawl error.
- Polling and embedding happen in retryable Celery tasks; the web request does not wait on crawl duration.
- Failed refreshes keep the last published vector revision and leave that bot disabled for the owner to inspect/retry.
- The app polls returned status/result links every 8 seconds, requests stop for a superseded crawl, and warns if the crawl reports `page_limit_reached=true`.
- A bot without a website skips the crawl request. An uploaded Markdown/text file is still indexed.
- The ignored Social Media app env was synchronized with the example's RAG settings after a mode-600 backup. A full mode-600 PostgreSQL backup is at `/var/backups/tejrun/energy_project-pre-local-embedding-20261201T192130Z.dump`. The pgvector OS package is installed and the migrations are applied. The model health, chunking, vector generation, index publication from the saved 329-page crawl, and database retrieval have been verified. `tejrun-web`, `tejrun-social`, `tejrun-telegram`, `tejrun-article`, and Business Discovery are running. Business Discovery and the other applications' tables were not modified by the embedding migration.
