# S7c Integration and payments (A19)

Third-party APIs (payments, email, SMS, maps, …) are built by their own agent, **A19 Integration**, in parallel with the backend (S7). The flow never names a vendor: the architecture marks a component `kind: integration`, the person picks the provider at G-ARCH, and the code talks to a port the app owns.

## Where it sits

| Step | What happens | Who decides |
|---|---|---|
| S4 Architecture | A component with `kind: integration` and `module_path: backend/app/integrations/<name>/` | A18 proposes |
| G-ARCH (includes G-INT) | For every integration component the reviewer gives `provider`, `data_shared`, `cost`. Missing → asked again (up to 3 rounds), then sent back for changes. Saved as `integration_approvals` and `docs/architecture/integrations.md` | Person |
| S5 Plan | Task `int-<comp>` in stage **S7c**, agent `a19-integration`, scope `<module_path>**` + `tests/<slug>-contract/**`, no dependency on S7; plus a `test-<comp>` task in S10 | Planner |
| S7c build | Skills `client-from-spec` → `adapter`, `webhooks`, `contract-tests` (first alone, rest in parallel); checks below; commit on `<topic>--int-<comp>` | A19 |
| G-INTB | Review the integration; on approval the branch is merged into the topic branch (A16) | Person |

What agents never do: create provider accounts, accept provider terms, or handle production keys. You create the accounts and put keys in `.env` / the secret store; code reads them by environment variable name only.

## Checks (no LLM) — `governance/integration_checks.py`

| ID | Rule |
|---|---|
| I01 | The component defines a port (Protocol / ABC); the app depends on that, not on the SDK |
| I02 | Provider SDKs are imported only inside the component's module path |
| I03 | Every webhook handler verifies a signature (`hmac.compare_digest`, `construct_event`, …) |
| I04 | Outgoing create/charge calls actually send an idempotency key (header or `idempotency_key=`) |
| I05 | No hard-coded credentials (including `sk_live_…`, `whsec_…`, `rzp_live_…` literals); read from the environment |
| I06 | Contract tests exist and never target a live provider host |

Added when the component is a payment one (name, responsibility or linked FRs mention payment, checkout, charge, refund, billing, …):

| ID | Rule |
|---|---|
| PAY01 | No card number / CVC / PAN / expiry fields anywhere — use the gateway's hosted checkout or tokens (keeps PCI scope to SAQ A) |
| PAY02 | Money is never `float`: integer minor units or `Decimal` |
| PAY03 | Every amount travels with a currency code |
| PAY04 | Payment confirmation comes from signed webhooks (required, not optional) |
| PAY05 | Payment creation sends an idempotency key (required) |

A failed check goes back to A19 with the reasons (max 2 attempts, then E2).

## Switching provider

Change the provider at G-ARCH (or in a later enhancement run): only the adapter under `backend/app/integrations/<name>/` is rebuilt. The port, the rest of the app and the flow stay the same — the same idea as the LLM gateway (`docs/llm-gateway.md`).

## Tests

`tests/test_integration_payments.py`: every check with good and bad code, planner S7c task, G-ARCH asking again until the provider is given, and an S7c build with real git where the first attempt (float money) is rejected and the fixed one is merged.
