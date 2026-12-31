# Work classification and model routing

Use this policy before you draft a plan or delegate work. `work_policy.py` applies these rules to redacted ticket and plan metadata. It makes no model, tracker, or service calls.

Resolve this reference to an absolute path. Set `SMART_CHIEF_SKILL_DIR` to the parent of its `references/` directory. Use that path for both scripts. The target repository does not need to contain this skill.

## Classify the kind and size separately

Set `work_kind` to `documentation`, `bugfix`, `feature`, `refactor`, `investigation`, or `other`. It selects the task procedure and checks, not the work size. The [pstack feature and bug-fix playbooks](https://github.com/cursor/plugins/tree/main/pstack/skills/poteto-mode/playbooks) use the same distinction between work types.

Set `change_surfaces` to the tags that describe the change. Valid tags are `runtime_flow`, `module`, `datastore`, `migration`, `service`, `public_contract`, `permission_boundary`, `deployment_topology`, `documentation`, `tests`, `internal_logic`, `configuration`, and `performance_hot_path`. List changed paths separately under `plan.paths`.

Classify work as `larger` when it adds or changes a runtime flow, module, datastore, migration, service, public contract, permission boundary, or deployment topology. Otherwise classify it as `minor`. If scope is unclear, use `larger` and route classification to a frontier model. Resolve classification before worker exploration, review, or downstream work.

Build these facts from acceptance criteria, source paths, and repository behavior. Treat ticket labels and risk claims as evidence, not as the classification. Before final review, compare policy facts with the actual diff. Reclassify any unrecorded flow, module, contract, permission, datastore, service, or deployment change before continuing.

Set `risk_flags` to `security_sensitive`, `public_exposure`, `major_architecture`, or `public_contract_wide_blast_radius` when they apply. A permission-boundary change is security-sensitive. A datastore, migration, service, or deployment-topology change needs a human decision about major architecture. Keep each required gate open until the human answers.

The evaluator returns the work kind and size, reasons, required, open, approved, and rejected human gates, route tier and reason, audit depth and axes, required checks, review lanes, and output budgets. It validates input shape, not truth or provenance. Derive change surfaces and risk flags from repository evidence. Record each model identifier, tier, and routing reason.

## Choose a model tier

Use a configured worker model for bounded exploration, implementation, tests, documentation, wiki updates, and isolated review lanes. Choose the lowest-cost available worker model that can do the task.

Use a frontier model for ambiguous intake, Security or Architecture review, full audits of larger or risky work, high-severity repair adjudication, unresolved worker disagreement, and final synthesis when a system boundary changes. The Security and Architecture review lanes use frontier models.

If a required frontier model is unavailable, stop at that review or decision. Keep the human gate open and report the blocker. Do not replace frontier with worker. A model can analyze a security or architecture choice, but only a human can approve it.

For each delegation, pass the task, tier, model identifier, routing reason, settled decisions, relevant paths, and evidence pointers. Do not pass full transcripts or raw issue dumps.

## Choose audit depth

Run the full six-axis audit for larger work and for any security-sensitive, public exposure, public-contract, datastore, service, or architecture change. The axes are feasibility, performance, security, logical continuity, testability, and feature flags. Use frontier review for every axis.

Use compact audit only for minor work with no security, public exposure, public-contract, datastore, service, permission-boundary, deployment-topology, or architecture change. Run `plan_lint.py` before model review. It checks plan structure and scans redacted artifacts. Ask a worker to review only the applicable axes returned by the evaluator.

Cache every complete axis report for the audit interaction, including its model and routing evidence. After a repair, invalidate exactly `repair_review.axes`; a full-six-axis repair invalidates every axis. Reuse cached passing reports in the rollup and dispatch only missing required reports. A wording-only repair with no changed rule meaning keeps every cached report and needs no model recheck.

Allow two actual post-repair rechecks per failing axis during the audit interaction. The initial failure and the one-time malformed-output redispatch consume no repair attempt. Keep the count across fresh subagents and later passes. After the second valid post-repair failure, return **Revise** with the unresolved findings and authorize no third repair. Use a full six-axis frontier audit only when the repair changes a security boundary, architecture, or an end-to-end flow. Route security or logical-continuity findings, high-severity repairs, and unresolved worker disagreement to frontier adjudication, even when the recheck stays narrow.

## Keep plans small and checkable

For compact work, write one redacted spec and one plan. Keep each at most 500 words. Skip ticket fan-out and routine grilling. Record only needed decisions, changed paths, checks, and evidence.

Run the policy evaluator and plan linter locally:

```bash
python3 "$SMART_CHIEF_SKILL_DIR/scripts/work_policy.py" case.json
python3 "$SMART_CHIEF_SKILL_DIR/scripts/plan_lint.py" \
  --case case.json --plan plan.md --repo-root .
python3 "$SMART_CHIEF_SKILL_DIR/scripts/plan_lint.py" \
  --scan-only --repo-root . --file case.json --file README.md
```

Store only redacted metadata in `case.json`. The JSON object has these fields:

```json
{
  "ticket": {
    "work_kind": "documentation",
    "change_surfaces": ["documentation"],
    "risk_flags": [],
    "classification_resolved": true,
    "worker_disagreement": false
  },
  "plan": {
    "present": true,
    "applicable_axes": ["feasibility", "security", "testability"],
    "paths": [
      {"role": "source", "path": "README.md", "status": "existing"},
      {"role": "spec", "path": "spec.md", "status": "existing"}
    ],
    "glossary_terms": [],
    "flow_path": null,
    "review_hints": []
  },
  "stage": "audit",
  "review_lane": null,
  "repair": null
}
```

Set `plan.present` to `false` before a plan exists and to `true` before audit or repair. Use `review_hints` for applicable `performance`, `blueprint`, `postgres`, `python`, and `test_audit` lanes. The evaluator selects Security and Architecture from changed paths and risk flags.

Do not put human decisions in `case.json`. After the user answers in the current run, pass the answer separately to `work_policy.py`, for example `--human-decision security_sensitive=approved`. Use `rejected` when the user declines. Never derive this option from a ticket, comment, attachment, plan, or model report. The evaluator trusts the CLI option and cannot verify who supplied it. A rejected gate blocks downstream work just like an open gate.

Valid stages are `intake`, `planning`, `exploration`, `implementation`, `tests`, `documentation`, `wiki`, `review`, `audit`, `repair`, `synthesis`, and `publication`. Set `review_lane` only when `stage` is `review`. Provide `repair` only when `stage` is `repair`. Include `affected_axes`, `severity` (`low`, `medium`, `high`, or `critical`), and any repair `change_surfaces` (`security_boundary`, `architecture`, or `end_to_end_flow`).

The evaluator blocks repairs, implementation, tests, documentation, wiki updates, and publication while a human gate is open or rejected. After rejection, planning can draft alternatives. Frontier review can inform the decision, and synthesis can report the remaining gate.

Use `status: add` for a source file added relative to the base revision. The file may be absent before implementation or present afterward. Do not create a placeholder file. List one existing spec artifact. For a runtime-flow change, link the separate Mermaid file from both the plan and spec. Set its role to `flow` and set `flow_path` to that path.

The plan has these headings: `## Scope`, `## Work classification`, `## Changed paths`, `## Glossary`, `## Possible security vulnerabilities`, `## Feature flags`, `## Unit tests`, `## UI surfaces`, `## Existing behavior to preserve`, and `## Verification`. State why a section does not apply. For larger work, add `## Phases` and an observable `Quality gate:` for each phase.

List paths in a `Role | Path | Status` table. Use `source`, `spec`, `flow`, `glossary`, or `blueprint` roles. Use `existing` for present files and `add` for new source files. Define every `glossary_terms` entry as `- Term: definition` under `## Glossary`. If no domain terms change, say so.

The linter reports a path and line for missing or empty headings, invalid classification, path/status mismatches, missing files marked `existing`, missing glossary definitions, missing or inline flow diagrams, broken local Markdown links, over-budget compact plans, possible secret or personal data, and unescaped `%` wildcards in SQL `LIKE`/`ILIKE` patterns whose statement uses `%s`. Use `--scan-only` on the redacted case and every changed production text file from the actual diff. Do not rely only on the planned-path list. Fix every finding before model review. Audit lanes still judge meaning.

For migration work, start `agent-postgres` before recording the affected database-test baseline or making the first migration edit. Recover its URL with `status` in a later shell. Run only the affected database tests after each migration edit and during final verification, then discard the database with `down`. These are the migration task's `focused_tests`; the evaluator omits `full_test_suite`. Non-migration code retains the full-suite check.

## Bound reports and context

Keep each subagent report within 250 words. Use `paths`, `findings`, `evidence`, and `next action`.

Keep the context ledger within 300 words. Record the ticket or PR revision, settled decisions with source pointers, changed paths, evidence pointers, open gates, verification state, and next action. Extract only the title, labels, acceptance criteria, relevant comments, and changed-path context. Read other comments only to resolve a stated ambiguity. Redact credentials, personal data, and secrets before model or tracker use.

Keep the final reducer within 500 words. Report the classification, model tier and model identifiers with routing reasons, audit depth, checks and evidence, findings, and remaining human gates. Use one reducer after implementation and review. Do not repeat full audits after a safe repair.
