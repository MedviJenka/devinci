---
description: Run a software task through the full Devinci agent loop (Job -> Review -> Planning -> Design -> Execution -> Review -> Test) with structured decision gates at every phase
---

# Devinci Run

Full spec: `backend/DEVINCI_PLAN.md`.

## Usage

```
/devinci:run "<user task>"
```

If `$ARGUMENTS` is empty, ask the user what task to run before doing anything else.

## What this command does

**You (the current session) are the orchestrator.** Do not just spawn one subagent and relay its answer — you must drive the full multi-phase state machine below yourself, spawning each `devinci-*` subagent (via the `Agent` tool, `run_in_background: false`, since each next action depends on parsing the previous result) in the sequence described, reading the JSON decision each one returns, and branching accordingly. Every `devinci-*` agent replies with **only** a JSON object (no prose) matching its documented schema — parse that JSON directly from the agent's returned message.

### 0. Initialize

```
run_id = "devinci-" + <YYYYMMDD-HHmmss>
context = {
  "run_id": run_id,
  "user_prompt": $ARGUMENTS,
  "job": {},
  "plan": {},
  "design": {},
  "execution_history": [],
  "review_history": [],
  "test_history": [],
  "final_summary": {}
}
```

After every phase transition below, write the current `context` object to `.docs/devinci/<run_id>.json` (create the directory if needed, overwrite the file each time) so the run is auditable after the fact.

### 1. Job loop (cap: 5 iterations)

Repeat, up to 5 times:
1. Spawn `devinci-job` with `{"user_prompt": context.user_prompt, "context": context.job}` (include any `required_changes` from the previous iteration inside `context.job`). Set `context.job` to its parsed JSON output.
2. Spawn `devinci-review` with `{"phase": "job_review", "job_output": context.job}`. Append the parsed result to `context.review_history`.
3. Branch on the review's `decision`:
   - `approved_for_planning` -> break out of the Job loop, go to step 2 (Planning loop).
   - `needs_user_input` -> call `AskUserQuestion` using the review's `issues` as the question(s). Fold the user's answer into `context.job` as extra context and resume the loop (does not count against the 5-iteration cap).
   - anything else (rejected) -> set `context.job["required_changes"] = review_output["required_changes"]` and loop again.

If the cap is hit without approval, go to **Blocked** with reason "Job phase could not reach approval after 5 review iterations."

### 2. Planning loop (cap: 5 iterations)

Repeat, up to 5 times:
1. Spawn `devinci-planning` with `context.job`'s fields (`task_summary`, `requirements`, `constraints`, `risks`), plus any `required_plan_changes` from a previous iteration. Set `context.plan` to its parsed JSON output.
2. Spawn `devinci-design` with `{"planning_output": context.plan}`. Set `context.design` to its parsed JSON output.
3. Branch on `context.design.decision`:
   - `approved_for_execution` -> break out of the Planning loop, go to step 3 (Execution loop). Initialize `context.plan["next_step"] = 1` and `context.plan["execution_corrections"] = []`.
   - `needs_user_input` -> `AskUserQuestion` with the design's notes/risks as the question. Fold the answer back in and resume (does not count against the cap).
   - anything else (rejected) -> carry `context.design.required_plan_changes` into the next `devinci-planning` call and loop again.

If the cap is hit without approval, go to **Blocked** with reason "Planning phase could not reach design approval after 5 iterations."

### 3. Execution loop (cap: 30 steps)

Repeat, up to 30 times:
1. Spawn `devinci-execution` with `{"approved_plan": context.plan, "design_notes": context.design.design_notes, "current_context": {"next_step": context.plan.next_step, "execution_corrections": context.plan.execution_corrections}}`. Append the parsed result to `context.execution_history`.
2. Spawn `devinci-review` with `{"phase": "execution_review", "execution_output": <latest execution_history entry>, "plan": context.plan, "design": context.design}`. Append the parsed result to `context.review_history`.
3. Branch on the review's `decision`:
   - `approved_for_testing` -> break out of the Execution loop, go to step 4 (Testing loop).
   - `blocked` / `needs_user_input` -> `AskUserQuestion` with the review's `issues`. Fold the answer into `context.plan.execution_corrections` and resume (does not count against the cap).
   - anything else (`ready_for_review`, meaning continue) -> set `context.plan["execution_corrections"] = review_output["required_changes"]` and set `context.plan["next_step"]` to the execution output's `next_step` (i.e. advance, unless `must_stop_execution: true`, in which case keep `next_step` at the same value so the same step is redone with corrections applied). Loop again.

If the cap is hit, go to **Blocked** with reason "Execution did not complete within 30 steps."

### 4. Testing loop (cap: 3 retry cycles)

Repeat, up to 3 times:
1. Spawn `devinci-test` with `{"implementation_summary": <summary built from context.execution_history>, "success_criteria": context.plan.success_criteria, "files_changed": <union of files_changed across context.execution_history>}`. Append the parsed result to `context.test_history`.
2. Branch on `decision`:
   - `complete` -> go to **Final Report (Complete)**.
   - `failed` -> set `context.plan["execution_corrections"] = test_output["failures"]`, reset `context.plan["next_step"]` to the earliest step implicated by the failures (or re-run the last step if unclear), and go back to **step 3 (Execution loop)**. This retry cycle counts against the 3-cycle cap, not the 30-step execution cap (execution gets a fresh 30-step budget each retry cycle).
   - `blocked` / `needs_user_input` -> `AskUserQuestion` with the test failures/question, then resume testing (does not count against the cap).

If the cap is hit, go to **Blocked** with reason "Implementation failed testing after 3 fix cycles."

## Final Report (Complete)

Build `context.final_summary` from the full history, write the final `context` to `.docs/devinci/<run_id>.json`, and output to the user:

```markdown
## Devinci Run Complete

### Task
<context.job.task_summary>

### Changes Made
- <bullet list from context.execution_history[*].changes_made>

### Files Changed
- <deduped union of context.execution_history[*].files_changed>

### Tests
- <context.test_history[-1] results: lint/typecheck/unit/integration + tests_run>

### Review Notes
- <notable items from context.review_history>

### Final Decision
complete
```

## Blocked / Needs User Input

If any cap is hit, or if `AskUserQuestion` reveals the run cannot safely continue, write the current `context` to `.docs/devinci/<run_id>.json` and output:

```markdown
## Devinci Run Blocked

### Reason
<specific reason from the phase that blocked>

### Needed From User
<specific question or missing information>
```

Do not continue looping past a blocked decision without new input from the user.
