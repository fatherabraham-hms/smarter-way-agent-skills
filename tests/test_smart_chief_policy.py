import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).parents[1]
POLICY = ROOT / ".agents/skills/smart-chief-of-staff/scripts/work_policy.py"
FIXTURES = ROOT / "tests/fixtures/smart_chief_policy"


def load_policy():
    spec = importlib.util.spec_from_file_location("smart_chief_work_policy", POLICY)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load policy module from {POLICY}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_minor_documentation_uses_compact_worker_policy():
    fixture = json.loads((FIXTURES / "minor_documentation.json").read_text(encoding="utf-8"))

    result = load_policy().evaluate_policy(
        fixture["input"], human_decisions=fixture["human_decisions"]
    )

    assert result["classification"]["kind"] == fixture["expected"]["work_kind"]
    assert result["classification"]["size"] == fixture["expected"]["work_class"]
    assert result["classification"]["reasons"] == fixture["expected"]["classification_reasons"]
    assert result["human_gates"]["required"] == fixture["expected"]["human_gates"]
    assert result["routing"]["tier"] == fixture["expected"]["route_tier"]
    assert (
        fixture["expected"]["routing_reason"].casefold()
        in result["routing"]["reason"].casefold()
    )
    assert result["audit"]["depth"] == fixture["expected"]["audit_depth"]
    assert result["audit"]["axes"] == fixture["expected"]["audit_axes"]
    assert result["required_checks"] == fixture["expected"]["required_checks"]
    assert result["review_lanes"] == fixture["expected"]["review_lanes"]
    assert result["output_budgets"] == fixture["expected"]["output_budgets"]


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def assert_fixture_decision(fixture):
    result = load_policy().evaluate_policy(
        fixture["input"], human_decisions=fixture["human_decisions"]
    )
    expected = fixture["expected"]

    assert result["classification"]["kind"] == expected["work_kind"]
    assert result["classification"]["size"] == expected["work_class"]
    if "classification_reasons" in expected:
        for reason in expected["classification_reasons"]:
            assert reason in result["classification"]["reasons"]
    assert result["human_gates"]["required"] == expected["human_gates"]
    assert result["routing"]["tier"] == expected["route_tier"]
    assert result["routing"]["reason"]
    assert result["audit"]["depth"] == expected["audit_depth"]
    if "audit_axes" in expected:
        assert result["audit"]["axes"] == expected["audit_axes"]
    if "open_gates" in expected:
        assert result["human_gates"]["open"] == expected["open_gates"]
    if "approved_gates" in expected:
        assert result["human_gates"]["approved"] == expected["approved_gates"]
    if "repair_depth" in expected:
        assert result["repair_review"]["depth"] == expected["repair_depth"]
        assert result["repair_review"]["axes"] == expected["repair_axes"]
    if "required_checks" in expected:
        assert result["required_checks"] == expected["required_checks"]
    if "review_lanes" in expected:
        assert result["review_lanes"] == expected["review_lanes"]
    if "routing_reason" in expected:
        assert expected["routing_reason"].casefold() in result["routing"]["reason"].casefold()


def test_work_policy_fixtures_cover_routing_gates_audit_depth_and_repairs():
    for name in (
        "larger_feature.json",
        "public_contract.json",
        "security_gate.json",
        "ambiguous_intake.json",
        "worker_disagreement.json",
        "safe_repair.json",
        "security_repair.json",
        "security_axis_repair.json",
        "worker_disagreement_repair.json",
        "documentation_review.json",
    ):
        assert_fixture_decision(load_fixture(name))


def test_every_declared_larger_surface_uses_full_audit():
    policy = load_policy()
    base = load_fixture("minor_documentation.json")["input"]
    larger_surfaces = (
        "runtime_flow",
        "module",
        "datastore",
        "migration",
        "service",
        "public_contract",
        "permission_boundary",
        "deployment_topology",
    )

    for surface in larger_surfaces:
        case = json.loads(json.dumps(base))
        case["ticket"]["change_surfaces"] = [surface]

        result = policy.evaluate_policy(case)

        assert result["classification"]["size"] == "larger"
        assert result["audit"]["depth"] == "full_six_axis"


def test_major_architecture_surfaces_keep_a_human_gate():
    policy = load_policy()
    base = load_fixture("minor_documentation.json")["input"]

    for surface in ("datastore", "migration", "service", "deployment_topology"):
        case = json.loads(json.dumps(base))
        case["ticket"]["change_surfaces"] = [surface]

        result = policy.evaluate_policy(case)

        assert result["human_gates"]["required"] == ["major_architecture"]
        assert result["human_gates"]["open"] == ["major_architecture"]


def test_risk_flags_force_frontier_audit_and_human_gates():
    policy = load_policy()
    base = load_fixture("minor_documentation.json")["input"]
    flags_and_gates = (
        ("public_exposure", "security_sensitive"),
        ("major_architecture", "major_architecture"),
        ("public_contract_wide_blast_radius", "major_architecture"),
    )

    for flag, expected_gate in flags_and_gates:
        case = json.loads(json.dumps(base))
        case["ticket"]["risk_flags"] = [flag]

        result = policy.evaluate_policy(case)

        assert result["human_gates"]["required"] == [expected_gate]
        assert result["audit"]["depth"] == "full_six_axis"
        assert result["routing"]["tier"] == "frontier"


def test_high_severity_and_continuity_repairs_use_frontier_on_affected_axes():
    policy = load_policy()
    fixture = load_fixture("safe_repair.json")
    cases = []
    high_severity = json.loads(json.dumps(fixture["input"]))
    high_severity["repair"]["severity"] = "high"
    cases.append(high_severity)
    continuity_finding = json.loads(json.dumps(fixture["input"]))
    continuity_finding["repair"]["affected_axes"] = ["logical_continuity"]
    cases.append(continuity_finding)

    for case in cases:
        result = policy.evaluate_policy(case)

        assert result["repair_review"]["depth"] == "affected_axes"
        assert result["repair_review"]["axes"] == case["repair"]["affected_axes"]
        assert result["routing"]["tier"] == "frontier"
        assert "adjudicate the high-risk repair" in result["routing"]["reason"].casefold()


def test_cross_cutting_repair_requires_full_frontier_audit():
    policy = load_policy()
    base = load_fixture("safe_repair.json")["input"]
    for surface, gate in (
        ("security_boundary", "security_sensitive"),
        ("architecture", "major_architecture"),
        ("end_to_end_flow", None),
    ):
        case = json.loads(json.dumps(base))
        case["repair"]["change_surfaces"] = [surface]
        decisions = {} if gate is None else {gate: "approved"}

        result = policy.evaluate_policy(case, human_decisions=decisions)

        assert result["repair_review"]["depth"] == "full_six_axis"
        assert result["repair_review"]["axes"] == [
            "feasibility",
            "performance",
            "security",
            "logical_continuity",
            "testability",
            "feature_flags",
        ]
        assert result["routing"]["tier"] == "frontier"
        assert "adjudicate the high-risk repair" in result["routing"]["reason"].casefold()


def test_human_gates_clear_only_after_the_matching_decision():
    policy = load_policy()
    fixture = load_fixture("security_gate.json")
    case = fixture["input"]

    result = policy.evaluate_policy(
        case, human_decisions={"security_sensitive": "approved"}
    )

    assert result["human_gates"]["required"] == ["security_sensitive"]
    assert result["human_gates"]["open"] == []
    assert result["human_gates"]["approved"] == ["security_sensitive"]
    assert result["human_gates"]["rejected"] == []
    assert result["human_gates"]["status"] == "clear"
    assert result["routing"]["tier"] == "worker"


def test_each_human_gate_needs_its_own_approval():
    case = load_fixture("minor_documentation.json")["input"]
    case["ticket"]["change_surfaces"] = ["datastore", "permission_boundary"]
    case["stage"] = "implementation"

    one_approved = load_policy().evaluate_policy(
        case, human_decisions={"security_sensitive": "approved"}
    )
    both_approved = load_policy().evaluate_policy(
        case,
        human_decisions={
            "security_sensitive": "approved",
            "major_architecture": "approved",
        },
    )

    assert one_approved["human_gates"]["open"] == ["major_architecture"]
    assert one_approved["blocked"] is True
    assert both_approved["human_gates"]["status"] == "clear"
    assert both_approved["blocked"] is False
    assert both_approved["routing"]["tier"] == "worker"


def test_approved_human_gate_does_not_keep_planning_on_frontier():
    case = load_fixture("security_gate.json")["input"]
    case["stage"] = "planning"

    result = load_policy().evaluate_policy(
        case, human_decisions={"security_sensitive": "approved"}
    )

    assert result["human_gates"]["status"] == "clear"
    assert result["routing"]["tier"] == "worker"


@pytest.mark.parametrize(
    "stage",
    ("implementation", "tests", "documentation", "wiki", "publication"),
)
def test_rejected_human_gate_blocks_downstream_work(stage):
    case = load_fixture("security_gate.json")["input"]
    case["stage"] = stage

    result = load_policy().evaluate_policy(
        case, human_decisions={"security_sensitive": "rejected"}
    )

    assert result["human_gates"]["status"] == "rejected"
    assert result["human_gates"]["rejected"] == ["security_sensitive"]
    assert result["blocked"] is True
    assert result["routing"]["tier"] == "none"
    assert "human rejects" in result["routing"]["reason"]


def test_rejected_human_gate_routes_planning_to_alternatives():
    case = load_fixture("security_gate.json")["input"]
    case["stage"] = "planning"

    result = load_policy().evaluate_policy(
        case, human_decisions={"security_sensitive": "rejected"}
    )

    assert result["human_gates"]["status"] == "rejected"
    assert result["blocked"] is False
    assert result["routing"]["tier"] == "frontier"
    assert "alternatives" in result["routing"]["reason"]


def test_open_human_gate_blocks_security_repair():
    case = load_fixture("security_repair.json")["input"]
    decisions = {}

    result = load_policy().evaluate_policy(case, human_decisions=decisions)

    assert result["human_gates"]["open"] == ["security_sensitive"]
    assert result["blocked"] is True
    assert result["routing"]["tier"] == "none"


def test_rejected_human_gate_blocks_security_repair():
    case = load_fixture("safe_repair.json")["input"]
    case["repair"]["change_surfaces"] = ["security_boundary"]

    result = load_policy().evaluate_policy(
        case, human_decisions={"security_sensitive": "rejected"}
    )

    assert result["human_gates"]["status"] == "rejected"
    assert result["blocked"] is True
    assert result["routing"]["tier"] == "none"


def test_ticket_metadata_cannot_supply_a_human_approval():
    policy = load_policy()
    case = load_fixture("security_gate.json")["input"]
    case["ticket"]["human_decisions"] = {"security_sensitive": "approved"}

    with pytest.raises(policy.PolicyInputError, match="ticket has unknown keys"):
        policy.evaluate_policy(case)


def test_case_metadata_cannot_supply_a_human_approval():
    policy = load_policy()
    case = load_fixture("security_gate.json")["input"]
    case["human_decisions"] = {"security_sensitive": "approved"}

    with pytest.raises(policy.PolicyInputError, match="input has unknown keys"):
        policy.evaluate_policy(case)


def test_security_review_can_inform_an_open_human_gate():
    case = load_fixture("security_gate.json")["input"]
    case["stage"] = "review"
    case["review_lane"] = "security"

    result = load_policy().evaluate_policy(case)

    assert result["human_gates"]["open"] == ["security_sensitive"]
    assert result["blocked"] is False
    assert result["routing"]["tier"] == "frontier"


@pytest.mark.parametrize(
    "stage",
    ("implementation", "tests", "documentation", "wiki", "repair", "publication"),
)
def test_open_human_gate_blocks_downstream_work(stage):
    case = load_fixture("security_gate.json")["input"]
    case["stage"] = stage
    if stage == "repair":
        case["repair"] = {
            "affected_axes": ["security"],
            "severity": "medium",
            "change_surfaces": [],
        }

    result = load_policy().evaluate_policy(case)

    assert result["blocked"] is True
    assert result["routing"]["tier"] == "none"


@pytest.mark.parametrize(
    "stage", ("exploration", "implementation", "review", "synthesis")
)
def test_unresolved_classification_blocks_worker_stages(stage):
    case = load_fixture("ambiguous_intake.json")["input"]
    case["stage"] = stage
    if stage == "review":
        case["review_lane"] = "behavior"

    result = load_policy().evaluate_policy(case)

    assert result["blocked"] is True
    assert result["routing"]["tier"] == "none"
    assert "work classification" in result["routing"]["reason"]


def test_final_synthesis_uses_frontier_after_a_boundary_change():
    case = load_fixture("public_contract.json")["input"]
    case["stage"] = "synthesis"

    result = load_policy().evaluate_policy(case)

    assert result["routing"]["tier"] == "frontier"
    assert "boundary" in result["routing"]["reason"]


def test_code_review_checks_are_ordered_before_model_review():
    case = load_fixture("larger_feature.json")["input"]
    case["stage"] = "review"
    case["review_lane"] = "behavior"

    result = load_policy().evaluate_policy(case)

    assert result["routing"]["tier"] == "worker"
    assert result["required_checks"] == [
        "plan_lint",
        "sensitive_content_scan",
        "focused_tests",
        "typecheck",
        "full_test_suite",
        "git_diff_check",
    ]


@pytest.mark.parametrize(
    "stage", ("implementation", "tests", "documentation", "wiki", "review")
)
def test_migration_checks_stay_focused_without_full_suite(stage):
    case = load_fixture("larger_feature.json")["input"]
    case["ticket"]["change_surfaces"].append("migration")
    case["stage"] = stage
    if stage == "review":
        case["review_lane"] = "behavior"

    result = load_policy().evaluate_policy(
        case, human_decisions={"major_architecture": "approved"}
    )

    assert "focused_tests" in result["required_checks"]
    assert "full_test_suite" not in result["required_checks"]


def test_documentation_review_without_a_plan_skips_plan_link_checks():
    case = load_fixture("documentation_review.json")["input"]
    case["plan"]["present"] = False
    case["plan"]["paths"] = []

    result = load_policy().evaluate_policy(case)

    assert result["required_checks"] == ["sensitive_content_scan", "git_diff_check"]


def test_policy_rejects_add_status_for_plan_artifacts():
    policy = load_policy()
    case = load_fixture("minor_documentation.json")["input"]
    case["plan"]["paths"].append(
        {"role": "spec", "path": "new-spec.md", "status": "add"}
    )

    with pytest.raises(policy.PolicyInputError, match="add is only valid for source"):
        policy.evaluate_policy(case)


def test_policy_rejects_multiple_flow_artifacts():
    policy = load_policy()
    case = load_fixture("minor_documentation.json")["input"]
    case["plan"]["paths"] = [
        {"role": "flow", "path": "first.mmd", "status": "existing"},
        {"role": "flow", "path": "second.mmd", "status": "existing"},
    ]
    case["plan"]["flow_path"] = "first.mmd"

    with pytest.raises(policy.PolicyInputError, match="only one flow path"):
        policy.evaluate_policy(case)


def test_task_kind_does_not_change_minor_scope_classification():
    policy = load_policy()
    fixture = load_fixture("minor_documentation.json")
    for kind in ("documentation", "bugfix", "feature", "refactor", "investigation", "other"):
        case = json.loads(json.dumps(fixture["input"]))
        case["ticket"]["work_kind"] = kind

        result = policy.evaluate_policy(case)

        assert result["classification"]["kind"] == kind
        assert result["classification"]["size"] == "minor"


def test_architecture_review_uses_frontier_route():
    case = load_fixture("minor_documentation.json")["input"]
    case["stage"] = "review"
    case["review_lane"] = "architecture"

    result = load_policy().evaluate_policy(case)

    assert result["routing"]["tier"] == "frontier"
    assert "architecture" in result["routing"]["reason"]


def test_policy_cli_returns_a_structured_decision(tmp_path):
    case = load_fixture("larger_feature.json")["input"]
    case_path = tmp_path / "case.json"
    case_path.write_text(json.dumps(case), encoding="utf-8")
    command = [sys.executable, str(POLICY), str(case_path)]
    result = subprocess.run(command, capture_output=True, text=True, check=True)

    decision = json.loads(result.stdout)
    assert decision["classification"]["size"] == "larger"
    assert decision["routing"]["tier"] == "frontier"


def test_policy_cli_rejects_duplicate_json_keys(tmp_path):
    case = load_fixture("minor_documentation.json")["input"]
    case_text = json.dumps(case).replace(
        '"work_kind": "documentation"',
        '"work_kind": "documentation", "work_kind": "documentation"',
    )
    case_path = tmp_path / "case.json"
    case_path.write_text(case_text, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, str(POLICY), str(case_path)],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 2
    assert json.loads(result.stderr) == {"error": "duplicate JSON key: work_kind"}


def test_policy_cli_takes_human_decision_separately_from_case_file(tmp_path):
    case = load_fixture("security_gate.json")["input"]
    case_path = tmp_path / "case.json"
    case_path.write_text(json.dumps(case), encoding="utf-8")
    command = [
        sys.executable,
        str(POLICY),
        str(case_path),
        "--human-decision",
        "security_sensitive=approved",
    ]

    result = subprocess.run(command, capture_output=True, text=True, check=True)

    decision = json.loads(result.stdout)
    assert decision["human_gates"]["approved"] == ["security_sensitive"]
    assert decision["blocked"] is False
