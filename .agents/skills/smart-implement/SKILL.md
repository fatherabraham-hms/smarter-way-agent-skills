---
name: smart-implement
description: "Implement a piece of work based on a spec or set of tickets, then review with /compr-code-review."
disable-model-invocation: true
---

Implement the user's spec or tickets.

Read [work classification and model routing](../smart-chief-of-staff/references/work-policy.md). Use the caller's decision card. If none exists, classify redacted metadata with `work_policy.py` before editing and set `plan.present` to `false` when no plan exists. Continue implementation only when required human gates are approved. If new security or architecture risk appears, stop before implementing that change, update the policy facts, and wait for the human decision. Use a worker model for bounded implementation, tests, and documentation. Record the model identifier and routing reason in the handoff.

If `PREP_WORKTREE_ID` is set, run `prep-worktree guard` before the first edit. If the work needs isolation, run `eval "$(prep-worktree acquire)"` first. Release the lease when the work is committed or otherwise saved.

Use /tdd where possible, at pre-agreed seams.

For migration work, follow the shared migration verification contract. Start `agent-postgres` before the affected-test baseline or first migration edit, recover its URL with `status` in later shells, run only affected database tests after each migration edit and during final verification, and discard it with `down`. These focused tests replace the final full suite for migration work.

Run deterministic checks before model review. For code changes, use the `--scan-only` command in the shared work-policy. Scan `case.json` and every changed production text file from the actual diff. Also run typechecking and focused tests regularly. Non-migration code runs the full suite once at the end.

For documentation-only changes with a plan, run `plan_lint.py` to check plan structure, sensitive content, and local Markdown links. Without a plan, run `plan_lint.py --scan-only --repo-root . --file case.json` and add one `--file path` for each changed Markdown file. Run `git diff --check` and skip typechecking and code test suites.

Then run `/compr-code-review` on applicable lanes. Use a frontier model for security or architecture review. Do not let a model resolve a human gate.

Pass workers only settled decisions, accepted test seams, relevant paths, evidence pointers, open gates, and the next action. Keep each report within 250 words with paths, findings, evidence, and next action.

Commit on the current branch.
