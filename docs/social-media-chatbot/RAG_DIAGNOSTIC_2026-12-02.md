# Social chatbot RAG diagnostic — 2026-12-02

## Scope and source data

The audit was limited to the Tejrun Social Media Chatbot app. The Business
Discovery code and service configuration were not changed. The previous
cached result was read through the documented Business Discovery `GET`
endpoints. After it
showed error pages, one diagnostic crawl was submitted through the documented
queue API with `Idempotency-Key` equal to its `request_id`; the job was allowed
to finish and polled with `GET` only.

Cached job `3c75f0545d4944f78fc8445c12e53807` reported `completed`, with
`page_limit_reached=false`, 329 unique URLs, and 329 returned page records.
However, 296 records contained a short WordPress critical-error response and
only 33 had usable page content. The new queued job
`a9704567adee43c595a7db49ad23ea64` returned the same 329 URLs, 296 error
pages, and 33 usable pages; the usable page Markdown matched the previous
result. The contact page still contains all three phone numbers. The crawl
status alone therefore did not mean that the content of all URLs was
available. Social RAG filters those short error pages and records
`knowledge_error=crawl_incomplete` while keeping the usable pages searchable.
The other 296 pages need a successful crawl result before their content can be
indexed.

## Root cause and changes

The cached contact page's Markdown contained all three public phone numbers.
The old index did not. The model tokenizer snapshot configured truncation at
128 tokens, and page text was encoded before being divided into chunks. That
silently cut long pages at the first 128 tokens. The old contact-page result
had two chunks totalling 539 characters and contained only the first number.

The embedding service now disables tokenizer truncation while splitting page
text. It then emits 110-token chunks with 18-token overlap, while each
embedding still respects the model's 128-token input limit. The contact page
now produces 22 chunks, and its second chunk contains the three-number contact
block.

There was a second retrieval issue after re-indexing: global top-k could pick a
contact-page FAQ chunk but omit the distant chunk containing the phone list.
For every source page represented in global top-k, retrieval now adds that
page's three best matches for the same query. This stays within the current
bot and revision filters. Four representative Persian contact/support queries
and three follow-up phrasings all returned context containing all three
numbers.

## Published state

- Bot: `tejrun` (database ID 3), active, `knowledge_status=ready`.
- Active revision: 3, with 4,121 chunks from the 33 usable crawl pages.
- Warning: `crawl_incomplete`, because the cached result had 296 error pages.
- The previous revision was replaced atomically only after all vectors were
  built; failed attempts left the previous revision intact.
- Fresh full database backup before re-indexing:
  `/var/backups/tejrun/energy_project-pre-rag-reindex-20261202T064113Z.dump`
  (mode 600).

The first long re-index attempt hit the embedding service's memory throttle.
The service now encodes at most four ONNX inputs at once, accepts app batches
of 16, and has a 600 MiB high-water mark with a 700 MiB maximum. The second
re-index completed without memory throttling or out-of-memory events.

## Model fallback and verification

The app reads the fallback key, base URL, and model from the social chatbot
environment file. In this deployment the configured fallback is
`openrouter/free` at `https://openrouter.ai/api/v1`. A mocked primary-model
failure verified that the fallback agent is called and its answer is returned;
no request was sent to an external model during that check.

Checks completed:

- `manage.py check` — passed.
- `makemigrations --check --dry-run` — no changes detected.
- Eight focused RAG, page-filtering, fallback, and chatbot-list regression
  tests — passed against the isolated `test_energy_project` database with
  `--keepdb`; the chatbot-list test exercises the page that previously raised
  `NoReverseMatch`.
- URL reversing for `social_media_chatbot_refresh_knowledge` — passed.
- Local chunking retained the three contact numbers; a 16-item embedding
  request returned 16 vectors of 384 dimensions.
- RAG retrieval checks for seven Persian contact/support phrasings — all
  returned context containing all three numbers.
- Database counts confirmed 4,121 active-revision chunks and 33 unique usable
  site URLs.

One diagnostic crawl job was created through the supported Business Discovery
API queue; no extractor code, service configuration, or direct Business
Discovery database changes were made. The intended social chatbot knowledge
index was rebuilt, and no other production app tables were changed. The shared
Tejrun web service and Social chatbot workers were restarted to load this
app's code; the Article worker was left running. The focused tests used the
separate `test_energy_project` database.
