"""`.env` loading for the command-line entry points, and Langflow sign-in when auto-login is off."""

import httpx
import pytest

from platform_core.envfile import load_env, parse
from platform_core.langflow.client import LangflowClient, LangflowError


def test_parse_handles_quotes_comments_and_blanks():
    text = ('# comment\nANTHROPIC_API_KEY=sk-ant-abc\nEMPTY=\nQUOTED="a b"\nexport X=1\nINLINE=v # note\n'
            "BAD NAME=1\nPATH_LIKE=D:\\GIT\\x\n")
    assert parse(text) == {"ANTHROPIC_API_KEY": "sk-ant-abc", "QUOTED": "a b", "X": "1", "INLINE": "v", "PATH_LIKE": "D:\\GIT\\x"}


def test_load_env_never_overrides_the_shell(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("AGENTIC_T1=from-file\nAGENTIC_T2=from-file\n", encoding="utf-8")
    monkeypatch.setenv("AGENTIC_T1", "from-shell")
    monkeypatch.delenv("AGENTIC_T2", raising=False)
    assert load_env(env) == ["AGENTIC_T2"]
    import os

    assert os.environ["AGENTIC_T1"] == "from-shell" and os.environ["AGENTIC_T2"] == "from-file"
    monkeypatch.delenv("AGENTIC_T2")
    assert load_env(tmp_path / "missing.env") == []


def langflow(handler):
    return httpx.AsyncClient(base_url="http://lf", transport=httpx.MockTransport(handler))


async def test_superuser_login_when_auto_login_is_off(monkeypatch):
    monkeypatch.delenv("LANGFLOW_API_KEY", raising=False)
    monkeypatch.setenv("LANGFLOW_AUTO_LOGIN", "False")
    monkeypatch.setenv("LANGFLOW_SUPERUSER", "admin")
    monkeypatch.setenv("LANGFLOW_SUPERUSER_PASSWORD", "pw-123")
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, req.headers.get("authorization"), req.content.decode()))
        if req.url.path == "/api/v1/login":
            return httpx.Response(200, json={"access_token": "tok"})
        return httpx.Response(200, json=[])

    client = LangflowClient("http://lf", http=langflow(handler))
    await client._request("GET", "/api/v1/flows/")
    assert seen[0][:2] == ("POST", "/api/v1/login") and "username=admin" in seen[0][3]
    assert seen[1][2] == "Bearer tok"


async def test_failed_login_names_the_user_not_the_password(monkeypatch):
    monkeypatch.delenv("LANGFLOW_API_KEY", raising=False)
    monkeypatch.setenv("LANGFLOW_AUTO_LOGIN", "false")
    monkeypatch.setenv("LANGFLOW_SUPERUSER", "admin")
    monkeypatch.setenv("LANGFLOW_SUPERUSER_PASSWORD", "wrong-secret")
    client = LangflowClient("http://lf", http=langflow(lambda req: httpx.Response(401, json={"detail": "bad"})))
    with pytest.raises(LangflowError) as err:
        await client._request("GET", "/api/v1/flows/")
    assert "admin" in str(err.value) and "wrong-secret" not in str(err.value)


async def test_auto_login_stays_the_default(monkeypatch):
    for name in ("LANGFLOW_API_KEY", "LANGFLOW_AUTO_LOGIN", "LANGFLOW_SUPERUSER", "LANGFLOW_SUPERUSER_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    paths = []

    def handler(req):
        paths.append(req.url.path)
        return httpx.Response(200, json={"access_token": "t"} if req.url.path == "/api/v1/auto_login" else [])

    await LangflowClient("http://lf", http=langflow(handler))._request("GET", "/api/v1/flows/")
    assert paths == ["/api/v1/auto_login", "/api/v1/flows/"]


async def test_a_failed_job_is_reported_not_raised(monkeypatch):
    monkeypatch.setenv("LANGFLOW_API_KEY", "k")
    body = {"detail": {"error": "Job failed", "code": "JOB_FAILED", "message": "Job j1 has failed execution.",
                       "error_detail": {"data": {"text": "URS not accepted after 2 attempts (E2).", "sender_name": "Agentic Stage"}}}}
    client = LangflowClient("http://lf", http=langflow(lambda req: httpx.Response(500, json=body)))
    st = await client.wait("j1", until={"suspended"}, timeout=5)
    assert st["status"] == "failed" and st["failed_node"] == "Agentic Stage" and "E2" in st["error"]
    other = LangflowClient("http://lf", http=langflow(lambda req: httpx.Response(500, text="boom")))
    with pytest.raises(LangflowError):
        await other.status("j2")
