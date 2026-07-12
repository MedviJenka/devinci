---
description: Fast-path Devinci run for small, low-risk tasks (UI tweaks, styling, small bug fixes) — one inline planning pass, execution without per-step review gates, single verification pass. No opus reviewers, no multi-iteration loops.
---

# Devinci Lite

Full spec (heavy mode): `backend/DEVINCI_PLAN.md`. This is the condensed fast-path variant of `/devinci:run` for tasks where the full Job→Review→Planning→Design→Execution→Review→Test state machine is overkill.

## When to use `/devinci:lite` vs `/devinci:run`

Use **lite** for: single-screen UI changes, styling/layout tweaks, copy changes, small isolated bug fixes, adding a prop/field, one-file backend tweaks — anything where the blast radius is obviously small and you (the orchestrator) can scope it yourself without a dedicated Job/Design gate.

Use full `/devinci:run` for: multi-service changes, new endpoints/schemas, auth/security-sensitive code, anything touching K8s/infra, or anything where you're not confident of the scope after a quick look.

If, partway through a lite run, the task turns out bigger than expected (touches auth, touches more than ~5 files, needs new infra, or the plan keeps failing verification), **stop and tell the user to run `/devinci:run` instead** rather than pushing through.

## Usage

```
/devinci:lite "<user task>"
```

If `$ARGUMENTS` is empty, ask the user what task to run before doing anything else.

## What this command does

**You (the current session) are the orchestrator.** Unlike `/devinci:run`, the Job/Review and Planning/Design gates are done by you inline (no subagent spawn, no iteration loop) — you only spawn subagents for the parts that require write access or independent verification: `devinci-execution` and `devinci-test`.

### 0. Initialize

```
run_id = "devinci-lite-" + <YYYYMMDD-HHmmss>
context = {
  "run_id": run_id,
  "user_prompt": $ARGUMENTS,
  "task_summary": "",
  "plan": {},
  "execution_history": [],
  "test_history": [],
  "final_summary": {}
}
```

No per-phase file logging is required for lite runs — this is what makes it fast. If the task escalates to `/devinci:run` mid-flight, hand off `context.user_prompt` as-is.

### 1. Quick scope (inline, no subagent)

Read only what you need (Glob/Grep/Read on the obviously relevant files) to write, in your own words:

- `task_summary`: 1-3 sentences.
- `requirements`: up to 5 bullets.
- `files_to_modify`: your best-guess file list (usually 1-5 files for lite-eligible work).

State reasonable assumptions instead of blocking. Only use `AskUserQuestion` here if the task is genuinely ambiguous in a way that would cause you to edit the wrong thing (e.g., two components with the same name, or a UI change with no visual spec and multiple plausible interpretations).

If `files_to_modify` comes out longer than ~5 files, or touches `core/security/`, `core/database/`, K8s manifests, or auth/payment code — stop here and tell the user this looks like a job for `/devinci:run` instead. Do not proceed.

### 2. Quick plan (inline, no subagent)

Write `context.plan` directly, in the same shape `devinci-planning` would produce, but skip the `devinci-design` review gate entirely:

```json
{
  "implementation_plan": [
    {"step": 1, "title": "string", "description": "string", "expected_result": "string"}
  ],
  "files_to_modify": ["string"],
  "success_criteria": ["string"],
  "next_step": 1
}
```

Keep it to **at most 4 steps**. If you find yourself needing more than 4 steps to describe the change, that's itself a signal this should be `/devinci:run` — say so and stop.

### 3. Execution loop (cap: 8 steps, no review gate between steps)

Repeat, up to 8 times:
1. Spawn `devinci-execution` with `{"approved_plan": context.plan, "design_notes": [], "current_context": {"next_step": context.plan.next_step, "execution_corrections": []}}`. Append the parsed result to `context.execution_history`.
2. If the execution output's `errors` is non-empty, read them yourself and decide: fix by setting `context.plan.next_step` to redo the same step with a one-line correction folded into the plan step's `description`, or continue if the error is inconsequential (e.g., a lint warning already handled).
3. If `next_step` exceeds the plan's step count, break out of the loop — go to step 4 (Verify).

There is no `devinci-review` call in this loop — you are the review gate. Skim each `changes_made`/`files_changed` yourself; if something looks off-plan or risky, stop and either correct it in the next step or escalate to the user.

If the cap is hit without finishing the plan, go to **Blocked**.

### 4. Verify (single pass, cap: 2 attempts)

1. Spawn `devinci-test` with `{"implementation_summary": <built from context.execution_history>, "success_criteria": context.plan.success_criteria, "files_changed": <union of files_changed>}`. Append to `context.test_history`.
2. If `decision == "complete"` -> go to **Final Report**.
3. If `decision == "failed"` and this is the first attempt -> spawn `devinci-execution` once more with the failures folded into `current_context.execution_corrections`, append to `context.execution_history`, then repeat step 1 (second and final attempt).
4. If it fails a second time, or returns `blocked`/`needs_user_input` -> go to **Blocked**.

## Final Report (Complete)

```markdown
## Devinci Lite Run Complete

### Task
<context.task_summary>

### Changes Made
- <bullet list from context.execution_history[*].changes_made>

### Files Changed
- <deduped union of context.execution_history[*].files_changed>

### Verification
- <context.test_history[-1] results>

### Final Decision
complete
```

## Blocked / Escalate

```markdown
## Devinci Lite Run Blocked

### Reason
<specific reason — including "scope larger than lite" if that's why>

### Suggested Next Step
Run `/devinci:run "<original task>"` for full planning/design/review gates, or provide clarification: <specific question>
```

Do not loop past a blocked state without new input from the user, and do not silently fall back to full `/devinci:run` yourself — surface it and let the user decide.
