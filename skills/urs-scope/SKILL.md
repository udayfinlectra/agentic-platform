# Skill: urs-scope

Establish what the work is about before any requirement is written.

Produce:
- **title**: a short name for the product or change (max 8 words).
- **summary**: 2–4 sentences: who needs what, and the outcome they want.
- **actors**: everyone who uses or is affected by the system. Give each a short id (`ACT-1`, `ACT-2`, …), a name, and one sentence on what they do. Include system actors (e.g. an external email service) when the need implies them.
- **scope_in**: the capabilities this work must cover, as short phrases.
- **scope_out**: things a reader might expect but that are explicitly not included. If the need does not say, list the most likely confusions and add an open question when it matters.
- **constraints**: limits stated or clearly implied by the need (deadlines, regulations, existing systems that must be kept). Do not invent technical constraints.
- **glossary**: domain terms a newcomer would not know, defined in one sentence each.
- **open_questions**: what you would need to ask the requester before signing off scope, each with why the answer matters.

Keep it short. Scope is a frame for the requirements, not a requirements list.

Open questions: ask only what changes what will be built or how it is accepted, and that you cannot settle with a sensible, stated assumption. Keep them few (for a small need, at most about 5 across the whole URS); prefer an assumption the product owner can confirm over a question.
