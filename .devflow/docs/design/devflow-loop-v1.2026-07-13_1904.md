# Design: DevFlow — CrewAI Flow Running Devflows in a Loop

**Date:** 2026-07-13
**Status:** Proposed
**Feeds:** IMPLEMENT (devflow:implement)

## Goal & Scope

A new `DevFlow(Flow[DevFlowState])` in `ai/flows/devflow.py` that executes the full
devflow pipeline — **plan → implement → review → test** — for a given task, in a
bounded loop:

- Each **phase** is executed by a `claude_agent_sdk.query()` session (Claude Code does
  the real work: writes plans, edits files, runs tests).
- Each phase is **gated** by the existing CrewAI `evaluation_agent`
  (`EvaluationSchema`: confidence_score / notes / improvements / should_rerun).
- Below-threshold results retry the phase with the evaluator's `improvements`
  threaded back as feedback (bounded attempts).
- Test-phase failures **backtrack** to the implement phase (bounded backtracks).
- Repeated failure triggers the existing `factory_agent` escalation, which designs a
  helper `AgentDefinition` injected into subsequent sessions (capped at `_MAX_HELPERS`).
- Global cost budget aborts early with a distinct status.

Out of scope for v1: CLI/TUI wiring of the flow (the "Run Flow" screen stays a
placeholder), parallel review+test execution, adaptive phase triage.

## Grounding (from codebase orientation)

- `ai/flows/main.py` — `MainFlow(Flow[FlowState])`: single `@start` containing the
  bounded retry loop, `@router` for terminal fan-out only, `FlowResult` dataclass,
  `run_flow()` public API. This is the template.
- ADR-001 / ADR-004 / memory `crewai-flow-idiom`: crewai 1.15.2 `@router`→`@listen`
  cycling is unreliable — **all loops live inside `@start`**; routers only fan out to
  terminal listeners.
- ADR-005: factory escalation on session error, turn-cap, or 2nd consecutive
  below-threshold; parse failures don't increment the escalation counter.
- `SingleAgent` wrapper (`ai/agents/config.py`) + module-level singletons
  (`evaluation_agent`, `factory_agent`) are reused as-is.

## Architecture Decisions

| # | Decision | Rationale |
|---|----------|-----------|
| D1 | Phases run as claude-agent-sdk sessions; CrewAI agents are the judges/meta layer | Sessions can edit files & run tests; SingleAgents are cheap structured-output gates. Matches MainFlow's proven split. |
| D2 | One `@start async def run_pipeline` holds the triple-nested bounded loop (backtracks → phases → attempts); `@router` only routes `SUFFICIENT`/`FAIL` to terminal listeners | ADR-001: router cycling is broken in crewai 1.15.2. |
| D3 | Reuse `evaluation_agent` with a phase-aware evaluation prompt (per-phase rubric embedded in the prompt) | Avoids 4 new agent yaml configs; the schema already carries everything the gate needs. |
| D4 | Forward **compact phase summaries** (`PhaseOutcome.summary`, capped length) between phases, never full transcripts | Token efficiency — each session gets task + prior summaries + feedback only. |
| D5 | Loop body decomposed into helpers: `_run_phase_session`, `_evaluate_phase`, `_maybe_escalate`, plus pure `_build_phase_prompt` / `_build_phase_eval_prompt` | Avoids a god-function `@start`; each helper single-responsibility and testable. |
| D6 | Budget guard checked before every session; exceeds → `status="BUDGET_EXCEEDED"` terminal via FAIL listener | Explicit bound on spend, matching `max_budget_usd` precedent. |
| D7 | Backtracking: only `test` may send the pipeline back, and only to `implement` (re-running review+test after), bounded by `max_backtracks=2` | Cheapest correct recovery loop; unbounded ping-pong forbidden. |

## State & Types

```python
class PhaseOutcome(BaseModel):
    phase: str
    attempts: int
    confidence: float
    summary: str          # compact, forwarded to later phases
    passed: bool

class DevFlowState(BaseModel):
    # inputs
    task: str = ""
    working_dir: str | None = None
    phases: list[str] = ["plan", "implement", "review", "test"]
    max_attempts_per_phase: int = 3
    max_backtracks: int = 2
    confidence_threshold: float = 70.0
    max_turns: int = 30
    max_budget_usd: float = 10.0
    # runtime
    current_phase: str = ""
    phase_outcomes: dict[str, PhaseOutcome] = {}
    total_cost_usd: float = 0.0
    evaluations: list[dict] = []
    helpers_created: list[str] = []
    helper_agents: dict = {}        # name -> AgentDefinition
    feedback: str | None = None
    consecutive_below: int = 0
    status: str = ""                # SUFFICIENT | FAIL | BUDGET_EXCEEDED
    hard_error: str = ""
    result: DevFlowResult | None = None

@dataclass
class DevFlowResult:
    status: str
    summary: str
    phase_outcomes: dict[str, PhaseOutcome]
    backtracks: int
    total_cost_usd: float
    evaluations: list[dict]
    helpers_created: list[str]
```

## Control Flow (inside `@start`)

```
for backtrack in range(max_backtracks + 1):                # bound 1
    for phase in pending_phases:                           # bound 2 (≤4)
        for attempt in range(1, max_attempts_per_phase+1): # bound 3
            if budget exceeded → status=BUDGET_EXCEEDED; return
            out = _run_phase_session(phase, ...)           # sdk query(); errors → FAIL path
            ev  = _evaluate_phase(phase, out, ...)         # evaluation_agent.run()
            if ev.confidence >= threshold: record outcome; break
            feedback = ev.improvements; _maybe_escalate(...)
        else: status=FAIL (phase exhausted); return
    if test phase reported regressions and backtracks remain:
        pending_phases = ["implement", "review", "test"]; feedback = test failures
        continue
    status=SUFFICIENT; return
status=FAIL (backtracks exhausted)
```

`@router(run_pipeline)` returns `"SUFFICIENT"` or `"FAIL"` (BUDGET_EXCEEDED maps to
FAIL route, preserved in `result.status`). `@listen` steps only build `DevFlowResult`.

Error handling: `CLINotFoundError`, `ProcessError`, `CLIJSONDecodeError` caught in
`_run_phase_session` → returned as failure value (`hard_error` set), never raised.
Malformed evaluator output → treated as below-threshold (counts toward
`consecutive_below`, not toward factory escalation — ADR-005).

## File-Level Changes

| Action | File | Content |
|--------|------|---------|
| create | `tests/test_devflow.py` | Hermetic behavior tests (written FIRST — TDD) |
| create | `ai/flows/devflow.py` | `PhaseOutcome`, `DevFlowState`, `DevFlowResult`, `DevFlow`, `run_devflow()`, pure prompt builders, loop helpers |
| modify | `ai/flows/__init__.py` (if exports exist) | export `run_devflow`, `DevFlowResult` |

No changes to `ai/agents/*` — `evaluation_agent` and `factory_agent` reused as-is (D3).

## Test Strategy (TDD — tests first, monkeypatch `query` + `SingleAgent.run`)

1. Happy path: 4 phases pass first attempt → `SUFFICIENT`, 4 `phase_outcomes`, `attempts==1` each.
2. Retry with feedback: implement fails once → evaluator `improvements` appear in the next session prompt; `attempts==2`.
3. Phase exhaustion: review never passes → `FAIL`, failing phase identifiable.
4. Backtrack: test phase regressions → implement/review/test re-run once; `backtracks==1`; bounded by `max_backtracks`.
5. Budget: cumulative cost over `max_budget_usd` → `BUDGET_EXCEEDED`, no further sessions.
6. Factory escalation: 2nd consecutive below-threshold → `factory_agent.run` called, helper injected into next session options, `helpers_created` populated, capped at 2.
7. Hard error: `ProcessError` from sdk → `FAIL` + `hard_error`, no raise.
8. Summary forwarding: later-phase prompts contain earlier `PhaseOutcome.summary`, not raw transcripts.

## Design Review (anti-patterns checked)

- **God function** — mitigated by D5 helper decomposition; `run_pipeline` is orchestration-only.
- **Error handling gaps** — every external call (sdk query, both agents) has an explicit failure conversion; no throws in business logic.
- **Unbounded loops** — all three loops + helper cap + budget cap explicitly bounded.
- **Sequential bottleneck** — phases are genuinely data-dependent; accepted. (Parallel review‖test noted as v2 option below.)
- **Missing caching** — module-level agent singletons reused; phase summaries prevent repeated context re-derivation.
- **Decomposition** — prompt building (pure) / session I/O / gating / escalation each own a function.

## Risks & Mitigations

- **crewai router regression** (known flaky) → routers used only for terminal fan-out, mirroring the already-tested MainFlow shape.
- **Evaluator drift across phases** (one rubric judging plans and diffs) → per-phase rubric embedded in eval prompt; if quality proves poor, split into per-phase SingleAgents later without state changes.
- **Cost blowup on backtracks** → budget checked before every session, not per phase.
- **Summary lossiness** → cap summaries generously (e.g. 2k chars) and always include test failure details verbatim in backtrack feedback.

## v2 Options (explicitly deferred)

- Triage agent for adaptive phase skipping (small task → skip plan).
- Run review and test phases concurrently (`asyncio.gather`; SingleAgent.run via `asyncio.to_thread`) with merged backtrack feedback.
- CLI "Run Flow" screen wiring via Textual async worker.

## PR Description Guidance

- **Problem:** devflow pipeline (plan→implement→review→test) only exists as CLI skills; no programmatic, bounded, gated orchestration in `ai/flows/`.
- **Key changes:** new `DevFlow` CrewAI Flow with per-phase evaluation gates, feedback-threaded retries, test→implement backtracking, factory escalation, budget guard.
- **Breaking changes:** none (additive module).
- **Reviewer focus:** loop bounds & exit conditions in `run_pipeline`; ADR-001/004/005 conformance; hermeticity of new tests.

## Open Questions

1. Should phase sessions invoke the devflow slash skills (`/devflow:implement` etc.) inside the sdk session, or use self-contained prompts? v1 assumes self-contained prompts (deterministic, no dependency on user-level skill installation).
2. Default `max_budget_usd` for a 4-phase pipeline — 10.0 proposed (MainFlow uses 5.0 for one phase).
