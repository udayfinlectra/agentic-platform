"""A19 integration with payment safeguards: checks, planner S7c task, G-INT on G-ARCH, and a build with real git."""

import copy

import pytest

from governance.git_naming import GitRules
from governance.integration_checks import check_integration, is_payment
from governance.urs_checks import failures
from platform_core.gates import GateDecision, RecordingGates, ScriptedGates
from platform_core.runstore import RunStore
from platform_core.scheduler import RunPlan, Scheduler
from platform_core.stages import architecture as arch_stage
from platform_core.stages.build import BuildStage, build_executor, integrate_on_approval
from platform_core.stages.callers import GatewayCaller
from platform_core.stages.plan import PlanStage, check_plan, derive_skeleton
from platform_core.workspace import Workspace
from tests import test_architecture_stage as A
from tests import test_build_stages as B
from tests import test_requirements_stage as R

PAYMENTS = {"id": "COMP-04", "name": "Payment gateway", "kind": "integration", "responsibility": "Card payments via the provider's hosted checkout",
            "module_path": "backend/app/integrations/payments/", "fr_refs": [], "nfr_refs": [], "depends_on": []}
ROOT = PAYMENTS["module_path"]

GOOD = [
    (f"{ROOT}port.py", ("from typing import Protocol\n\n\nclass PaymentGateway(Protocol):\n"
                       "    async def create_checkout(self, amount_minor: int, currency: str, idempotency_key: str) -> str: ...\n")),
    (f"{ROOT}adapter.py", ("import os\n\nimport httpx\n\n\nclass ProviderAdapter:\n    def __init__(self):\n"
                          "        self.key = os.environ['PAYMENTS_SECRET_KEY']\n\n"
                          "    async def create_checkout(self, amount_minor: int, currency: str, idempotency_key: str) -> str:\n"
                          "        async with httpx.AsyncClient() as client:\n"
                          "            r = await client.post(os.environ['PAYMENTS_BASE_URL'] + '/v1/checkout/sessions',\n"
                          "                                  headers={'Idempotency-Key': idempotency_key},\n"
                          "                                  data={'amount': amount_minor, 'currency': currency})\n"
                          "        return r.json()['id']\n")),
    (f"{ROOT}webhooks.py", ("import hashlib\nimport hmac\nimport os\n\n\ndef verify(body: bytes, signature: str) -> bool:\n"
                           "    expected = hmac.new(os.environ['PAYMENTS_WEBHOOK_SECRET'].encode(), body, hashlib.sha256).hexdigest()\n"
                           "    return hmac.compare_digest(expected, signature)\n")),
    ("tests/payment-gateway-contract/test_contract.py", "def test_checkout_against_mock():\n    assert True\n"),
]


def bundle(files):
    return {"files": [{"path": p, "content": c, "purpose": ""} for p, c in files], "notes": []}


def replace(files, path, old, new):
    return [(p, c.replace(old, new) if p == path else c) for p, c in files]


# ---- checks -------------------------------------------------------------------------------

def test_good_payment_integration_passes_every_check():
    results = check_integration(bundle(GOOD), PAYMENTS, payment=True)
    assert [r.id for r in results] == ["I01", "I02", "I03", "I04", "I05", "I06", "PAY01", "PAY02", "PAY03", "PAY04", "PAY05"]
    assert all(r.ok for r in results), failures(results)


@pytest.mark.parametrize("files,check", [
    ([(p, c) for p, c in GOOD if not p.endswith("port.py")], "I01"),
    (GOOD + [("backend/app/leave/pay.py", "import stripe\n")], "I02"),
    (replace(GOOD, f"{ROOT}webhooks.py", "return hmac.compare_digest(expected, signature)", "return expected == signature"), "I03"),
    (replace(GOOD, f"{ROOT}adapter.py", "headers={'Idempotency-Key': idempotency_key},", "headers={},"), "I04"),
    (replace(GOOD, f"{ROOT}adapter.py", "os.environ['PAYMENTS_SECRET_KEY']", "'sk_live_abcdefghijkl'"), "I05"),
    ([(p, c) for p, c in GOOD if not p.startswith("tests/")], "I06"),
    (replace(GOOD, "tests/payment-gateway-contract/test_contract.py", "assert True", "assert 'https://api.stripe.com/v1'"), "I06"),
    (GOOD + [(f"{ROOT}models.py", "card_number: str\n")], "PAY01"),
    (replace(GOOD, f"{ROOT}port.py", "amount_minor: int", "amount: float"), "PAY02"),
    (replace(replace(GOOD, f"{ROOT}port.py", "currency: str, ", ""), f"{ROOT}adapter.py", "currency", "unit"), "PAY03"),
    ([(p, c) for p, c in GOOD if not p.endswith("webhooks.py")], "PAY04"),
])
def test_each_integration_and_payment_check(files, check):
    assert any(f.startswith(check) for f in failures(check_integration(bundle(files), PAYMENTS, payment=True)))


def test_payment_detection():
    assert is_payment(PAYMENTS) and not is_payment({**PAYMENTS, "name": "Email service", "responsibility": "Sends notifications"})


# ---- planner and G-INT -------------------------------------------------------------------

def architecture_with_payments():
    solution = copy.deepcopy(A.SOLUTION)
    solution["components"].append(PAYMENTS)
    deploy = copy.deepcopy(A.DEPLOY)
    deploy["services"][0]["component_ids"].append("COMP-04")
    deploy["services"][0]["env_vars"] += ["PAYMENTS_SECRET_KEY", "PAYMENTS_BASE_URL", "PAYMENTS_WEBHOOK_SECRET"]
    return A.scripted({"solution-architecture": [solution], "deployment-architecture": [deploy]})


async def designed_with_payments():
    script, _ = architecture_with_payments()
    arch, openapi, *_ = await A.stage_with(script).run(A.URS, A.REQ)
    return arch, openapi


async def test_planner_adds_an_integration_task_in_parallel_with_backend():
    arch, _ = await designed_with_payments()
    skeleton = {t["id"]: t for t in derive_skeleton(arch)}
    task = skeleton["int-comp-04"]
    assert task["stage"] == "S7c" and task["agent_id"] == "a19-integration" and task["depends_on"] == []
    assert task["file_scope"] == ["backend/app/integrations/payments/**", "tests/payment-gateway-contract/**"]
    assert "test-comp-04" in skeleton
    refinement = {"tasks": [{"task_id": t, "description": "", "budget_usd": 0.5, "skills": s["allowed_skills"]} for t, s in skeleton.items()],
                  "risks": [], "assumptions": []}
    plan = PlanStage(GatewayCaller(R.gateway_with(lambda c: None))).assemble("r", "enhancement", "feature/pay", 10, list(skeleton.values()),
                                                                             refinement)
    assert all(r.ok for r in check_plan(arch, A.REQ, plan, list(skeleton.values()), refinement))
    assert ("S7c", "G-INTB") in [(s["name"], s["gate"]) for s in plan["stages"]]


async def test_g_arch_requires_provider_approval_for_integrations(tmp_path):
    store = RunStore.create(tmp_path, "run-1")
    store.write_artifact("urs_approved", A.URS)
    store.write_artifact("requirements_approved", A.REQ)
    script, _ = architecture_with_payments()
    reviewer = ScriptedGates({"G-ARCH": [
        GateDecision("approve", reviewer="tl"),  # no providers -> asked again
        GateDecision("approve", reviewer="tl", data={"providers": {"COMP-04": {"provider": "Stripe", "data_shared": "amount, currency, order id",
                                                                               "cost": "1.4 % + 0.25 EUR per payment"}}}),
    ]})
    plan = RunPlan.from_dict({"run_id": "run-1", "work_type": "enhancement", "topic_branch": "feature/pay", "budget_usd": 5,
                              "stages": [{"name": "S4", "gate": "G-ARCH"}], "tasks": [{"id": "architecture", "stage": "S4", "agent_id": "a18-architect"}]})
    gates = RecordingGates(arch_stage.IntegrationApprovalGuard(reviewer, store), store)
    result = await Scheduler(plan, arch_stage.architecture_executor(A.stage_with(script), store), gates, store=store,
                             on_stage_approved=arch_stage.finalize_on_approval(store)).run()
    assert result.status == "completed"
    assert len(reviewer.requests) == 2 and "Still missing: COMP-04.provider" in reviewer.requests[1].summary
    assert "G-INT" in reviewer.requests[0].summary and "You create the provider accounts" in reviewer.requests[0].summary
    assert store.read_artifact("integration_approvals")["providers"]["COMP-04"]["provider"] == "Stripe"
    assert "Stripe" in (store.path / "docs" / "architecture" / "integrations.md").read_text(encoding="utf-8")


# ---- S7c build with real git ----------------------------------------------------------------

async def test_payment_integration_is_built_checked_and_integrated(tmp_path):
    arch, _ = await designed_with_payments()
    store = RunStore.create(tmp_path / "runs", "run-1")
    store.write_artifact("architecture_approved", arch)
    store.write_artifact("requirements_approved", A.REQ)
    ws = Workspace(tmp_path / "repo", tmp_path / "wt", "feature/pay", GitRules.load())
    ws.init_new("Payments")
    skeleton = [t for t in derive_skeleton(arch) if t["id"] == "int-comp-04"]
    plan = RunPlan.from_dict(PlanStage(GatewayCaller(R.gateway_with(lambda c: None))).assemble(
        "run-1", "enhancement", "feature/pay", 10, skeleton,
        {"tasks": [{"task_id": "int-comp-04", "description": "", "budget_usd": 1, "skills": ["adapter"]}], "risks": [], "assumptions": []}))
    float_first = replace(GOOD, f"{ROOT}port.py", "amount_minor: int", "amount: float")
    queue = [bundle(float_first), bundle(GOOD)]
    seen = []

    def script(call):
        seen.append(call.user)
        assert "# Skill: adapter" in call.system and "hosted checkout" in call.system  # A19 role carries the payment rules
        return queue.pop(0)

    stage = BuildStage(GatewayCaller(R.gateway_with(script)), store, ws)
    result = await Scheduler(plan, build_executor(stage), ScriptedGates(), store=store,
                             on_stage_approved=integrate_on_approval(store, ws, plan)).run()
    assert result.status == "completed", result.reason
    assert "PAY02 money type" in seen[1] and "stores money as float" in seen[1]
    assert {f"{ROOT}adapter.py", f"{ROOT}webhooks.py", "tests/payment-gateway-contract/test_contract.py"} <= set(ws.files_on_topic())
    assert B.RULES  # shared fixtures module stays imported
