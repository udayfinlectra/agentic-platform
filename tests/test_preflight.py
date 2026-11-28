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
        "docker info --format {{.OSType}}": (0, "linux"),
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


def test_local_deployment_prerequisites_become_required_with_release():
    env = {"ANTHROPIC_API_KEY": "x"}
    ok = by_name(Preflight(runner=runner_with(), get=lambda url: 200, env=env, release=True, path_exists=lambda p: True).run())
    for name in ("terraform", "docker linux mode", "docker endpoint", "docker provider", "terraform state dir"):
        assert ok[name].ok and ok[name].group == "deploy", name
    assert ok["terraform"].required and ok["docker endpoint"].required and not ok["docker provider"].required

    def windows_mode(cmd):
        return (0, "windows") if cmd[-1] == "{{.OSType}}" else runner_with()(cmd)

    bad = by_name(Preflight(runner=windows_mode, get=lambda url: 0, env=env, release=True, path_exists=lambda p: False).run())
    assert not bad["docker linux mode"].ok and "Switch to Linux containers" in bad["docker linux mode"].fix
    assert not bad["docker provider"].ok and "plugin_cache_dir" in bad["docker provider"].fix
    if __import__("sys").platform == "win32":
        assert not bad["docker endpoint"].ok and "docker_engine" in bad["docker endpoint"].detail
    assert not passed(list(bad.values()))
    with_host = by_name(Preflight(runner=runner_with(), get=lambda url: 200, env={**env, "DOCKER_HOST": "tcp://127.0.0.1:2375"},
                                  release=True, path_exists=lambda p: False).run())
    assert with_host["docker endpoint"].ok and "DOCKER_HOST" in with_host["docker endpoint"].detail
    down = by_name(Preflight(runner=runner_with(failing=("docker info",)), get=lambda url: 200, env=env, release=True).run())
    assert down["docker linux mode"].fix == "Start Docker Desktop"


def test_old_terraform_fails_the_version_check():
    def old(cmd):
        return (0, "Terraform v1.5.7") if cmd[0] == "terraform" else runner_with()(cmd)
    tf = by_name(Preflight(runner=old, get=lambda url: 200, env={"ANTHROPIC_API_KEY": "x"}, release=True).run())["terraform"]
    assert not tf.ok and "1.9 or later" in tf.fix
