from platform_core.preflight import Preflight, passed


def runner_with(failing=()):
    outputs = {
        "git --version": (0, "git version 2.56.1"),
        "git config user.name": (0, "dev"),
        "git config user.email": (0, "dev@example.com"),
        "gh auth status": (0, "Logged in"),
        "docker info --format {{.ServerVersion}}": (0, "29.9.3"),
        "docker compose version --short": (0, "5.7.1"),
        "terraform -version": (0, "Terraform v1.17.2\non windows_amd64"),
    }

    def run(cmd):
        key = " ".join(cmd)
        if any(key.startswith(f) for f in failing):
            return 1, f"{cmd[0]} failed"
        return outputs.get(key, (127, "unknown"))

    return run


def by_name(results):
    return {r.name: r for r in results}


def test_all_green_with_keys_and_langflow():
    pf = Preflight(runner=runner_with(), get=lambda url: 200, env={"ANTHROPIC_API_KEY": "x"})
    results = by_name(pf.run())
    assert results["docker"].detail == "engine 29.9.3" and results["terraform"].detail == "Terraform v1.17.2"
    assert results["llm-keys"].ok and results["langflow"].ok
    assert passed(list(results.values())) == results["packages"].ok  # packages depends on the real .venv


def test_missing_key_fails_online_but_not_offline():
    online = by_name(Preflight(runner=runner_with(), get=lambda url: 200, env={}).run())
    assert not online["llm-keys"].ok and online["llm-keys"].required and "ANTHROPIC_API_KEY" in online["llm-keys"].detail
    offline = by_name(Preflight(runner=runner_with(), get=lambda url: 0, env={}, offline=True).run())
    assert not offline["llm-keys"].required and not offline["langflow"].required


def test_docker_down_is_a_required_failure_with_a_fix():
    results = by_name(Preflight(runner=runner_with(failing=("docker info",)), get=lambda url: 200,
                                env={"ANTHROPIC_API_KEY": "x"}).run())
    docker = results["docker"]
    assert not docker.ok and docker.required and "Docker Desktop" in docker.fix
    assert not passed(list(results.values()))


def test_terraform_missing_is_only_a_warning():
    results = by_name(Preflight(runner=runner_with(failing=("terraform",)), get=lambda url: 200,
                                env={"ANTHROPIC_API_KEY": "x"}).run())
    assert not results["terraform"].ok and not results["terraform"].required


def test_key_values_never_appear_in_details():
    results = Preflight(runner=runner_with(), get=lambda url: 200, env={"ANTHROPIC_API_KEY": "sk-secret-value"}).run()
    assert all("sk-secret-value" not in r.detail for r in results)
