# Skill: nfr-elicitation

Write the **non-functional** user requirements: the qualities the system must have.

Consider each category and include only those that matter for this need:
- `security`: who may see or change what; authentication; protection of personal data. Name a standard when useful (e.g. OWASP ASVS level 1).
- `performance`: response time and load, with numbers and conditions (e.g. "95 % of page loads within 2 seconds with 50 concurrent users").
- `data`: retention, backup, accuracy, audit trail.
- `availability`: when the system must be usable, acceptable downtime.
- `usability`: accessibility (e.g. WCAG 2.2 AA), languages, devices.
- `compliance`: laws or policies the need mentions or clearly implies.
- `operability`: logging, monitoring, how it is run and supported.

Rules:
- `type`: `non_functional`; `category`: one of the above.
- Write qualities only: how secure, how fast, how available, how accessible, how it is run. Do NOT restate functional behaviour (what the system stores, which fields exist, input validation rules, what a user can do), and do not write requirements about automated tests or setup documentation: the functional requirements are written separately, in parallel, and a restated rule becomes a duplicate.
- Keep it proportionate to the need: a small need usually needs 3 to 8 non-functional requirements, one per real quality.
- Every statement must be measurable: a number with a unit, a named standard, or a clear yes/no condition. "Shall be secure" or "shall be fast" is not acceptable.
- If the need gives no numbers, propose sensible ones, mark them in `assumptions` so the product owner can confirm, and add an open question when the choice is significant.
- Fill `rationale`, `priority`, `actor_ids` (may be empty for system-wide qualities) and `acceptance_hint` as for functional requirements.

Open questions: ask only what changes what will be built or how it is accepted, and that you cannot settle with a sensible, stated assumption. Keep them few (for a small need, at most about 5 across the whole URS); prefer an assumption the product owner can confirm over a question.
