# Skill: requirements-analysis

From the approved URS, produce:

**functional** (`FR-001`, `FR-002`, … in order)
- `statement`: one behaviour, "The system shall …". Split URS items that hide several behaviours (e.g. "approve or reject" becomes two FRs when they behave differently).
- `urs_refs`: the URS ids it serves (at least one).
- `priority`: inherit from the URS item unless the split makes a part less important.
- `actor_ids`: actors from the URS.

**non_functional** (`NFR-001`, …)
- `category`, `statement`, `urs_refs`, `priority`.
- `metric`: how it is measured, with numbers or a named standard (e.g. "p95 page load < 2 s at 50 concurrent users", "OWASP ASVS L1", "WCAG 2.2 AA").

**data_entities**: the domain things the system stores (e.g. Employee, LeaveRequest). For each: `name` (PascalCase singular), `description`, `attributes` (name in snake_case, type, required, description) and `relations` to other entities in this list. Only what the requirements need.

**api_needs** (`API-001`, …): the operations a user interface or another system needs, in domain words (e.g. "submit leave request"), with `inputs`, `outputs` and `fr_refs` (FR ids that need the operation). Do not design URLs or HTTP methods; the architect does that.

**notes**: gaps, conflicts or decisions you could not make from the URS.

Coverage rule: every URS requirement id must appear in some `urs_refs`. Functional URS items are covered by FRs; non-functional URS items by NFRs.
