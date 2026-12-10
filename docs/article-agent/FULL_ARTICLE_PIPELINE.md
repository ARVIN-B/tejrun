# Full Article Generation Pipeline

## Flow

Each job makes two whole-article model calls:

1. `full_article_write` receives the request and produces the complete draft as
   structured JSON. The schema keeps the article title, SEO metadata, requested
   H2 headings, optional H3 headings, body paragraphs, and factual review notes
   in separate fields.
2. `full_article_review` receives that complete draft and the original request.
   It edits the full article and returns the complete final JSON. The review is
   pinned to the model that produced the draft, including when a configured
   fallback produced it.

After the self-review, deterministic checks feed up to two targeted
`full_article_quality_repair` calls. They include the original request, both
Tejran briefs, the complete article, and the exact failed checks. If a check
still fails, the best complete article is rendered and saved with visible
quality warnings; a failed check alone never stops a job. A quality-triggered
retry reuses its complete checkpoint so it can continue at the repair stage.

The prompt represents the SEO specialist, Persian editor and writer, electrical
engineer, electrician, and solar specialist as one editorial board. They shape
the two prompts; the application does not claim that each role returned a
separate report. A saved checkpoint includes a request fingerprint and the
selected model, so a worker retry can resume without regenerating the draft. A
user-triggered retry of a quality failure preserves its complete checkpoint and
resumes at repair.

The output gate checks the requested title and H2 order, metadata lengths, a
15% word-count acceptance band, the 10,000-word ceiling, keyword presence,
self-referential roadmaps, and duplicate paragraphs. The configured tighter
word-count preference is diagnostic and cannot reject an article inside the
15% band. Thus a 3,500-word article for a 4,000-word request is accepted. The
submitted title is preserved exactly; the model's SEO alternative is kept in
`meta_title`. The DOCX renderer writes real Word Heading 2 and Heading 3 styles
and separates prose paragraphs. It does not claim to detect or guarantee the
absence of AI authorship.

The creation form accepts a title, target word count, audience, headings,
keywords, and optional brand. Search intent and the free-form specific
information field are removed. A missing audience defaults to general readers.

## Runtime configuration

The Article Agent's OpenRouter model override is independent of other apps.
`ARTICLE_AGENT_LLM_MAX_OUTPUT_TOKENS`, `ARTICLE_AGENT_OUTPUT_TOKENS_PER_WORD`,
and `ARTICLE_AGENT_OUTPUT_TOKEN_BUFFER` reserve enough completion capacity for
the full JSON article and its complete review. The context-window setting must
match the configured model. Long provider calls are bounded by the Article
Agent timeout and the matching Redis lease. The local token limiter must allow
the estimated input plus completion reservation for a single full-article
request; the provider still enforces the account's own limits.

The maximum accepted request is 10,000 words. The default word-count preference
is 20 percent; the publication acceptance band is 15 percent. The hard maximum
applies separately even for a request whose target is 10,000 words. Word count
is the user's requested editorial constraint, not an SEO ranking formula.

The writer first prepares a longer complete draft using
`ARTICLE_AGENT_DRAFT_WORD_COUNT_FACTOR` (default `2.0`). For the self-review,
the pipeline gives the model the measured draft count, target count, safe
internal range, and per-heading final word budgets. The final gate uses the 15%
acceptance band and hard 10,000-word ceiling. The factor is configurable from
1.0 to 3.0.

Fact-check notes and any unresolved quality checks are preserved and surfaced
as content warnings in the job list. `completed` means a complete article and
DOCX were saved after the repair attempts; inspect `quality_report.passed` and
warnings for any remaining editorial work. It does not mean claims were
independently checked against sources.
The current full-article flow has no configured research provider, so current
tender dates, financial guarantees, technical standards, prices, and vendor
specifications must not be presented as verified facts without primary-source
evidence. The writer is instructed to qualify or omit details it cannot support.

## Search quality guidance

The prompt prioritizes useful, accurate, original, people-first content and
natural keyword use. Google's guidance does not prescribe a preferred article
word count; the app's count is the user's editorial request. Google's systems
may also select a page excerpt instead of its supplied meta description, so
the app's 60-character title and 160-character description limits are internal
editing bounds, not ranking guarantees. See [Google's people-first content
guidance](https://developers.google.com/search/docs/fundamentals/creating-helpful-content),
[spam policies](https://developers.google.com/search/docs/essentials/spam-policies),
and [snippet guidance](https://developers.google.com/search/docs/appearance/snippet).

## Acceptance evidence

- [x] `manage.py check` passes.
- [x] The earlier 140-test Article Agent baseline passed before this re-audit.
  All 141 tests now pass using a disposable isolated test database; the
  configured application role cannot create databases or install `vector`, so
  the test database was prepared separately and dropped after the run. The 11
  tests covering the changed pipeline and quality gate also pass.
- [x] After the re-audit changes, all 11 targeted quality-gate and full-pipeline
  tests pass, including the stricter target band.
- [x] A live 2,000-word Persian sample completes both calls and the DOCX opens.
- [x] The sample is reviewed for direct prose, natural Persian, factual caution,
  repetition, paragraph variation, and H2/H3 integrity.
- [x] Web and Article Agent worker restart successfully; no other service is
  restarted. Deployment evidence is in `FULL_ARTICLE_REFACTOR_TASKS.md`.

## Live sample result

`sample/article-63-refactor-2000-v18.md` and `.docx` contain the latest accepted
test article. It has 1,824 words against a 2,000-word target and passed the
configured 20% gate and the 15% target band, all title/metadata/heading/keyword/
direct-prose/duplicate checks, and the 10,000-word ceiling. Both model calls
used the configured Claude Haiku 5.5 model. Its DOCX opens with four Word
Heading 2 styles; no H3 was needed in this run. The earlier v17 DOCX also
validated Heading 3 output. One technical/source note remains visible in full
in the job UI; it is not independently verified because the research provider
is disabled. This editorial review cannot guarantee AI-detector outcomes.
