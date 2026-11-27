"""Integration (I01–I06) and payment (PAY01–PAY05) checks for S7c output (blueprint §8.1). No LLM.

I01 port          the component defines a port (Protocol/ABC) the app depends on
I02 SDK boundary  provider SDKs / hosts are used only inside the component's module path
I03 webhooks      every webhook handler verifies a signature (hmac.compare_digest or the SDK's construct_event)
I04 idempotency   outgoing create/charge calls send an idempotency key
I05 secrets       credentials come from environment variables by name
I06 mock tests    contract tests exist and never target a live provider host

PAY01 no card data      no card number / CVC / PAN / expiry fields stored, modelled or logged (keeps PCI scope minimal)
PAY02 money type        amounts are integers in minor units or Decimal, never float
PAY03 currency          every amount travels with a currency code
PAY04 signed webhooks   a payment component must handle webhooks and verify their signatures (same as I03, but required)
PAY05 idempotent charge payment creation sends an idempotency key (same as I04, but required)
"""

from __future__ import annotations

import re
from typing import Any

from .urs_checks import CheckResult

SDK_IMPORTS = re.compile(r"^\s*(?:import|from)\s+(stripe|razorpay|paypalrestsdk|adyen|braintree|square|mollie|twilio|sendgrid)\b", re.MULTILINE)
LIVE_HOSTS = re.compile(r"https://(api\.stripe\.com|api\.razorpay\.com|api-m\.paypal\.com|checkout-live\.adyen\.com|api\.sendgrid\.com)")
CARD_FIELDS = re.compile(r"\b(card_?number|cardnumber|\bpan\b|cvc|cvv|cvv2|card_?expiry|exp_?month|exp_?year|security_?code)\b", re.IGNORECASE)
FLOAT_MONEY = re.compile(r"\b(amount|price|total|fee|balance|subtotal)\w*\s*(?::\s*float\b|=\s*Column\(\s*Float|:\s*Mapped\[\s*float)", re.IGNORECASE)
MONEY_FIELD = re.compile(r"\b(amount|price|total|fee|subtotal)\w*\s*[:=]", re.IGNORECASE)


def _r(cid: str, name: str, problems: list[str]) -> CheckResult:
    return CheckResult(cid, name, not problems, tuple(problems))


def _code(files: list[dict[str, str]], suffix=(".py",)) -> list[dict[str, str]]:
    return [f for f in files if f["path"].endswith(suffix)]


def _signature_verified(text: str) -> bool:
    return bool(re.search(r"hmac\.compare_digest|construct_event|verify_webhook_signature|verify_signature|utility\.verify", text))


def is_payment(component: dict[str, Any], requirements: list[dict[str, Any]] | None = None) -> bool:
    text = f"{component['name']} {component['responsibility']} " + " ".join(r.get("statement", "") for r in requirements or [])
    return bool(re.search(r"\b(payment|checkout|charge|refund|invoice|billing|subscription|stripe|razorpay|paypal|adyen)\b", text, re.IGNORECASE))


def check_integration(bundle: dict[str, Any], component: dict[str, Any], all_files_on_topic: list[str] | None = None,
                      payment: bool = False) -> list[CheckResult]:
    files = bundle["files"]
    py = _code(files)
    root = component["module_path"]
    tests = [f for f in py if f["path"].startswith("tests/") or "/tests/" in f["path"] or f["path"].split("/")[-1].startswith("test_")]
    src = [f for f in py if f not in tests]
    src_text = "\n".join(f["content"] for f in src)

    results = [_r("I01", "port", [] if re.search(r"class \w+\((typing\.)?Protocol\)|class \w+\(ABC\)|class \w+\(abc\.ABC\)", src_text)
                  else [f"{component['id']} defines no port (Protocol or ABC) for the app to depend on"])]
    results.append(_r("I02", "SDK boundary", [f"{f['path']} uses a provider SDK outside {root}" for f in src
                                             if SDK_IMPORTS.search(f["content"]) and not f["path"].startswith(root)]))
    webhook_files = [f for f in src if re.search(r"webhook", f["path"] + f["content"], re.IGNORECASE)]
    results.append(_r("I03", "webhooks", [f"{f['path']} handles webhooks without verifying a signature" for f in webhook_files
                                         if not _signature_verified(f["content"])]))
    creates = re.search(r"\.(create|charge|capture|post)\(|client\.post\(|httpx\.post\(|requests\.post\(", src_text)
    idem = re.search(r"Idempotency-Key|idempotency_key\s*=", src_text, re.IGNORECASE)  # actually sent, not just a parameter name
    results.append(_r("I04", "idempotency", ["outgoing create/charge calls send no idempotency key"] if creates and not idem else []))
    hard = (re.search(r"(?i)(api_key|key|secret|token|password)\s*=\s*['\"][^'\"\s]{8,}['\"]", src_text)
            or re.search(r"['\"](?:sk|rk|pk)_(?:live|test)_\w{8,}|['\"]whsec_\w{8,}|['\"]rzp_(?:live|test)_\w{6,}", src_text))
    env = re.search(r"os\.environ|os\.getenv|settings\.", src_text)
    results.append(_r("I05", "secrets", (["a credential is hard-coded"] if hard else []) + ([] if env else ["credentials are not read from the environment"])))
    problems = [] if tests else ["no contract tests for the integration"]
    problems += [f"{f['path']} targets a live provider host" for f in tests if LIVE_HOSTS.search(f["content"])]
    results.append(_r("I06", "mock tests", problems))

    if payment:
        results.append(_r("PAY01", "no card data", [f"{f['path']} handles card data ({m.group(0)}); use the gateway's hosted checkout or tokens"
                                                   for f in files for m in [CARD_FIELDS.search(f["content"])] if m]))
        results.append(_r("PAY02", "money type", [f"{f['path']} stores money as float" for f in files if FLOAT_MONEY.search(f["content"])]))
        has_money = bool(MONEY_FIELD.search(src_text))
        results.append(_r("PAY03", "currency", ["amounts appear without a currency code"] if has_money and not re.search(r"currency", src_text, re.IGNORECASE) else []))
        results.append(_r("PAY04", "signed webhooks", [] if webhook_files and all(_signature_verified(f["content"]) for f in webhook_files)
                          else ["payment confirmation must come from signed webhooks"]))
        results.append(_r("PAY05", "idempotent charge", [] if idem else ["payment creation sends no idempotency key"]))
    return results
