---
name: operator-runbook
description: >-
  Build and verify one resumable shell runbook when the user must run
  privileged or production-checkout steps, or when a rollout or verification
  checklist needs to become a script instead of copy-pasted commands.
---

# operator-runbook

Use the bundled `template.sh` as the runbook library and example. The agent
does all unprivileged preparation and verification. The agent never runs
`sudo`, never writes to a production checkout, and never claims that a dry run
proved root-only behaviour.

Track this checklist and finish each item before the next:

```text
- [ ] 1. Gather machine facts and resolve absolute paths
- [ ] 2. Write the runbook from template.sh
- [ ] 3. Run verify-runbook.sh (static gate plus sandboxed dry run)
- [ ] 4. Inspect every check, apply, and verify result
- [ ] 5. Hand over one absolute-path command and state dry-run limits
```

## 1. Gather facts

Resolve facts from the target machine before writing commands:

- production checkout root, confirmed with `git -C <path> rev-parse --show-toplevel`
- current branch, remote, and the intended resume point
- absolute deployment paths and service unit name
- commands available on `PATH` and the original user behind `sudo`
- whether a unit is `oneshot`; a live trading pass is never restarted as a
  side effect of verification

Record facts in the script's absolute constants. Do not derive the production
root from `BASH_SOURCE` or from the script directory.

## 2. Write the runbook

Copy `template.sh` to an absolute path in the working checkout, then replace
its example constants and steps. Keep every step in the `step NAME CHECK APPLY
VERIFY` shape:

1. `CHECK` is read-only and runs during the dry run.
2. `APPLY` performs changes only through `run_mutation`.
3. `VERIFY` proves the result, or reports why the dry run cannot prove it.

Each phase runs in a subshell with `set -e`, so the first failing command
fails the phase, and variables set in one phase do not reach the next.
Recompute values in each phase. All selected checks run before the first
apply. `--from-step N` first runs the VERIFY of steps 1 to N-1 and stops if
one fails, so a resume never skips an incomplete step. Keep pagers disabled. Use
`run_as_original_user` for Git or other user-scoped commands so a root shell
loads the original user's login environment and credentials without printing
secrets. Use `confirm_irreversible` for irreversible changes. The wrapper
logs step names as the original user, not command arguments or command output.
In the real run, `run_mutation` refuses to stop, kill, or restart a `oneshot`
unit. The dry run cannot prove that guard because it has no D-Bus access.

## 3. Verify

Run `bash /absolute/path/to/verify-runbook.sh /absolute/path/to/runbook.sh`.
Do not run `runbook.sh --dry-run` directly: a runbook that ignores
`--dry-run` or mutates in a CHECK would change the machine. The verifier:

- runs `bash -n` and `shellcheck` when installed
- scans for mutating commands outside `run_mutation`, absolute redirections,
  and `run_mutation NAME git` without `run_as_original_user`; this scan is a
  heuristic and the only guard for branches the dry run does not execute
- runs the dry run under `bwrap` with a read-only root, no network, no Unix
  sockets (no D-Bus, systemd, Postgres, or tmux), and a reset environment

A CHECK that needs the network, a socket, or a root-only file fails in the
sandbox. Gather that fact during step 1 instead. If `bwrap` is missing, stop
and tell the user.

## 4. Inspect

Read every `[check]`, `[apply]`, and `[verify]` line in the verifier output.
Every apply must show `[dry-run]` for each mutation.

## 5. Handoff

Only after the verifier passes, give the user exactly
one command with the runbook's absolute path. Use `--from-step N` only when
resuming a known completed prefix:

```text
sudo -- /absolute/path/to/runbook.sh [--from-step N]
```

After that command, provide a plain list of what the dry run could not verify:
root-only paths and permissions, interactive confirmations, and external
production state. Do not give the user a list of individual commands to copy.
