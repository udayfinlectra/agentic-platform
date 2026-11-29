# Skill: solution-architecture

Decide the components of the solution.

**components** (`COMP-01`, `COMP-02`, …):
- `kind`: backend, frontend, middleware, worker or integration.
- `responsibility`: one or two sentences.
- `module_path`: the folder this component owns, under the stack's module roots (e.g. `backend/app/leave/`, `frontend/leave/`). Paths must not overlap: no path may be inside another component's path.
- `fr_refs` / `nfr_refs`: the requirements this component implements. Every FR must appear in at least one component.
- `depends_on`: other component ids it calls. No cycles.

Components are runtime code only, each under the root of its own kind (backend under the backend root, frontend under the frontend root, ...). Never model tests, CI pipelines or documentation as components: the planner gives every component its own test task under the tests root, and the delivery stages handle packaging and pipelines.

Typical small web app: one backend component per business area, one middleware component (auth, errors), one frontend component per screen group. Do not add workers or integrations unless a requirement needs them.

**app_entry**: where the whole backend application starts, so every agent uses the same place: `module` (dotted path, e.g.
`backend.app.main`), `object` (the ASGI app, e.g. `app`) and `component_id` (the backend component that owns that file; the
file `<module as path>.py` must be inside its `module_path`, e.g. a core/app component with `backend/app/core/` and
`backend.app.core.main`). Tests import it, the container runs it, and the owning component writes it.

**decisions** (become ADRs): the 2–5 choices a reviewer must understand (e.g. how approval state is modelled, how roles are enforced), each with a one-paragraph rationale.

**nfr_mapping**: for every NFR id, the approach that meets it and the components involved.
