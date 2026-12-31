#!/usr/bin/env python3
"""Evaluate redacted work metadata without external calls."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict


__all__ = [
    "PolicyInputError",
    "evaluate_policy",
    "main",
    "parse_policy_input",
    "unique_object",
]

WORK_KINDS = frozenset(
    {"documentation", "bugfix", "feature", "refactor", "investigation", "other"}
)
CHANGE_SURFACES = frozenset(
    {
        "runtime_flow",
        "module",
        "datastore",
        "migration",
        "service",
        "public_contract",
        "permission_boundary",
        "deployment_topology",
        "documentation",
        "tests",
        "internal_logic",
        "configuration",
        "performance_hot_path",
    }
)
RISK_FLAGS = frozenset(
    {
        "security_sensitive",
        "major_architecture",
        "public_exposure",
        "public_contract_wide_blast_radius",
    }
)
AUDIT_AXES = (
    "feasibility",
    "performance",
    "security",
    "logical_continuity",
    "testability",
    "feature_flags",
)
REVIEW_HINTS = frozenset({"performance", "blueprint", "postgres", "python", "test_audit"})
REVIEW_LANES = (
    "behavior",
    "standards",
    "security",
    "architecture",
    "performance",
    "blueprint",
    "postgres",
    "python",
    "test_audit",
)
HUMAN_GATES = frozenset({"security_sensitive", "major_architecture"})
STAGES = frozenset(
    {
        "intake",
        "planning",
        "exploration",
        "implementation",
        "tests",
        "documentation",
        "wiki",
        "review",
        "audit",
        "repair",
        "synthesis",
        "publication",
    }
)
REVIEW_LANE_NAMES = frozenset(REVIEW_LANES)
LARGER_SURFACES = frozenset(
    {
        "runtime_flow",
        "module",
        "datastore",
        "migration",
        "service",
        "public_contract",
        "permission_boundary",
        "deployment_topology",
    }
)
FULL_AUDIT_FLAGS = frozenset(
    {
        "security_sensitive",
        "major_architecture",
        "public_exposure",
        "public_contract_wide_blast_radius",
    }
)
FRONTIER_REPAIR_SURFACES = frozenset(
    {"security_boundary", "architecture", "end_to_end_flow"}
)
OUTPUT_BUDGETS = {
    "compact_spec_words": 500,
    "compact_plan_words": 500,
    "worker_report_words": 250,
    "context_ledger_words": 300,
    "final_reducer_words": 500,
}
STAGE_CHECKS = {
    "intake": ("redacted_metadata_validation", "sensitive_content_scan"),
    "planning": ("redacted_metadata_validation", "sensitive_content_scan"),
    "audit": ("plan_lint", "sensitive_content_scan"),
    "exploration": ("targeted_source_review",),
    "implementation": ("sensitive_content_scan",),
    "tests": ("sensitive_content_scan",),
    "documentation": ("sensitive_content_scan",),
    "wiki": ("sensitive_content_scan",),
    "review": ("sensitive_content_scan",),
    "repair": ("plan_lint", "sensitive_content_scan"),
    "synthesis": ("verification_evidence", "remaining_gate_check"),
    "publication": ("verified_head", "remaining_gate_check"),
}
DOWNSTREAM_STAGES = frozenset(
    {"implementation", "tests", "documentation", "wiki", "repair", "publication"}
)
CLASSIFICATION_GATED_STAGES = DOWNSTREAM_STAGES | {
    "exploration",
    "review",
    "synthesis",
}


class PolicyInputError(ValueError):
    """Raised when redacted policy metadata does not match the input contract."""


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise PolicyInputError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


@dataclass(frozen=True, slots=True)
class PlanPath:
    role: str
    path: str
    status: str


@dataclass(frozen=True, slots=True)
class TicketFacts:
    work_kind: str
    change_surfaces: frozenset[str]
    risk_flags: frozenset[str]
    classification_resolved: bool
    worker_disagreement: bool


@dataclass(frozen=True, slots=True)
class HumanDecision:
    gate: str
    outcome: str


@dataclass(frozen=True, slots=True)
class PlanFacts:
    present: bool
    applicable_axes: tuple[str, ...]
    paths: tuple[PlanPath, ...]
    glossary_terms: tuple[str, ...]
    flow_path: str | None
    review_hints: frozenset[str]


@dataclass(frozen=True, slots=True)
class RepairFacts:
    affected_axes: frozenset[str]
    severity: str
    change_surfaces: frozenset[str]


@dataclass(frozen=True, slots=True)
class PolicyInput:
    ticket: TicketFacts
    plan: PlanFacts
    stage: str
    review_lane: str | None
    repair: RepairFacts | None


class WorkClassification(TypedDict):
    kind: str
    size: str
    reasons: list[str]


class HumanGateDecision(TypedDict):
    required: list[str]
    open: list[str]
    approved: list[str]
    rejected: list[str]
    status: str


class RouteDecision(TypedDict):
    tier: str
    reason: str


class AuditDecision(TypedDict):
    depth: str
    axes: list[str]


class RepairReview(TypedDict):
    depth: str
    axes: list[str]


class PolicyDecision(TypedDict):
    classification: WorkClassification
    human_gates: HumanGateDecision
    routing: RouteDecision
    blocked: bool
    audit: AuditDecision
    repair_review: RepairReview | None
    required_checks: list[str]
    review_lanes: list[str]
    output_budgets: dict[str, int]


def _mapping(value: object, name: str, keys: frozenset[str]) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise PolicyInputError(f"{name} must be an object")
    actual_keys = set(value.keys())
    if any(not isinstance(key, str) for key in actual_keys):
        raise PolicyInputError(f"{name} keys must be strings")
    missing = keys - actual_keys
    unknown = actual_keys - keys
    if missing:
        raise PolicyInputError(f"{name} is missing keys: {', '.join(sorted(missing))}")
    if unknown:
        raise PolicyInputError(f"{name} has unknown keys: {', '.join(sorted(unknown))}")
    return value


def _text(value: object, name: str, allowed: frozenset[str]) -> str:
    if not isinstance(value, str) or value not in allowed:
        options = ", ".join(sorted(allowed))
        raise PolicyInputError(f"{name} must be one of: {options}")
    return value


def _strings(value: object, name: str, allowed: frozenset[str]) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise PolicyInputError(f"{name} must be a list of strings")
    strings = []
    for item in value:
        if not isinstance(item, str):
            raise PolicyInputError(f"{name} must be a list of strings")
        strings.append(item)
    if len(strings) != len(set(strings)):
        raise PolicyInputError(f"{name} must not contain duplicates")
    invalid = set(strings) - allowed
    if invalid:
        raise PolicyInputError(f"{name} has unsupported values: {', '.join(sorted(invalid))}")
    return tuple(strings)


def _boolean(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise PolicyInputError(f"{name} must be a boolean")
    return value


def _human_decisions(value: object) -> tuple[HumanDecision, ...]:
    if value is None:
        return ()
    if not isinstance(value, Mapping):
        raise PolicyInputError("human_decisions must be an object")
    decisions = {}
    for gate, outcome in value.items():
        gate_name = _text(gate, "human_decisions key", HUMAN_GATES)
        decisions[gate_name] = _text(
            outcome,
            f"human_decisions.{gate_name}",
            frozenset({"approved", "rejected"}),
        )
    return tuple(
        HumanDecision(gate=gate, outcome=decisions[gate])
        for gate in ("security_sensitive", "major_architecture")
        if gate in decisions
    )


def _string_list(value: object, name: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise PolicyInputError(f"{name} must be a list of non-empty strings")
    strings = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise PolicyInputError(f"{name} must be a list of non-empty strings")
        strings.append(item)
    if len(strings) != len(set(strings)):
        raise PolicyInputError(f"{name} must not contain duplicates")
    return tuple(strings)


def _optional_text(value: object, name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise PolicyInputError(f"{name} must be null or a non-empty string")
    return value


def _parse_paths(value: object) -> tuple[PlanPath, ...]:
    if not isinstance(value, list):
        raise PolicyInputError("plan.paths must be a list")
    paths: list[PlanPath] = []
    seen = set()
    for index, item in enumerate(value):
        row = _mapping(
            item,
            f"plan.paths[{index}]",
            frozenset({"role", "path", "status"}),
        )
        role = _text(
            row["role"],
            f"plan.paths[{index}].role",
            frozenset({"source", "spec", "flow", "glossary", "blueprint"}),
        )
        path = row["path"]
        if not isinstance(path, str) or not path.strip():
            raise PolicyInputError(f"plan.paths[{index}].path must be a non-empty string")
        status = _text(row["status"], f"plan.paths[{index}].status", frozenset({"existing", "add"}))
        if status == "add" and role != "source":
            raise PolicyInputError(f"plan.paths[{index}].status add is only valid for source paths")
        if path in seen:
            raise PolicyInputError(f"plan.paths contains duplicate path: {path}")
        seen.add(path)
        paths.append(PlanPath(role=role, path=path, status=status))
    return tuple(paths)


def parse_policy_input(value: object) -> PolicyInput:
    if isinstance(value, PolicyInput):
        return value
    case = _mapping(
        value,
        "input",
        frozenset({"ticket", "plan", "stage", "review_lane", "repair"}),
    )
    ticket = _mapping(
        case["ticket"],
        "ticket",
        frozenset(
            {
                "work_kind",
                "change_surfaces",
                "risk_flags",
                "classification_resolved",
                "worker_disagreement",
            }
        ),
    )
    work_kind = _text(ticket["work_kind"], "ticket.work_kind", WORK_KINDS)
    change_surfaces = _strings(
        ticket["change_surfaces"], "ticket.change_surfaces", CHANGE_SURFACES
    )
    risk_flags = _strings(ticket["risk_flags"], "ticket.risk_flags", RISK_FLAGS)
    ticket_facts = TicketFacts(
        work_kind=work_kind,
        change_surfaces=frozenset(change_surfaces),
        risk_flags=frozenset(risk_flags),
        classification_resolved=_boolean(
            ticket["classification_resolved"], "ticket.classification_resolved"
        ),
        worker_disagreement=_boolean(
            ticket["worker_disagreement"], "ticket.worker_disagreement"
        ),
    )

    plan = _mapping(
        case["plan"],
        "plan",
        frozenset(
            {
                "present",
                "applicable_axes",
                "paths",
                "glossary_terms",
                "flow_path",
                "review_hints",
            }
        ),
    )
    plan_present = _boolean(plan["present"], "plan.present")
    applicable_axis_values = _strings(
        plan["applicable_axes"], "plan.applicable_axes", frozenset(AUDIT_AXES)
    )
    if not applicable_axis_values:
        raise PolicyInputError("plan.applicable_axes must not be empty")
    applicable_axes = tuple(axis for axis in AUDIT_AXES if axis in applicable_axis_values)
    paths = _parse_paths(plan["paths"])
    glossary_terms = _string_list(plan["glossary_terms"], "plan.glossary_terms")
    flow_path = _optional_text(plan["flow_path"], "plan.flow_path")
    review_hints = frozenset(
        _strings(plan["review_hints"], "plan.review_hints", REVIEW_HINTS)
    )
    flow_entries = tuple(row for row in paths if row.role == "flow")
    if len(flow_entries) > 1:
        raise PolicyInputError("plan.paths may contain only one flow path")
    if flow_entries and flow_path is None:
        raise PolicyInputError("plan.flow_path is required when a flow path is listed")
    if flow_path is not None and not any(
        row.role == "flow" and row.path == flow_path for row in paths
    ):
        raise PolicyInputError("plan.flow_path must match a plan.paths entry with role flow")
    plan_facts = PlanFacts(
        present=plan_present,
        applicable_axes=applicable_axes,
        paths=paths,
        glossary_terms=glossary_terms,
        flow_path=flow_path,
        review_hints=review_hints,
    )

    stage = _text(case["stage"], "stage", STAGES)
    if stage in {"audit", "repair"} and not plan_facts.present:
        raise PolicyInputError(f"plan.present must be true when stage is {stage}")
    raw_review_lane = case["review_lane"]
    review_lane = None
    if stage == "review":
        review_lane = _text(raw_review_lane, "review_lane", REVIEW_LANE_NAMES)
    elif raw_review_lane is not None:
        raise PolicyInputError("review_lane must be null unless stage is review")

    repair_value = case["repair"]
    repair_facts: RepairFacts | None = None
    if repair_value is not None:
        repair_row = _mapping(
            repair_value,
            "repair",
            frozenset({"affected_axes", "severity", "change_surfaces"}),
        )
        affected_axes = _strings(
            repair_row["affected_axes"],
            "repair.affected_axes",
            frozenset(AUDIT_AXES),
        )
        if not affected_axes:
            raise PolicyInputError("repair.affected_axes must not be empty")
        severity = _text(
            repair_row["severity"],
            "repair.severity",
            frozenset({"low", "medium", "high", "critical"}),
        )
        repair_surfaces = _strings(
            repair_row["change_surfaces"],
            "repair.change_surfaces",
            FRONTIER_REPAIR_SURFACES,
        )
        repair_facts = RepairFacts(
            affected_axes=frozenset(affected_axes),
            severity=severity,
            change_surfaces=frozenset(repair_surfaces),
        )
    if stage == "repair" and repair_facts is None:
        raise PolicyInputError("repair metadata is required when stage is repair")
    if stage != "repair" and repair_facts is not None:
        raise PolicyInputError("repair metadata is only valid when stage is repair")

    return PolicyInput(
        ticket=ticket_facts,
        plan=plan_facts,
        stage=stage,
        review_lane=review_lane,
        repair=repair_facts,
    )


def _required_gates(
    ticket: TicketFacts,
    repair: RepairFacts | None,
) -> tuple[str, ...]:
    surfaces = ticket.change_surfaces
    flags = ticket.risk_flags
    repair_surfaces = frozenset() if repair is None else repair.change_surfaces
    required = []
    if (
        "security_sensitive" in flags
        or "public_exposure" in flags
        or "permission_boundary" in surfaces
        or "security_boundary" in repair_surfaces
    ):
        required.append("security_sensitive")
    if (
        "major_architecture" in flags
        or "public_contract_wide_blast_radius" in flags
        or surfaces & {"datastore", "migration", "service", "deployment_topology"}
        or "architecture" in repair_surfaces
    ):
        required.append("major_architecture")
    return tuple(required)


def _full_audit(ticket: TicketFacts, work_class: str) -> bool:
    return (
        work_class == "larger"
        or not ticket.classification_resolved
        or bool(ticket.risk_flags & FULL_AUDIT_FLAGS)
    )


def _review_lanes(ticket: TicketFacts, plan: PlanFacts) -> tuple[str, ...]:
    surfaces = ticket.change_surfaces
    flags = ticket.risk_flags
    hints = plan.review_hints
    lanes = {"behavior", "standards"}
    if (
        flags
        & {
            "security_sensitive",
            "public_exposure",
            "public_contract_wide_blast_radius",
        }
        or surfaces & {"public_contract", "permission_boundary"}
    ):
        lanes.add("security")
    if (
        "major_architecture" in flags
        or "public_contract_wide_blast_radius" in flags
        or surfaces & {"datastore", "migration", "service", "deployment_topology"}
    ):
        lanes.add("architecture")
    if "performance_hot_path" in surfaces or "performance" in hints:
        lanes.add("performance")
    if surfaces & {"datastore", "migration"} or "postgres" in hints:
        lanes.add("postgres")
    if "python" in hints:
        lanes.add("python")
    if "tests" in surfaces or "test_audit" in hints:
        lanes.add("test_audit")
    if "blueprint" in hints:
        lanes.add("blueprint")
    return tuple(lane for lane in REVIEW_LANES if lane in lanes)


def _repair_escalates(repair: RepairFacts, worker_disagreement: bool) -> bool:
    return (
        repair.severity in {"high", "critical"}
        or bool(repair.affected_axes & {"security", "logical_continuity"})
        or bool(repair.change_surfaces & FRONTIER_REPAIR_SURFACES)
        or worker_disagreement
    )


def _repair_requires_full_audit(repair: RepairFacts) -> bool:
    return bool(repair.change_surfaces & FRONTIER_REPAIR_SURFACES)


def _route(
    *,
    stage: str,
    review_lane: str | None,
    work_kind: str,
    classification_resolved: bool,
    worker_disagreement: bool,
    full_audit: bool,
    gates_open: tuple[str, ...],
    gates_rejected: tuple[str, ...],
    boundary_changed: bool,
    repair: RepairFacts | None,
) -> RouteDecision:
    if (gates_open or gates_rejected) and stage in DOWNSTREAM_STAGES:
        reason = (
            "Wait for the required human decision before continuing."
            if gates_open
            else "Do not continue after the human rejects a required decision."
        )
        return {
            "tier": "none",
            "reason": reason,
        }
    if not classification_resolved and stage in CLASSIFICATION_GATED_STAGES:
        return {
            "tier": "none",
            "reason": "Resolve work classification before continuing.",
        }
    if worker_disagreement:
        return {
            "tier": "frontier",
            "reason": "Resolve the remaining worker disagreement.",
        }
    if stage in {"intake", "planning"} and gates_rejected:
        return {
            "tier": "frontier",
            "reason": "Prepare alternatives for the rejected human decision; do not implement it.",
        }
    if stage in {"intake", "planning"} and gates_open:
        return {
            "tier": "frontier",
            "reason": "Assess the security or architecture choice while keeping "
            "its human gate open.",
        }
    if stage in {"intake", "planning"} and not classification_resolved:
        return {
            "tier": "frontier",
            "reason": "Resolve ambiguous intake and work classification.",
        }
    if stage == "audit" and full_audit:
        return {
            "tier": "frontier",
            "reason": "Run the full six-axis audit for larger or risky work.",
        }
    if stage == "review" and review_lane in {"security", "architecture"}:
        return {
            "tier": "frontier",
            "reason": f"The {review_lane} review needs frontier reasoning.",
        }
    if stage == "repair" and repair is not None and _repair_escalates(repair, False):
        return {
            "tier": "frontier",
            "reason": "Adjudicate the high-risk repair before rechecking it.",
        }
    if stage == "synthesis" and boundary_changed:
        return {
            "tier": "frontier",
            "reason": "Synthesize the final result because a system boundary changed.",
        }
    if stage == "audit":
        return {
            "tier": "worker",
            "reason": "A safe minor-work audit uses a bounded worker review.",
        }
    if stage == "review":
        return {"tier": "worker", "reason": "An isolated review lane uses a worker model."}
    if stage == "synthesis":
        return {"tier": "worker", "reason": "A local final reducer uses the worker model."}
    if stage == "publication":
        return {
            "tier": "worker",
            "reason": "Publish only the verified commit after required gates clear.",
        }
    if stage in {"implementation", "tests", "documentation", "wiki", "exploration"}:
        return {"tier": "worker", "reason": f"Bounded {work_kind} work uses the worker model."}
    if stage == "repair":
        return {"tier": "worker", "reason": "A contained repair uses a worker model."}
    return {"tier": "worker", "reason": "Routine intake and planning use the worker model."}


def _required_checks(
    stage: str,
    work_kind: str,
    plan_present: bool,
    change_surfaces: frozenset[str],
) -> tuple[str, ...]:
    checks = list(STAGE_CHECKS[stage])
    if plan_present and "plan_lint" not in checks:
        checks.insert(0, "plan_lint")
    if stage in {"implementation", "tests", "documentation", "wiki", "review"}:
        if work_kind == "documentation":
            if plan_present:
                checks.append("markdown_link_check")
            checks.append("git_diff_check")
        elif work_kind == "investigation":
            checks.append("source_evidence")
        else:
            checks.extend(("focused_tests", "typecheck"))
            if "migration" not in change_surfaces:
                checks.append("full_test_suite")
            checks.append("git_diff_check")
    return tuple(dict.fromkeys(checks))


def evaluate_policy(
    value: object,
    *,
    human_decisions: object = None,
) -> PolicyDecision:
    """Return the classification, gates, route, checks, and budgets for one stage."""
    parsed = parse_policy_input(value)
    ticket = parsed.ticket
    plan = parsed.plan
    surfaces = ticket.change_surfaces
    risk_flags = ticket.risk_flags
    larger_signals = surfaces & LARGER_SURFACES
    work_class = "larger" if larger_signals or not ticket.classification_resolved else "minor"
    reasons = [f"Changes {surface.replace('_', ' ')}." for surface in sorted(larger_signals)]
    if not ticket.classification_resolved:
        reasons.append("Classification is unresolved, so policy fails closed as larger work.")
    if work_class == "minor":
        reasons.append("No larger change surface is declared.")

    required_gates = _required_gates(ticket, parsed.repair)
    human_decision_facts = _human_decisions(human_decisions)
    decisions = {
        decision.gate: decision.outcome for decision in human_decision_facts
    }
    unused_decisions = set(decisions) - set(required_gates)
    if unused_decisions:
        raise PolicyInputError(
            "human_decisions contains an unrequired gate: "
            + ", ".join(sorted(unused_decisions))
        )
    open_gates = tuple(gate for gate in required_gates if gate not in decisions)
    approved_gates = tuple(
        gate for gate in required_gates if decisions.get(gate) == "approved"
    )
    rejected_gates = tuple(
        gate for gate in required_gates if decisions.get(gate) == "rejected"
    )
    full_audit = _full_audit(ticket, work_class)
    axes = AUDIT_AXES if full_audit else plan.applicable_axes
    boundary_changed = bool(
        surfaces
        & {
            "datastore",
            "migration",
            "service",
            "public_contract",
            "permission_boundary",
            "deployment_topology",
        }
    ) or bool(
        risk_flags
        & {
            "security_sensitive",
            "major_architecture",
            "public_exposure",
            "public_contract_wide_blast_radius",
        }
    )
    repair = parsed.repair
    repair_review: RepairReview | None = None
    if repair is not None:
        full_recheck = _repair_requires_full_audit(repair)
        repair_review = {
            "depth": "full_six_axis" if full_recheck else "affected_axes",
            "axes": list(AUDIT_AXES)
            if full_recheck
            else [axis for axis in AUDIT_AXES if axis in repair.affected_axes],
        }

    routing = _route(
        stage=parsed.stage,
        review_lane=parsed.review_lane,
        work_kind=ticket.work_kind,
        classification_resolved=ticket.classification_resolved,
        worker_disagreement=ticket.worker_disagreement,
        full_audit=full_audit,
        gates_open=open_gates,
        gates_rejected=rejected_gates,
        boundary_changed=boundary_changed,
        repair=repair,
    )
    return {
        "classification": {
            "kind": ticket.work_kind,
            "size": work_class,
            "reasons": reasons,
        },
        "human_gates": {
            "required": list(required_gates),
            "open": list(open_gates),
            "approved": list(approved_gates),
            "rejected": list(rejected_gates),
            "status": "open" if open_gates else "rejected" if rejected_gates else "clear",
        },
        "blocked": bool(
            (
                parsed.stage in DOWNSTREAM_STAGES
                and (open_gates or rejected_gates)
            )
            or (
                parsed.stage in CLASSIFICATION_GATED_STAGES
                and not ticket.classification_resolved
            )
        ),
        "routing": routing,
        "audit": {
            "depth": "full_six_axis" if full_audit else "compact",
            "axes": list(axes),
        },
        "repair_review": repair_review,
        "required_checks": list(
            _required_checks(
                parsed.stage,
                ticket.work_kind,
                plan.present,
                ticket.change_surfaces,
            )
        ),
        "review_lanes": list(_review_lanes(ticket, plan)),
        "output_budgets": dict(OUTPUT_BUDGETS),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path, help="JSON file containing redacted policy input")
    parser.add_argument(
        "--human-decision",
        action="append",
        default=[],
        metavar="GATE=OUTCOME",
        help="explicit current-user response, such as security_sensitive=approved",
    )
    args = parser.parse_args(argv)
    try:
        with args.case.open(encoding="utf-8") as source:
            value = json.load(source, object_pairs_hook=unique_object)
        if not isinstance(value, Mapping):
            raise PolicyInputError("input must be an object")
        human_decisions = {}
        for entry in args.human_decision:
            gate, separator, outcome = entry.partition("=")
            if not separator or gate in human_decisions:
                raise PolicyInputError("human decisions must use unique GATE=OUTCOME values")
            human_decisions[gate] = outcome
        result = evaluate_policy(value, human_decisions=human_decisions)
    except (OSError, UnicodeError, json.JSONDecodeError, PolicyInputError) as error:
        print(json.dumps({"error": str(error)}, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
