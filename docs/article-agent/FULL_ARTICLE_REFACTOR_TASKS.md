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
- [x] The 140-test Article Agent baseline passed before this re-audit; the 11
  tests covering the changed pipeline and quality gate pass now. A rerun of the
  current 141-test suite could not start because the configured PostgreSQL role
  cannot create a test database. Django checks and the migration check pass.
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
| v18a | Claude Haiku 5.5 | 2.0 | 1,784 | Rejected during re-audit: 10% target band and direct-prose gate caught a roadmap sentence. |
| v18 | Claude Haiku 5.5 | 2.0 | 1,824 | Passed the 15% target band and all deterministic checks in 2 calls; one source warning remains. DOCX validated. |

Each completed run used exactly two article model calls. v18 is the latest
accepted sample at `sample/article-63-refactor-2000-v18.md` and `.docx`; v17 is
preserved at its original paths. The original sample hashes remain unchanged.

## Execution order

1. Check for active article jobs and service unit names.
2. Make a fresh restricted backup of the current Article Agent code, root
   runtime environment file, configuration and docs.
3. Restart only the Article Agent web and worker units and verify both services
   and the article page.

## Earlier deployment evidence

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

## Final re-audit validation and deployment

- 2026-12-06 UTC: the 11 targeted quality-gate and full-pipeline tests passed.
  Django `check`, `makemigrations --check --dry-run article_agent`, Python
  compilation, and whitespace checks passed.
- All 141 Article Agent tests passed using a disposable isolated test database.
  The configured application role cannot create databases or install `vector`,
  so the database was created and prepared separately, then dropped after the
  run. The earlier 140-test baseline had also passed before these final changes.
- Database jobs 4 (`queued`, last updated 2026-10-08) and 47
  (`cancel_requested`, last updated 2026-10-11) are stale persisted records.
  Direct Celery broadcasts received two worker replies and both reported zero
  active and zero reserved tasks. The records were left unchanged.
- Final pre-restart backup:
  `/var/backups/tejrun/article-agent-final-reaudit-pre-restart-20261206T101438Z.tgz`
  (root-owned, mode 0600; 91 archive entries verified, including the root
  runtime env file and both original and generated samples).
- Restarted only `tejrun-web.service` and `tejrun-article.service` after a fresh
  Celery check again found zero active and zero reserved tasks across both
  worker replies. Both units and `tejrun-social.service` are active afterward.
- The article page returns the expected authenticated `302` to
  `/login/?next=/article-agent/`. Post-restart Celery again reports zero active
  and zero reserved tasks; Django `check` passes.

## Line-by-line re-audit of the user's full request

| Requirement | Finding | Status |
| --- | --- | --- |
| Inspect `sample/63.md` and replace its advice about writing with an actual article | The supplied file talks about how the article should be written. The generated sample is a direct guide about solar tenders, not instructions to the writer. | Complete |
| Replace the old section-at-a-time flow with a full draft and one full self-review | Production uses `full_article_write` and `full_article_review`; the review receives the complete draft and is pinned to the draft model. | Complete |
| Include SEO, Persian writing, electrical, installation, and solar expertise | These roles are included in both full-article prompts. They are editorial perspectives in one model call, not separate human/expert reviews. | Complete with that scope |
| Get the article in one structured response with headings | The writer and reviewer each return the complete schema; H2/H3 are structured and rendered as Word heading styles. | Complete |
| Accept up to 10,000 words | Form, domain contract, output reservation, and final ceiling enforce the cap. | Complete |
| Remove search intent and specific-information fields | They are absent from the creation request and form; the remaining audience, headings, keywords, and optional brand fields are separate inputs. | Complete |
| Produce a natural, publication-style Persian article | v18 is direct, coherent, and uses varied explanations and examples without article-roadmap language. It keeps a formal advisory register. Editorial naturalness is an estimate, not a detector result or a separate human review. | Editorially improved; no detector guarantee |
| Test a 2,000-word article | v18 has 1,824 counted article words (8.8% under target), within the 15% target band; all deterministic gates pass. One technical/source warning remains. | Count and structure complete; source confidence remains partial |
| Make the result directly publishable | JSON/DOCX structure and SEO metadata are generated. The research provider is disabled and no research URL is configured; v18's source note is surfaced in full in the job UI but not independently verified. | Partial: review that note before publishing |
| Keep the original sample files unchanged | SHA-256 values still match the earlier verified values. | Complete |
| Keep generated SEO fields and warnings accessible in the job UI | The prior UI clipped metadata and showed only the number of source warnings. It now wraps the full metadata and displays each warning in full. | Fixed |
| Keep the documentation consistent with deployment | The old unchecked restart item in `FULL_ARTICLE_PIPELINE.md` contradicted the completed deployment. It is now checked and points to this deployment record. | Fixed |

## Re-audit corrections applied

- [x] Add a strict 15% target band alongside the configurable outer length
  tolerance, and make the reviewer prompt use the same band.
- [x] Add a regression test that fails a 200-word request at 169 words even
  though it remains inside the broader 20% tolerance.
- [x] Record that Google does not prescribe a preferred article word count and
  that metadata bounds are editing conventions, not ranking guarantees.
- [x] Correct the stale acceptance checkbox in `FULL_ARTICLE_PIPELINE.md`.
- [x] Run the targeted Article Agent quality and full-pipeline tests after the
  re-audit changes: 11 tests passed.
- [x] Generate and validate the live v18 sample; all deterministic checks passed
  and the DOCX contains the requested H2 headings.

## Explicit quality limits

- The pipeline checks naturalness signals such as self-reference, duplicate
  paragraphs, keyword use, and direct prose. It cannot certify human authorship
  or predict AI-detector output.
- A self-review model cannot independently verify current legal, procurement,
  price, standard, or vendor claims without source material. The configured
  research mode is `disabled` on this host. The generated job warning must be
  reviewed before publishing when it lists unresolved claims.
