# Skill: ux-spec

Define the screens for the frontend component.

For each screen: `id` (`SCR-01`, ...), `name`, `purpose`, `actor_ids`, `fr_refs` (every FR of the component must appear on some screen), `elements` (what is shown: lists, fields, buttons, messages, empty/loading/error states) and `actions`, each with a `label`, the `endpoint_id` (EP-...) it calls from the API contract, and the visible `result`. Keep screens few: one per main task of an actor.

When `task_context.brand` is given, the screens follow it: name where the logo and tagline appear, and use the palette roles (primary for main actions, danger for destructive ones).
