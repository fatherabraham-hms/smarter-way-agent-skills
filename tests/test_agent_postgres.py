import json
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).parents[1]
CLI = ROOT / ".agents/skills/agent-postgres/bin/agent-postgres"


FAKE_PODMAN = r'''#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
state = Path(os.environ["FAKE_PODMAN_STATE"])
state.mkdir(parents=True, exist_ok=True)
with (state / "calls.jsonl").open("a", encoding="utf-8") as calls:
    calls.write(json.dumps(args) + "\n")

def marker(name):
    return state / name

if args[:3] == ["system", "connection", "list"]:
    print("[]")
elif args[:2] == ["network", "inspect"]:
    if marker("network").exists():
        if "--format" in args:
            print(marker("network").read_text(encoding="utf-8") or "agent-postgres")
        raise SystemExit(0)
    raise SystemExit(1)
elif args[:2] == ["network", "create"]:
    marker("network").touch()
elif args[:2] == ["network", "rm"]:
    marker("network").unlink(missing_ok=True)
elif args[:1] == ["inspect"]:
    if marker("container").exists():
        if "--format" in args:
            print(marker("container").read_text(encoding="utf-8") or "agent-postgres")
        raise SystemExit(0)
    raise SystemExit(1)
elif args[:1] == ["run"]:
    marker("container").touch()
    print("container-id")
elif args[:1] == ["exec"]:
    pass
elif args[:1] == ["port"]:
    print(os.environ.get("FAKE_PODMAN_PORT", "127.0.0.1:49152"))
elif args[:1] == ["rm"]:
    marker("container").unlink(missing_ok=True)
elif args[:1] == ["info"]:
    pass
else:
    print("unexpected fake Podman arguments: " + repr(args), file=sys.stderr)
    raise SystemExit(2)
'''


def setup(tmp_path: Path) -> tuple[dict[str, str], Path]:
    bindir = tmp_path / "bin"
    bindir.mkdir()
    executable = bindir / "podman"
    executable.write_text(FAKE_PODMAN, encoding="utf-8")
    executable.chmod(0o755)
    project = tmp_path / "project"
    project.mkdir()
    state = tmp_path / "fake-state"
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    env = os.environ.copy()
    env.update(
        PATH=f"{bindir}:{env['PATH']}",
        XDG_RUNTIME_DIR=str(runtime),
        FAKE_PODMAN_STATE=str(state),
    )
    return env, project


def run(env: dict[str, str], cwd: Path, command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CLI), command],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


def calls(env: dict[str, str]) -> list[list[str]]:
    path = Path(env["FAKE_PODMAN_STATE"]) / "calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_up_uses_podman_loopback_port_and_private_secret_mount(tmp_path):
    env, project = setup(tmp_path)

    result = run(env, project, "up")

    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("postgresql://agent:")
    assert result.stdout.endswith("@127.0.0.1:49152/agent\n")
    commands = calls(env)
    create_network = next(call for call in commands if call[:2] == ["network", "create"])
    run_container = next(call for call in commands if call[:1] == ["run"])
    assert "--internal" in create_network
    assert "--publish" in run_container
    assert run_container[run_container.index("--publish") + 1] == "127.0.0.1::5432/tcp"
    mount = run_container[run_container.index("--mount") + 1]
    assert "dst=/run/secrets/postgres-password,readonly" in mount
    assert not any("POSTGRES_PASSWORD=" in arg for arg in run_container)

    secret = next((tmp_path / "runtime/agent-postgres").glob("*/password"))
    assert secret.stat().st_mode & 0o777 == 0o600
    assert secret.read_text(encoding="ascii").strip() in result.stdout


def test_up_again_reuses_url_and_down_removes_only_owned_resources(tmp_path):
    env, project = setup(tmp_path)
    first = run(env, project, "up")
    second = run(env, project, "up")
    assert first.returncode == second.returncode == 0
    assert first.stdout == second.stdout
    assert sum(call[:1] == ["run"] for call in calls(env)) == 1

    stopped = run(env, project, "down")
    assert stopped.returncode == 0, stopped.stderr
    assert not (Path(env["FAKE_PODMAN_STATE"]) / "container").exists()
    assert not (Path(env["FAKE_PODMAN_STATE"]) / "network").exists()
    assert not list((tmp_path / "runtime/agent-postgres").glob("*/password"))


def test_up_rejects_non_loopback_publication_and_cleans_up(tmp_path):
    env, project = setup(tmp_path)
    env["FAKE_PODMAN_PORT"] = "0.0.0.0:49152"

    result = run(env, project, "up")

    assert result.returncode != 0
    assert "not bound only to IPv4 loopback" in result.stderr
    assert not (Path(env["FAKE_PODMAN_STATE"]) / "container").exists()
    assert not (Path(env["FAKE_PODMAN_STATE"]) / "network").exists()


def test_remote_podman_connection_is_refused(tmp_path):
    env, project = setup(tmp_path)
    env["CONTAINER_HOST"] = "ssh://host.example/run/user/1000/podman/podman.sock"

    result = run(env, project, "up")

    assert result.returncode != 0
    assert "local container engine is required" in result.stderr
    assert not any(call[:2] == ["network", "create"] for call in calls(env))


def test_down_refuses_to_remove_unowned_container(tmp_path):
    env, project = setup(tmp_path)
    marker = Path(env["FAKE_PODMAN_STATE"]) / "container"
    marker.parent.mkdir(parents=True)
    marker.write_text("another-owner", encoding="utf-8")

    result = run(env, project, "down")

    assert result.returncode != 0
    assert "Refusing to remove unowned container" in result.stderr
    assert marker.read_text(encoding="utf-8") == "another-owner"
    assert not any(call[:1] == ["rm"] for call in calls(env))
