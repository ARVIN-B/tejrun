# Full Article Refactor: Audit and Remaining Tasks

Updated: 2026-12-06

Scope: `apps/article_agent` only. Preserve the supplied `sample/63.md` and
`sample/article-63.docx`; do not modify Business Discovery, Social Media, or
other application data.

## Completed before this audit

- [x] Read the supplied article sample. It is largely instructions and advice
  about how an article should be written, rather than a finished article.
- [x] Replaced the production generation flow with one complete structured
  article-writing call followed by one complete self-review call.
- [x] Put SEO, Persian editing, article writing, electrical engineering,
  electrical installation, and solar expertise into the shared editorial
  prompt; the app does not claim that separate experts actually reviewed it.
- [x] Added request-scoped draft checkpoints and pinned the review call to the
  model that wrote the draft.
- [x] Removed the search-intent and specific-information fields from the form
  and request flow; set the maximum requested length to 10,000 words.
- [x] Added structured title, meta fields, H2/H3 output, and DOCX Heading 2/3
  rendering. The submitted title is preserved.
- [x] Added publication checks for section order, word count, metadata,
  keywords, meta-writing, repeated paragraphs, and the 10,000-word ceiling.
- [x] Added a check for subtle article roadmaps left in the prose.
- [x] Corrected OpenRouter reasoning parameters for Sonnet 5.5. Targeted tests
  for the provider and quality gate passed after this change.
- [x] Detect provider responses explicitly marked as truncated and route them
  through the configured transient-failure path instead of parsing partial
  article text.
- [x] Give the reviewer concrete per-heading word budgets, a safe internal
  range, and the exact word delta from the measured draft to the target.
- [x] Add an explicit body-level keyword requirement and cover article-roadmap
  phrases in the publication gate.
- [x] Kept the original user-provided sample files unchanged.
- [x] Earlier broad checks passed: Django system check and no pending
  `article_agent` migrations. A pre-refactor code/env backup exists at
  `/var/backups/tejrun/article-agent-full-article-refactor-20261203T082436Z/`.

## Remaining tasks

- [x] Resolve live word-count failures while keeping exactly two article model
  calls. The gate rejects incomplete or under/over-length results.
- [x] Complete and read a live 2,000-word sample within the configured range.
- [x] Confirm the generated DOCX opens and H2/H3 headings use Word styles.
- [x] Run all 140 Article Agent tests, Django checks, and migration check.
- [x] Update the operations document and this checklist with evidence.
- [x] Check for active Article Agent jobs, create a fresh protected backup of
  the final app/config/env changes, restart only the Article Agent web/worker
  services, and verify service health and the article page.

## Current live-test evidence

| Run | Model | Draft factor | Final words | Outcome |
| --- | --- | ---: | ---: | --- |
| v5 | Claude Haiku 5.5 | 2.0 | 1,726 | Passed the 20% length gate; prose still had roadmap/filler issues. |
| v6 | Claude Haiku 5.5 | 2.0 | 1,151 | Rejected: below the 1,600-word minimum. |
| v7 | Claude Sonnet 5.5 | 2.0 | 1,390 | Rejected: below the 1,600-word minimum. |
| v8 | Claude Haiku 5.5 | 5.0 (test override) | 1,356 | Rejected: below the 1,600-word minimum. |
| v9 | Claude Haiku 5.5 | 2.0 | — | Rejected: malformed structured output. |
| v10 | Claude Haiku 5.5 | 2.0 | 2,507 | Rejected: above the 2,400-word maximum. |
| v11 | Claude Haiku 5.5 | 2.0 | 1,819 | Passed the length and output gates before the latest roadmap check. |
| v12 | Claude Haiku 5.5 | 2.0 | 1,888 | Passed; later style review found self-reference in the output. |
| v13 | Claude Haiku 5.5 | 2.0 | 1,786 | Passed initial gates; later roadmap checks caught a meta sentence. |
| v14 | Claude Haiku 5.5 | 2.0 | 142 | Rejected: incomplete sections, length and roadmap. |
| v15 | Claude Haiku 5.5 | 2.0 | 1,646 | Rejected: required primary phrase missing from article body. |
| v16 | Claude Haiku 5.5 | 2.0 | 1,579 | Rejected: 21 words below the 1,600-word minimum. |
| v17 | Claude Haiku 5.5 | 2.0 | 1,861 | Passed the current gate; 2 calls used the same model. DOCX validated. |

Each completed run used exactly two article model calls. v17 is the delivered
sample at `sample/article-63-refactor-2000.md` and `.docx`; the original sample
hashes were unchanged.

## Execution order

1. Check for active article jobs and service unit names.
2. Make a fresh restricted backup of the current Article Agent code, root
   runtime environment file, configuration and docs.
3. Restart only the Article Agent web and worker units and verify both services
   and the article page.

## Deployment evidence

- 2026-12-06 UTC: Celery reported no active or reserved task before restart.
  The Article Agent worker was listening on `article_generation`; no article
  work was in progress when the restart began.
- Database records 4 (`queued`, updated 2026-10-08) and 47
  (`cancel_requested`, updated 2026-10-11) remain unchanged. No Celery task was
  active for either record, and this deployment did not resubmit or alter them.
- Pre-restart backup: `/var/backups/tejrun/article-agent-refactor-pre-restart-20261206T084347Z.tgz`
  (root-owned, mode 0600; archive contents verified).
- Restarted only `tejrun-web.service` and `tejrun-article.service`; both are
  active. `tejrun-social.service` remained active and was not restarted.
- `GET http://127.0.0.1:8000/article-agent/` returns the expected login
  redirect (`302`, `/login/?next=/article-agent/`), confirming the page route
  is served behind authentication.
- Post-restart Celery inspection showed no active tasks. Django `check` passed
  and `makemigrations --check --dry-run article_agent` reported no changes.
