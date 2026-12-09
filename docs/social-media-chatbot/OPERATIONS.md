# Social Media Chatbot Operations

## App-only environment

Copy `.env.social_media_chatbot.example` to `.env.social_media_chatbot` in the
Django project root. Protect the file as a secret. Fill in:

- `SOCIAL_MEDIA_CHATBOT_ENCRYPTION_KEY`: one stable Fernet key.
- `SOCIAL_MEDIA_CHATBOT_LLM_*`: this app's LLM configuration; it does not read
  the root `.env` `LLM_*` values.
- `SOCIAL_MEDIA_CHATBOT_EVOLUTION_API_KEY`: the Evolution global key, copied by
  the operator from the Evolution server's protected configuration. It is used
  only for administrative create/delete operations and never goes to a browser.
- `SOCIAL_MEDIA_CHATBOT_EVOLUTION_BASE_URL`: use
  `http://127.0.0.1:8080` when Django runs directly on the Evolution host. If
  Django is containerized, use a private address such as
  `http://evolution_api:8080` only after connecting it to `evolution-net`.
  The client permits plain HTTP only to loopback, private IPs, single-label
  Docker service names, and `.internal` / `.local` hosts. Do not expose port
  8080 publicly to make this work.
- `SOCIAL_MEDIA_CHATBOT_PUBLIC_BASE_URL`: the Django application's public HTTPS
  origin, used for inbound Evolution webhooks.

No Evolution global or per-instance key is entered in the dashboard. Each
WhatsApp bot gets a separately generated instance token, which is encrypted in
the Django database and used for its own messages, QR/status requests, and
webhook configuration.

Generate the Fernet key once after installing the chatbot-specific
requirements:

```powershell
.\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

The project root already pins `cryptography==47.0.0`; QR rendering is isolated
in `apps/social_media_chatbot/requirements.txt` so the shared project
requirements were not expanded. Install that app-only file manually:

```powershell
.\.venv\Scripts\python.exe -m pip install -r apps\social_media_chatbot\requirements.txt
```

Back up the Django database before migrations. Store the Fernet key separately
and securely; encrypted chatbot credentials cannot be recovered without it.

## Evolution API v2.3.7 flow

Creating a WhatsApp bot saves an active bot row, creates a uniquely named
`WHATSAPP-BAILEYS` instance using the server-only global key, configures a
per-instance webhook, and displays the QR on an owner-only page. QR refresh and
connection status use the per-instance token. The QR is rendered locally when
the Evolution response returns its raw pairing string, so pairing data is not
sent to a third-party QR service.

Evolution API v2 documents instance creation and QR generation through
`POST /instance/create` and `GET /instance/connect/{instance}` ([create](https://github.com/evolution-foundation/evolution-docs/blob/main/docs/03-Instance%20contoller/00-create-instance.md),
[connect](https://docs.evoapicloud.com/api-reference/instance-controller/instance-connect)).
Text sends use `POST /message/sendText/{instance}` ([send text](https://github.com/evolution-foundation/evolution-docs/blob/main/docs/05-Endpoints/00-send-plain-text.md));
webhook setup uses `POST /webhook/set/{instance}` ([webhook](https://docs.evoapicloud.com/api-reference/webhook/set)).

Deleting a WhatsApp bot first deletes its Evolution instance with the global
key. If Evolution is unavailable, the Django record is retained so a failed
remote delete cannot silently leave a disconnected ownership record. Disabling
a bot turns off its webhook but preserves the linked WhatsApp session.

## Runtime processes

- Run `python manage.py run_social_chatbots` as one long-running Telegram
  supervisor. Do not run multiple copies; distributed singleton leasing is not
  implemented yet.
- Run a Celery worker subscribed only to `social_chatbot` with concurrency 1,
  for example `celery -A config worker -Q social_chatbot --loglevel=INFO
  --concurrency=1`.
- Keep the web app, Telegram supervisor, and Celery worker on the same
  app-specific environment and encryption key.
- Monitor memory as connected Baileys accounts grow. No extra Evolution
  containers are created by this app.

The webhook URL includes a per-bot secret. Configure application and reverse
proxy logs to redact that URL path.

## Website RAG and bot activation

Website URLs are sent from the Social Media Chatbot worker to the local
Business Discovery API using the app-only variables
`SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_BASE_URL` and
`SOCIAL_MEDIA_CHATBOT_BUSINESS_DISCOVERY_API_KEY`. The integration uses the
existing Business Discovery API key; keep its app-only copy in the ignored,
mode-600 `.env.social_media_chatbot` file. A website request is added to the
same durable, one-at-a-time queue as Info discovery jobs. Social workers poll
the crawl asynchronously, so a long crawl does not occupy a Celery worker.

Embeddings run locally in the isolated `tejrun-embedding.service`; website
content and Telegram queries are not sent to an embedding API. It uses
`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` through its
quantized ONNX CPU graph and tokenizer, pinned to a downloaded model snapshot.
This avoids loading PyTorch in the application or shared Django environment.
The model returns 384-dimensional vectors and accepts up to 128 tokens. Its chunker uses
110 content tokens with 18 tokens of overlap, with page-level tokenizer
truncation disabled before chunking. After global top-k retrieval, the app also
includes up to three best-matching chunks from each matched source page. The
app talks to the service on `127.0.0.1:8092`; no embedding API key is required.
The service is limited to one CPU core, 600 MiB memory high-water mark,
700 MiB maximum memory, and no
swap. Knowledge chunks remain isolated by chatbot ID and active knowledge
revision. `SOCIAL_MEDIA_CHATBOT_MAX_RAG_CHUNKS` defaults to 5000; publication
fails atomically if a site's content exceeds that limit.

Chat generation always tries the configured OpenRouter models in this exact
order: `SOCIAL_MEDIA_CHATBOT_MAIN_LLM_MODEL`, `_MODEL_2`, then `_MODEL_3`.
All three use `SOCIAL_MEDIA_CHATBOT_MAIN_LLM_API_KEY` and
`SOCIAL_MEDIA_CHATBOT_MAIN_LLM_BASE_URL`. Only after all three fail does it try
the final Groq model configured by `SOCIAL_MEDIA_CHATBOT_LLM_MODEL`,
`SOCIAL_MEDIA_CHATBOT_LLM_API_KEY`, and `SOCIAL_MEDIA_CHATBOT_LLM_BASE_URL`.
Telegram uses only the OpenRouter main-model chain and never calls the Groq
last-resort model. Each Telegram message starts at `_MODEL`; a rate-limit
response advances immediately to the next configured OpenRouter model. Other
provider errors, including empty responses, retry the same model ten more times
with a 30-second pause between attempts, then advance. After the last main
model, a failed cycle is retried from `_MODEL` with bounded exponential delay.
Each attempt receives the same prompt, conversation history and bot-specific
RAG context. Provider requests have a finite timeout and the SDK does not hide
extra retries inside an attempt.

Other channels keep the general main-model then final-Groq chain. If that full
chain fails, API and Telegram calls retry from the first main model; WhatsApp
schedules an unlimited Celery retry so the worker can serve other messages
meanwhile. Telegram does not send a generic failure reply: it keeps retrying
transient processing errors, sends malformed HTML as plain text, and splits
long answers to fit Telegram's message limit. WhatsApp keeps the event pending
while its unlimited Celery retry is scheduled.

Keep both provider keys in the ignored, mode-600 `.env.social_media_chatbot`
file; never print or commit them. After changing these values, restart Django,
the `social_chatbot` worker, and the Telegram supervisor.

## Reply prompts and message formatting

The built-in system prompt is business-neutral. It does not assume Tejran,
solar products, or any other company or industry. A greeting-only message gets
a brief greeting without a product or contact pitch. Each bot's configured
brand, manager instructions, conversation history, and RAG results are supplied
for that bot only. The model produces a draft response, then the same selected
model makes one final edit against the same user message and references before
the response is stored and sent. This review removes repeated introductions,
irrelevant checklists, unsupported facts, and markup while preserving source
numbers and URLs.

Telegram sends a sanitized HTML representation: Markdown image links are
removed, HTTP links use anchors, and phone-like numbers and visible URLs use
left-to-right marks for stable rendering inside Persian text. Long or
HTML-rejected messages are sent as plain-text chunks. The bot does not use a
fixed greeting or a prewritten product questionnaire.

Keep the model runtime in `/opt/tejrun-embeddings/.venv`, separate from the
shared Django environment used by other apps. Install
`apps/social_media_chatbot/embedding-requirements.txt` in that virtualenv, then
run `scripts/download_social_embedding_model.py` from the project root. The
download script pins the model revision and fetches the AVX2 quantized ONNX
graph and tokenizer into `/var/cache/tejrun-embeddings/model`. Install the unit
from `deploy/systemd/tejrun-embedding.service`, enable it, and wait for its
`/health` endpoint to report 384 dimensions before restarting the social
worker. The unit denies non-loopback network traffic and runs in offline mode
after the model download. Keep PyTorch and `sentence-transformers` out of the
shared Django environment; the isolated runtime needs only NumPy, ONNX Runtime,
and Tokenizers.

Migration `0003_local_embedding_384` alters only the
`social_media_chatbot_chatbotknowledgechunk.embedding` column from 1536 to 384
dimensions. It does not truncate application tables or touch other apps'
tables. Take a full database backup before applying the migration. The
knowledge-chunk table was empty at migration time, so no embeddings needed to
be converted. The existing Business Discovery crawl result can then be
re-indexed without crawling the site again.

Install the app-only requirements before starting Django/Celery. PostgreSQL
must have the pgvector server extension installed and available to the Django
database role; migration `apps.social_media_chatbot.0002` enables it and adds
the vector table/index. Back up the Tejrun database before running migrations.
Apply the normal Django migrations during rollout; this source change does not
run migrations. Restart Django and the `social_chatbot` Celery worker after
deploying code changes so they load the updated URLconf and task definitions.
On the current Tejrun host, the full database backup and migrations have been
completed. The local embedding health check, token chunking, vector dimensions,
and database retrieval were verified. A deeper audit of the cached 329-URL
crawl found 296 WordPress error pages and 33 pages with usable content. The
social app skips those error pages and marks the bot `crawl_incomplete`; it does
not mistake the crawl's `completed` status or `page_limit_reached=false` for
proof that every response contained page content. One diagnostic crawl through
the supported queue API returned the same 329 URLs and same 296 error pages;
its 33 usable pages matched the previous result. The 33 usable pages are
indexed into 4121 chunks in revision 3. The `tejrun` bot is active and ready
with a partial-crawl warning. The web app, social worker, Telegram supervisor,
embedding service, and article worker were confirmed running. The social
chatbot's own knowledge index was rebuilt; no other production app tables or
Business Discovery code were changed. The shared Tejrun web service and Social
chatbot workers were restarted to load the updated code; the Article worker
was left running.

Quick verification on the host:

```bash
curl -fsS http://127.0.0.1:8092/health
curl -fsS http://127.0.0.1:8092/embeddings \
  -H 'Content-Type: application/json' \
  -d '{"input":["فروش تجهیزات خورشیدی و باتری برق اضطراری"]}'
```

To verify retrieval against a bot's published index, run Django shell and use
its database ID:

```python
from apps.agents.models import Chatbot
from apps.social_media_chatbot.infrastructure.ai.knowledge import retrieve_knowledge_context

bot = Chatbot.objects.get(pk=3)  # replace with the bot ID
hits = retrieve_knowledge_context(
    bot.pk,
    bot.knowledge_revision,
    "این کسب‌وکار چه خدماتی ارائه می‌کند؟",
)
print([(hit["title"], hit["url"]) for hit in hits])
```

Bot creation with a website stores the bot as inactive, then queues site
crawling, file indexing, and atomic vector-index publication. Bots without a
website skip Business Discovery. Markdown and UTF-8 text uploads up to 5 MiB
are also indexed. Bots without a website or uploaded file activate immediately.
The dashboard reports queued/crawling/indexing/ready/failed state and refreshes
while work is pending. A bot becomes active after indexing completes; a
failure preserves its previous vector revision and leaves it disabled.

Site-crawl polling uses the returned `status_url` and `result_url` on an
8-second interval while the job is queued or running. A refresh that replaces
an in-flight request asks Business Discovery to stop the earlier crawl and
polls until it reaches a terminal state. If the result reports
`page_limit_reached=true`, the returned pages are still indexed and the
dashboard warns that some site content may be missing.

The management-page refresh action disables one bot, queues a new crawl, and
publishes a replacement revision only after the crawl and embedding succeed.
Normal enable/disable toggles use the saved revision and never trigger another
crawl. Existing bots from before this migration keep their legacy page-fetch
fallback until the owner runs refresh once; afterwards they use the persistent
index.
