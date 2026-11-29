# Skill: test-authoring

Write pytest tests for the component in your file scope. For each acceptance criterion of the component's requirements write at least one test named `test_<ac_id_lowercase>_<short_name>` (e.g. `test_ac_001_submit_request`) following its Given / When / Then, using `httpx.AsyncClient` with `httpx.ASGITransport` against the application named in `app_entry` (`from <app_entry.module> import <app_entry.object>`, never another path) for backend components, or checking the served HTML and `api.js` calls for frontend components. Add the security test named in the threat model when a threat lists this component (`test_sec_test_001_...`).

Keep the tests compact so they fit in one answer: put shared setup in fixtures, use `pytest.mark.parametrize` for cases that differ only in their data, and do not repeat the same assertions in several tests.
