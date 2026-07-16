# Architecture Decision Records

---

## ADR-001 — CrewAI Flow retry loop kept internal; @router cycling not used for attempt loop

**ID:** obs_a1f3c9
**Date:** 2026-07-13
**Status:** Accepted
**Confidence:** 0.97

### Context
Designing a multi-attempt orchestration loop in crewai 1.15.2 where Claude SDK sessions must retry with accumulated state (cost, helper agents, evaluation history).

### Decision
Keep the bounded retry attempt loop inside a single `@start` step rather than wiring retries through `@router` → `@listen` cycles.

### Rationale
crewai 1.15.2's router does not re-fire for `@start` methods that are invoked manually from `@listen`. Experimentally verified: after 3 intended cycles, only `attempt=2` was reached and `on_done` never triggered. The `MainFlow(Flow[FlowState])` class is used as the public facade, but the loop itself runs inside the `@start` body.

---

## ADR-002 — Textual chosen for CLI TUI with k9s-style keyboard navigation

**ID:** obs_b2e7d4
**Date:** 2026-07-13
**Status:** Accepted
**Confidence:** 0.95

### Context
User requested a CLI landing page resembling k9s with ASCII Da Vinci portrait, bordered menu, and keyboard navigation.

### Decision
Use the Textual framework. Compose `HomeScreen` (logo + portrait + menu + footer), `SectionScreen` stubs, and `NavigableMenu` (arrow + vim j/k keys). Represent menu entries as an immutable `MENU_ITEMS` tuple of frozen `MenuItem` dataclasses so adding a section is one line.

### Rationale
Textual provides a headless test pilot for CI (no real terminal needed), idiomatic Python TUI composition, and minimal setup versus raw curses. The `MenuItem` dataclass approach keeps structure and behavior cleanly separated.

---

## ADR-003 — Tests-first (TDD) for CLI package: 13 behavior tests before implementation

**ID:** obs_c3f8a2
**Date:** 2026-07-13
**Status:** Accepted
**Confidence:** 0.93

### Context
Adding a new `cli/` package to an existing codebase that already had 36 passing tests.

### Decision
Write all 13 behavior tests (portrait renders, menu contents, j/k and arrow navigation, hotkey jumps, Enter/Esc screen flow, quit) before any implementation code.

### Rationale
Forces explicit API surface design upfront, prevents regressions against existing tests, and Textual's pilot API allows full behavioral coverage headlessly in CI.

---

## ADR-004 — Plain bounded async loop for orchestration state accumulation, not declarative Flow API

**ID:** obs_d4a9b5
**Date:** 2026-07-13
**Status:** Accepted
**Confidence:** 0.95

### Context
The full-loop orchestrator needs to accumulate cost, helper agents, and evaluation history across attempts.

### Decision
Implement the loop as a plain bounded `async` loop internally. Expose it via `MainFlow(Flow[FlowState])` as the public entry point, but keep all state mutation inside the loop body.

### Rationale
CrewAI's declarative Flow API (YAML-driven) actively fought against cross-attempt state accumulation. A plain loop is more testable and produces predictable behavior.

---

## ADR-005 — Factory agent escalation: second consecutive below-threshold evaluation or session error

**ID:** obs_e5b0c6
**Date:** 2026-07-13
**Status:** Accepted
**Confidence:** 0.94

### Context
Orchestration loop needs a policy for when to escalate from plain rerun to factory-agent helper creation.

### Decision
Escalate to factory agent on: session error, turn-cap hit, or second consecutive confidence < 70. Parse failures (`{}`) count as confidence=0 rerun but do **not** increment the factory-escalation counter.

### Rationale
Prevents spurious escalation from transient reviewer failures (a flaky parser can't spawn helpers) while reliably detecting genuine capability gaps that warrant a new agent definition.

---

## ADR-006 — Image-to-ASCII: Pillow crop-to-subject + min-filter + luminance-to-density-ramp pipeline

**ID:** obs_l2c7d3
**Date:** 2026-07-13
**Status:** Accepted
**Confidence:** 0.90

### Context
Replacing the hand-drawn ASCII Da Vinci face in `cli/art.py` with a real image (Vitruvian Man) required converting a photograph/illustration to 60×25 monochrome ASCII art that survives terminal rendering.

### Decision
Use a Pillow pipeline: (1) crop to subject bounds, (2) apply a min-filter before downscaling so thin pen strokes are not averaged away, (3) map pixel luminance to a character density ramp to produce the final 60×25 ASCII block.

### Rationale
Standard resize/thumbnail averaging blurs thin lines into oblivion. The min-filter step darkens rather than averages, keeping fine strokes visible at low resolution. Luminance-to-density mapping gives perceptually accurate tonal reproduction. The generated string is embedded directly so runtime Pillow is not a dependency.

---

## ADR-007 — TDD rename refactor: update tests first (RED) then implementation (GREEN)

**ID:** obs_m3d8e4
**Date:** 2026-07-13
**Status:** Accepted
**Confidence:** 0.88

### Context
Renaming a module-level constant (`DA_VINCI_PORTRAIT` → `VITRUVIAN_MAN`) that is imported and referenced across multiple files (`cli/art.py`, `cli/app.py`, tests).

### Decision
For rename refactors, update all test references to the new name first (tests go RED), then rename in the implementation files (tests go GREEN). Do not rename both simultaneously.

### Rationale
The RED phase acts as a compile-time check: if any import or usage is missed, the tests stay RED and the gap is visible before shipping. This mirrors standard TDD discipline applied specifically to refactor renames and eliminates the risk of silent dangling references to the old name.

---
