"""Tests do not depend on which scanners happen to be installed on the machine.

By default every external tool (tflint, checkov, trivy, k6, act, semgrep, ...) looks "not installed" to the platform,
so results are the same everywhere. A test that wants a tool marks itself with @pytest.mark.tools("k6", ...) and
the command then resolves to the bare name, which the test's fake runner answers.
"""

import pytest

import platform_core.stages.release as release_module
import platform_core.tools as tools_module


def pytest_configure(config):
    config.addinivalue_line("markers", "tools(*names): external tools that should look installed in this test")


@pytest.fixture(autouse=True)
def _hermetic_tools(request, monkeypatch):
    marker = request.node.get_closest_marker("tools")
    present = set(marker.args) if marker else set()
    passthrough = {"git", "docker", "terraform", "python", "gh"}

    def find_tool(exe):
        return exe if exe in present or exe in passthrough else None

    def tool_command(exe):
        return [exe] if exe in present or exe in passthrough else None

    monkeypatch.setattr(tools_module, "find_tool", find_tool)
    monkeypatch.setattr(tools_module, "tool_command", tool_command)
    monkeypatch.setattr(release_module, "find_tool", find_tool)
    monkeypatch.setattr(release_module, "tool_command", tool_command)


@pytest.fixture(autouse=True)
def _restore_environment():
    """Code under test may load the machine's .env into os.environ (platform_core.envfile.load_env); undo it after every
    test, so no test sees another test's (or the machine's) Langflow sign-in or keys."""
    import os

    saved = dict(os.environ)
    yield
    for key in set(os.environ) - set(saved):
        del os.environ[key]
    os.environ.update(saved)
