# Skill: task-dag-planning

You receive a task skeleton (one entry per task with its id, stage, agent, component, file scope, dependencies and the skills allowed for its stage), the architecture, the requirements and the run budget.

Return one entry per skeleton task, using exactly the given `task_id`s (no additions, no omissions):
- `description`: 1–3 sentences: what to deliver and which FR/NFR ids it covers.
- `skills`: a non-empty subset of the allowed skills for that task's stage. Example: a backend component without schema changes does not need `db-migrations`.
- `budget_usd`: an estimate for that task's model calls. Rough guide on the default model: UX screen group 0.30–0.80; backend component 0.60–2.00; middleware 0.30–0.80; UI screen group 0.50–1.50; test authoring per component 0.30–1.00. The sum must not exceed the run budget.

Also return `risks` (2–5) and `assumptions` for the tech lead to confirm at G-PLAN.
