# Tejran Brief Integration: Audit, Flow, and Tasks

Updated: 2026-12-06

## Scope

Apply the supplied `briefs/1.md` brand/content guide and `briefs/2.md` article
brief standard to `apps/article_agent`. Keep whole-article writing and review,
allow targeted quality-repair calls, retain the 10,000-word ceiling and current
user form, and leave all other applications unchanged. The removed search-
intent and free-form specific-information inputs stay removed.

## What the two briefs require

- Use Tejran's company identity, audiences, solar and emergency-power
  categories, relevant services, preferred natural expert tone, and
  people-first commercial approach.
- Do not invent inventory, prices, contact details, warranties, exclusivity,
  technical specifications, delivery promises, or service coverage.
- Keep the requested H2 outline, use H3 only when useful, answer the core
  question early, and include only topic-relevant comparisons, calculations,
  common mistakes, products/services, FAQ, and CTA.
- Return the SEO and publishing handoff: title/meta description, slug, primary
  and supporting terms, internal-link suggestions, related products/services,
  image/Alt suggestions, and source references when actually verified.
- Treat the article skeleton as a flexible guide. The app does not request a
  podcast script, so it must not add one by default.

## Flow

```text
article request
    -> read and version both Tejran briefs
    -> one full structured write: article + publishing package
    -> one full self-review: article + package against the same briefs
    -> check quality and make up to two targeted full-article repairs if needed
    -> validate fields, H2s, keywords and approved internal URLs
    -> save the best complete article even when advisory checks remain
    -> persist the JSON package with the article and render the DOCX
    -> show SEO, links, Alt text and source warnings in the job dashboard
```

The form remains unchanged. Search intent is not reintroduced as a field or
output key. It may be inferred by the model while writing, but it is not stored
as a user-facing input.

## Task checklist

- [x] Read all 1,220 lines of `briefs/1.md` and all 61 lines of `briefs/2.md`.
- [x] Create and verify a protected pre-refactor backup containing the app,
  config, runtime env, briefs and original samples.
- [x] Load the relevant brand/content sections and article standard into both
  model prompts; exclude volatile phone/address details from prompt context.
- [x] Version the brief contents in the job checkpoint fingerprint so a brief
  update cannot reuse a draft made against older instructions.
- [x] Extend the single structured response with the publication handoff,
  without adding model calls or database columns.
- [x] Restrict internal-link suggestions to the 23 exact Tejran URLs in the
  supplied brief; identify them as needing a live URL check.
- [x] Prevent invented source citations; display unresolved source warnings.
- [x] Expose slug, keywords, link plan, related services, Alt suggestions,
  source list, CTA and heading purposes in the article dashboard.
- [x] Run Article Agent tests and system checks: 145 tests passed; Django
  system check and migration drift check passed.
- [x] Generate and inspect a live 2,000-word article using the new package;
  reviewed the Markdown, DOCX headings and publication JSON. The sample has
  1,804 words, a separate publishing package, and four specific technical
  source warnings; no external sources were marked verified.
- [x] Restart only `tejrun-web.service` and `tejrun-article.service`; both are
  active and healthy. The separate `tejrun-social.service`, embedding service
  and Telegram service stayed active and were not restarted.

## Boundaries and verification notes

- The source briefs are the business reference. Product availability and other
  changing details are not treated as verified just because they appear there.
- The listed internal URL paths are suggestions copied from the supplied brief;
  the app does not currently request them from the live site, so users must
  check that each suggested route is still active.
- The research provider is disabled on this host. The generated `sources` list
  must remain empty unless verified source URLs are supplied; the model cannot
  create evidence by naming a source. Specific unresolved claims stay visible
  as content warnings.
- The article still starts with one complete write and one complete review
  call. If the quality report has blocking findings, up to two full-article
  repair calls use the same request and both briefs. Remaining quality findings
  are saved as warnings and do not block the article or DOCX. Brief fields do
  not become article prose.
- Before restart, the article-generation broker queue was empty and the worker
  reported no active or reserved task. Two database jobs remain in old
  `queued`/`cancel_requested` states from October 2026; neither has a queued
  broker message, so those historical records were left unchanged.
- Protected post-refactor backup created at
  `/var/backups/tejrun/article-agent-tejrun-briefs-post-refactor-20261206T113243Z.tgz`.
- Post-deployment verification: both article and social dashboards return the
  expected unauthenticated redirect (HTTP 302); Django system check passes;
  web and article worker startup logs show no error.
- Final protected backup created at
  `/var/backups/tejrun/article-agent-tejrun-briefs-final-20261206T113408Z.tgz`.
