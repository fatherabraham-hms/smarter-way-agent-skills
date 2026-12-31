import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


ROOT = Path(__file__).parents[1]
LINTER = ROOT / ".agents/skills/smart-chief-of-staff/scripts/plan_lint.py"
FIXTURES = ROOT / "tests/fixtures/smart_chief_policy"
VALID_PLAN = FIXTURES / "plans/minor/plan.md"


def lint(
    tmp_path,
    case,
    plan_text=None,
    spec_text=None,
    source_text=None,
    case_text=None,
    plan_bytes=None,
    spec_bytes=None,
):
    shutil.copytree(FIXTURES / "plans/minor", tmp_path, dirs_exist_ok=True)
    plan_path = tmp_path / "plan.md"
    if plan_text is not None:
        plan_path.write_text(plan_text, encoding="utf-8")
    if plan_bytes is not None:
        plan_path.write_bytes(plan_bytes)
    if spec_text is not None:
        (tmp_path / "spec.md").write_text(spec_text, encoding="utf-8")
    if spec_bytes is not None:
        (tmp_path / "spec.md").write_bytes(spec_bytes)
    if source_text is not None:
        (tmp_path / "README.md").write_text(source_text, encoding="utf-8")
    case_path = tmp_path / "case.json"
    case_path.write_text(json.dumps(case) if case_text is None else case_text, encoding="utf-8")
    command = [
        sys.executable,
        str(LINTER),
        "--case",
        str(case_path),
        "--plan",
        str(plan_path),
        "--repo-root",
        str(tmp_path),
    ]
    return subprocess.run(command, capture_output=True, text=True)


def scan_file(tmp_path, filename, text):
    artifact = tmp_path / filename
    artifact.write_text(text, encoding="utf-8")
    command = [
        sys.executable,
        str(LINTER),
        "--scan-only",
        "--repo-root",
        str(tmp_path),
        "--file",
        str(artifact),
    ]
    return subprocess.run(command, capture_output=True, text=True)


def test_valid_minor_plan_passes_with_concrete_existing_paths(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))

    result = lint(tmp_path, case)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}


def test_plan_lint_cli_rejects_duplicate_json_keys(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case_text = json.dumps(case).replace(
        '"present": true', '"present": true, "present": false'
    )

    result = lint(tmp_path, case, case_text=case_text)

    assert result.returncode == 2
    assert json.loads(result.stderr) == {
        "error": "duplicate JSON key: present",
        "status": "invalid",
    }


def test_linked_glossary_and_blueprint_artifacts_are_accepted(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["plan"]["paths"].extend(
        [
            {"role": "glossary", "path": "GLOSSARY.md", "status": "existing"},
            {"role": "blueprint", "path": "blueprint.md", "status": "existing"},
        ]
    )
    plan = VALID_PLAN.read_text(encoding="utf-8")
    plan = plan.replace(
        "No domain terms change.",
        "No domain terms change. See [glossary](GLOSSARY.md), "
        "[blueprint](blueprint.md), and [unchanged module](unchanged.md).",
    )
    plan = plan.replace(
        "| spec | spec.md | existing |",
        "| spec | spec.md | existing |\n"
        "| glossary | GLOSSARY.md | existing |\n"
        "| blueprint | blueprint.md | existing |",
    )
    (tmp_path / "GLOSSARY.md").write_text("# Glossary\n", encoding="utf-8")
    (tmp_path / "blueprint.md").write_text("# Blueprint\n", encoding="utf-8")
    (tmp_path / "unchanged.md").write_text("# Existing file\n", encoding="utf-8")

    result = lint(tmp_path, case, plan_text=plan)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}


@pytest.mark.parametrize(
    "sensitive_value",
    (
        "test.person@example.com",
        "api_key=abcdefghijklmnop",
        "415-555-0137",
        "AWS_SECRET_ACCESS_KEY=abcdefghijklmnop",
        "ASIA1234567890123456",
        "OPENAI_API_KEY=sk-proj-abcdefghijklmnopqrstuvwx",
        "sk-proj-abcdefghijklmnopqrstuvwx",
        "AKIA1234567890123456",
        "github_pat_aaaaaaaaaaaaaaaaaaaa",
        "xoxb-0123456789abcdefghijklmnop",
        "DATABASE_URL=postgres://alice:secret@127.0.0.1/app",
        "-----BEGIN PRIVATE KEY-----",
        "ghp_aaaaaaaaaaaaaaaaaaaa",
        "glpat-aaaaaaaaaaaaaaaaaaaa",
        "eyJaaaaaaaaaa.bbbbbbbbbb.cccccccccc",
        "Bearer aaaaaaaaaaaa",
        "123-45-6789",
        "4111111111111111",
        "+44 20 7946 0958",
        "AIza12345678901234567890123456789012345",
    ),
)
def test_sensitive_content_reports_exact_artifact_and_line(tmp_path, sensitive_value):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    spec = (FIXTURES / "plans/minor/spec.md").read_text(encoding="utf-8")
    result = lint(tmp_path, case, spec_text=f"{spec}\nSensitive value: {sensitive_value}\n")

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["findings"] == [
        {
            "code": "PL010",
            "line": 5,
            "message": "possible personal or secret data",
            "path": "spec.md",
        }
    ]


def test_new_source_path_does_not_need_a_placeholder_file(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["ticket"]["work_kind"] = "feature"
    case["ticket"]["change_surfaces"] = ["module"]
    case["plan"]["paths"].append(
        {"role": "source", "path": "src/new_module.py", "status": "add"}
    )
    plan = VALID_PLAN.read_text(encoding="utf-8")
    plan = plan.replace("Work kind: documentation", "Work kind: feature")
    plan = plan.replace("Work class: minor", "Work class: larger")
    plan = plan.replace("Audit depth: compact", "Audit depth: full_six_axis")
    plan = plan.replace(
        "| spec | spec.md | existing |",
        "| spec | spec.md | existing |\n| source | src/new_module.py | add |",
    )
    plan += "\n## Phases\n### Phase 1\nQuality gate: focused tests pass.\n"

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 0
    assert report == {"findings": [], "status": "pass"}
    assert not (tmp_path / "src/new_module.py").exists()


def test_existing_path_must_exist(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["plan"]["paths"][0]["path"] = "missing.md"
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "| source | README.md | existing |",
        "| source | missing.md | existing |",
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL007"
        and finding["message"] == "existing path does not exist: missing.md"
        for finding in report["findings"]
    )


def test_declared_path_cannot_escape_repository_root(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["plan"]["paths"][0]["path"] = "../outside.md"
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "| source | README.md | existing |",
        "| source | ../outside.md | existing |",
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(finding["code"] == "PL005" for finding in report["findings"])


def test_glossary_terms_must_have_definitions(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["plan"]["glossary_terms"] = ["Widget"]
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "No domain terms change.", "- Gadget: a setup item."
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL011"
        and finding["message"] == "glossary term has no definition: Widget"
        for finding in report["findings"]
    )


def test_classification_must_match_policy_metadata(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "Work class: minor", "Work class: larger"
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(finding["code"] == "PL003" for finding in report["findings"])


def test_required_plan_section_cannot_be_empty(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "Not applicable. No runtime behavior changes.", ""
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL001"
        and finding["message"] == "required section is empty: ## Feature flags"
        for finding in report["findings"]
    )


def test_headings_inside_markdown_fences_do_not_satisfy_plan_shape(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = "```markdown\n" + VALID_PLAN.read_text(encoding="utf-8") + "\n```\n"

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL001"
        and finding["message"] == "missing required heading: ## Scope"
        for finding in report["findings"]
    )

    commented = "<!--\n" + VALID_PLAN.read_text(encoding="utf-8") + "\n-->\n"
    result = lint(tmp_path, case, plan_text=commented)
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL001"
        and finding["message"] == "missing required heading: ## Scope"
        for finding in report["findings"]
    )


def test_markdown_links_inside_fences_are_not_checked_as_rendered_links(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8") + "\n```markdown\n[Example](missing.md)\n```\n"

    result = lint(tmp_path, case, plan_text=plan)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}


def test_runtime_flow_plan_uses_a_separate_linked_diagram(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["ticket"]["work_kind"] = "feature"
    case["ticket"]["change_surfaces"] = ["runtime_flow"]
    case["plan"]["flow_path"] = "flow.mmd"
    case["plan"]["paths"].extend(
        [
            {"role": "source", "path": "src/new_flow.py", "status": "add"},
            {"role": "flow", "path": "flow.mmd", "status": "existing"},
        ]
    )
    plan = VALID_PLAN.read_text(encoding="utf-8")
    plan = plan.replace("Work kind: documentation", "Work kind: feature")
    plan = plan.replace("Work class: minor", "Work class: larger")
    plan = plan.replace("Audit depth: compact", "Audit depth: full_six_axis")
    plan = plan.replace(
        "See the [spec](spec.md).",
        "See the [spec](spec.md) and [flow](flow.mmd).",
    )
    plan = plan.replace(
        "| spec | spec.md | existing |",
        "| spec | spec.md | existing |\n"
        "| source | src/new_flow.py | add |\n"
        "| flow | flow.mmd | existing |",
    )
    plan += "\n## Phases\n### Phase 1\nQuality gate: focused tests pass.\n"

    def run_with_flow(plan_text, spec_text, flow_text="flowchart TD\n  A --> B\n"):
        (tmp_path / "flow.mmd").write_text(flow_text, encoding="utf-8")
        return lint(
            tmp_path,
            case,
            plan_text=plan_text,
            spec_text=spec_text,
        )

    spec = "# Flow change\n\n[Flow diagram](flow.mmd)\n"
    result = run_with_flow(plan, spec)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}

    missing_plan_link = run_with_flow(
        plan.replace(" and [flow](flow.mmd)", ""), spec
    )
    missing_plan_report = json.loads(missing_plan_link.stdout)
    assert any(
        finding["path"] == "plan.md"
        and finding["message"] == "flow diagram must be linked from the plan"
        for finding in missing_plan_report["findings"]
    )

    missing_spec_link = run_with_flow(plan, "# Flow change\n")
    missing_spec_report = json.loads(missing_spec_link.stdout)
    assert any(
        finding["path"] == "spec.md"
        and finding["message"] == "flow diagram must be linked from the spec"
        for finding in missing_spec_report["findings"]
    )

    empty_flow = run_with_flow(plan, spec, flow_text="not a diagram\n")
    empty_flow_report = json.loads(empty_flow.stdout)
    assert empty_flow.returncode == 1
    assert any(
        finding["code"] == "PL009"
        and finding["message"] == "flow artifact has no Mermaid diagram: flow.mmd"
        for finding in empty_flow_report["findings"]
    )

    inline = plan + "\n```mermaid\nflowchart TD\n```\n"
    result = lint(tmp_path, case, plan_text=inline, spec_text=spec)
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(finding["code"] == "PL009" for finding in report["findings"])

    tilde_inline = plan + "\n~~~mermaid\nflowchart TD\n~~~\n"
    result = lint(tmp_path, case, plan_text=tilde_inline, spec_text=spec)
    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(finding["code"] == "PL009" for finding in report["findings"])


def test_markdown_flow_artifact_accepts_tilde_mermaid_fence(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["ticket"]["work_kind"] = "feature"
    case["ticket"]["change_surfaces"] = ["runtime_flow"]
    case["plan"]["flow_path"] = "flow.md"
    case["plan"]["paths"].extend(
        [
            {"role": "source", "path": "src/new_flow.py", "status": "add"},
            {"role": "flow", "path": "flow.md", "status": "existing"},
        ]
    )
    plan = VALID_PLAN.read_text(encoding="utf-8")
    plan = plan.replace("Work kind: documentation", "Work kind: feature")
    plan = plan.replace("Work class: minor", "Work class: larger")
    plan = plan.replace("Audit depth: compact", "Audit depth: full_six_axis")
    plan = plan.replace(
        "See the [spec](spec.md).",
        "See the [spec](spec.md) and [flow](flow.md).",
    )
    plan = plan.replace(
        "| spec | spec.md | existing |",
        "| spec | spec.md | existing |\n"
        "| source | src/new_flow.py | add |\n"
        "| flow | flow.md | existing |",
    )
    plan += "\n## Phases\n### Phase 1\nQuality gate: focused tests pass.\n"
    (tmp_path / "flow.md").write_text(
        "~~~mermaid\nflowchart TD\n  A --> B\n~~~\n", encoding="utf-8"
    )

    result = lint(
        tmp_path,
        case,
        plan_text=plan,
        spec_text="# Flow update\n\n[Flow](flow.md)\n",
    )

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}

    (tmp_path / "flow.md").write_text("~~~mermaid\n~~~\n", encoding="utf-8")
    empty = lint(
        tmp_path,
        case,
        plan_text=plan,
        spec_text="# Flow update\n\n[Flow](flow.md)\n",
    )
    empty_report = json.loads(empty.stdout)
    assert empty.returncode == 1
    assert any(
        finding["code"] == "PL009"
        and finding["message"] == "flow artifact has no Mermaid diagram: flow.md"
        for finding in empty_report["findings"]
    )


def test_changed_markdown_reports_a_broken_local_link(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    result = lint(tmp_path, case, source_text="# Setup\n\n[Broken](missing.md)\n")

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["path"] == "README.md"
        and finding["line"] == 3
        and finding["code"] == "PL015"
        for finding in report["findings"]
    )


def test_valid_angle_and_tel_links_do_not_fail_plan_lint(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["plan"]["paths"].append(
        {"role": "source", "path": "guide_(draft_(old)).md", "status": "existing"}
    )
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)",
        "[spec](<spec.md>) and [support](tel:911) "
        "and [draft guide](guide_(draft_(old)).md)",
    )
    plan = plan.replace(
        "| spec | spec.md | existing |",
        "| spec | spec.md | existing |\n"
        "| source | guide_(draft_(old)).md | existing |",
    )
    (tmp_path / "guide_(draft_(old)).md").write_text("# Guide\n", encoding="utf-8")

    result = lint(tmp_path, case, plan_text=plan)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}


def test_reference_style_markdown_links_validate_their_definitions(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)", "[spec][plan-spec]"
    )
    plan += "\n[plan-spec]: spec.md\n"

    result = lint(tmp_path, case, plan_text=plan)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}


def test_defined_reference_to_missing_file_fails_lint(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)", "[spec][plan-spec]"
    )
    plan += "\n[plan-spec]: missing.md\n"

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL008"
        and finding["message"] == "local link is not listed in changed paths: missing.md"
        for finding in report["findings"]
    )


def test_undefined_reference_style_markdown_link_fails_lint(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)", "[spec][missing-spec]"
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL015"
        and finding["message"] == "undefined Markdown reference: missing-spec"
        for finding in report["findings"]
    )


def test_nested_markdown_link_label_still_checks_its_destination(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)", "[spec [with details]](missing.md)"
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL008"
        and finding["message"] == "local link is not listed in changed paths: missing.md"
        for finding in report["findings"]
    )


def test_encoded_nul_link_reports_a_structured_path_finding(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)", "[spec](spec.md) [invalid](bad%00.md)"
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL005"
        and finding["message"] == "Markdown link destination has control characters"
        for finding in report["findings"]
    )


def test_url_encoded_path_traversal_is_rejected(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)", "[spec](%2e%2e/private.md)"
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL005"
        and finding["message"] == "local link must stay inside repository root"
        for finding in report["findings"]
    )


@pytest.mark.parametrize(
    "unsafe_link",
    (
        "javascript:alert(1)",
        "javascript&#58;alert(1)",
        "data:text/plain,private",
        "file:///etc/passwd",
    ),
)
def test_unsafe_uri_schemes_are_rejected(tmp_path, unsafe_link):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)", f"[external]({unsafe_link})"
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["code"] == "PL017"
        and finding["message"].startswith("unsupported Markdown link scheme")
        for finding in report["findings"]
    )


def test_compact_plan_word_budget_is_enforced(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan_at_limit = "word " * 500
    accepted = lint(tmp_path, case, plan_text=plan_at_limit)
    accepted_findings = json.loads(accepted.stdout)["findings"]
    assert not any(finding["code"] == "PL012" for finding in accepted_findings)

    plan_over_limit = "word " * 501

    result = lint(tmp_path, case, plan_text=plan_over_limit)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(finding["code"] == "PL012" for finding in report["findings"])


def test_compact_spec_word_budget_is_enforced(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    result = lint(tmp_path, case, spec_text="setup " * 501)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["path"] == "spec.md" and finding["code"] == "PL012"
        for finding in report["findings"]
    )


def test_compact_spec_at_word_budget_passes(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    spec_at_limit = "setup " * 500

    result = lint(tmp_path, case, spec_text=spec_at_limit)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}


@pytest.mark.parametrize(
    "filename,source,expected_line",
    (
        (
            "query.py",
            'cursor.execute("SELECT * FROM users WHERE name LIKE \'%alice%\' AND id = %s", (user_id,))\n',
            1,
        ),
        (
            "query.py",
            'cursor.execute("""SELECT * FROM users\nWHERE name ILIKE \'%alice\'\nAND id = %s""", (user_id,))\n',
            2,
        ),
        (
            "query.py",
            'cursor.execute("SELECT * FROM users WHERE name LIKE \'%\' || %s || \'%\'", (name,))\n',
            1,
        ),
        (
            "query.sql",
            "SELECT * FROM users\nWHERE name LIKE '%alice%'\nAND id = %s;\n",
            2,
        ),
        (
            "query.py",
            'cursor.execute("SELECT * FROM users WHERE name LIKE \'%and%\' AND id = %s", (user_id,))\n',
            1,
        ),
        (
            "query.py",
            'cursor.execute("SELECT * FROM users WHERE name LIKE \'%x%\'" + " AND id = %s", (user_id,))\n',
            1,
        ),
        (
            "query.py",
            'cursor.execute("SELECT * FROM users WHERE name LIKE "\n    "\'%alice%\'"\n    " AND id = %s", (user_id,))\n',
            2,
        ),
        (
            "query.sql",
            "SELECT * FROM users WHERE name LIKE '%a; b%' AND id = %s;\n",
            1,
        ),
        (
            "query.py",
            'cursor.execute(f"SELECT * FROM users WHERE name LIKE \'%{term}%\' AND id = %s", (user_id,))\n',
            1,
        ),
        (
            "query.py",
            'query = "SELECT * FROM users WHERE name LIKE \'%x%\' " + clause + " AND id = %s"\n',
            1,
        ),
        (
            "query.sql",
            "SELECT * FROM users WHERE name LIKE $$%x%$$ AND id = %s;\n",
            1,
        ),
        (
            "query.sql",
            "SELECT * FROM users WHERE name LIKE E'%a\\'b%' AND id = %s;\n",
            1,
        ),
        (
            "query.sql",
            "EXPLAIN SELECT * FROM users WHERE name LIKE '%x%' AND id = %s;\n",
            1,
        ),
    ),
)
def test_sql_wildcard_with_pyformat_placeholder_reports_pl018(
    tmp_path, filename, source, expected_line
):
    result = scan_file(tmp_path, filename, source)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert report["findings"] == [
        {
            "code": "PL018",
            "line": expected_line,
            "message": "unescaped % in SQL LIKE pattern with %s placeholder; use %% for literal percent",
            "path": filename,
        }
    ]


@pytest.mark.parametrize(
    "filename,source",
    (
        (
            "query.py",
            'cursor.execute("SELECT * FROM users WHERE name LIKE \'%%alice%%\' AND id = %s", (user_id,))\n',
        ),
        ("query.py", 'cursor.execute("SELECT * FROM users WHERE name LIKE \'%s\'", (name,))\n'),
        ("query.py", 'cursor.execute("SELECT * FROM users WHERE name LIKE \'%alice%\'")\n'),
        ("query.py", 'cursor.execute("SELECT * FROM users WHERE name LIKE \'%%%s\'", (name,))\n'),
        ("query.py", 'message = "format %s: 100%"\n'),
        ("query.py", 'remainder = value % 3\n'),
        (
            "query.py",
            'description = "Example SQL: SELECT * FROM users WHERE name LIKE \'%x%\' AND id = %s"\n',
        ),
        (
            "query.py",
            '# cursor.execute("SELECT * FROM users WHERE name LIKE \'%alice%\' AND id = %s")\n',
        ),
        (
            "query.py",
            'cursor.execute("SELECT * FROM users WHERE name LIKE \'%\' AND label = \'%%s\'")\n',
        ),
        ("query.sql", "SELECT * FROM users WHERE name LIKE '%%alice%%' AND id = %s;\n"),
        ("query.sql", "-- SELECT * FROM users WHERE name LIKE '%alice%' AND id = %s;\n"),
        ("query.txt", "SQL: SELECT * FROM users WHERE name LIKE '%alice%' AND id = %s\n"),
    ),
)
def test_sql_wildcard_scan_accepts_escaped_or_unrelated_percent(
    tmp_path, filename, source
):
    result = scan_file(tmp_path, filename, source)

    assert result.returncode == 0
    assert json.loads(result.stdout) == {"findings": [], "status": "pass"}


def test_plan_lint_checks_declared_python_source_for_sql_wildcards(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["ticket"]["work_kind"] = "feature"
    case["ticket"]["change_surfaces"] = ["internal_logic"]
    case["plan"]["paths"].append(
        {"role": "source", "path": "query.py", "status": "existing"}
    )
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "Work kind: documentation", "Work kind: feature"
    )
    plan = plan.replace(
        "| source | README.md | existing |",
        "| source | README.md | existing |\n| source | query.py | existing |",
    )
    (tmp_path / "query.py").write_text(
        'cursor.execute("SELECT * FROM users WHERE name LIKE \'%alice%\' AND id = %s", (user_id,))\n',
        encoding="utf-8",
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["path"] == "query.py" and finding["code"] == "PL018"
        for finding in report["findings"]
    )


def test_sensitive_scan_runs_without_a_plan(tmp_path):
    artifact = tmp_path / "ticket.json"
    artifact.write_text('{"contact": "test.person@example.com"}\n', encoding="utf-8")
    command = [
        sys.executable,
        str(LINTER),
        "--scan-only",
        "--repo-root",
        str(tmp_path),
        "--file",
        str(artifact),
    ]

    result = subprocess.run(command, capture_output=True, text=True)

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "findings": [
            {
                "code": "PL010",
                "line": 1,
                "message": "possible personal or secret data",
                "path": "ticket.json",
            }
        ],
        "status": "fail",
    }


def test_plan_lint_scans_existing_non_markdown_source_paths(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["ticket"]["work_kind"] = "feature"
    case["ticket"]["change_surfaces"] = ["internal_logic"]
    case["plan"]["paths"].append(
        {"role": "source", "path": "config.py", "status": "existing"}
    )
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "Work kind: documentation", "Work kind: feature"
    )
    plan = plan.replace(
        "| source | README.md | existing |",
        "| source | README.md | existing |\n| source | config.py | existing |",
    )
    (tmp_path / "config.py").write_text(
        "API_KEY = 'abcdefghijklmnop'\n", encoding="utf-8"
    )

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["path"] == "config.py" and finding["code"] == "PL010"
        for finding in report["findings"]
    )


def test_plan_lint_scans_an_added_source_file_after_implementation(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["ticket"]["work_kind"] = "feature"
    case["ticket"]["change_surfaces"] = ["module"]
    case["plan"]["paths"].append(
        {"role": "source", "path": "src/new_module.py", "status": "add"}
    )
    plan = VALID_PLAN.read_text(encoding="utf-8")
    plan = plan.replace("Work kind: documentation", "Work kind: feature")
    plan = plan.replace("Work class: minor", "Work class: larger")
    plan = plan.replace("Audit depth: compact", "Audit depth: full_six_axis")
    plan = plan.replace(
        "| spec | spec.md | existing |",
        "| spec | spec.md | existing |\n| source | src/new_module.py | add |",
    )
    plan += "\n## Phases\n### Phase 1\nQuality gate: focused tests pass.\n"
    source = tmp_path / "src/new_module.py"
    source.parent.mkdir()
    source.write_text("API_KEY = 'abcdefghijklmnop'\n", encoding="utf-8")

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["path"] == "src/new_module.py" and finding["code"] == "PL010"
        for finding in report["findings"]
    )


def test_sensitive_scan_returns_a_structured_error_for_invalid_utf8(tmp_path):
    artifact = tmp_path / "invalid.txt"
    artifact.write_bytes(b"\xff")
    command = [
        sys.executable,
        str(LINTER),
        "--scan-only",
        "--repo-root",
        str(tmp_path),
        "--file",
        str(artifact),
    ]

    result = subprocess.run(command, capture_output=True, text=True)

    assert result.returncode == 1
    assert json.loads(result.stdout)["findings"] == [
        {
            "code": "PL016",
            "line": 1,
            "message": "cannot read scan file",
            "path": "invalid.txt",
        }
    ]


@pytest.mark.parametrize(
    "artifact,expected_path,expected_message",
    (
        ("plan", "plan.md", "cannot read plan file"),
        ("spec", "spec.md", "cannot read artifact"),
    ),
)
def test_invalid_utf8_in_plan_artifacts_returns_a_finding(
    tmp_path,
    artifact,
    expected_path,
    expected_message,
):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    result = lint(
        tmp_path,
        case,
        plan_bytes=b"\xff" if artifact == "plan" else None,
        spec_bytes=b"\xff" if artifact == "spec" else None,
    )

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["path"] == expected_path
        and finding["code"] == "PL016"
        and finding["message"] == expected_message
        for finding in report["findings"]
    )


def test_sensitive_scan_rejects_files_outside_repository_root(tmp_path):
    external = tmp_path.parent / f"external-{tmp_path.name}.txt"
    external.write_text("nothing sensitive\n", encoding="utf-8")
    command = [
        sys.executable,
        str(LINTER),
        "--scan-only",
        "--repo-root",
        str(tmp_path),
        "--file",
        f"../{external.name}",
    ]

    result = subprocess.run(command, capture_output=True, text=True)

    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert any(
        finding["code"] == "PL005"
        and finding["message"] == "scan path must stay inside repository root"
        for finding in report["findings"]
    )


def test_plan_symlink_loop_returns_a_structured_finding(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case_path = tmp_path / "case.json"
    case_path.write_text(json.dumps(case), encoding="utf-8")
    plan_path = tmp_path / "loop.md"
    try:
        plan_path.symlink_to(plan_path.name)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")
    command = [
        sys.executable,
        str(LINTER),
        "--case",
        str(case_path),
        "--plan",
        str(plan_path),
        "--repo-root",
        str(tmp_path),
    ]

    result = subprocess.run(command, capture_output=True, text=True)

    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "findings": [
            {
                "code": "PL016",
                "line": 1,
                "message": "cannot read plan file",
                "path": "loop.md",
            }
        ],
        "status": "fail",
    }


def test_existing_artifact_symlink_cannot_escape_repository_root(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    case["plan"]["paths"].append(
        {"role": "source", "path": "outside.md", "status": "existing"}
    )
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "| spec | spec.md | existing |",
        "| spec | spec.md | existing |\n| source | outside.md | existing |",
    )
    external = tmp_path.parent / f"external-{tmp_path.name}.md"
    try:
        (tmp_path / "outside.md").symlink_to(external)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["path"] == "plan.md"
        and finding["code"] == "PL005"
        for finding in report["findings"]
    )


def test_markdown_link_symlink_cannot_escape_repository_root(tmp_path):
    case = json.loads((FIXTURES / "plan_lint_minor.json").read_text(encoding="utf-8"))
    plan = VALID_PLAN.read_text(encoding="utf-8").replace(
        "[spec](spec.md)", "[spec](spec.md) and [outside](outside.md)"
    )
    external = tmp_path.parent / f"external-link-{tmp_path.name}.md"
    try:
        (tmp_path / "outside.md").symlink_to(external)
    except OSError as error:
        pytest.skip(f"symlinks are unavailable: {error}")

    result = lint(tmp_path, case, plan_text=plan)

    report = json.loads(result.stdout)
    assert result.returncode == 1
    assert any(
        finding["path"] == "plan.md"
        and finding["code"] == "PL005"
        and finding["message"] == "local link must stay inside repository root"
        for finding in report["findings"]
    )
