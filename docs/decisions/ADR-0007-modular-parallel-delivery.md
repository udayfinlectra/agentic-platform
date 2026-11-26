# ADR-0007: Modular parallel orchestration, local execution, PR flow, infra and CI/CD agents, skills

- **Status:** Proposed
- **Date:** 2026-11-27
- **Related:** [ADR-0002](ADR-0002-langflow-canvas-is-the-orchestrator.md) (refined), [ADR-0005](ADR-0005-human-approval-gates.md), [ADR-0006](ADR-0006-work-types-git-memory.md)

## Decision
- **Modules and templates.** Every capability is a module (Langflow sub-flow + manifest in `modules/registry.yaml`). Work types are templates (`workflows/<type>.yaml`) that compose modules. A0 Planner turns a template into a task DAG approved at G2.
- **Parallel execution.** A Scheduler runs every task whose dependencies and gates are satisfied, within `max_parallel_tasks`, `max_parallel_llm_calls` and `max_parallel_runs`. Gates block only their downstream tasks. This refines ADR-0002: the canvas defines modules and templates; the Scheduler executes them.
- **Topic-branch delivery.** The work-type agent writes all code on its topic branch, runs the full tests, runs the product locally (A17 Local Runner, gate G7 Local acceptance), rebases and re-tests, then raises the PR to `development` (hot fix: `main` plus back-merge). Merge only at G8 and with green target-repo CI once it exists.
- **Infra and CI/CD agents.** After a merge to `development`, G9 asks whether to proceed with infra, CI/CD, both or neither. W5 Infra (Terraform by default) and W6 CI/CD (GitHub Actions by default) read `development` and work in parallel on `infra/<name>` and `cicd/<name>`. Plans and costs are approved at G10, pipelines at G11, apply and first deploy at G12. Destructive plans open E6. Agents never apply infrastructure directly; apply runs in the pipeline with OIDC credentials.
- **Skills.** A shared skill catalog (`skills/`, Anthropic skill format with `skill.yaml`). Each agent maps to versioned skills; an agent's permissions are the union of its skills' tools. Mapping is checked by Preflight and flow lint and recorded in memory.
- **Gate profiles** (full, standard, light) reduce approval waits for low-risk work; exception gates are always on.

## Consequences
- The P1 spike (2026-11-27, [results](../spikes/langflow-pause-resume.md)) proved native Human Input pause/resume that survives restarts, concurrent background runs and parallel branches in one run. Gates use the native Human Input node; Langflow executes module sub-flows; the Scheduler starts them as background jobs for the dynamic DAG. The custom Resume Run and Dispatcher nodes are dropped.
- Cloud work needs a Terraform state backend, an OIDC trust in AWS and read-only plan credentials, set up by a person.
- Thirteen stage gates exist in total; profiles decide which are required per work type.

## Amendment, 2026-11-27
- **Hot fix and release:** the agent fixes on `hot_fix/<name>`, tests, runs locally and raises a PR **to `main` only**. Releases `development` → `main` and the hot-fix back-merge into `development` stay manual.
- **Infra target:** Terraform defaults to the **Docker provider on the local machine** with local state. Cloud (AWS, remote state, OIDC, cost estimates) becomes a later optional profile.
- **Local run:** A17 uses Docker Compose with the same images and database engine as W5, so local and deployed environments match.
- **Skill-based sub-agents:** each agent can split its work into sub-agents, one per skill, each with only that skill's tools, a file scope inside the parent's, its own branch `<topic>--<agent>-<skill>` and worktree, and its own Langflow background job. Depth 1, limited per agent, budget carved from the parent, no gates inside sub-agents (blueprint §12.3).
- **Parent–child hierarchy:** orchestrator (level 0) → work-type agent (1, owns topic branch and PR) → module agent (2, owns a task) → skill sub-agent (3, leaf). One parent per agent; scope, permissions and budget narrow downward; results roll up; only levels 0–1 own gates (blueprint §12.4).
- **Gate names:** the numbered gates G0–G12 and the gate profiles are replaced by one named gate per stage (see [ADR-0008](ADR-0008-architecture-stage-gates-artifacts.md)).
