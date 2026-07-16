---
title: Full Loop v1 Orchestrator
date: 2026-07-12_1606
branch: fix/single-agent-wiring
status: ready-for-implementation
---

# Full Loop v1 Orchestrator

## Goal

Wire the existing SingleAgent pieces into a bounded evaluate→rerun loop.
Single cycle: Planner+Coder crew → Evaluate → [Rerun if needed, up to max_iterations].

## Architecture Decisions

| Decision | Choice | Rationale |
|----------|--------|-----------|
| Function vs CrewAI Flow | Plain function in `ai/flows/loop.py` | Flow router looping is unproven; existing crew+executor pattern is proven |
| Layer placement of `make_crew` | Move to `ai/crew/agent.py` | `ai/` is lower-layer; `desktop/` should depend on `ai/`, not the reverse |
| Evaluator instance | Fresh per `run_loop()` call, not shared singleton | Keeps schema a call-site concern; avoids module-level coupling |
| EvaluationSchema location | `ai/agents/schemas.py` (canonical) | DRY; both `evaluation_agent` and `factory_agent` re-export from here |
| Error handling | Defensive `.get()` on all eval dict access; no raise in loop | `SingleAgent.run()` returns `{}` on parse failure; must be handled |
| Loop termination | `confidence_score >= CONFIDENCE_THRESHOLD OR not should_rerun` | Both signals from EvaluationSchema wired; hard cap at `max_iterations` |

## Files to Create

### `ai/agents/schemas.py`
Canonical shared schema. Single `EvaluationSchema` class.

### `ai/crew/__init__.py`
Empty package marker.

### `ai/crew/agent.py`
Relocated `make_crew` from `desktop/crew_agent.py` with:
- `log` param changed to `Callable[[str, str], None] | None = None`
- `_noop_log(level: str, text: str) -> None` sentinel defined at module level
- `log = log or _noop_log` coalesced before passing to inner functions

### `ai/flows/loop.py`
Core orchestrator. Key contracts:

```python
CONFIDENCE_THRESHOLD: float = 70.0

def _noop_log(level: str, text: str) -> None: ...

def run_loop(
    task: str,
    working_dir: Path,
    log: Callable[[str, str], None] | None = None,
    max_iterations: int = 3,
) -> dict[str, Any]:
    """
    Returns dict with keys:
      output: str          — final crew output string
      confidence_score: float  — 0-100, safe default 0.0
      notes: str           — safe default ""
      improvements: str    — safe default "" (v2: feed back into next iteration prompt)
      should_rerun: bool   — safe default False
      iterations: int      — number of crew invocations performed
    Never raises. Captures per-iteration crew exceptions into notes.
    """
```

Internal decomposition (design review requirement):
- `_run_crew_once(task, working_dir, log, make_crew_fn)` → `str` — runs crew, returns raw string
- `_evaluate(task, crew_output, evaluator)` → `dict[str, Any]` — calls evaluator, returns safe dict
- `run_loop` orchestrates: for loop, calls helpers, applies break condition

Per-iteration exception handling: if `_run_crew_once` raises, capture exception message
into `notes`, set `confidence_score=0.0`, `should_rerun=True`, continue to next iteration
(or break at max_iterations).

### `tests/test_full_loop_flow.py`
Test cases (all hermetic, no network):
1. `test_returns_expected_keys` — happy path, result dict has all 6 keys
2. `test_breaks_early_on_confidence_threshold` — confidence=85 → iterations=1
3. `test_breaks_early_on_should_rerun_false` — confidence=50, should_rerun=False → iterations=1
4. `test_respects_max_iterations` — confidence=50, should_rerun=True → iterations==max_iterations
5. `test_handles_empty_eval_dict` — eval returns {} → safe defaults, no raise, valid dict
6. `test_handles_none_log` — log=None → no crash, make_crew receives callable
7. `test_crew_exception_captured_in_notes` — kickoff raises → iterations increments, notes non-empty, no re-raise
8. `test_schema_backward_compat_evaluation_agent` — evaluation_agent.schemas.EvaluationSchema is ai.agents.schemas.EvaluationSchema
9. `test_schema_backward_compat_factory_agent` — factory_agent.schemas.EvaluationSchema is ai.agents.schemas.EvaluationSchema

Patch targets:
- `ai.flows.loop.make_crew` (top-level import in loop.py)
- `ai.flows.loop.SingleAgent` (top-level import in loop.py)

## Files to Modify

### `ai/agents/evaluation_agent/schemas.py`
Replace body with:
```python
"""Re-export EvaluationSchema from canonical location."""
from ai.agents.schemas import EvaluationSchema
__all__ = ["EvaluationSchema"]
```

### `ai/agents/factory_agent/schemas.py`
Same pattern as above.

### `desktop/crew_agent.py`
Replace body with re-export shim:
```python
"""Backward-compat shim — crew implementation lives in ai/crew/agent.py."""
from ai.crew.agent import make_crew
__all__ = ["make_crew"]
```

### `desktop/pipeline_server.py` — `_run_crew` method only
Replace `_crew_sync` body:
```python
def _crew_sync() -> dict[str, Any]:
    from ai.flows.loop import run_loop
    def _sync_log(level: str, text: str) -> None:
        asyncio.run_coroutine_threadsafe(_broadcast_log(level, text), loop)
    return run_loop(task, self._wd, _sync_log, max_iterations=3)
```
Update extraction of string result:
```python
result = await loop.run_in_executor(None, _crew_sync)
output = result.get("output", "") if isinstance(result, dict) else str(result)
summary = output[:220] if output else "task complete"
```

## Files to Leave Unchanged
- `ai/agents/config.py` — SingleAgent is correct
- `ai/agents/evaluation_agent/agent.py` — singleton must keep `_config["agent"]["role"] == "Evaluation"` (existing test)
- `ai/agents/factory_agent/agent.py` — singleton must keep `_config["agent"]["role"] == "Factory Agent"` (existing test)
- `ai/agents/voice_agent/voice_agent.py`
- `tests/test_single_agent_wiring.py` — all 18 tests unchanged
- All YAML config files

## Design Review Notes
- [MEDIUM] Decompose `run_loop` into `_run_crew_once` + `_evaluate` helpers (single responsibility)
- [HIGH] Capture per-iteration crew exceptions; return degraded dict rather than propagate
- [SHOULD-ADDRESS] Extract `70` to `CONFIDENCE_THRESHOLD: float = 70.0` module constant
- [LOW] Drop `evaluation_agent_structured` from evaluation_agent/agent.py — dead code

## Out of Scope (v2)
- Factory agent trigger on struggle detection
- Claude Agent SDK session spawning
- Hierarchical nested loops
- Session isolation / per-session cwd
- Feed `improvements` back into next-iteration prompt (hook is there, intentionally unused in v1)

## PR Description Guidance

**Problem**: The evaluate→rerun loop was never wired. `should_rerun` and `confidence_score`
from EvaluationSchema were computed but ignored. The pipeline went: crew → done, no gate.

**Key Changes**:
- `ai/crew/agent.py` — crew factory moved to correct layer, `log=None` now safe
- `ai/flows/loop.py` — bounded iteration loop with evaluation gate
- `ai/agents/schemas.py` — single source for `EvaluationSchema`
- `desktop/pipeline_server._run_crew` — wired to loop, not raw crew

**Breaking Changes**: `make_crew` in `desktop/crew_agent.py` is now a re-export shim.
Any code that directly imported `desktop.crew_agent.make_crew` continues to work unchanged.
`make_crew` signature gains an optional `log=None` default (previously required).

**Reviewer Focus**:
- `ai/flows/loop.py` break condition logic (lines with `CONFIDENCE_THRESHOLD`)
- Per-iteration exception capture — does it mask real errors?
- `pipeline_server._run_crew` dict extraction — ensure `output` key presence
