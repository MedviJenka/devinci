Grammar correction:

Is this an innovation? I mean, with this approach, AI agents can build AI agents.

Potentially, yes—but the innovation is probably not the fact that AI agents build AI agents. That idea already exists in several research and open-source projects.

Where your idea becomes interesting is how you're structuring the process.

From what you've described over the past few weeks, your architecture looks something like this:

Human Goal
      │
      ▼
CrewAI Orchestrator
      │
 ┌────┴─────────────┐
 │                  │
Planning Agent   Review Agent
 │                  ▲
 ▼                  │
Claude SDK Session──┘
 │
Implementation
 │
 ▼
Test Agent
 │
 ▼
If failed → spawn another Claude session

The distinctive aspects are:

Fresh Claude sessions for each major iteration, instead of one ever-growing context.
CrewAI as the meta-orchestrator, deciding when to spawn, stop, or restart Claude sessions.
Claude Code doing the implementation, taking advantage of its tools, skills, and repository awareness.
Reviewer agents interrupting or rejecting work and triggering another implementation loop.
Agents generating or modifying other agents and their prompts/workflows as part of the process.
Is "AI building AI" new?

Not by itself.

There are already systems such as:

Meta-agent frameworks that generate new agents.
Self-improving coding agents.
Multi-agent software engineering frameworks.
Research projects where an LLM designs other LLM workflows.

So simply saying "AI agents build AI agents" would not be novel.

Where you could innovate

The stronger idea is treating the development process as a hierarchy of controlled loops.

For example:

Loop 1
Planning ↔ Review

        │
        ▼

Loop 2
Implementation ↔ Critique

        │
        ▼

Loop 3
Testing ↔ Repair

        │
        ▼

Loop 4
Architecture Review ↔ Refactoring

        │
        ▼

Repeat until convergence

Instead of a linear pipeline, you have nested convergence loops where each stage continues until predefined success criteria are met before handing off to the next stage.

One extension that could make this genuinely novel

Imagine agents not only writing code, but also evaluating the quality of the agent system itself.

For example:

Meta Agent
    │
    ├── evaluates Planner
    ├── evaluates Reviewer
    ├── rewrites prompts
    ├── changes loop topology
    ├── creates new specialist agents
    └── retires ineffective agents

At that point, the system is no longer just "AI writing code." It's optimizing its own organization within boundaries you define. That's a more compelling research and engineering direction.

My assessment

The individual technologies—CrewAI, Claude Code SDK, multiple agents, iterative reviews, and agent generation—already exist.

The opportunity is in combining them into a reusable orchestration framework with properties like:

Stateful orchestration with stateless implementation sessions.
Hierarchical review loops that converge on quality.
Dynamic creation, replacement, and retirement of specialist agents.
Explicit stopping criteria rather than a fixed sequence of steps.
Automatic management of context by using fresh Claude sessions instead of accumulating history.

That combination is much more interesting than "AI agents can build AI agents." If you can make it reliable, configurable, and demonstrably better than existing pipelines on real software projects, it could become a valuable framework rather than just another multi-agent setup.