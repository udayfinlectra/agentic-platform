"""Generate the S4 architecture contracts (LLM-facing parts and the final contract). Run once; output is committed."""

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "contracts"
S = {"type": "string"}
LS = {"type": "array", "items": S}


def obj(props, required=None):
    return {"type": "object", "additionalProperties": False, "required": required or list(props), "properties": props}


def arr(item):
    return {"type": "array", "items": item}


component = obj({"id": S, "name": S, "kind": {"enum": ["backend", "frontend", "middleware", "worker", "integration"]},
                 "responsibility": S, "module_path": S, "fr_refs": LS, "nfr_refs": LS, "depends_on": LS})
decision = obj({"title": S, "decision": S, "rationale": S})
nfr_map = obj({"nfr_id": S, "approach": S, "component_ids": LS})
field_ = obj({"name": S, "type": {"enum": ["string", "text", "integer", "decimal", "boolean", "date", "datetime", "enum", "uuid",
                                           "foreign_key"]},
              "nullable": {"type": "boolean"}, "primary_key": {"type": "boolean"}, "references": S})
entity = obj({"name": S, "table": S, "fields": arr(field_)})
endpoint = obj({"method": {"enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]}, "path": S, "summary": S, "component_id": S,
                "need_refs": LS, "fr_refs": LS, "request_fields": LS, "response_fields": LS,
                "auth": {"enum": ["public", "user", "role"]}})
threat = obj({"stride": {"enum": ["spoofing", "tampering", "repudiation", "information_disclosure", "denial_of_service",
                                  "elevation_of_privilege"]},
              "asset": S, "threat": S, "mitigation": S, "nfr_refs": LS, "component_ids": LS})
service = obj({"name": S, "image": S, "build_context": S, "ports": LS, "depends_on": LS, "env_vars": LS, "component_ids": LS})

llm = {
    "arch_solution": obj({"components": arr(component), "decisions": arr(decision), "nfr_mapping": arr(nfr_map)}),
    "arch_data": obj({"entities": arr(entity)}),
    "arch_api": obj({"endpoints": arr(endpoint)}),
    "arch_security": obj({"threats": arr(threat)}),
    "arch_deployment": obj({"services": arr(service), "volumes": LS}),
}
for name, schema in llm.items():
    (OUT / f"{name}.schema.json").write_text(json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": name,
                                                          **schema}, indent=2) + "\n", encoding="utf-8")


def with_id(item_schema, pattern, extra=None):
    s = json.loads(json.dumps(item_schema))
    s["properties"] = {"id": {"type": "string", "pattern": pattern}, **s["properties"], **(extra or {})}
    s["required"] = list(s["properties"])
    return s


final = obj({
    "work_id": {"type": "string", "minLength": 1},
    "requirements_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
    "stack": {"type": "object"},
    "components": arr(with_id({**component, "properties": {k: v for k, v in component["properties"].items() if k != "id"}},
                              "^COMP-[0-9]{2}$")),
    "data_model": arr(entity),
    "endpoints": arr(with_id(endpoint, "^EP-[0-9]{3}$")),
    "threats": arr(with_id(threat, "^THR-[0-9]{3}$", {"test_id": {"type": "string", "pattern": "^SEC-TEST-[0-9]{3}$"}})),
    "deployment": obj({"services": arr(service), "volumes": LS}),
    "decisions": arr(with_id(decision, "^ADR-[0-9]{2}$")),
    "nfr_mapping": arr(nfr_map),
})
(OUT / "architecture.schema.json").write_text(json.dumps({"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "architecture",
                                                          "title": "Architecture (stage S4 output, reviewed at G-ARCH)", **final},
                                                         indent=2) + "\n", encoding="utf-8")
print("written")
