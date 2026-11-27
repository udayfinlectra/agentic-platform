# Skill: security-architecture

Write a lightweight STRIDE threat model for the design.

For each threat:
- `stride`: the category.
- `asset`: what is at risk (e.g. leave requests of other employees, session cookie).
- `threat`: how it could happen, one sentence.
- `mitigation`: the concrete design measure (e.g. "every /api/leave-requests/{id} handler checks the request belongs to the caller or the caller is their manager").
- `nfr_refs`: security NFRs it supports; `component_ids`: where the mitigation lives.

Cover at least: authentication, access to other users' data (IDOR), input validation, and audit of decisions where the requirements imply accountability. Each mitigation must be testable; a test id is assigned to every threat and the security tester must make that test pass.
