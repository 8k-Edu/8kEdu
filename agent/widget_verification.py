"""Strict widget verification."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent import widget_checks

CHAPTER_CHARS = 4000
PROPOSAL_CHARS = 2000
SPEC_CHARS = 6000
CODE_CHARS = 6000
STDOUT_CHARS = 1200
VARIABLE_CHARS = 120
NAMESPACE_VARIABLES = 12
HTML_BLOCK_CHARS = 3000
MAX_HTML_BLOCKS = 3
MAX_ASSERTIONS = 6
AUDIT_MAX_TOKENS = 2000
NODE_TIMEOUT_S = 5.0

AUDIT_SYSTEM = (
    "You verify an interactive learning widget built from a lecture chapter. Report only "
    "concrete correctness and behavior defects tied to specific code, a control value, or a "
    "captured output: a claimed behavior that is not implemented, wrong math, units or bounds, "
    "subtle formatting such as -0 where a positive zero is claimed, undefined names or scope "
    "errors, state that is not reset between interactions, controls that change nothing, and "
    "outputs that contradict the lecture or the widget's own copy. Never report style, tone, "
    "or readability. Never call a value wrong only because it is NaN, Inf or -0: decide from "
    "the claim and the code whether that value is wrong. Every issue must state the expected "
    "behavior, the actual behavior, and the fix."
)

AUDIT_CHECKLIST = (
    "Trace the widget end to end:\n"
    "- initialization: every name is defined before use and every element referenced exists\n"
    "- event handlers: each control is wired to a handler that updates real state\n"
    "- state resets: repeated interactions do not accumulate stale state or keep output from a "
    "previous control value\n"
    "- bounds and coordinates: control ranges, clamping, units and pixel/world mapping match "
    "the claim\n"
    "- claimed behavior: the title, explanation and proposal claims are implemented by the code\n"
    "- formatting: values render as claimed (a claimed 0.0 must not print -0.0); NaN, Inf and "
    "-0 are wrong only when the claim or the math says they must not appear"
)

_SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script\b[^>]*>", re.IGNORECASE | re.DOTALL)
_MODULE_JS_RE = re.compile(r"(?m)^\s*(?:import|export)\b")
_JS_PARAM_KEYS = ("js", "javascript", "code", "html", "template")


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class IssueCode(StrEnum):
    RUNTIME_ERROR = "runtime_error"
    ASSERTION_FAILED = "assertion_failed"
    VERIFICATION_INCOMPLETE = "verification_incomplete"
    INVALID_SPEC = "invalid_spec"
    MODEL_FINDING = "model_finding"
    CLAIM_NOT_IMPLEMENTED = "claim_not_implemented"
    WRONG_MATH = "wrong_math"
    WRONG_UNITS = "wrong_units"
    WRONG_BOUNDS = "wrong_bounds"
    FORMATTING = "formatting"
    UNDEFINED_NAME = "undefined_name"
    STATE_RESET = "state_reset"
    DEAD_CONTROL = "dead_control"
    OUTPUT_CONTRADICTION = "output_contradiction"
    INITIALIZATION = "initialization"
    EVENT_HANDLING = "event_handling"
    COORDINATE_MAPPING = "coordinate_mapping"
    SYNTAX_ERROR = "syntax_error"


MODEL_ISSUE_CODES: tuple[str, ...] = (
    IssueCode.CLAIM_NOT_IMPLEMENTED.value,
    IssueCode.WRONG_MATH.value,
    IssueCode.WRONG_UNITS.value,
    IssueCode.WRONG_BOUNDS.value,
    IssueCode.FORMATTING.value,
    IssueCode.UNDEFINED_NAME.value,
    IssueCode.STATE_RESET.value,
    IssueCode.DEAD_CONTROL.value,
    IssueCode.OUTPUT_CONTRADICTION.value,
    IssueCode.INITIALIZATION.value,
    IssueCode.EVENT_HANDLING.value,
    IssueCode.COORDINATE_MAPPING.value,
    IssueCode.SYNTAX_ERROR.value,
)


class JsonBackend(Protocol):
    def complete_json(
        self, prompt: str, system: str | None = None, **kwargs: Any,
    ) -> Any: ...


class VerificationIssue(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    severity: Severity = Severity.ERROR
    scenario: str | None = None

    def describe(self) -> str:
        suffix = f" (scenario: {self.scenario})" if self.scenario is not None else ""
        return f"{self.code}: {self.message}{suffix}"


class AssertionOutcome(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str
    ok: bool = False
    error: str | None = None


class ScenarioRun(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    overrides: dict[str, float] = Field(default_factory=dict)
    error: str | None = None
    stdout: str = ""
    figures: list[str] = Field(default_factory=list)
    html_count: int = 0
    htmls: list[str] = Field(default_factory=list)
    namespace: dict[str, str] = Field(default_factory=dict)
    assertions: list[AssertionOutcome] = Field(default_factory=list)

    @property
    def figure_count(self) -> int:
        return len(self.figures)

    def prompt_block(self, *, include_namespace: bool, include_html: bool) -> str:
        lines = [f"scenario {self.name}: controls {_format_overrides(self.overrides)}"]
        if self.error is not None:
            lines.append(f"  runtime error: {self.error}")
        figures = ",".join(self.figures) if self.figures else "none"
        lines.append(f"  figures={self.figure_count} [{figures}] html_blocks={self.html_count}")
        if self.stdout.strip():
            lines.append("  stdout: " + _truncate(self.stdout, STDOUT_CHARS))
        else:
            lines.append("  stdout: (empty)")
        if include_namespace and self.namespace:
            variables = list(self.namespace.items())[:NAMESPACE_VARIABLES]
            lines.append("  variables: " + ", ".join(
                f"{name}={_truncate(value, VARIABLE_CHARS)}" for name, value in variables))
        if include_html and self.htmls:
            lines.append("  display_html output: "
                         + _truncate("\n".join(self.htmls), HTML_BLOCK_CHARS))
        for outcome in self.assertions:
            state = "ok" if outcome.ok else (outcome.error or "false")
            lines.append(f"  assertion {outcome.code}: {state}")
        return "\n".join(lines)


class VerificationResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    widget: str = ""
    issues: list[VerificationIssue] = Field(default_factory=list)
    scenarios: list[ScenarioRun] = Field(default_factory=list)
    model_checked: bool = False
    notes: list[str] = Field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.error_issues

    @property
    def error_issues(self) -> list[VerificationIssue]:
        return [issue for issue in self.issues if issue.severity is Severity.ERROR]

    @property
    def warning_issues(self) -> list[VerificationIssue]:
        return [issue for issue in self.issues if issue.severity is Severity.WARNING]

    def repair_issues(self) -> list[str]:
        return [issue.describe() for issue in self.error_issues]


class _ModelAudit(BaseModel):
    model_config = ConfigDict(extra="ignore")

    issues: list[VerificationIssue] = Field(default_factory=list)
    assertions: list[str] = Field(default_factory=list)
    dropped: int = 0


class _RawRun(BaseModel):
    model_config = ConfigDict(extra="ignore")

    stdout: str = ""
    figures: list[str] = Field(default_factory=list)
    htmls: list[str] = Field(default_factory=list)
    error: str | None = None
    namespace: dict[str, str] = Field(default_factory=dict)
    assertions: list[AssertionOutcome] = Field(default_factory=list)


def _truncate(text: str, limit: int) -> str:
    stripped = text.strip()
    if len(stripped) <= limit:
        return stripped
    return stripped[:limit] + f"\n...[truncated {len(stripped) - limit} chars]"


def _format_overrides(overrides: Mapping[str, float]) -> str:
    if not overrides:
        return "declared defaults"
    return ", ".join(f"{name}={value:g}" for name, value in overrides.items())


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def _params(spec: Mapping[str, Any]) -> Mapping[str, Any]:
    params = spec.get("params")
    return params if isinstance(params, Mapping) else {}


def _cells(params: Mapping[str, Any]) -> list[str]:
    raw = params.get("cells")
    if not isinstance(raw, list):
        return []
    return [cell for cell in raw if isinstance(cell, str) and cell.strip()]


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _cell_titles(params: Mapping[str, Any]) -> list[str]:
    raw = params.get("cell_titles")
    if not isinstance(raw, list):
        return []
    return [title for title in raw if isinstance(title, str) and title.strip()]


def _script_blocks(html: str) -> list[str]:
    return [match.group(1).strip() for match in _SCRIPT_RE.finditer(html)
            if match.group(1).strip()]


def _widget_scripts(params: Mapping[str, Any]) -> list[str]:
    sources: list[str] = []
    for key in _JS_PARAM_KEYS:
        value = params.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        blocks = _script_blocks(value)
        if blocks:
            sources.extend(blocks)
        elif key in ("js", "javascript", "code"):
            sources.append(value.strip())
    return _unique(sources)


def _json_object(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, Mapping):
        return {str(key): value for key, value in raw.items()}
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    try:
        parsed: Any = json.loads(text)
    except ValueError:
        start = text.find("{")
        end = text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            parsed = json.loads(text[start:end + 1])
        except ValueError:
            return None
    if not isinstance(parsed, Mapping):
        return None
    return {str(key): value for key, value in parsed.items()}


def _parse_issue(raw: Any) -> VerificationIssue | None:
    if not isinstance(raw, Mapping):
        return None
    message = raw.get("message")
    if not isinstance(message, str) or not message.strip():
        return None
    code = raw.get("code")
    severity = raw.get("severity")
    scenario = raw.get("scenario")
    return VerificationIssue(
        code=code.strip() if isinstance(code, str) and code.strip()
        else IssueCode.MODEL_FINDING.value,
        message=message.strip(),
        severity=Severity(severity) if severity in (
            Severity.ERROR.value, Severity.WARNING.value) else Severity.ERROR,
        scenario=scenario.strip() if isinstance(scenario, str) and scenario.strip() else None,
    )


def _parse_assertions(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(item.strip())
        if len(out) >= MAX_ASSERTIONS:
            break
    return out


def _parse_audit(raw: Any, *, allow_assertions: bool) -> _ModelAudit | None:
    payload = _json_object(raw)
    if payload is None:
        return None
    raw_issues = payload.get("issues")
    if not isinstance(raw_issues, list):
        return None
    issues = [issue for item in raw_issues if (issue := _parse_issue(item)) is not None]
    if raw_issues and not issues:
        return None
    assertions = _parse_assertions(payload.get("assertions")) if allow_assertions else []
    return _ModelAudit(
        issues=issues, assertions=assertions, dropped=len(raw_issues) - len(issues))


def _audit_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "issues": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string", "enum": list(MODEL_ISSUE_CODES)},
                        "severity": {"type": "string", "enum": [
                            Severity.ERROR.value, Severity.WARNING.value]},
                        "message": {"type": "string"},
                        "scenario": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    },
                    "required": ["code", "severity", "message"],
                    "additionalProperties": False,
                },
            },
            "assertions": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["issues"],
        "additionalProperties": False,
    }


def _scenario_run(
    name: str, payload: Any, overrides: Mapping[str, float],
) -> ScenarioRun | None:
    try:
        raw = _RawRun.model_validate(payload)
    except ValidationError:
        return None
    return ScenarioRun(
        name=name,
        overrides=dict(overrides),
        error=raw.error,
        stdout=raw.stdout,
        figures=raw.figures,
        html_count=len(raw.htmls),
        htmls=[block[:HTML_BLOCK_CHARS] for block in raw.htmls[:MAX_HTML_BLOCKS]],
        namespace=raw.namespace,
        assertions=raw.assertions,
    )


def _parse_runs(
    raw: Mapping[str, Any], matrix: Mapping[str, Mapping[str, float]],
) -> tuple[dict[str, ScenarioRun], list[str]]:
    runs: dict[str, ScenarioRun] = {}
    notes: list[str] = []
    for name, payload in raw.items():
        if name == "__light__":
            continue
        run = _scenario_run(name, payload, matrix.get(name, {}))
        if run is None:
            notes.append(f"scenario {name} returned an unreadable payload")
            continue
        runs[name] = run
    return runs, notes


def _runtime_issues(runs: Mapping[str, ScenarioRun]) -> list[VerificationIssue]:
    issues: list[VerificationIssue] = []
    reported: set[str] = set()
    for run in runs.values():
        if run.error is None or run.error in reported:
            continue
        reported.add(run.error)
        issues.append(VerificationIssue(
            code=IssueCode.RUNTIME_ERROR.value,
            message=f"notebook raised in scenario {run.name}: {run.error}",
            scenario=run.name))
    return issues


def _controls_line(sliders: Sequence[widget_checks.SliderBinding]) -> str:
    if not sliders:
        return "none (no sliders)"
    return "; ".join(
        f"{slider['name']} in [{slider['min']:g}, {slider['max']:g}] "
        f"default {slider['value']:g}" for slider in sliders)


def _code_block(cells: Sequence[str]) -> str:
    return _truncate(
        "\n\n".join(f"cell {index}:\n{cell}" for index, cell in enumerate(cells)), CODE_CHARS)


def _issue_instructions(*, allow_assertions: bool) -> str:
    assertions = (
        'Also add up to 4 Python expressions in "assertions" that must be True for the widget '
        "to be correct. They run in the notebook namespace after the cells in every scenario, "
        "so they may use the variables listed under \"variables\". Return [] when no simple "
        "check exists.\n" if allow_assertions else '"assertions": [].\n')
    return (
        'Return JSON {"issues": [{"code": "...", "severity": "error"|"warning", '
        '"message": "...", "scenario": "..."|null}], "assertions": [...]}.\n'
        f'"code" is one of: {", ".join(MODEL_ISSUE_CODES)}.\n'
        "Each message names the expected behavior, the actual behavior, and the fix. Use "
        '"error" for anything that makes the widget wrong or broken and "warning" only for a '
        "cosmetic nit. Report at most 6 issues; return an empty list when the widget is correct.\n"
        + assertions
    )


class WidgetVerifier:
    def verify(
        self, spec: Mapping[str, Any], chapter_text: str, proposal_summary: str,
        backend: JsonBackend, *, run_code: bool = True,
    ) -> VerificationResult:
        kind = spec.get("widget")
        widget = kind.strip() if isinstance(kind, str) else ""
        if widget == "notebook":
            return self._verify_notebook(
                spec, _params(spec), chapter_text, proposal_summary, backend,
                run_code=run_code)
        return self._verify_spec_audit(
            spec, widget, chapter_text, proposal_summary, backend)

    def scenario_matrix(
        self, sliders: Sequence[widget_checks.SliderBinding],
    ) -> dict[str, dict[str, float]]:
        matrix: dict[str, dict[str, float]] = {"baseline": {}}
        varying = [slider for slider in sliders if slider["min"] != slider["max"]]
        for slider in varying:
            low, high = slider["min"], slider["max"]
            for label, value in (("min", low), ("mid", (low + high) / 2.0), ("max", high)):
                matrix[f"{slider['name']}={label}"] = {slider["name"]: value}
        if len(varying) >= 2:
            matrix["all-min"] = {slider["name"]: slider["min"] for slider in varying}
            matrix["all-max"] = {slider["name"]: slider["max"] for slider in varying}
            matrix["alternating"] = {
                slider["name"]: (slider["min"] if position % 2 == 0 else slider["max"])
                for position, slider in enumerate(varying)}
        return matrix

    def _verify_notebook(
        self, spec: Mapping[str, Any], params: Mapping[str, Any], chapter_text: str,
        proposal_summary: str, backend: JsonBackend, *, run_code: bool,
    ) -> VerificationResult:
        cells = _cells(params)
        if not cells:
            return VerificationResult(
                widget="notebook",
                issues=[VerificationIssue(
                    code=IssueCode.INVALID_SPEC.value,
                    message="notebook spec has no executable cells")])
        issues: list[VerificationIssue] = []
        notes: list[str] = []
        sliders = widget_checks.normalize_sliders(params)
        matrix = self.scenario_matrix(sliders)
        runs: dict[str, ScenarioRun] = {}
        if run_code:
            raw_runs, error = widget_checks.run_notebook(cells, sliders, scenarios=matrix)
            if raw_runs is None:
                issues.append(VerificationIssue(
                    code=IssueCode.RUNTIME_ERROR.value,
                    message=f"notebook failed to execute: {error or 'no result'}"))
                notes.append("scenario outputs unavailable because the notebook did not run")
            else:
                runs, run_notes = _parse_runs(raw_runs, matrix)
                notes.extend(run_notes)
                issues.extend(_runtime_issues(runs))
        else:
            notes.append(
                "notebook execution skipped (run_code=False); audit used source code only")
        node_issues, node_notes = self._node_syntax_issues(
            self._notebook_scripts(cells, runs))
        issues.extend(node_issues)
        notes.extend(node_notes)
        prompt = self._notebook_prompt(
            spec, cells, sliders, list(runs.values()), chapter_text, proposal_summary,
            allow_assertions=bool(runs))
        audit, audit_note = self._request_audit(
            prompt, backend, allow_assertions=bool(runs))
        if audit is None:
            note = audit_note or "verifier model returned no usable audit"
            notes.append(note)
            issues.append(VerificationIssue(
                code=IssueCode.VERIFICATION_INCOMPLETE.value, message=note,
                severity=Severity.WARNING))
            return VerificationResult(
                widget="notebook", issues=issues, scenarios=list(runs.values()),
                model_checked=False, notes=notes)
        if audit_note is not None:
            notes.append(audit_note)
        issues.extend(audit.issues)
        if audit.assertions and runs:
            assertion_issues, assertion_notes = self._evaluate_assertions(
                cells, sliders, matrix, audit.assertions, runs)
            issues.extend(assertion_issues)
            notes.extend(assertion_notes)
        return VerificationResult(
            widget="notebook", issues=issues, scenarios=list(runs.values()),
            model_checked=True, notes=notes)

    def _verify_spec_audit(
        self, spec: Mapping[str, Any], widget: str, chapter_text: str,
        proposal_summary: str, backend: JsonBackend,
    ) -> VerificationResult:
        issues: list[VerificationIssue] = []
        notes: list[str] = []
        node_issues, node_notes = self._node_syntax_issues(
            _widget_scripts(_params(spec)))
        issues.extend(node_issues)
        notes.extend(node_notes)
        prompt = self._spec_audit_prompt(spec, widget, chapter_text, proposal_summary)
        audit, audit_note = self._request_audit(
            prompt, backend, allow_assertions=False)
        if audit is None:
            note = audit_note or "verifier model returned no usable audit"
            notes.append(note)
            issues.append(VerificationIssue(
                code=IssueCode.VERIFICATION_INCOMPLETE.value, message=note,
                severity=Severity.WARNING))
            return VerificationResult(
                widget=widget, issues=issues, model_checked=False, notes=notes)
        if audit_note is not None:
            notes.append(audit_note)
        issues.extend(audit.issues)
        return VerificationResult(
            widget=widget, issues=issues, model_checked=True, notes=notes)

    def _evaluate_assertions(
        self, cells: Sequence[str], sliders: Sequence[widget_checks.SliderBinding],
        matrix: Mapping[str, Mapping[str, float]], assertions: Sequence[str],
        runs: dict[str, ScenarioRun],
    ) -> tuple[list[VerificationIssue], list[str]]:
        raw_runs, error = widget_checks.run_notebook(
            cells, sliders, scenarios=matrix, assertions=assertions)
        if raw_runs is None:
            return [], [f"assertion evaluation skipped: {error or 'notebook did not run'}"]
        evaluated, notes = _parse_runs(raw_runs, matrix)
        issues: list[VerificationIssue] = []
        reported: set[str] = set()
        for name, run in list(runs.items()):
            fresh = evaluated.get(name)
            if fresh is None:
                notes.append(f"assertion results unavailable for scenario {name}")
                continue
            runs[name] = run.model_copy(update={"assertions": fresh.assertions})
            if fresh.error is not None and fresh.error != run.error:
                notes.append(f"assertion run in scenario {name} failed: {fresh.error}")
            for outcome in fresh.assertions:
                if outcome.error is not None:
                    notes.append(
                        f"assertion could not be evaluated in {name}: "
                        f"{outcome.code} -> {outcome.error}")
                elif not outcome.ok and outcome.code not in reported:
                    reported.add(outcome.code)
                    issues.append(VerificationIssue(
                        code=IssueCode.ASSERTION_FAILED.value,
                        message=f"assertion is false in scenario {name}: {outcome.code}",
                        scenario=name))
        return issues, notes

    def _request_audit(
        self, prompt: str, backend: JsonBackend, *, allow_assertions: bool,
    ) -> tuple[_ModelAudit | None, str | None]:
        try:
            raw = self._complete(backend, prompt)
        except Exception as error:
            return None, (
                f"verifier model call failed: {type(error).__name__}: {str(error)[:160]}")
        audit = _parse_audit(raw, allow_assertions=allow_assertions)
        if audit is None:
            return None, "verifier model returned no usable JSON audit"
        if audit.dropped:
            return audit, (
                f"{audit.dropped} model issue(s) had no usable message and were ignored")
        return audit, None

    def _complete(self, backend: JsonBackend, prompt: str) -> Any:
        try:
            return backend.complete_json(
                prompt, AUDIT_SYSTEM, schema=_audit_schema(), max_tokens=AUDIT_MAX_TOKENS)
        except TypeError:
            return backend.complete_json(prompt, AUDIT_SYSTEM)

    def _notebook_prompt(
        self, spec: Mapping[str, Any], cells: Sequence[str],
        sliders: Sequence[widget_checks.SliderBinding], scenarios: Sequence[ScenarioRun],
        chapter_text: str, proposal_summary: str, *, allow_assertions: bool,
    ) -> str:
        params = _params(spec)
        sections = [
            "Lecture chapter:\n" + _truncate(chapter_text, CHAPTER_CHARS),
            "Proposal (what this widget must teach):\n"
            + _truncate(proposal_summary, PROPOSAL_CHARS),
            "Widget title: " + _text(spec.get("title"))
            + "\nExplanation: " + _text(spec.get("explanation"))
            + "\nCell titles: " + ", ".join(_cell_titles(params)),
            "Controls: " + _controls_line(sliders),
            "Notebook code:\n" + _code_block(cells),
        ]
        if scenarios:
            sections.append("Executed scenarios:\n" + "\n\n".join(
                run.prompt_block(include_namespace=index == 0, include_html=index == 0)
                for index, run in enumerate(scenarios)))
        else:
            sections.append("Executed scenarios: none (the notebook was not executed)")
        sections.extend([AUDIT_CHECKLIST, _issue_instructions(allow_assertions=allow_assertions)])
        return "\n\n".join(section for section in sections if section.strip())

    def _spec_audit_prompt(
        self, spec: Mapping[str, Any], widget: str, chapter_text: str,
        proposal_summary: str,
    ) -> str:
        return "\n\n".join([
            "Lecture chapter:\n" + _truncate(chapter_text, CHAPTER_CHARS),
            "Proposal (what this widget must teach):\n"
            + _truncate(proposal_summary, PROPOSAL_CHARS),
            f"Widget kind: {widget or 'unknown'}\nWidget spec:\n" + _truncate(
                json.dumps(spec, ensure_ascii=False, default=str, indent=1), SPEC_CHARS),
            AUDIT_CHECKLIST,
            _issue_instructions(allow_assertions=False),
        ])

    def _notebook_scripts(
        self, cells: Sequence[str], runs: Mapping[str, ScenarioRun],
    ) -> list[str]:
        sources: list[str] = []
        for run in runs.values():
            for html in run.htmls:
                sources.extend(_script_blocks(html))
        for cell in cells:
            sources.extend(_script_blocks(cell))
        return _unique(sources)

    def _node_syntax_issues(
        self, sources: Sequence[str],
    ) -> tuple[list[VerificationIssue], list[str]]:
        if not sources:
            return [], []
        node = shutil.which("node")
        if node is None:
            return [], ["node is unavailable; JavaScript syntax check skipped"]
        issues: list[VerificationIssue] = []
        notes: list[str] = []
        for index, source in enumerate(sources):
            if _MODULE_JS_RE.search(source):
                notes.append(
                    f"JavaScript block {index} uses module syntax; syntax check skipped")
                continue
            completed = self._node_check(node, index, source)
            if completed is None:
                notes.append(f"JavaScript block {index} could not be checked")
                continue
            if completed.returncode != 0:
                detail = (completed.stderr or completed.stdout).strip()[-300:]
                issues.append(VerificationIssue(
                    code=IssueCode.SYNTAX_ERROR.value,
                    message=f"JavaScript block {index} does not parse: {detail}"))
        return issues, notes

    def _node_check(
        self, node: str, index: int, source: str,
    ) -> subprocess.CompletedProcess[str] | None:
        try:
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / f"block_{index}.js"
                path.write_text(source)
                return subprocess.run(
                    [node, "--check", str(path)], capture_output=True, text=True,
                    timeout=NODE_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired):
            return None
