# Pitfalls Log

---

## PF-001 — CrewAI 1.15.2 @router cycling unreliable

**ID:** obs_f6c1d7
**Date:** 2026-07-13
**Confidence:** 0.97

**Area:** CrewAI Flow orchestration

**Issue:** `@router` does not observe routing events for `@start` methods invoked manually from `@listen`. Only methods the Flow engine dispatched itself trigger the router again.

**Impact:** Retry loops built on `@router` cycling silently stop after the first cycle; tasks never complete. Experimentally: after 3 intended cycles only `attempt=2` was reached and `on_done` never triggered.

**Resolution:** Keep the retry attempt loop inside the `@start` step body. Use the `Flow` class only as a public facade. Do not rely on `@router` → `@listen` → re-invoke-`@start` for looping behavior in crewai 1.15.2.

---

## PF-002 — Two divergent SingleAgent class definitions coexisted

**ID:** obs_g7d2e8
**Date:** 2026-07-13
**Confidence:** 0.96

**Area:** Agent class architecture

**Issue:** `SingleAgent` was defined in two places (`ai/config.py` and `ai/agents/single_agents.py`), and `hub.py` imported from neither correctly (it was effectively empty).

**Impact:** Runtime `ImportError` when any agent tried to import `SingleAgent` from `hub`. Silent config divergence between the two definitions.

**Resolution:** Consolidate into a single canonical `ai/agents/config.py`. Delete `ai/config.py` and `ai/agents/single_agents.py`. All agents import from `ai.agents.config`.

---

## PF-003 — YAML config paths resolved against cwd, not agent package directory

**ID:** obs_h8e3f9
**Date:** 2026-07-13
**Confidence:** 0.95

**Area:** Agent YAML config loading

**Issue:** Config path was constructed relative to `cwd` rather than `__file__`.

**Impact:** Agent YAML configs silently not found when the process was started from any directory other than the project root. No error — agent just ran with empty config.

**Resolution:** Use `Path(__file__).parent / 'config' / 'agent.yaml'` in `SingleAgent.__init__`. This makes config loading process-cwd-independent.

---

## PF-004 — SingleAgent.run() returned {} on parse failure, indistinguishable from success

**ID:** obs_i9f4a0
**Date:** 2026-07-13
**Confidence:** 0.94

**Area:** Agent output parsing

**Issue:** `pydantic.model_dump()` on a failed parse silently returned `{}`. The caller had no signal that parsing had failed.

**Impact:** Orchestration loop treated parse failures as genuine empty outputs, leading to silent data loss and potentially incorrect `SUFFICIENT` decisions.

**Resolution:** Add an explicit `None` guard before `model_dump()`. In the orchestration loop, treat `{}` as `confidence=0` and force a rerun (without incrementing the factory-escalation counter).

---

## PF-005 — gh CLI authenticated as non-owner account blocks push/PR on target repo

**ID:** obs_j0a5b1
**Date:** 2026-07-13
**Confidence:** 0.98

**Area:** GitHub / CI workflow

**Issue:** `gh` CLI is authenticated as `jenia-alefy` which has no write access to `MedviJenka/devinci`.

**Impact:** All automated `git push` and `gh pr create` steps silently fail. Agents cannot complete the push/PR step of the pipeline.

**Resolution:** Agents commit locally only. User manually runs `git push -u origin <branch>` and `gh pr create` using personal credentials when ready to publish. This constraint is documented in project memory.

---

## PF-006 — EvaluationSchema.should_rerun field was dead — nothing consumed it

**ID:** obs_k1b6c2
**Date:** 2026-07-13
**Confidence:** 0.93

**Area:** Evaluation agent schema design

**Issue:** `should_rerun` was declared in `EvaluationSchema` but the evaluation agent was producing unstructured text (no schema wired), so `should_rerun` was never populated and no caller checked it.

**Impact:** The orchestration loop had no machine-readable rerun signal. The evaluation gate was effectively inert.

**Resolution:** Wire `schema=EvaluationSchema` into the evaluation agent's CrewAI config. Consume `should_rerun` and `confidence_score` in the orchestration loop's decision routing.

---
