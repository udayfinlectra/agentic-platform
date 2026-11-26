# ADR-0009: Security and performance testing stages

- **Status:** Proposed
- **Date:** 2026-11-27
- **Related:** [ADR-0008](ADR-0008-architecture-stage-gates-artifacts.md)

## Decision
- **A20 Security Tester** (stage S14a) and **A21 Performance Tester** (stage S14b) run in parallel after A17 starts the packaged app locally, each on its own Docker Compose instance, and end at **G-SECURITY** and **G-PERF** before **G-LOCAL**.
- Security layers: SAST (bandit, semgrep), secret scan (gitleaks), dependency audit (pip-audit, npm audit), licence check, container image scan (trivy), DAST (OWASP ZAP API scan from `openapi.yaml`), generated authorization and IDOR tests, and a test for every threat in A18's threat model. Critical findings and secrets are never waived; high findings need a reason and an expiry.
- Performance: k6 smoke/load/stress profiles generated from `openapi.yaml` and the acceptance criteria, measured against NFR targets; resource profile via `docker stats`; results compared with `perf-baseline.json` in memory (> 10 % regression fails).
- Requirements must state measurable NFRs; the architecture threat model gives every threat a test ID; A8 runs the static scanners before its LLM review; S13 scans the image; W6 repeats the checks in CI.

## Consequences
- Scanner images (gitleaks, trivy, OWASP ZAP, k6) must be pulled once, with the owner's approval.
- About two more gates per run; a laptop cannot prove production capacity, so G-PERF judges regressions and bottlenecks.
