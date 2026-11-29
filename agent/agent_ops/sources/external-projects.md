# External Project Lessons For WillFate

Collected: 2026-06-19

This file keeps short, non-verbatim research notes. It is not an archive of the WeChat articles or external project documentation.

## Karpathy Autoresearch

Source: https://github.com/karpathy/autoresearch

Useful idea: make improvement measurable and iterative. The original project lets an agent change training code, run a fixed-time experiment, keep metric improvements, discard regressions, and repeat.

WillFate adaptation:

- Use fixed, local, non-LLM metrics for short loops.
- Keep `eval-set` and full health checks as slow acceptance gates, not the inner loop.
- Start with `agent_ops/tools/quick_score.py` and explicit loop programs under `loops/programs/`.
- Never let a loop mutate `memory_store`, `books`, live bridge files, or formal agent code without a separate plan.

## Open Knowledge Format / LLM Wiki

Sources:

- https://cloud.google.com/blog/products/data-analytics/how-the-open-knowledge-format-can-improve-data-sharing
- https://github.com/GoogleCloudPlatform/knowledge-catalog

Useful idea: durable agent knowledge should be Markdown, frontmatter-backed, source-attributed, and portable across tools.

WillFate adaptation:

- Use `agent_ops/wiki/` for public-safe project knowledge only.
- Add frontmatter fields: `title`, `type`, `status`, `privacy`, `source`, `updated`.
- Keep privacy labels explicit so future agents can avoid mixing project knowledge with private user memory.

## Trellis

Sources:

- https://docs.trytrellis.app/start/install-and-first-task
- https://docs.trytrellis.app/advanced/architecture

Useful idea: task state, specs, journals, and research should live in files instead of only in chat history.

WillFate adaptation:

- Do not run `trellis init` in this phase because it writes `.trellis/`, `.codex/`, `AGENTS.md`, and platform config.
- Borrow the structure inside `agent_ops/`: specs in `wiki/`, tasks or loop plans in `loops/`, research in `sources/`, and reports in `reports/`.
- Keep implementation/check boundaries explicit before any future live-code change.

## Kami

Source: https://github.com/tw93/kami

Useful idea: agent-facing rules should be hard constraints, tables, and invariants, not vague advice.

WillFate adaptation:

- Move core answer rules into `cheatsheets/willfate-invariants.md`.
- Prefer `must`, `never`, and `if/then` wording.
- Add explicit failure behavior for missing evidence, high-risk topics, and third-party subject ambiguity.

## book-to-skill

Source: https://github.com/virgiliojr94/book-to-skill

Useful idea: long sources can become a lightweight skill with a main index, chapters, glossary, patterns, and cheatsheet.

WillFate adaptation:

- Use the pattern only for public or approved internal documentation.
- Do not run it over private DOCX files, family samples, raw books, raw logs, or birth data during this phase.
- Use summaries and navigational indexes rather than copying protected source text into prompts.

