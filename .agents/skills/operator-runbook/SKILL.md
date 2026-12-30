---
name: operator-runbook
description: >-
  Turn a runbook, checklist, or rollout steps into one verified, resumable shell
  script. Use when the user wants a runbook scripted, or must run privileged or
  production-checkout commands.
---

# operator-runbook

Do all unprivileged preparation yourself. Leave `sudo` and production-checkout
writes to the user.

## 1. Inventory the steps

Take them from the runbook the user names, otherwise from the task. Each becomes
a `step NAME CHECK APPLY VERIFY`. A manual or judgement step becomes a
`confirm_irreversible` or printed instruction, followed by a VERIFY.

Done when every source item maps to a step or is listed as left out, with the
reason.

## 2. Gather facts

Resolve from the target machine: production checkout root
(`git -C <path> rev-parse --show-toplevel`), branch, remote, resume point,
deployment paths, service unit and its type, needed commands.

Done when every constant in the script has an observed value. Ask the user for
any you cannot observe.

## 3. Write the script

Copy [`template.sh`](template.sh) into `$XDG_RUNTIME_DIR/operator-runbooks/`, or
`$(mktemp -d)/operator-runbooks/` if that is unset.
Replace its constants, example steps, and `register_example_steps`.

- CHECK is read-only. APPLY changes state only through `run_mutation`. VERIFY
  proves the result or says why a dry run cannot.
- Phases run in separate subshells: recompute values in each.
- Run Git and other user-scoped commands through `run_as_original_user`, so root
  leaves no root-owned files and the user's credentials load.
- Guard irreversible changes with `confirm_irreversible`.
- Never restart a `oneshot` unit to verify it; it may be a live trading pass.

## 4. Verify

`chmod +x` the script, then run
[`verify-runbook.sh`](verify-runbook.sh) on it, both by absolute path. Run the
dry run only through the verifier: a faulty runbook can mutate the machine.

The sandbox has no network, sockets (D-Bus, systemd, Postgres, tmux), or root,
so a CHECK needing one fails: gather that fact in step 2. If `bwrap` is missing,
stop and tell the user. The dry run cannot prove the `oneshot` guard.

Done when the verifier passes and every `[apply]` shows `[dry-run]` for each
mutation.

## 5. Hand off

Give one command, never a list to copy. Add `--from-step N` only to resume a
known completed prefix.

```text
sudo -- /absolute/path/to/runbook.sh [--from-step N]
```

Tell the user the script deletes itself after a successful run. A failed one
stays for resume until a restart or logout; if it is gone, write it again.

Then list what the dry run did not prove: root-only paths and permissions,
interactive confirmations, external production state.
