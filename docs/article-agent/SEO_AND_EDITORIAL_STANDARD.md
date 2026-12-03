# Article Agent: SEO and editorial standard

This standard guides Persian articles prepared for publication in WordPress. It targets useful, accurate writing for readers; it does not try to predict Google rankings or classify authorship. No workflow can promise a ranking or a detector score.

## Search and writing rules

1. **Start from the reader's task.** Record the intended audience and search intent. Answer the main question early, then give each heading a distinct job. Avoid an introduction that delays the answer.
2. **Add information the reader can use.** Explain meaningful distinctions, decisions, limitations, and next steps. Add first-hand experience only when the publisher actually supplied it. Do not pad an article to reach a supposedly ideal length.
3. **Support claims.** Verify current, legal, technical, safety, and numerical statements against reliable primary sources. Attribute sources where a reader needs to check a claim. Do not invent a source, statistic, experience, or company detail. When research is unavailable, the job reports a publication warning; an editor must verify these claims before publishing.
4. **Use natural language.** Keep Persian idiomatic and direct. Remove repeated explanations, generic openings, empty transitions, unnecessary keyword repeats, and comments about the writing process. Vary sentence structure only when it makes the explanation clearer.
5. **Use descriptive titles and headings.** Keep titles accurate, specific, and concise. Avoid exaggerated promises, boilerplate, and keyword stuffing. Headings should describe the section that follows and preserve a logical outline.
6. **Use links and images meaningfully.** Link to relevant internal pages with descriptive anchor text. Give informative images concise alt text that explains what the image contributes; decorative images should not carry keyword lists in alt text.
7. **Make authorship and responsibility clear.** The publisher should identify a real, accountable author or reviewer where appropriate, especially for technical or consequential advice. Do not fabricate credentials or first-hand experience.
8. **Treat structured data as a publishing aid.** WordPress themes/plugins may emit Article or BlogPosting structured data. Keep its author, headline, image, publication date, and modification date consistent with the visible page, then validate it. Structured data does not guarantee a rich result.

Google does not set a fixed word count or a hard character limit for title links or snippets. The app's 60-character title and 160-character description limits are compact editorial caps used for predictable metadata output; Google may rewrite or truncate either field based on the device and query.

## Current Article Agent behavior

- The request form stores audience, search intent, and optional editorial context with the job. The context is treated as evidence only for claims it explicitly supports.
- The planner preserves user headings and does not add mandatory FAQ, mistakes, or applications sections. It adds a separate conclusion only when the outline does not already contain a conclusion/summary heading.
- Section review, a whole-article review, an editor, the configured specialist roles, deterministic style checks, and publication-safety checks run before rendering. Required editorial fixes trigger targeted revisions; failed final quality checks stop publication output.
- The style checks look for visible writing problems such as repeated phrases, generic transitions, and keyword stuffing. They do not estimate whether an author is human.
- The OpenRouter Claude Haiku 5.5 route is the configured writing primary. `openai/gpt-oss-120b` is the configured fallback/review model. Transient empty, timeout, or provider-capacity failures may move to that fallback; quota policy remains separately controlled.
- Research is currently disabled in the live environment and no research endpoint is configured. The app warns about claims requiring current verification. Do not treat generated copy as publication-ready until those claims have sources.

## WordPress handoff checklist

Before publishing the generated DOCX:

- Review each heading and paragraph against the actual search intent and the publisher's firsthand information.
- Verify every current or consequential factual claim and add source links in WordPress.
- Set a unique page title, URL slug, and meta description that accurately match the article. The app's character caps are guidance for handoff, not Google's display limits.
- Set the real author/reviewer and publication/update dates. Keep any Article/BlogPosting metadata aligned with the visible page.
- Add relevant internal links, and review image selection, captions, and alt text.
- Preview the page on mobile, check that headings render in order, and validate structured data if the site uses it.

## Google references

- [Creating helpful, reliable, people-first content](https://developers.google.com/search/docs/fundamentals/creating-helpful-content)
- [Google Search guidance about generative AI content](https://developers.google.com/search/docs/fundamentals/using-gen-ai-content)
- [Spam policies for Google web search, including scaled content abuse](https://developers.google.com/search/docs/essentials/spam-policies)
- [Google title link guidance](https://developers.google.com/search/docs/appearance/title-link)
- [Google snippets and meta description guidance](https://developers.google.com/search/docs/appearance/snippet)
- [SEO Starter Guide: crawlable links and image alt text](https://developers.google.com/search/docs/fundamentals/seo-starter-guide)
- [Article structured data](https://developers.google.com/search/docs/appearance/structured-data/article)
