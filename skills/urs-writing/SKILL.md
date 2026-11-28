# Skill: urs-writing

Write the **functional** user requirements for the agreed scope.

Rules for each requirement:
- `type`: `functional`; `category`: `feature`.
- `statement`: one sentence in the form "The system shall …" or "<Actor> shall be able to …". One behaviour per statement. No "and/or" chains that hide two requirements.
- Avoid vague words: fast, easy, user-friendly, intuitive, appropriate, flexible, robust, as needed, etc., TBD. If a value is unknown, write the requirement with what is known and add an open question for the rest.
- `rationale`: why the user needs it, in one sentence.
- `priority`: `must` (the work fails without it), `should` (important, can follow shortly), `could` (nice to have).
- `actor_ids`: the actors from the scope who benefit or act.
- `acceptance_hint`: one sentence describing how a tester would know it works.

Also return:
- `assumptions`: things you assumed to write a requirement, phrased so the product owner can confirm or correct them.
- `open_questions`: anything you could not decide, with why it matters.

Cover every item in scope_in. Do not add features outside scope_in.

Keep it proportionate: one requirement per user-visible behaviour, without restating the same rule in other words. Qualities (performance, security, availability, accessibility) are written separately by the non-functional writer; leave them out. Do not write requirements about automated tests or setup documentation unless the need asks for them.

Open questions: ask only what changes what will be built or how it is accepted, and that you cannot settle with a sensible, stated assumption. Keep them few (for a small need, at most about 5 across the whole URS); prefer an assumption the product owner can confirm over a question.
