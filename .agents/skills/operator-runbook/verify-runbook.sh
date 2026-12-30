#!/usr/bin/env bash
set -Eeuo pipefail

if (( $# != 1 )); then
    printf 'Usage: %s RUNBOOK.sh\n' "$0" >&2
    exit 2
fi

RUNBOOK=$1
[[ -f "$RUNBOOK" ]] || { printf 'runbook not found: %s\n' "$RUNBOOK" >&2; exit 2; }
RUNBOOK=$(realpath -- "$RUNBOOK")

if ! bash -n "$RUNBOOK"; then
    printf 'FAIL: bash -n\n' >&2
    exit 1
fi

if command -v shellcheck >/dev/null 2>&1; then
    if ! shellcheck "$RUNBOOK"; then
        printf 'FAIL: shellcheck\n' >&2
        exit 1
    fi
    printf 'PASS: shellcheck\n'
else
    printf 'NOTE: shellcheck is not installed; bash -n is the available static check\n'
fi

if ! grep -Eq '^[[:space:]]*run_mutation[[:space:]]*\(\)' "$RUNBOOK"; then
    printf 'FAIL: run_mutation wrapper is missing\n' >&2
    exit 1
fi

# The scan covers branches the dry run does not execute, such as
# `(( DRY_RUN )) || ...`. The sandbox below covers what the dry run executes.
if ! python3 - "$RUNBOOK" <<'PY'
import re
import sys
from pathlib import Path

lines = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()

function_re = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*\(\s*\)\s*\{")
mutator_re = re.compile(
    r"(?:\b(?:sudo|install|cp|mv|rm|tee|touch|mkdir|chmod|chown|ln|truncate|dd)\b|"
    r"\bsed\s+-i|"
    r"\bsystemctl\s+(?:start|stop|restart|try-restart|enable|disable|kill|reload|daemon-reload)\b|"
    r"\bgit\s+(?:clone|pull|push|fetch|reset|checkout|switch|add|branch|tag|"
    r"commit|merge|rebase|stash|clean)\b|"
    r"\bpsql\b.*\b(?:INSERT|UPDATE|DELETE|ALTER|CREATE|DROP|TRUNCATE|GRANT)\b)",
    re.IGNORECASE,
)


def function_lines(wanted):
    for start, raw in enumerate(lines, 1):
        match = function_re.match(raw.split("#", 1)[0])
        if match and match.group(1) == wanted:
            end = next(
                (n for n in range(start, len(lines) + 1)
                 if lines[n - 1].rstrip() == "}" or (n == start and raw.rstrip().endswith("}"))),
                len(lines),
            )
            return set(range(start, end + 1))
    return set()


wrapper_lines = function_lines("run_mutation")
helper_lines = function_lines("run_as_original_user")
if not wrapper_lines:
    print("FAIL: no run_mutation function found", file=sys.stderr)
    raise SystemExit(1)

failures = []
for number, raw in enumerate(lines, 1):
    code = raw.split("#", 1)[0]
    stripped = code.strip()
    if not stripped or number in wrapper_lines:
        continue
    for redirection in re.finditer(r">\s*>?\s*[\"']?(/[^\s\"';|&)]*)", code):
        if redirection.group(1) != "/dev/null":
            failures.append(f"{number}: absolute redirection runs as root in the real run: {stripped}")
    if re.search(r"\brun_mutation\s+\S+\s+git\b", stripped):
        failures.append(f"{number}: git as root leaves root-owned files; use run_as_original_user: {stripped}")
    if stripped.startswith(("printf ", "echo ")):
        continue
    if re.search(r"(?:^|[;{]\s*)run_mutation(?:\s|$)", stripped):
        continue
    if number in helper_lines and re.search(r"\bsudo\b", code):
        continue
    if mutator_re.search(code):
        failures.append(f"{number}: mutating command outside run_mutation: {stripped}")

if failures:
    print("\n".join(failures), file=sys.stderr)
    raise SystemExit(1)
PY
then
    printf 'FAIL: mutation scan\n' >&2
    exit 1
fi

command -v bwrap >/dev/null 2>&1 || {
    printf 'FAIL: bwrap is required to run the dry run in a read-only sandbox\n' >&2
    exit 1
}
[[ $(uname -m) == x86_64 ]] || { printf 'FAIL: the seccomp filter supports x86_64 only\n' >&2; exit 1; }

SANDBOX=$(mktemp -d "${TMPDIR:-/tmp}/operator-runbook-verify.XXXXXX")
trap 'rm -rf "$SANDBOX"' EXIT
mkdir -p "$SANDBOX/home" "$SANDBOX/work" "$SANDBOX/tmp"

# A read-only bind does not stop connect() to D-Bus, systemd, Postgres, tmux or
# ssh-agent sockets. Deny AF_UNIX sockets and io_uring; kill other syscall ABIs.
python3 -c '
import struct, sys
ARCH, KILL, ALLOW, EPERM = 0xC000003E, 0x80000000, 0x7FFF0000, 0x00050001
program = [
    (0x20, 0, 0, 4), (0x15, 0, 9, ARCH),        # arch is not x86_64: kill
    (0x20, 0, 0, 0), (0x35, 7, 0, 0x40000000),  # x32 ABI: kill
    (0x15, 2, 0, 41), (0x15, 3, 0, 425),        # socket, io_uring_setup
    (0x06, 0, 0, ALLOW),
    (0x20, 0, 0, 16), (0x15, 0, 1, 1),          # socket(AF_UNIX, ...): EPERM
    (0x06, 0, 0, EPERM), (0x06, 0, 0, ALLOW), (0x06, 0, 0, KILL),
]
open(sys.argv[1], "wb").write(b"".join(struct.pack("<HBBI", *op) for op in program))
' "$SANDBOX/seccomp.bpf"

state() {
    find "$SANDBOX/home" "$SANDBOX/work" "$SANDBOX/tmp" -mindepth 1 -printf '%p %s %T@\n' | sort
}
before_state=$(state)

# Read-only root, private /dev and /dev/shm, no network, no host PIDs or IPC,
# no controlling terminal, and a sudo-like reset environment.
if ! bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /dev/shm \
    --bind "$SANDBOX/home" "$SANDBOX/home" --bind "$SANDBOX/tmp" "$SANDBOX/tmp" \
    --unshare-all --new-session --die-with-parent --chdir "$SANDBOX/work" \
    --clearenv --setenv PATH "$PATH" --setenv HOME "$SANDBOX/home" \
    --setenv USER "$(id -un)" --setenv LANG C.UTF-8 --setenv TERM dumb \
    --setenv TMPDIR "$SANDBOX/tmp" --setenv GIT_OPTIONAL_LOCKS 0 \
    --setenv RUNBOOK_LOG_FILE "$SANDBOX/home/runbook.log" \
    --add-seccomp-fd 9 \
    bash "$RUNBOOK" --dry-run 9<"$SANDBOX/seccomp.bpf" </dev/null \
    >"$SANDBOX/stdout" 2>"$SANDBOX/stderr"; then
    cat "$SANDBOX/stdout" >&2 || true
    cat "$SANDBOX/stderr" >&2 || true
    printf 'FAIL: dry run exited nonzero (writes, network, and local sockets are blocked)\n' >&2
    exit 1
fi
cat "$SANDBOX/stdout"

if [[ "$before_state" != "$(state)" ]]; then
    printf 'FAIL: dry run changed files in its sandbox\n' >&2
    diff -u <(printf '%s\n' "$before_state") <(state) >&2 || true
    exit 1
fi

if [[ ! -x "$RUNBOOK" ]]; then
    printf 'FAIL: runbook is not executable, so sudo cannot run it; chmod +x\n' >&2
    exit 1
fi

printf 'PASS: bash -n\n'
printf 'PASS: mutation scan (heuristic; covers branches the dry run skips)\n'
printf 'PASS: dry run completed in a read-only, offline sandbox\n'
