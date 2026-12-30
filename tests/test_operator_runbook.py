import os
import shutil
import socket
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).parents[1]
TEMPLATE = ROOT / ".agents/skills/operator-runbook/template.sh"
VERIFIER = ROOT / ".agents/skills/operator-runbook/verify-runbook.sh"


def run(command, *, env=None, cwd=None, stdin=None):
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        stdin=stdin,
        capture_output=True,
        text=True,
    )


def stub_mutators(tmp_path: Path) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "mutated"
    for name in ("sudo", "systemctl", "install", "cp", "mv", "rm", "tee", "touch"):
        (bin_dir / name).write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' {name!r} >> \"$RUNBOOK_MUTATION_MARKER\"\n"
            "exit 0\n",
            encoding="utf-8",
        )
        (bin_dir / name).chmod(0o755)
    return bin_dir, marker


def test_dry_run_performs_no_mutation_with_stub_commands(tmp_path):
    bin_dir, marker = stub_mutators(tmp_path)
    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env["RUNBOOK_MUTATION_MARKER"] = str(marker)

    result = run(["bash", str(TEMPLATE), "--dry-run"], env=env)

    assert result.returncode == 0, result.stderr
    assert not marker.exists()
    assert "[dry-run]" in result.stdout
    assert "preflight" in result.stdout


def write_fixture(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "fixture.sh"
    path.write_text(
        "#!/usr/bin/env bash\n"
        "set -Eeuo pipefail\n"
        f"source {str(TEMPLATE)!r}\n"
        f"{body}\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def test_check_failure_stops_before_any_apply(tmp_path):
    marker = tmp_path / "applied"
    fixture = write_fixture(
        tmp_path,
        f"""
check_fails() {{ return 1; }}
apply_writes() {{ run_mutation first touch {str(marker)!r}; }}
verify_ok() {{ :; }}
step first check_fails apply_writes verify_ok
runbook_main
""",
    )

    result = run(["bash", str(fixture)])

    assert result.returncode != 0
    assert not marker.exists()
    assert "preconditions failed" in result.stderr


def test_from_step_skips_completed_step(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    fixture = write_fixture(
        tmp_path,
        f"""
check_ok() {{ :; }}
apply_first() {{ run_mutation first touch {str(first)!r}; }}
apply_second() {{ run_mutation second touch {str(second)!r}; }}
verify_ok() {{ :; }}
step first check_ok apply_first verify_ok
step second check_ok apply_second verify_ok
runbook_main "$@"
""",
    )

    env = os.environ.copy()
    env["RUNBOOK_LOG_FILE"] = str(tmp_path / "runbook.log")
    result = run(["bash", str(fixture), "--from-step", "2"], env=env)

    assert result.returncode == 0, result.stderr
    assert not first.exists()
    assert second.exists()
    assert "from step 2" in result.stdout


def test_verifier_rejects_unwrapped_mutation(tmp_path):
    fixture = tmp_path / "unsafe.sh"
    fixture.write_text(
        "#!/usr/bin/env bash\n"
        "run_mutation() { \"$@\"; }\n"
        "check_ok() { :; }\n"
        "apply_step() { rm -f /tmp/operator-runbook-test; }\n"
        "verify_ok() { :; }\n"
        "step one check_ok apply_step verify_ok\n",
        encoding="utf-8",
    )

    result = run(["bash", str(VERIFIER), str(fixture)])

    assert result.returncode != 0
    assert "outside run_mutation" in result.stderr


def test_verifier_rejects_bash_syntax_error(tmp_path):
    fixture = tmp_path / "syntax-error.sh"
    fixture.write_text("#!/usr/bin/env bash\nif true; then\n", encoding="utf-8")

    result = run(["bash", str(VERIFIER), str(fixture)])

    assert result.returncode != 0
    assert "bash -n" in result.stderr


def test_verifier_rejects_nonzero_dry_run(tmp_path):
    fixture = tmp_path / "failed-dry-run.sh"
    fixture.write_text(
        "#!/usr/bin/env bash\n"
        "run_mutation() { :; }\n"
        "exit 3\n",
        encoding="utf-8",
    )

    result = run(["bash", str(VERIFIER), str(fixture)])

    assert result.returncode != 0
    assert "dry run exited nonzero" in result.stderr


def test_template_passes_verifier():
    result = run(["bash", str(VERIFIER), str(TEMPLATE)])

    assert result.returncode == 0, result.stderr
    assert "PASS" in result.stdout


needs_bwrap = pytest.mark.skipif(shutil.which("bwrap") is None, reason="bwrap unavailable")


def runbook_from_template(tmp_path: Path, steps: str, name: str = "runbook") -> Path:
    lines = TEMPLATE.read_text(encoding="utf-8").splitlines()
    main_guard = lines.index('if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then')
    path = tmp_path / f"{name}.sh"
    path.write_text(
        "\n".join(lines[:main_guard])
        + f"\n{steps}\nregister_steps\nrunbook_main \"$@\"\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


@needs_bwrap
@pytest.mark.parametrize(
    "check",
    [
        "python3 -c \"open('{target}', 'w')\"",
        "X=/usr/bin/to; \"${{X}}uch\" '{target}'",
        "T='{target}'; eval 'ec''ho x > \"$T\"'",
        "T='{target}' bash -c 'exec 3>\"$T\"'",
        "v=$(python3 - <<'PY'\nopen('{target}', 'w')\nPY\n)",
    ],
)
def test_verifier_sandbox_blocks_dynamic_writes(tmp_path, check):
    target = tmp_path / "pwned"
    runbook = runbook_from_template(
        tmp_path,
        "check_x() {\n" + check.format(target=target) + "\n}\n"
        "apply_x() { :; }\nverify_x() { :; }\n"
        "register_steps() { step x check_x apply_x verify_x; }",
    )

    result = run(["bash", str(VERIFIER), str(runbook)])

    assert not target.exists()
    assert result.returncode != 0
    assert "dry run exited nonzero" in result.stderr


@needs_bwrap
def test_verifier_sandbox_blocks_unix_sockets(tmp_path):
    sock_path = tmp_path / "s.sock"
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(sock_path))
    server.listen()
    runbook = runbook_from_template(
        tmp_path,
        "check_x() { python3 -c 'import socket,sys; "
        f"socket.socket(socket.AF_UNIX).connect(\"{sock_path}\")'; }}\n"
        "apply_x() { :; }\nverify_x() { :; }\n"
        "register_steps() { step x check_x apply_x verify_x; }",
    )

    result = run(["bash", str(VERIFIER), str(runbook)])

    server.settimeout(0.2)
    with pytest.raises(socket.timeout):
        server.accept()
    server.close()
    assert result.returncode != 0


@pytest.mark.parametrize(
    "apply",
    [
        "(( DRY_RUN )) ||\n    printf x > /etc/operator-runbook-test",
        "printf x > /tmp/predictable-root-path",
        "run_mutation pull git -C /srv/repo pull",
    ],
)
def test_verifier_scan_rejects_root_hazards(tmp_path, apply):
    runbook = runbook_from_template(
        tmp_path,
        "check_x() { :; }\n"
        f"apply_x() {{ {apply}; }}\n"
        "verify_x() { :; }\n"
        "register_steps() { step x check_x apply_x verify_x; }",
    )

    result = run(["bash", str(VERIFIER), str(runbook)])

    assert result.returncode != 0
    assert "mutation scan" in result.stderr


def test_check_failure_midway_fails_despite_later_success(tmp_path):
    marker = tmp_path / "applied"
    fixture = write_fixture(
        tmp_path,
        f"""
check_x() {{ false; true; }}
apply_x() {{ run_mutation x touch {str(marker)!r}; }}
verify_x() {{ :; }}
step x check_x apply_x verify_x
runbook_main
""",
    )

    result = run(["bash", str(fixture)])

    assert result.returncode != 0
    assert not marker.exists()
    assert "preconditions failed" in result.stderr


def test_from_step_verifies_completed_prefix(tmp_path):
    second = tmp_path / "second"
    fixture = write_fixture(
        tmp_path,
        f"""
check_ok() {{ :; }}
apply_noop() {{ :; }}
verify_missing() {{ [[ -e {str(tmp_path / 'first')!r} ]]; }}
apply_second() {{ run_mutation second touch {str(second)!r}; }}
verify_ok() {{ :; }}
step first check_ok apply_noop verify_missing
step second check_ok apply_second verify_ok
runbook_main "$@"
""",
    )

    result = run(["bash", str(fixture), "--from-step", "2"])

    assert result.returncode != 0
    assert not second.exists()
    assert "step 1" in result.stderr


def test_dry_run_confirmation_does_not_need_tty(tmp_path):
    fixture = write_fixture(
        tmp_path,
        """
check_ok() { :; }
apply_x() { confirm_irreversible "Drop it?" && run_mutation x true; }
verify_ok() { :; }
step x check_ok apply_x verify_ok
runbook_main --dry-run
""",
    )

    result = run(["bash", str(fixture)], stdin=subprocess.DEVNULL)

    assert result.returncode == 0, result.stderr
    assert "Drop it?" in result.stdout


@pytest.mark.parametrize("verb", ["restart", "try-restart", "stop"])
def test_refuses_to_interrupt_oneshot_unit(tmp_path, verb):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "interrupted"
    (bin_dir / "systemctl").write_text(
        "#!/bin/sh\n"
        'case "$1" in show) echo oneshot ;; *) touch "$MARKER" ;; esac\n',
        encoding="utf-8",
    )
    (bin_dir / "systemctl").chmod(0o755)
    fixture = write_fixture(
        tmp_path,
        f"run_mutation unit systemctl --no-block {verb} -- trading-pass.service",
    )
    env = os.environ | {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "MARKER": str(marker),
        "RUNBOOK_LOG_FILE": str(tmp_path / "log"),
    }

    result = run(["bash", str(fixture)], env=env)

    assert result.returncode != 0
    assert not marker.exists()
    assert "oneshot" in result.stderr


@needs_bwrap
def test_run_as_original_user_preserves_arguments_as_root(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "sudo").write_text(
        '#!/bin/bash\nwhile [[ $1 != bash ]]; do shift; done\nexec "$@"\n',
        encoding="utf-8",
    )
    (bin_dir / "sudo").chmod(0o755)
    fixture = write_fixture(
        tmp_path,
        "run_as_original_user printf '<%s>' 'a b' 'c;d' '$(id)'",
    )

    result = run(
        [
            "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--unshare-all", "--uid", "0", "--die-with-parent",
            "--setenv", "PATH", f"{bin_dir}:{os.environ['PATH']}",
            "--setenv", "SUDO_USER", "nobody", "--setenv", "HOME", str(tmp_path),
            "bash", str(fixture),
        ],
        stdin=subprocess.DEVNULL,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.endswith("<a b><c;d><$(id)>")


@needs_bwrap
def test_verifier_passes_read_only_checks_of_real_paths(tmp_path):
    runbook = runbook_from_template(
        tmp_path,
        f"check_x() {{ git -C {str(ROOT)!r} rev-parse --show-toplevel >/dev/null; [[ -d / ]]; }}\n"
        "apply_x() { run_mutation x run_as_original_user git -C /srv/repo fetch; }\n"
        "verify_x() { :; }\n"
        "register_steps() { step x check_x apply_x verify_x; }",
    )

    result = run(["bash", str(VERIFIER), str(runbook)])

    assert result.returncode == 0, result.stderr


@needs_bwrap
def test_verifier_rejects_non_executable_runbook(tmp_path):
    runbook = runbook_from_template(
        tmp_path,
        "check_x() { :; }\napply_x() { :; }\nverify_x() { :; }\n"
        "register_steps() { step x check_x apply_x verify_x; }",
    )
    runbook.chmod(0o644)

    result = run(["bash", str(VERIFIER), str(runbook)])

    assert result.returncode != 0
    assert "not executable" in result.stderr


@pytest.mark.parametrize(
    ("folder", "args", "apply", "kept"),
    [
        ("operator-runbooks", [], ":", False),
        ("operator-runbooks", ["--dry-run"], ":", True),
        ("operator-runbooks", [], "false", True),
        ("scripts", [], ":", True),
    ],
)
def test_script_removes_itself_only_after_a_successful_throwaway_run(
    tmp_path, folder, args, apply, kept
):
    directory = tmp_path / folder
    directory.mkdir()
    fixture = write_fixture(
        directory,
        f"""
check_ok() {{ :; }}
apply_x() {{ {apply}; }}
verify_ok() {{ :; }}
step x check_ok apply_x verify_ok
runbook_main "$@"
""",
    )
    env = os.environ | {"RUNBOOK_LOG_FILE": str(tmp_path / "runbook.log")}

    run(["bash", str(fixture), *args], env=env)

    assert fixture.exists() is kept
