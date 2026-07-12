---
description: Research current security best practices for Windman's actual stack via web search, cross-check them against the repo, and persist a living reference doc to .docs/security/best-practices.md so the project stays up to date over time.
---

# Devinci Security

Keeps a standing security-best-practices doc current by researching the web, not by re-deriving guidance from a training cutoff. This is **not** a diff/PR review — for reviewing pending code changes use `security-review` or `github-pr-reviewer` instead. This command maintains reference knowledge; it does not fix anything itself.

## Usage

```
/devinci:security [topic]
```

`topic` is optional. Valid values: `all` (default when empty), `fastapi`, `crewai-llm`, `supabase-auth`, `qdrant`, `k8s`, `revenuecat`, `dependencies`, or free text naming another area. Omitting it refreshes every section.

## What this command does

**You (the current session) are the orchestrator**, but this is a single-agent command — no multi-phase loop. Spawn `devinci-security` (via the `Agent` tool, `run_in_background: false` since you relay its result directly) with:

```json
{
  "topic": "<$ARGUMENTS, or 'all' if empty>",
  "existing_doc_path": ".docs/security/best-practices.md"
}
```

The agent will:
1. Read the existing doc (if present) so it updates rather than starts over.
2. Web-search current guidance for the in-scope stack area(s), grounded in the actual libraries/versions this repo uses (`backend/pyproject.toml`, `backend/uv.lock`).
3. Cross-check each finding against the real code (`core/security/auth.py`, `core/api/middleware.py`, `k8s/base/`, etc.) and mark Windman's status against it.
4. Write `.docs/security/best-practices.md`, replacing only the section(s) in scope and leaving the rest untouched.

## After the agent returns

Relay its summary to the user as-is: which sections were refreshed, and the highest-severity gaps found. Do not re-summarize or re-research yourself — the agent already did that.

If the agent reports one or more ❌ gaps, mention that `/devinci:run` or `/devinci:lite` can be used to actually fix them — but do not start fixing anything in this command; `/devinci:security` only researches and records.
