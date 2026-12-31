---
name: audit-plan
description: Lint plans, then run compact applicable-axis or full six-axis audits and report Pass or Revise.
disable-model-invocation: true
---

# audit-plan

Read [work classification and model routing](../smart-chief-of-staff/references/work-policy.md). Use its evaluator and plan linter before model review.

## 1. Resolve the plan set

The plan set is the plan plus files it relies on (linked blueprint, glossary, flow diagram).

Open the first match:

1. A path or attachment the user named.
2. Frontmatter `arch_blueprint:` on a named plan, or `cursor_plan:` on a named blueprint. Read both when either pointer is present.
3. When `plans_path` is set in `$XDG_CONFIG_HOME/smarter-way/config.json`, else `$HOME/.config/smarter-way/config.json`: the recipe under that root the user named. Expand `~` and environment variables. Read `plans_path` only from that file.

Done when every file in the plan set has an absolute path. When no plan can be opened, say so and stop.

## 2. Classify

Run `plan_lint.py` before any model pass. It checks plan structure and scans redacted artifacts for sensitive content. Use the shared evaluator to fill the dispatch card. Keep its classification and do not apply a second scope rule.

Run `work_policy.py` with the redacted `case.json`, then run the plan linter:

```bash
python3 "$SMART_CHIEF_SKILL_DIR/scripts/work_policy.py" case.json
python3 "$SMART_CHIEF_SKILL_DIR/scripts/plan_lint.py" \
  --case case.json --plan plan.md --repo-root .
```

| Fact | Values | Decide |
|------|--------|--------|
| Field | `brownfield` or `greenfield` | Brownfield when the plan changes a codebase you can open. Greenfield when the system has no code yet. |
| Work kind | `documentation`, `bugfix`, `feature`, `refactor`, `investigation`, or `other` | Copy the task kind from the evaluator. |
| Work class | `minor` or `larger` | Copy the class from the evaluator. |
| UI | `present` or `absent` | `present` when the plan adds or changes a screen, component, or other user-visible surface. |
| Audit depth | `compact` or `full_six_axis` | Copy the depth and applicable axes from the evaluator. |
| Risk flags | Policy flags or `none` | Copy the security, exposure, public-contract, and architecture flags. |
| Human gates | Gate names or `none` | Copy every required and open gate from the evaluator. |
| Model route | Tier, model identifier, and reason | Record the actual route used for each pass. |

Done when the card lists the plan-set paths, the codebase root when brownfield, work kind and class, UI, audit depth, applicable axes, human gates, and model route.

## 3. Dispatch

For `full_six_axis`, launch all six passes in one parallel dispatch at the frontier tier. Paste the card and that axis's numbered rules, unchanged, into each prompt.

For `compact`, launch only applicable axes at the evaluator's route tier. The default is worker. Use frontier when a trigger requires adjudication, such as unresolved worker disagreement. Give each pass its routing reason, plan paths, and relevant source paths. Keep each report within 250 words. Include `Axis`, `Tier`, `Model`, `Routing reason`, `Verdict`, `Rules`, `Evidence`, and `Next action`.

Run deterministic checks before these passes. If a worker finds a security, logical-continuity, architecture, or high-severity issue, send the finding to a frontier reviewer. Keep security and major-architecture choices human-gated.

Return this shape only:

```text
Axis: <name>
Tier: worker | frontier
Model: <model identifier>
Routing reason: <short reason>
Verdict: Pass | Fail
Rules:
- <n> | Pass | Fail | N/A | <file:line or heading> | <one sentence>
Evidence: <paths or sources>
Next action: <action or none>
```

One line per rule. Security rule 1 adds one line per gap. `N/A` only when that rule's condition is off. A missing required section is Fail.

Done when every required axis report is back and names its model tier and identifier.

### Feasibility

Apply the rule for `field`. Mark the other N/A.

1. Brownfield: the plan lists each changed path with a role and status. An `existing` source path and every plan artifact must exist. A source path marked `add` may be absent before implementation or present afterward. A cited path without a valid status is Fail.
2. Greenfield:
   - Vague — a requirement with no artifact or observable outcome.
   - Verbose — a passage that restates another and adds no constraint, artifact, or decision.
   - Conflict — quote both sides.

### Performance and scalability

1. When work class is `larger`, the plan has ordered phases and a quality gate on each phase. A gate names an observable check and the evidence that proves it. "Make sure it scales" is Fail. When work class is `minor`, N/A.
2. The plan keeps a modular, pluggable architecture. `minor` passes when the change keeps existing module boundaries. `larger` names the seams and what swaps without editing callers.
3. Domain-modeling review: challenge each term against the glossary, name a precise replacement for any fuzzy term, give one scenario that breaks a boundary between two terms, and cross-check claims against code when brownfield.

### Security

Read [owasp-top-10.md](owasp-top-10.md). Apply every category.

1. A gap that violates the OWASP Top 10 is Fail. Cite the category id on each gap.
2. Unprotected credentials, PII, or API keys are Fail. Count a secret written in the plan, and a design that stores or transmits them with no stated protection.
3. The plan has an explicit section listing possible security vulnerabilities. Quote its heading.

### Logical continuity

1. When runtime flow changes, the plan and spec link a Mermaid diagram in its own file. Open it and check that it matches the planned flow. An inline fence is Fail. When no runtime flow changes, mark this rule N/A and give the reason.
2. The plan set includes a glossary (a section or a linked file).
3. Trace one end-to-end data path and, when UI is present, one user path. Name any break, loop with no exit, or step whose input the previous step does not produce.
4. Entity names describe this system. Fail a name that could belong to another system, or two names for one concept.
5. The modules in the architecture section are the modules in the diagram and the glossary.

### Testability

1. The plan names unit tests and what a failure looks like.
2. When UI is `present`, the plan names each surface and the assertion. When `absent`, N/A.
3. When brownfield, the plan names existing behavior the change must leave intact. When greenfield, N/A.

### Feature flags

Check the current feature's flag on every audit.

1. The plan names one flag for the current feature: key, where it is set, and default. When work class is `minor` and the plan adds no flag, N/A.
2. A conflict is two or more flags that gate this feature's behavior and contradict each other. List each conflicting flag and explain the conflict, including which wins. None is Pass. An unexplained conflict is Fail. When brownfield, search the codebase as well as the plan set.
3. The current feature flag can be turned off, and previous functionality returns quickly. The off switch is that flag. The plan names the behavior that returns and the steps that make the return quick. When rule 1 is N/A, N/A.

## 4. Repair

Confirm that each cited location exists. Accept each pass's `Pass`, `Fail`, or `N/A`. Re-dispatch an axis once when a rule line is missing or a location is outside the plan set.

Apply the cached-axis repair protocol in the shared work policy. Reuse every complete passing report not selected by `repair_review.axes`, preserve its routing evidence, and merge it with new valid reports. Keep each axis's two-attempt repair count across dispatches. A wording-only repair needs no model recheck. Return **Revise** after an axis's second valid post-repair failure; do not offer another repair. Use a full six-axis frontier audit only when the repair changes a security boundary, architecture decision, or end-to-end flow.

Before applying a repair, evaluate it with `stage: repair`. Stop if the evaluator returns `blocked`. If the repair requires a human gate, wait for the user's approval and pass it separately with `--human-decision`. Otherwise, continue at the routed tier. Use `repair_review.axes` and `repair_review.depth` to select the recheck.

Done when every required axis has a complete cached or new passing report, or an exhausted axis returns its unresolved findings with **Revise**.

## 5. Roll up

Write the report yourself from cached complete reports and new valid rechecks. Include work kind, class, audit depth, model tiers and identifiers, and the routing reasons, preserving the original evidence for cached reports. Deduplicate one gap that several axes hit, and keep every axis on that row. An axis is Fail when any of its rules is Fail. The plan is **Revise** when any required axis is Fail, otherwise **Pass**. List Fail, then Pass, then N/A.

```markdown
# Plan audit: [title]

## Summary
[Pass or Revise]. Work kind [kind], class [minor or larger], UI [present or absent], audit [compact or full_six_axis].
[The strongest gap, or why the plan holds.]

## Plan set files
| Artifact | Path | Status |
|----------|------|--------|
| Plan | | |
| Spec | | |
| Flow | | |
| Glossary | | |
| Blueprint | | |

## Routing
| Axis | Tier | Model | Reason |
|------|------|-------|--------|

## Axis rollup
| Axis | Verdict | Failed rules |
|------|---------|--------------|
| Feasibility | | |
| Performance and scalability | | |
| Security | | |
| Logical continuity | | |
| Testability | | |
| Feature flags | | |

## Findings
| Axis | Rule | Location | Result | Evidence |
|------|------|----------|--------|----------|

## Verdict
**Pass** or **Revise** — what must change before implementation.
```

Done when the report is in the reply and the plan set is unchanged.
