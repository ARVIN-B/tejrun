# Full Article Generation Pipeline

## Flow

Each job now uses two whole-article model calls:

1. `full_article_write` receives the request and produces the complete draft as
   structured JSON. The schema keeps the article title, SEO metadata, requested
   H2 headings, optional H3 headings, body paragraphs, and factual review notes
   in separate fields.
2. `full_article_review` receives that complete draft and the original request.
   It edits the full article and returns the complete final JSON. The review is
   pinned to the model that produced the draft, including when a configured
   fallback produced it.

The prompt represents the SEO specialist, Persian editor and writer, electrical
engineer, electrician, and solar specialist as one editorial board. They shape
the two prompts; the application does not claim that each role returned a
separate report. A saved draft checkpoint includes a request fingerprint and
the selected model, so a worker retry can resume at self-review without
regenerating the draft. A user-triggered retry clears that checkpoint and starts
again.

The output gate checks the requested title and H2 order, metadata lengths,
target word-count tolerance, the 10,000-word ceiling, keyword presence,
self-referential roadmaps, and duplicate paragraphs. The review prompt asks for
a narrower internal word range to leave room for model variation; the
publication gate still uses the configured tolerance. The submitted title is
preserved exactly; the model's SEO alternative is kept in `meta_title`. The
DOCX renderer writes real Word Heading 2 and Heading 3 styles and separates
prose paragraphs. It does not claim to detect or guarantee the absence of AI
authorship.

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

The maximum accepted request is 10,000 words. The default word-count tolerance
is 20 percent; the hard maximum applies separately even for a request whose
target is 10,000 words.

The writer first prepares a longer complete draft using
`ARTICLE_AGENT_DRAFT_WORD_COUNT_FACTOR` (default `2.0`). For the self-review,
the pipeline gives the model the measured draft count, target count, safe
internal range, and per-heading final word budgets. The final gate retains the
configured tolerance and hard 10,000-word ceiling. The factor is configurable
from 1.0 to 3.0.

Fact-check notes are preserved and surfaced as content warnings in the job
list. The model's self-review has no independent source feed in this flow, so
current tender dates, financial guarantees, technical standards and vendor
specifications must be checked against primary documents when the job reports
them.

## Acceptance evidence

- [x] `manage.py check` passes.
- [x] All 140 Article Agent tests pass, including exact two-call flow, selected-model
  continuity, checkpoint resume, heading preservation, and form field removal.
- [x] A live 2,000-word Persian sample completes both calls and the DOCX opens.
- [x] The sample is reviewed for direct prose, natural Persian, factual caution,
  repetition, paragraph variation, and H2/H3 integrity.
- [ ] Web and Article Agent worker restart successfully; no other service is
  restarted.

## Live sample result

`sample/article-63-refactor-2000.md` and `.docx` contain the accepted test
article. It has 1,861 words against a 2,000-word target and passed the configured
20% gate, all title/metadata/heading/keyword/direct-prose/duplicate checks, and
the 10,000-word ceiling. Both model calls used the configured Claude Haiku 5.5
model. The DOCX opened and contains Word Heading 2 and Heading 3 styles. Four
fact-check notes remain visible as content warnings. This is an editorial
assessment, not a guarantee about AI detectors or a substitute for checking
changing legal and technical claims.
