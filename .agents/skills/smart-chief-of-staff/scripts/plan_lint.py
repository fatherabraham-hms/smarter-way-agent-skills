#!/usr/bin/env python3
"""Check plan structure, sensitive content, and SQL placeholders before review."""

from __future__ import annotations

import argparse
import ast
from html import unescape
import io
import json
import re
import sys
import tokenize
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict
from urllib.parse import unquote, urlsplit

from work_policy import (
    OUTPUT_BUDGETS,
    PlanPath,
    PolicyInput,
    PolicyDecision,
    PolicyInputError,
    evaluate_policy,
    parse_policy_input,
    unique_object,
)


__all__ = ["lint_plan", "main"]


class LintFinding(TypedDict):
    path: str
    line: int
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class MarkdownLink:
    start: int
    target: str
    malformed: bool
    error: str | None = None


@dataclass(frozen=True, slots=True)
class PlanDocument:
    path: Path
    root: Path
    display_path: str
    text: str
    markdown_text: str
    sections: dict[str, tuple[int, str]]
    headings: list[tuple[int, int, str]]

REQUIRED_HEADINGS = (
    "Scope",
    "Work classification",
    "Changed paths",
    "Glossary",
    "Possible security vulnerabilities",
    "Feature flags",
    "Unit tests",
    "UI surfaces",
    "Existing behavior to preserve",
    "Verification",
)
PLACEHOLDER_PATH = re.compile(
    r"(?:^|[/_. -])(?:tbd|todo)(?:$|[/_. -])|<[^>]+>|\.\.\.",
    re.IGNORECASE,
)
INLINE_MERMAID = re.compile(
    r"^\s*(?:`{3,}|~{3,})\s*mermaid\b",
    re.IGNORECASE | re.MULTILINE,
)
MERMAID_FENCE_OPEN = re.compile(r"^\s*(`{3,}|~{3,})\s*mermaid\b", re.IGNORECASE)
MERMAID_FENCE_CLOSE = re.compile(r"^\s*(`{3,}|~{3,})\s*$")
MERMAID_DECLARATION = re.compile(
    r"(?im)^\s*(?:flowchart|graph|sequenceDiagram|stateDiagram|erDiagram|"
    r"classDiagram|journey|gantt|pie|mindmap|timeline|gitGraph|sankey-beta|"
    r"xychart-beta|block-beta|architecture-beta|quadrantChart|requirementDiagram|"
    r"C4Context)\b"
)
REFERENCE_DEFINITION = re.compile(r"(?im)^\s*\[([^\]]+)\]:\s*(\S+)")
REFERENCE_USE = re.compile(r"(?<!!)!?\[([^\]]+)\]\[([^\]]*)\]")
SENSITIVE_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|"
        r"github_pat_[A-Za-z0-9_]{20,})\b"
    ),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\b(?:xox[baprs]-[A-Za-z0-9-]{20,}|AIza[0-9A-Za-z_-]{35})\b"),
    re.compile(
        r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."
        r"[A-Za-z0-9_-]{10,}\b"
    ),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}"),
    re.compile(
        r"(?i)\b(?:[A-Z0-9]+[_-])?(?:aws[_-]?)?(?:secret[_-]?access[_-]?key|"
        r"access[_-]?key[_-]?id|api[_-]?key|secret|password|"
        r"(?:access|session)?[_-]?token|token)\b\s*[:=]\s*"
        r"[\"']?[A-Za-z0-9_./+=-]{12,}"
    ),
    re.compile(
        r"(?i)\b[a-z][a-z0-9+.-]*://[^:/@\s]+:[^/@\s]+@"
    ),
    re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    re.compile(
        r"\b(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})"
        r"[-.\s]\d{3}[-.\s]\d{4}\b"
    ),
    re.compile(r"(?<!\w)\+\d(?:[ .()-]?\d){7,14}(?!\w)"),
    re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w.-]+\.[A-Za-z]{2,}"),
)
PAYMENT_CARD_CANDIDATE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
SQL_LIKE_EXPRESSION = re.compile(
    r"\bI?LIKE\b(.*?)(?=\b(?:AND|OR|WHERE|GROUP|HAVING|ORDER|LIMIT|OFFSET|"
    r"RETURNING|UNION|JOIN|ON|WHEN|THEN|ELSE|END|VALUES|SET)\b|$)",
    re.IGNORECASE | re.DOTALL,
)
SQL_QUOTED_TEXT = re.compile(
    r"(?:E'(?:\\.|''|[^'])*'|\$[A-Za-z_0-9]*\$.*?\$[A-Za-z_0-9]*\$|"
    r"'(?:''|[^'])*')",
    re.IGNORECASE | re.DOTALL,
)
SQL_COMMENT_OR_QUOTE = re.compile(
    r"--[^\n]*|/\*.*?\*/|\"(?:\"\"|[^\"])*\"|"
    r"(?:E'(?:\\.|''|[^'])*'|\$[A-Za-z_0-9]*\$.*?\$[A-Za-z_0-9]*\$|"
    r"'(?:''|[^'])*')",
    re.IGNORECASE | re.DOTALL,
)
SQL_STATEMENT = re.compile(r"[^;]+(?:;|$)", re.DOTALL)
SQL_START = re.compile(
    r"^\s*(?:SELECT|INSERT|UPDATE|DELETE|WITH|MERGE|CREATE|ALTER|DROP|EXPLAIN)\b",
    re.IGNORECASE,
)
PERCENT_RUN = re.compile(r"%+")


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, RuntimeError, ValueError):
        return str(path)


def _finding(path: str, line: int, code: str, message: str) -> LintFinding:
    return {"path": path, "line": line, "code": code, "message": message}


def _safe_path(
    value: str,
    root: Path,
    owner: str,
    line: int,
    findings: list[LintFinding],
) -> Path | None:
    relative = Path(value)
    if (
        not relative.parts
        or relative.is_absolute()
        or ".." in relative.parts
        or "\\" in value
        or any(ord(character) < 32 for character in value)
    ):
        findings.append(
            _finding(owner, line, "PL005", "path must be relative and stay inside repository root")
        )
        return None
    try:
        root_path = root.resolve()
        target = (root_path / relative).resolve()
        target.relative_to(root_path)
    except (OSError, RuntimeError, ValueError):
        findings.append(
            _finding(owner, line, "PL005", "path must be relative and stay inside repository root")
        )
        return None
    if PLACEHOLDER_PATH.search(value):
        findings.append(
            _finding(
                owner,
                line,
                "PL006",
                "placeholder paths are not allowed; declare a concrete path",
            )
        )
        return None
    return target


def _markdown_view(text: str) -> str:
    visible_lines = []
    fence: tuple[str, int] | None = None
    in_html_comment = False
    for line in text.splitlines():
        if fence is not None:
            marker = re.match(r"^\s*(`{3,}|~{3,})", line)
            if marker is not None:
                run = marker.group(1)
                if run[0] == fence[0] and len(run) >= fence[1]:
                    fence = None
            visible_lines.append("")
            continue
        line, in_html_comment = _strip_html_comments(line, in_html_comment)
        marker = re.match(r"^\s*(`{3,}|~{3,})", line)
        if marker is not None:
            run = marker.group(1)
            fence = (run[0], len(run))
            visible_lines.append("")
            continue
        visible_lines.append(re.sub(r"`+[^`]*`+", lambda match: " " * len(match.group()), line))
    return "\n".join(visible_lines)


def _strip_html_comments(line: str, in_comment: bool) -> tuple[str, bool]:
    visible = []
    offset = 0
    while offset < len(line):
        if in_comment:
            end = line.find("-->", offset)
            if end == -1:
                return "".join(visible), True
            in_comment = False
            offset = end + 3
            continue
        start = line.find("<!--", offset)
        if start == -1:
            visible.append(line[offset:])
            break
        visible.append(line[offset:start])
        end = line.find("-->", start + 4)
        if end == -1:
            return "".join(visible), True
        offset = end + 3
    return "".join(visible), in_comment


def _link_close(text: str, start: int) -> int:
    depth = 0
    quote: str | None = None
    escaped = False
    for index in range(start, len(text)):
        character = text[index]
        if escaped:
            escaped = False
            continue
        if character == "\\":
            escaped = True
            continue
        if quote is not None:
            if character == quote:
                quote = None
            continue
        if character in {'"', "'"}:
            quote = character
        elif character == "(":
            depth += 1
        elif character == ")":
            if depth == 0:
                return index
            depth -= 1
    return -1


def _markdown_link_openings(text: str) -> list[tuple[int, int]]:
    openings = []
    index = 0
    while index < len(text):
        if text[index] == "\\":
            index += 2
            continue
        label_start = (
            index + 1
            if text[index] == "!" and index + 1 < len(text) and text[index + 1] == "["
            else index
        )
        if text[label_start] != "[":
            index += 1
            continue
        cursor = label_start + 1
        depth = 0
        while cursor < len(text):
            character = text[cursor]
            if character == "\\":
                cursor += 2
                continue
            if character == "[":
                depth += 1
            elif character == "]":
                if depth == 0:
                    break
                depth -= 1
            cursor += 1
        if cursor + 1 < len(text) and text[cursor] == "]" and text[cursor + 1] == "(":
            openings.append((index, cursor + 2))
            index = cursor + 2
        else:
            index = max(cursor + 1, index + 1)
    return openings


def _markdown_links(text: str) -> list[MarkdownLink]:
    links = []
    definitions = {}
    for match in REFERENCE_DEFINITION.finditer(text):
        label = re.sub(r"\s+", " ", match.group(1).strip()).casefold()
        definitions[label] = match
        links.append(MarkdownLink(match.start(), match.group(2), False))
    for match in REFERENCE_USE.finditer(text):
        label = match.group(2) or match.group(1)
        label = re.sub(r"\s+", " ", label.strip()).casefold()
        if label not in definitions:
            links.append(
                MarkdownLink(
                    match.start(),
                    "",
                    True,
                    f"undefined Markdown reference: {label}",
                )
            )
    for link_start, destination_start in _markdown_link_openings(text):
        cursor = destination_start
        if cursor < len(text) and text[cursor] == "<":
            close_angle = text.find(">", cursor + 1)
            if close_angle == -1:
                links.append(MarkdownLink(link_start, text[cursor + 1 :], True))
                continue
            target = text[cursor + 1 : close_angle]
            close_paren = _link_close(text, close_angle + 1)
            malformed = close_paren == -1
        else:
            depth = 0
            while cursor < len(text):
                character = text[cursor]
                if character == "\\":
                    cursor += 2
                    continue
                if character == "(":
                    depth += 1
                elif character == ")":
                    if depth == 0:
                        break
                    depth -= 1
                elif character.isspace() and depth == 0:
                    break
                cursor += 1
            target = text[destination_start:cursor].strip()
            if cursor < len(text) and text[cursor] == ")" and depth == 0:
                close_paren = cursor
                malformed = False
            else:
                close_paren = _link_close(text, cursor)
                malformed = close_paren == -1 or depth != 0
        links.append(MarkdownLink(link_start, target, malformed))
    return sorted(links, key=lambda link: link.start)


def _sections(
    markdown_text: str,
) -> tuple[dict[str, tuple[int, str]], list[tuple[int, int, str]]]:
    lines = markdown_text.splitlines()
    headings = []
    for line_number, line in enumerate(lines, start=1):
        match = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if match:
            headings.append((line_number, len(match.group(1)), match.group(2).strip()))
    sections = {}
    for index, (line_number, level, title) in enumerate(headings):
        if level != 2:
            continue
        next_section = next(
            (heading[0] for heading in headings[index + 1 :] if heading[1] == 2),
            len(lines) + 1,
        )
        body = "\n".join(lines[line_number : next_section - 1])
        sections[title.casefold()] = (line_number, body)
    return sections, headings


def _manifest_rows(
    section: tuple[int, str] | None,
    plan_path: str,
    findings: list[LintFinding],
) -> tuple[dict[str, tuple[str, str]], dict[str, int]]:
    if section is None:
        return {}, {}
    heading_line, body = section
    rows = []
    for line_number, line in enumerate(body.splitlines(), start=heading_line + 1):
        if line.strip().startswith("|"):
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            rows.append((line_number, cells))
    if len(rows) < 2:
        findings.append(
            _finding(
                plan_path,
                heading_line,
                "PL004",
                "changed paths table must declare role, path, and status",
            )
        )
        return {}, {}
    header = [cell.casefold() for cell in rows[0][1]]
    if header != ["role", "path", "status"]:
        findings.append(
            _finding(
                plan_path,
                rows[0][0],
                "PL004",
                "changed paths table must declare role, path, and status",
            )
        )
        return {}, {}
    declared = {}
    lines = {}
    for line_number, cells in rows[1:]:
        if cells and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            continue
        if (
            len(cells) != 3
            or cells[0].casefold()
            not in {"source", "spec", "flow", "glossary", "blueprint"}
            or cells[2] not in {"existing", "add"}
        ):
            findings.append(
                _finding(
                    plan_path,
                    line_number,
                    "PL004",
                    "changed path row must use a known role and existing or add status",
                )
            )
            continue
        path = cells[1]
        if path in declared:
            findings.append(
                _finding(plan_path, line_number, "PL004", f"duplicate changed path: {path}")
            )
            continue
        declared[path] = (cells[0].casefold(), cells[2])
        lines[path] = line_number
    return declared, lines


def _sensitive_findings(path: str, text: str) -> list[LintFinding]:
    findings = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        if any(pattern.search(line) for pattern in SENSITIVE_PATTERNS) or _has_payment_card(line):
            findings.append(
                _finding(path, line_number, "PL010", "possible personal or secret data")
            )
    return findings


def _mask_sql(text: str, *, quotes: bool) -> str:
    def mask(match: re.Match[str]) -> str:
        token = match.group()
        if not quotes and token.startswith(("'", '"', "E", "e", "$")):
            return token
        return re.sub(r"[^\n]", " ", token)

    return SQL_COMMENT_OR_QUOTE.sub(mask, text)


def _is_string_expression(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.JoinedStr):
        return True
    return (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.Add)
        and (_is_string_expression(node.left) or _is_string_expression(node.right))
    )


def _python_sql_segments(text: str) -> list[list[tuple[str, int, int]]]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    parents = {
        child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)
    }
    segments = []
    for node in ast.walk(tree):
        if not _is_string_expression(node):
            continue
        parent = parents.get(node)
        if parent is not None and _is_string_expression(parent):
            continue
        source = ast.get_source_segment(text, node)
        if source is None:
            continue
        parts = []
        try:
            tokens = tokenize.generate_tokens(io.StringIO(source).readline)
            for token in tokens:
                if token.type == tokenize.NAME or token.string == "{":
                    value = " "
                elif token.type == tokenize.STRING:
                    value = ast.literal_eval(token.string)
                    if not isinstance(value, str):
                        raise ValueError("not a text literal")
                elif tokenize.tok_name[token.type] == "FSTRING_MIDDLE":
                    value = token.string
                else:
                    continue
                parts.append(
                    (
                        value,
                        node.lineno + token.start[0] - 1,
                        node.lineno + token.end[0] - 1,
                    )
                )
        except (SyntaxError, ValueError, tokenize.TokenError):
            continue
        if parts:
            segments.append(parts)
    return segments


def _sql_statement_segments(path: str, text: str) -> list[list[tuple[str, int, int]]]:
    suffix = Path(path).suffix.casefold()
    if suffix == ".py":
        return _python_sql_segments(text)
    if suffix != ".sql":
        return []
    masked = _mask_sql(text, quotes=True)
    return [
        [
            (
                text[match.start() : match.end()],
                text.count("\n", 0, match.start()) + 1,
                text.count("\n", 0, match.end()) + 1,
            )
        ]
        for match in SQL_STATEMENT.finditer(masked)
    ]


def _has_pyformat_placeholder(statement: str) -> bool:
    return any(
        len(run.group()) % 2 == 1 and statement[run.end() :].startswith("s")
        for run in PERCENT_RUN.finditer(statement)
    )


def _sql_pattern(quoted: str) -> tuple[str, int]:
    if quoted[:2].casefold() == "e'":
        return quoted[2:-1], 2
    if quoted.startswith("$"):
        opening = re.match(r"\$[A-Za-z_0-9]*\$", quoted)
        if opening is not None:
            return quoted[opening.end() : -opening.end()], opening.end()
    return quoted[1:-1], 1


def _sql_wildcard_offsets(statement: str) -> list[int]:
    code = _mask_sql(statement, quotes=False)
    if not SQL_START.search(code) or not _has_pyformat_placeholder(code):
        return []
    masked = _mask_sql(code, quotes=True)
    offsets = []
    for expression in SQL_LIKE_EXPRESSION.finditer(masked):
        original = code[expression.start(1) : expression.end(1)]
        for quoted in SQL_QUOTED_TEXT.finditer(original):
            pattern, pattern_offset = _sql_pattern(quoted.group())
            for run in PERCENT_RUN.finditer(pattern):
                if len(run.group()) % 2 == 0:
                    continue
                if pattern[run.end() :].startswith("s"):
                    continue
                offsets.append(
                    expression.start(1) + quoted.start() + pattern_offset + run.end() - 1
                )
    return offsets


def _sql_wildcard_findings(path: str, text: str) -> list[LintFinding]:
    findings = []
    reported_lines = set()
    for parts in _sql_statement_segments(path, text):
        statement = "".join(part[0] for part in parts)
        for offset in _sql_wildcard_offsets(statement):
            part_start = 0
            for value, start_line, end_line in parts:
                if offset < part_start + len(value):
                    local_offset = offset - part_start
                    line = min(
                        start_line + value.count("\n", 0, local_offset),
                        end_line,
                    )
                    if line not in reported_lines:
                        reported_lines.add(line)
                        findings.append(
                            _finding(
                                path,
                                line,
                                "PL018",
                                "unescaped % in SQL LIKE pattern with %s placeholder; use %% for literal percent",
                            )
                        )
                    break
                part_start += len(value)
    return findings


def _content_findings(path: str, text: str) -> list[LintFinding]:
    return [*_sensitive_findings(path, text), *_sql_wildcard_findings(path, text)]


def _has_payment_card(text: str) -> bool:
    for match in PAYMENT_CARD_CANDIDATE.finditer(text):
        digits = re.sub(r"[ -]", "", match.group())
        total = 0
        for index, character in enumerate(reversed(digits)):
            digit = int(character)
            if index % 2:
                digit *= 2
                if digit > 9:
                    digit -= 9
            total += digit
        if total % 10 == 0:
            return True
    return False


def _word_count(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text))


def _local_link_target(
    source: Path,
    raw_target: str,
    root: Path,
    owner: str,
    line: int,
    findings: list[LintFinding],
) -> Path | None:
    raw_target = raw_target.strip()
    if not raw_target:
        return None
    if raw_target.startswith("<"):
        closing_bracket = raw_target.find(">")
        if closing_bracket == -1:
            findings.append(
                _finding(owner, line, "PL015", "malformed Markdown link destination")
            )
            return None
        target_text = raw_target[1:closing_bracket]
    else:
        target_text = raw_target.split()[0]
    target_text = unescape(target_text)
    try:
        parsed_target = urlsplit(target_text)
    except ValueError:
        findings.append(
            _finding(owner, line, "PL005", "invalid Markdown link destination")
        )
        return None
    if parsed_target.scheme in {"http", "https", "mailto", "tel"}:
        return None
    if parsed_target.scheme:
        findings.append(
            _finding(
                owner,
                line,
                "PL017",
                f"unsupported Markdown link scheme: {parsed_target.scheme}",
            )
        )
        return None
    if target_text.startswith("//"):
        return None
    target_text = unquote(parsed_target.path)
    if not target_text:
        return None
    if any(ord(character) < 32 for character in target_text):
        findings.append(
            _finding(owner, line, "PL005", "Markdown link destination has control characters")
        )
        return None
    try:
        if target_text.startswith("/"):
            target = (root / target_text.lstrip("/")).resolve()
        else:
            target = (source.parent / target_text).resolve()
    except (OSError, RuntimeError, ValueError):
        findings.append(
            _finding(owner, line, "PL005", "invalid Markdown link destination")
        )
        return None
    try:
        target.relative_to(root.resolve())
    except (OSError, RuntimeError, ValueError):
        return target
    return target


def _read_plan_document(
    plan_path: Path,
    repo_root: Path,
) -> tuple[PlanDocument | None, LintFinding | None]:
    try:
        root = repo_root.resolve()
        path = plan_path.resolve()
        path.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return None, _finding(
            str(plan_path),
            1,
            "PL005",
            "plan path must stay inside repository root",
        )
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None, _finding(_display_path(path, root), 1, "PL016", "cannot read plan file")
    markdown_text = _markdown_view(text)
    sections, headings = _sections(markdown_text)
    return (
        PlanDocument(
            path=path,
            root=root,
            display_path=_display_path(path, root),
            text=text,
            markdown_text=markdown_text,
            sections=sections,
            headings=headings,
        ),
        None,
    )


def _required_heading_findings(document: PlanDocument) -> list[LintFinding]:
    findings = []
    for title in REQUIRED_HEADINGS:
        section = document.sections.get(title.casefold())
        if section is None:
            findings.append(
                _finding(
                    document.display_path,
                    1,
                    "PL001",
                    f"missing required heading: ## {title}",
                )
            )
        elif not section[1].strip():
            findings.append(
                _finding(
                    document.display_path,
                    section[0],
                    "PL001",
                    f"required section is empty: ## {title}",
                )
            )
    return findings


def _classification_findings(
    document: PlanDocument,
    decision: PolicyDecision,
) -> list[LintFinding]:
    section = document.sections.get("work classification")
    if section is None:
        return []
    heading_line, body = section
    declared = {
        key: re.search(rf"(?im)^\s*{key}:\s*([^\r\n]+)", body)
        for key in ("Work kind", "Work class", "Audit depth")
    }
    if any(match is None for match in declared.values()):
        return [
            _finding(
                document.display_path,
                heading_line,
                "PL002",
                "classification must state work kind, work class, and audit depth",
            )
        ]
    expected = {
        "Work kind": decision["classification"]["kind"],
        "Work class": decision["classification"]["size"],
        "Audit depth": decision["audit"]["depth"],
    }
    mismatches = [
        key
        for key, match in declared.items()
        if match is not None and match.group(1).strip() != expected[key]
    ]
    if not mismatches:
        return []
    return [
        _finding(
            document.display_path,
            heading_line,
            "PL003",
            "declared classification does not match policy: " + ", ".join(mismatches),
        )
    ]


def _path_manifest(
    document: PlanDocument,
    paths: Sequence[PlanPath],
) -> tuple[
    dict[str, tuple[str, str]],
    dict[str, int],
    dict[str, Path],
    list[LintFinding],
]:
    findings: list[LintFinding] = []
    manifest, lines = _manifest_rows(
        document.sections.get("changed paths"),
        document.display_path,
        findings,
    )
    expected = {entry.path: (entry.role, entry.status) for entry in paths}
    manifest_line = document.sections.get("changed paths", (1, ""))[0]
    if sum(role == "spec" for role, _ in expected.values()) != 1:
        findings.append(
            _finding(
                document.display_path,
                manifest_line,
                "PL014",
                "plan must name exactly one spec artifact",
            )
        )
    if manifest != expected:
        findings.append(
            _finding(
                document.display_path,
                manifest_line,
                "PL004",
                "changed paths table does not match policy metadata",
            )
        )

    resolved = {}
    for path, (role, status) in expected.items():
        line = lines.get(path, manifest_line)
        target = _safe_path(path, document.root, document.display_path, line, findings)
        if target is None:
            continue
        resolved[path] = target
        if status == "existing" and not target.is_file():
            findings.append(
                _finding(
                    document.display_path,
                    line,
                    "PL007",
                    f"existing path does not exist: {path}",
                )
            )
        if status == "add" and role != "source":
            findings.append(
                _finding(
                    document.display_path,
                    line,
                    "PL008",
                    f"add is only valid for source paths: {path}",
                )
            )
    return expected, lines, resolved, findings


def _plan_link_findings(
    document: PlanDocument,
    expected_paths: Mapping[str, tuple[str, str]],
) -> list[LintFinding]:
    findings = []
    for link in _markdown_links(document.markdown_text):
        line = document.markdown_text[: link.start].count("\n") + 1
        if link.malformed:
            findings.append(
                _finding(
                    document.display_path,
                    line,
                    "PL015",
                    link.error or "malformed Markdown link destination",
                )
            )
            continue
        if not link.target.strip():
            findings.append(
                _finding(document.display_path, line, "PL015", "Markdown link has no target")
            )
            continue
        target = _local_link_target(
            document.path,
            link.target,
            document.root,
            document.display_path,
            line,
            findings,
        )
        if target is None:
            continue
        try:
            target_key = target.relative_to(document.root).as_posix()
        except ValueError:
            findings.append(
                _finding(
                    document.display_path,
                    line,
                    "PL005",
                    "local link must stay inside repository root",
                )
            )
            continue
        if target_key not in expected_paths and not target.exists():
            findings.append(
                _finding(
                    document.display_path,
                    line,
                    "PL008",
                    f"local link is not listed in changed paths: {target_key}",
                )
            )
    return findings


def _contains_mermaid_flow(text: str, suffix: str) -> bool:
    if suffix.casefold() != ".md":
        return bool(MERMAID_DECLARATION.search(text))
    lines = text.splitlines()
    for start, line in enumerate(lines):
        opening = MERMAID_FENCE_OPEN.match(line)
        if opening is None:
            continue
        fence = opening.group(1)
        body = []
        for candidate in lines[start + 1 :]:
            closing = MERMAID_FENCE_CLOSE.match(candidate)
            if (
                closing is not None
                and closing.group(1)[0] == fence[0]
                and len(closing.group(1)) >= len(fence)
            ):
                if MERMAID_DECLARATION.search("\n".join(body)):
                    return True
                break
            body.append(candidate)
    return False


def _flow_findings(
    document: PlanDocument,
    parsed: PolicyInput,
    resolved_paths: Mapping[str, Path],
) -> tuple[str | None, list[LintFinding]]:
    findings = []
    inline_match = INLINE_MERMAID.search(document.text)
    if inline_match:
        line = document.text[: inline_match.start()].count("\n") + 1
        findings.append(
            _finding(
                document.display_path,
                line,
                "PL009",
                "put Mermaid flow diagrams in a separate linked file",
            )
        )
    flow_path = parsed.plan.flow_path
    if "runtime_flow" in parsed.ticket.change_surfaces and flow_path is None:
        findings.append(
            _finding(
                document.display_path,
                document.sections.get("scope", (1, ""))[0],
                "PL009",
                "runtime-flow changes need a separate flow diagram",
            )
        )
    if flow_path is None:
        return None, findings
    target = resolved_paths.get(flow_path)
    if target is None:
        return None, findings
    linked = False
    for link in _markdown_links(document.markdown_text):
        if link.malformed or not link.target.strip():
            continue
        line = document.markdown_text[: link.start].count("\n") + 1
        link_target = _local_link_target(
            document.path,
            link.target,
            document.root,
            document.display_path,
            line,
            findings,
        )
        linked = linked or link_target == target
    if not linked:
        findings.append(
            _finding(
                document.display_path,
                document.sections.get("scope", (1, ""))[0],
                "PL009",
                "flow diagram must be linked from the plan",
            )
        )
    spec_path = next(
        (entry.path for entry in parsed.plan.paths if entry.role == "spec"),
        None,
    )
    spec_target = None if spec_path is None else resolved_paths.get(spec_path)
    if spec_target is not None and spec_target.is_file():
        try:
            spec_text = spec_target.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            spec_text = ""
        spec_display = _display_path(spec_target, document.root)
        inline_spec_flow = INLINE_MERMAID.search(spec_text)
        if inline_spec_flow:
            line = spec_text[: inline_spec_flow.start()].count("\n") + 1
            findings.append(
                _finding(
                    spec_display,
                    line,
                    "PL009",
                    "put Mermaid flow diagrams in a separate linked file",
                )
            )
        spec_markdown = _markdown_view(spec_text)
        spec_links_flow = False
        for link in _markdown_links(spec_markdown):
            if link.malformed or not link.target.strip():
                continue
            line = spec_markdown[: link.start].count("\n") + 1
            link_target = _local_link_target(
                spec_target,
                link.target,
                document.root,
                spec_display,
                line,
                findings,
            )
            spec_links_flow = spec_links_flow or link_target == target
        if not spec_links_flow:
            findings.append(
                _finding(
                    spec_display,
                    1,
                    "PL009",
                    "flow diagram must be linked from the spec",
                )
            )
    try:
        flow_text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        findings.append(
            _finding(
                document.display_path,
                document.sections.get("scope", (1, ""))[0],
                "PL009",
                f"flow diagram does not exist: {flow_path}",
            )
        )
        return None, findings
    contains_diagram = _contains_mermaid_flow(flow_text, target.suffix)
    if not contains_diagram:
        findings.append(
            _finding(
                document.display_path,
                document.sections.get("scope", (1, ""))[0],
                "PL009",
                f"flow artifact has no Mermaid diagram: {flow_path}",
            )
        )
    return flow_text, findings


def _glossary_findings(
    document: PlanDocument,
    terms: Sequence[str],
) -> list[LintFinding]:
    section = document.sections.get("glossary")
    body = "" if section is None else section[1]
    line = 1 if section is None else section[0]
    findings = []
    if terms:
        for term in terms:
            if not re.search(rf"(?im)^\s*[-*]\s*{re.escape(term)}\s*:", body):
                findings.append(
                    _finding(
                        document.display_path,
                        line,
                        "PL011",
                        f"glossary term has no definition: {term}",
                    )
                )
    elif not re.search(r"(?i)no domain terms|not applicable", body):
        findings.append(
            _finding(document.display_path, line, "PL011", "state that no domain terms changed")
        )
    return findings


def _phase_findings(
    document: PlanDocument,
    work_class: str,
) -> list[LintFinding]:
    if work_class != "larger":
        return []
    phases = document.sections.get("phases")
    if phases is None:
        return [_finding(document.display_path, 1, "PL013", "larger plans need ## Phases")]
    phase_headings = [
        (line, title)
        for line, level, title in document.headings
        if level == 3
        and title.casefold().startswith("phase ")
        and line > phases[0]
        and not any(
            other_level == 2 and phases[0] < other_line < line
            for other_line, other_level, _ in document.headings
        )
    ]
    findings = []
    plan_lines = document.text.splitlines()
    if not phase_headings:
        findings.append(
            _finding(
                document.display_path,
                phases[0],
                "PL013",
                "each phase needs an observable Quality gate:",
            )
        )
    for line_number, title in phase_headings:
        next_heading = next(
            (
                other_line
                for other_line, level, _ in document.headings
                if other_line > line_number and level <= 3
            ),
            len(plan_lines) + 1,
        )
        body = "\n".join(plan_lines[line_number : next_heading - 1])
        if not re.search(r"(?im)^\s*Quality gate:\s*\S+", body):
            findings.append(
                _finding(
                    document.display_path,
                    line_number,
                    "PL013",
                    f"phase {title} needs an observable Quality gate:",
                )
            )
    return findings


def _artifact_findings(
    document: PlanDocument,
    case_path: Path,
    case_text: str,
    expected_paths: Mapping[str, tuple[str, str]],
    resolved_paths: Mapping[str, Path],
    flow_text: str | None,
) -> list[LintFinding]:
    findings = []
    sources = [
        (document.display_path, document.text),
        (_display_path(case_path, document.root), case_text),
    ]
    planned_additions = {
        resolved_paths[path]
        for path, (role, status) in expected_paths.items()
        if role == "source" and status == "add" and path in resolved_paths
    }
    if flow_text is not None:
        flow_path = next(
            path for path, (role, _) in expected_paths.items() if role == "flow"
        )
        sources.append((_display_path(resolved_paths[flow_path], document.root), flow_text))
    for path, (role, _) in expected_paths.items():
        target = resolved_paths.get(path)
        if target is None or not target.is_file():
            continue
        if role == "flow":
            continue
        if role not in {"source", "spec", "glossary", "blueprint"}:
            continue
        display_path = _display_path(target, document.root)
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            findings.append(
                _finding(
                    display_path,
                    1,
                    "PL016",
                    "cannot read artifact",
                )
            )
            continue
        sources.append((display_path, text))
        if target.suffix.casefold() != ".md":
            continue
        markdown_text = _markdown_view(text)
        for link in _markdown_links(markdown_text):
            line = markdown_text[: link.start].count("\n") + 1
            if link.malformed:
                findings.append(
                    _finding(
                        display_path,
                        line,
                        "PL015",
                        link.error or "malformed Markdown link destination",
                    )
                )
                continue
            if not link.target.strip():
                findings.append(
                    _finding(display_path, line, "PL015", "Markdown link has no target")
                )
                continue
            linked = _local_link_target(
                target,
                link.target,
                document.root,
                display_path,
                line,
                findings,
            )
            if linked is None:
                continue
            try:
                linked.relative_to(document.root)
            except ValueError:
                findings.append(
                    _finding(
                        display_path,
                        line,
                        "PL005",
                        "local link must stay inside repository root",
                    )
                )
                continue
            if not linked.exists() and linked not in planned_additions:
                findings.append(
                    _finding(
                        display_path,
                        line,
                        "PL015",
                        "Markdown link target does not exist: "
                        f"{linked.relative_to(document.root).as_posix()}",
                    )
                )
    findings.extend(
        finding
        for path, text in sources
        for finding in _content_findings(path, text)
    )
    return findings


def _budget_findings(
    document: PlanDocument,
    decision: PolicyDecision,
    expected_paths: Mapping[str, tuple[str, str]],
    resolved_paths: Mapping[str, Path],
) -> list[LintFinding]:
    if decision["audit"]["depth"] != "compact":
        return []
    findings = []
    if _word_count(document.text) > OUTPUT_BUDGETS["compact_plan_words"]:
        findings.append(
            _finding(document.display_path, 1, "PL012", "compact plan exceeds its word budget")
        )
    for path, (role, status) in expected_paths.items():
        target = resolved_paths.get(path)
        if role != "spec" or status != "existing" or target is None or not target.is_file():
            continue
        try:
            words = _word_count(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            continue
        if words > OUTPUT_BUDGETS["compact_spec_words"]:
            findings.append(
                _finding(
                    _display_path(target, document.root),
                    1,
                    "PL012",
                    "compact spec exceeds its word budget",
                )
            )
    return findings


def lint_plan(
    case: Mapping[str, object],
    plan_path: Path,
    case_path: Path,
    repo_root: Path,
    *,
    case_text: str,
) -> list[LintFinding]:
    parsed = parse_policy_input(case)
    decision = evaluate_policy(parsed)
    document, read_error = _read_plan_document(plan_path, repo_root)
    if read_error is not None:
        return [read_error]
    if document is None:
        raise RuntimeError("plan reader returned no document or error")

    expected_paths, manifest_lines, resolved_paths, path_findings = _path_manifest(
        document, parsed.plan.paths
    )
    findings = [
        *_required_heading_findings(document),
        *_classification_findings(document, decision),
        *path_findings,
        *_plan_link_findings(document, expected_paths),
    ]
    flow_text, flow_findings = _flow_findings(document, parsed, resolved_paths)
    findings.extend(flow_findings)
    findings.extend(_glossary_findings(document, parsed.plan.glossary_terms))
    findings.extend(_phase_findings(document, decision["classification"]["size"]))
    findings.extend(
        _artifact_findings(
            document,
            case_path,
            case_text,
            expected_paths,
            resolved_paths,
            flow_text,
        )
    )
    findings.extend(
        _budget_findings(document, decision, expected_paths, resolved_paths)
    )
    return sorted(
        findings,
        key=lambda item: (str(item["path"]), int(item["line"]), str(item["code"])),
    )


def _scan_files(files: Sequence[Path], repo_root: Path) -> list[LintFinding]:
    findings = []
    try:
        root = repo_root.resolve()
    except (OSError, RuntimeError, ValueError):
        return [_finding(str(repo_root), 1, "PL005", "invalid repository root")]
    for file in files:
        try:
            target = (root / file).resolve() if not file.is_absolute() else file.resolve()
            target.relative_to(root)
        except (OSError, RuntimeError, ValueError):
            findings.append(
                _finding(str(file), 1, "PL005", "scan path must stay inside repository root")
            )
            continue
        try:
            text = target.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            findings.append(
                _finding(_display_path(target, root), 1, "PL016", "cannot read scan file")
            )
            continue
        findings.extend(_content_findings(_display_path(target, root), text))
    return sorted(
        findings,
        key=lambda item: (item["path"], item["line"], item["code"]),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", type=Path, help="redacted policy metadata JSON")
    parser.add_argument("--plan", type=Path, help="plan Markdown path")
    parser.add_argument("--repo-root", required=True, type=Path, help="repository root")
    parser.add_argument(
        "--scan-only",
        action="store_true",
        help="scan listed files for sensitive data and unsafe SQL wildcards",
    )
    parser.add_argument(
        "--file",
        action="append",
        type=Path,
        default=[],
        help="file to scan; repeat this option",
    )
    args = parser.parse_args(argv)
    if args.scan_only:
        if not args.file:
            print(
                json.dumps({"error": "--scan-only needs at least one --file", "status": "invalid"}),
                file=sys.stderr,
            )
            return 2
        findings = _scan_files(args.file, args.repo_root)
        report = {"findings": findings, "status": "fail" if findings else "pass"}
        print(json.dumps(report, sort_keys=True))
        return 1 if findings else 0
    if args.case is None or args.plan is None:
        print(
            json.dumps({"error": "plan lint needs --case and --plan", "status": "invalid"}),
            file=sys.stderr,
        )
        return 2
    try:
        case_text = args.case.read_text(encoding="utf-8")
        case = json.loads(case_text, object_pairs_hook=unique_object)
        if not isinstance(case, Mapping):
            raise PolicyInputError("case must be a JSON object")
        findings = lint_plan(case, args.plan, args.case, args.repo_root, case_text=case_text)
    except (OSError, UnicodeError, json.JSONDecodeError, PolicyInputError) as error:
        print(
            json.dumps({"error": str(error), "status": "invalid"}, sort_keys=True),
            file=sys.stderr,
        )
        return 2
    report = {"findings": findings, "status": "fail" if findings else "pass"}
    print(json.dumps(report, sort_keys=True))
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
