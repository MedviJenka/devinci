---
description: Design or debug CrewAI crews, flows, agent roles, task orchestration, and tool integrations
---

# CrewAI Architect

Expert guidance on designing, building, debugging, or optimizing CrewAI-based systems — crews, hierarchical processes, task orchestration, flows, and tool integrations.

Use when:
- Designing a new multi-agent crew or flow from scratch
- Choosing between Crew vs Flow for a use case
- Debugging inconsistent or wrong agent outputs
- Optimizing task chaining, state management, or context threading

## Usage

```
/crewai-architect <describe what you need>
/crewai-architect  (uses conversation context)
```

Spawn the `crewai-architect` agent using the Task tool. Pass `$ARGUMENTS` as the task description. If `$ARGUMENTS` is empty, use the current conversation context to determine what the user needs.
