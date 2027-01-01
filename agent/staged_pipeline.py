"""Staged widget generation: script → rank → sample → brief → propose → author → verify.

  1. planner (text) segments the script into concept chapters, before any frame is read;
  2. ranking orders the chapters from the script alone (teachability, groundability, importance);
  3. frames are sampled around the chosen chapter's teaching time;
  4. vision describes every sampled frame in one request;
  5. proposal writer states the teaching idea; the decision gate accepts or revises it;
  6. author writes the spec from the chapter, the brief, and the accepted proposal;
  7. deterministic checks, decision review, and the strict verification gate with repairs.
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, Protocol, cast

import analyze
from agent import (
    analysis_pipeline,
    contracts,
    decisions,
    script_stages,
    widget_checks,
    widget_proposals,
    widget_verification,
)
from agent.subjects import resolve
from agent.video_meta import Frame

PROMPT_VERSION = "staged-pipeline-v3"

MIN_FRAMES_PER_MOMENT = 1
MAX_FRAMES_PER_MOMENT = 5
MAX_PROPOSAL_ATTEMPTS = 5
MAX_VERIFICATION_REPAIRS = 3
WIDGET_TIMEOUT = "widget_timeout"

AUTHOR_SYSTEM = (
    "You turn a lecture chapter, a grounded visual brief, and an accepted widget proposal into "
    "a complete concept widget spec. You do not see the frame image; rely on the brief and the "
    "chapter and do not invent visuals, numbers, or terms absent from them. Follow the widget "
    "catalog and rules below. Reply with ONLY the JSON concept spec.\n\n"
    + analyze.SYSTEM
    + "\n\nSTAGED AUTHOR NOTE: The user message contains the chapter transcript, a structured "
    "visual brief, and the accepted proposal (teaching idea, pattern, interaction, learner "
    "action, what changes). Author exactly that proposal: keep the title and explanation "
    "concept-focused (never advertise the widget), stay within the difficulty and claim bounds, "
    "and make every control materially change the output. Address the learner as 'you' in "
    "second person; never write 'the student', 'students', 'the learner', or 'learners'.\n\n"
    "CRITICAL NOTEBOOK CHECKLIST:\n"
    "- Never import IPython or ipywidgets. `display_html(html)` is already a global function "
    "in the cell namespace; call it directly.\n"
    "- Cell source must be syntactically valid Python. If you substitute placeholders into "
    "an HTML string, use a separate statement on the next line, for example:\n"
    "  html = '''<div id=\"app\"></div>'''\n"
    "  html = html.replace('__DARK__', 'true' if dark_mode else 'false')\n"
    "  display_html(html)\n"
    "  Never leave `html = '''...'''` followed by a newline starting with `.replace`.\n"
    "- Build HTML strings with triple double quotes (or triple single quotes when the HTML "
    "has no triple single quotes) so quotes inside JavaScript markup do not break Python.\n"
    "- Every cell must print, plot, or call display_html/plt.show so it has visible output. "
    "Every control must actually change the printed/plotted/DOM/canvas output.\n"
    "- For HTML/JS output, branch every background, text, stroke, canvas and element color "
    "on `dark_mode` so the rendered result differs between dark and light themes.\n"
    "- Keep the implementation compact and focused; prefer one notebook cell."
)


class DecisionBackend(Protocol):
    """What the staged pipeline needs from the decision model (see `agent/decisions.py`)."""

    model: str

    @property
    def available(self) -> bool: ...

    def ask(
        self,
        state: str | Sequence[Mapping[str, Any]],
        questions: Mapping[str, decisions.Question],
        *,
        assets: Mapping[str, Any] | None = None,
    ) -> decisions.DecisionAnswers: ...


def _env_str(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default


def _env_float(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return value if value >= minimum else default


def _env_models(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


class WidgetTimeout(TimeoutError):
    """One moment's stages overran its per-widget time cap."""

    def __init__(self, message: str, *, stage: str = "") -> None:
        super().__init__(message)
        self.stage = stage


@dataclass(frozen=True)
class WidgetDeadline:
    """Wall-clock cap on one moment's stages, measured on `time.perf_counter`."""

    seconds: float
    started: float

    @classmethod
    def start(cls, seconds: float) -> WidgetDeadline | None:
        return cls(seconds, time.perf_counter()) if seconds > 0 else None

    def remaining(self) -> float:
        return self.seconds - (time.perf_counter() - self.started)

    def expired(self) -> bool:
        return self.remaining() <= 0.0


def _within_deadline[T](
    deadline: WidgetDeadline | None, label: str, call: Callable[[], T],
) -> T:
    if deadline is None:
        return call()
    remaining = deadline.remaining()
    if remaining <= 0.0:
        raise WidgetTimeout(f"{label}: {deadline.seconds:.0f}s widget budget spent")
    try:
        return cast(T, analyze.run_with_timeout(call, remaining, label))
    except TimeoutError as error:
        raise WidgetTimeout(str(error), stage=label) from error


def _within_deadline_parallel(
    deadline: WidgetDeadline | None, calls: Mapping[str, Callable[[], Any]],
) -> dict[str, Any]:
    """Run independent stages concurrently, all bounded by the same deadline."""
    box: dict[str, Any] = {}
    errors: dict[str, BaseException] = {}
    done = {label: threading.Event() for label in calls}

    def target(label: str, call: Callable[[], Any]) -> None:
        try:
            box[label] = call()
        except BaseException as error:
            errors[label] = error
        finally:
            done[label].set()

    for label, call in calls.items():
        threading.Thread(target=target, args=(label, call), daemon=True).start()
    pending = set(calls)
    while pending:
        for label in sorted(pending):
            if done[label].is_set():
                pending.remove(label)
                if label in errors:
                    raise errors[label]
        if not pending:
            break
        remaining = deadline.remaining() if deadline is not None else None
        if deadline is not None and remaining is not None and remaining <= 0.0:
            names = ", ".join(sorted(pending))
            raise WidgetTimeout(
                f"{names}: {deadline.seconds:.0f}s widget budget spent",
                stage=sorted(pending)[0])
        probe = next(iter(pending))
        done[probe].wait(remaining)
    return {label: box.get(label) for label in calls}


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(0, int(value))


@dataclass
class StageUsage:
    """What one stage, moment, or run spent: tokens in, tokens out, and dollars."""

    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def add(self, other: StageUsage) -> None:
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.cost_usd += other.cost_usd

    def difference(self, earlier: StageUsage) -> StageUsage:
        return StageUsage(
            tokens_in=max(0, self.tokens_in - earlier.tokens_in),
            tokens_out=max(0, self.tokens_out - earlier.tokens_out),
            cost_usd=max(0.0, self.cost_usd - earlier.cost_usd))

    def as_dict(self) -> dict[str, Any]:
        return {
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "tokens": self.tokens,
            "cost_usd": round(self.cost_usd, 6),
        }


def _usage_from_mapping(raw: Mapping[str, Any]) -> StageUsage:
    tokens_in = _count(raw.get("prompt_tokens", raw.get("input_tokens")))
    tokens_out = _count(raw.get("completion_tokens", raw.get("output_tokens")))
    total = _count(raw.get("total_tokens"))
    if total > tokens_in + tokens_out:
        tokens_in += total - tokens_in - tokens_out
    cost = raw.get("cost")
    return StageUsage(
        tokens_in=tokens_in, tokens_out=tokens_out,
        cost_usd=float(cost) if isinstance(cost, (int, float)) and not isinstance(cost, bool)
        else 0.0)


def _usage_from_backend(backend: object) -> StageUsage:
    raw = getattr(backend, "last_usage", None)
    usage = _usage_from_mapping(raw) if isinstance(raw, Mapping) else StageUsage()
    cost = getattr(backend, "last_cost_usd", None)
    if usage.cost_usd == 0.0 and isinstance(cost, (int, float)) \
            and not isinstance(cost, bool):
        usage.cost_usd = float(cost)
    return usage


class UsageLedger:
    """Accumulates the spend every stage call reports, across worker threads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stages: dict[str, StageUsage] = {}

    def record(self, stage: str, backend: object) -> None:
        usage = _usage_from_backend(backend)
        with self._lock:
            self._stages.setdefault(stage, StageUsage()).add(usage)

    def record_decision(self, client: object) -> None:
        raw = getattr(client, "usage", None)
        if not isinstance(raw, list):
            return
        total = StageUsage()
        for entry in raw:
            if isinstance(entry, Mapping):
                total.add(_usage_from_mapping(entry))
        with self._lock:
            self._stages["decision"] = total

    @property
    def totals(self) -> StageUsage:
        total = StageUsage()
        with self._lock:
            for usage in self._stages.values():
                total.add(usage)
        return total

    def per_stage(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                stage: usage.as_dict()
                for stage, usage in sorted(self._stages.items())}

    def report(self, elapsed_s: float) -> dict[str, Any]:
        return {
            **self.totals.as_dict(),
            "elapsed_s": round(elapsed_s, 3),
            "stages": self.per_stage(),
        }


class MeteredTextBackend:
    """Records what each call spends in the thread that made it."""

    def __init__(self, backend: script_stages.TextBackend | widget_proposals.TextBackend,
                 stage: str, ledger: UsageLedger) -> None:
        self._backend = backend
        self._stage = stage
        self._ledger = ledger

    def complete_json(self, prompt: str, system: str | None = None,
                      **kwargs: Any) -> str:
        try:
            return self._backend.complete_json(prompt, system, **kwargs)
        finally:
            self._ledger.record(self._stage, self._backend)


class MeteredVisionBackend:
    def __init__(self, backend: script_stages.VisionBackend, stage: str,
                 ledger: UsageLedger) -> None:
        self._backend = backend
        self._stage = stage
        self._ledger = ledger

    def ask_images_json(self, frames: Sequence[Path], prompt: str,
                        system: str | None = None, max_px: int | None = None,
                        **kwargs: Any) -> str:
        try:
            return self._backend.ask_images_json(frames, prompt, system, max_px, **kwargs)
        finally:
            self._ledger.record(self._stage, self._backend)


class MeteredDecisionBackend:
    def __init__(self, client: DecisionBackend, ledger: UsageLedger) -> None:
        self._client = client
        self._ledger = ledger
        self.model = client.model

    @property
    def available(self) -> bool:
        return self._client.available

    def ask(
        self, state: str | Sequence[Mapping[str, Any]],
        questions: Mapping[str, decisions.Question], *,
        assets: Mapping[str, Any] | None = None,
    ) -> decisions.DecisionAnswers:
        try:
            return self._client.ask(state, questions, assets=assets)
        finally:
            self._ledger.record_decision(self._client)


def _metered_backends(backends: StageBackends, ledger: UsageLedger) -> StageBackends:
    return StageBackends(
        planner=MeteredTextBackend(backends.planner, "planner", ledger),
        vision=MeteredVisionBackend(backends.vision, "vision", ledger),
        designer=MeteredTextBackend(backends.designer, "proposal", ledger),
        author=MeteredTextBackend(backends.author, "author", ledger),
        decision=(MeteredDecisionBackend(backends.decision, ledger)
                  if backends.decision is not None else None),
        verifier=None,
    )


@dataclass(frozen=True)
class StagedConfig:
    min_widgets: int = 5
    candidate_moments: int = 12
    planner_model: str = "glm-5.3"
    vision_model: str = "kimi-k3.2-flash"
    designer_model: str = "kimi-k3.2-flash"
    author_model: str = "kimi-k3.2-flash"
    author_fallbacks: tuple[str, ...] = ("glm-5.3", "deepseek-v4.1-flash-fast")
    verifier_model: str = ""
    reasoning_effort: str = "low"
    max_px: int | None = 768
    frames_per_moment: int = 3
    proposal_attempts: int = 3
    verification_repairs: int = 1
    use_decision_ranking: bool = True
    use_decision_review: bool = True
    parallel_review_verify: bool = True
    max_repairs: int = 2
    max_review_repairs: int = 1
    widget_deadline_s: float = 30.0
    time_budget_s: float = 0.0
    token_budget: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "frames_per_moment",
            _clamp(self.frames_per_moment, MIN_FRAMES_PER_MOMENT, MAX_FRAMES_PER_MOMENT))
        object.__setattr__(
            self, "proposal_attempts",
            _clamp(self.proposal_attempts, 1, MAX_PROPOSAL_ATTEMPTS))
        object.__setattr__(
            self, "verification_repairs",
            _clamp(self.verification_repairs, 0, MAX_VERIFICATION_REPAIRS))
        object.__setattr__(
            self, "widget_deadline_s", max(0.0, float(self.widget_deadline_s)))
        object.__setattr__(self, "time_budget_s", max(0.0, float(self.time_budget_s)))
        object.__setattr__(self, "token_budget", max(0, int(self.token_budget)))

    @classmethod
    def from_env(cls, base: StagedConfig | None = None) -> StagedConfig:
        current = base or cls()
        return replace(
            current,
            planner_model=_env_str("KEDU_STAGED_PLANNER_MODEL", current.planner_model),
            vision_model=_env_str("KEDU_STAGED_VISION_MODEL", current.vision_model),
            designer_model=_env_str("KEDU_STAGED_DESIGNER_MODEL", current.designer_model),
            author_model=_env_str("KEDU_STAGED_AUTHOR_MODEL", current.author_model),
            author_fallbacks=_env_models(
                "KEDU_STAGED_AUTHOR_FALLBACKS", current.author_fallbacks),
            verifier_model=_env_str("KEDU_STAGED_VERIFIER_MODEL", current.verifier_model),
            reasoning_effort=_env_str(
                "KEDU_STAGED_REASONING_EFFORT", current.reasoning_effort),
            max_px=analysis_pipeline._env_int(
                "KEDU_STAGED_MAX_PX", current.max_px or 0) or None,
            candidate_moments=analysis_pipeline._env_int(
                "KEDU_STAGED_CANDIDATE_MOMENTS", current.candidate_moments, minimum=1),
            frames_per_moment=analysis_pipeline._env_int(
                "KEDU_STAGED_FRAMES_PER_MOMENT", current.frames_per_moment, minimum=1),
            proposal_attempts=analysis_pipeline._env_int(
                "KEDU_STAGED_PROPOSAL_ATTEMPTS", current.proposal_attempts, minimum=1),
            verification_repairs=analysis_pipeline._env_int(
                "KEDU_STAGED_VERIFICATION_REPAIRS", current.verification_repairs),
            widget_deadline_s=_env_float(
                "KEDU_STAGED_WIDGET_DEADLINE_S", current.widget_deadline_s),
            time_budget_s=_env_float(
                "KEDU_STAGED_TIME_BUDGET_S", current.time_budget_s),
            token_budget=analysis_pipeline._env_int(
                "KEDU_STAGED_TOKEN_BUDGET", current.token_budget),
            parallel_review_verify=analysis_pipeline._env_bool(
                "KEDU_STAGED_PARALLEL_REVIEW_VERIFY", current.parallel_review_verify),
        )


@dataclass(frozen=True)
class MomentRank:
    """How the script-only ranking stage ordered one chapter."""

    score: float = 0.0
    decision: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class StagedMoment:
    """Everything one selected chapter contributes to authoring, review, and verification."""

    moment: script_stages.ScriptMoment
    chapter: str
    difficulty: str
    visual: script_stages.VisualBrief
    proposal: widget_proposals.WidgetProposal
    existing: tuple[str, ...]


@dataclass
class StageBackends:
    planner: script_stages.TextBackend
    vision: script_stages.VisionBackend
    designer: widget_proposals.TextBackend
    author: widget_proposals.TextBackend
    decision: DecisionBackend | None = None
    verifier: widget_proposals.TextBackend | None = None


@dataclass
class StagedResult:
    candidates: list[analysis_pipeline.Candidate]
    metadata: dict[str, Any] = field(default_factory=dict)


def make_stage_backends(
    config: StagedConfig, *,
    decision: DecisionBackend | None = None,
) -> StageBackends:
    key = analyze.opencode_key()
    if not key:
        raise SystemExit("staged generation needs OPENCODE_API_KEY_SHARED or OPENCODE_API_KEY")
    effort = config.reasoning_effort or None

    def chain(primary: str, *fallbacks: str) -> list[str]:
        out: list[str] = []
        for model in (primary, *fallbacks):
            if model and model not in out:
                out.append(model)
        return out

    planner = analyze.OpenCodeBackend(
        key, chain(config.planner_model, "glm-5.3", "deepseek-v4.1-flash-fast"),
        reasoning_effort=effort, call_timeout=25.0)
    vision = analyze.OpenCodeBackend(
        key, chain(config.vision_model, "deepseek-v4.1-flash-fast", "glm-5.3-flash"),
        reasoning_effort=effort, max_tokens=max(analyze.KEDU_MAX_TOKENS, 3000),
        call_timeout=25.0)
    designer = analyze.OpenCodeBackend(
        key, chain(config.designer_model, "glm-5.3", "deepseek-v4.1-flash-fast"),
        reasoning_effort=effort, call_timeout=25.0)
    author = analyze.OpenCodeBackend(
        key, chain(config.author_model, *config.author_fallbacks),
        reasoning_effort=effort, max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000),
        call_timeout=55.0)
    verifier = (
        analyze.OpenCodeBackend(
            key, chain(config.verifier_model, *config.author_fallbacks),
            reasoning_effort=effort, max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000),
            call_timeout=40.0)
        if config.verifier_model else None)
    if decision is None:
        decision = decisions.default_client()
    return StageBackends(
        planner=planner, vision=vision, designer=designer, author=author,
        decision=decision, verifier=verifier)


def _json_block(payload: object) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=1, default=str)


def _extract_json(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, Mapping):
        return {str(key): value for key, value in raw.items()}
    if not isinstance(raw, str):
        return None
    return analyze.extract_json(raw)


def _complete_json(
    backend: widget_proposals.TextBackend, prompt: str, system: str, *,
    schema: dict[str, Any] | None = None, max_tokens: int | None = None,
) -> dict[str, Any] | None:
    try:
        raw = backend.complete_json(prompt, system, schema=schema, max_tokens=max_tokens)
    except TypeError:
        raw = backend.complete_json(prompt, system)
    return _extract_json(raw)


def _chapter_at(context: analysis_pipeline.VideoContext, teaching_time: float) -> str:
    """The window `script_stages.chapter_text` uses, for a frame re-anchored after authoring."""
    return analyze.transcript_window(
        context.cues, teaching_time, radius=script_stages.CHAPTER_RADIUS_S)


def _primary_frame(
    sampled: Sequence[script_stages.SampledFrame], visual: script_stages.VisualBrief,
) -> Frame | None:
    for frame in sampled:
        if frame.file == visual.primary_frame:
            return Frame(time=frame.time, file=frame.file)
    return None


def _moment_report(
    moment: script_stages.ScriptMoment, rank: MomentRank,
) -> dict[str, Any]:
    return {
        "start": moment.start,
        "end": moment.end,
        "teaching_time": moment.teaching_time,
        "title": moment.title,
        "key_idea": moment.key_idea,
        "importance": moment.importance,
        "key_terms": list(moment.key_terms),
        "suggested_pattern": moment.suggested_pattern,
        "score": rank.score,
        "decision": dict(rank.decision),
    }


def _plan_moments(
    context: analysis_pipeline.VideoContext, planner: script_stages.ScriptFirstPlanner,
    backends: StageBackends, config: StagedConfig, warnings: list[str],
) -> script_stages.ScriptPlan:
    count = config.candidate_moments
    try:
        plan = planner.plan_moments(context, backends.planner, count)
    except script_stages.ScriptStageError as error:
        warnings.append(f"planner failed: {str(error)[:160]}")
        return script_stages.ScriptPlan()
    warnings.extend(plan.warnings)
    if not plan.moments:
        warnings.append("planner returned no usable moments")
    return plan


def _rank_moments(
    context: analysis_pipeline.VideoContext,
    moments: Sequence[script_stages.ScriptMoment],
    backends: StageBackends, config: StagedConfig, warnings: list[str],
) -> list[tuple[script_stages.ScriptMoment, MomentRank]]:
    """Order chapters from the script alone: importance first, decision scores when available."""
    ranked = [(moment, MomentRank(score=float(moment.importance))) for moment in moments]
    planner_order = sorted(
        ranked, key=lambda item: (-item[1].score, item[0].teaching_time))
    client = backends.decision if config.use_decision_ranking else None
    if not ranked or client is None or not client.available:
        return planner_order
    state: list[dict[str, Any]] = [{
        "type": "text",
        "text": (
            "Rank candidate teaching moments for an interactive widget from the script only. "
            "For each numbered moment you get the timestamp, the chapter's claim, and the "
            "teacher's words around it."
        ),
    }]
    questions: dict[str, decisions.Question] = {}
    for position, (moment, _rank) in enumerate(ranked):
        chapter = script_stages.chapter_text(context, moment)[:900]
        state.append({
            "type": "text",
            "text": (f"Moment {position + 1} at {moment.teaching_time:.1f}s: {moment.title} — "
                     f"{moment.key_idea}\nChapter: {chapter}"),
        })
        questions[f"m{position}_teach"] = decisions.noul(
            f"Moment {position + 1}: does it teach a concrete manipulable idea a learner "
            "could understand better by interacting with it?",
            "concrete idea with a manipulable relationship",
            "filler, purely verbal, admin, or not yet explained")
        questions[f"m{position}_ground"] = decisions.noul(
            f"Moment {position + 1}: does the chapter contain enough specific "
            "claims/numbers/bounds to ground a widget without inventing?",
            "specific grounded claim or numbers are present",
            "vague or missing details")
        questions[f"m{position}_importance"] = decisions.score(
            f"Moment {position + 1}: how important is this idea to the lecture?",
            ["Filler / skip", "Minor detail", "Useful supporting idea",
             "Core concept of the lecture"])
    try:
        answers = client.ask(state, questions)
    except decisions.DecisionUnavailable as error:
        warnings.append(f"decision ranking unavailable: {error}")
        return planner_order
    scored: list[tuple[script_stages.ScriptMoment, MomentRank]] = []
    for position, (moment, _rank) in enumerate(ranked):
        teach = answers.noul(f"m{position}_teach")
        ground = answers.noul(f"m{position}_ground")
        importance = answers.fraction(f"m{position}_importance")
        score = round(teach * (0.35 + importance) * (0.7 + 0.3 * ground), 4)
        scored.append((moment, MomentRank(score=score, decision={
            "teach": round(teach, 4),
            "ground": round(ground, 4),
            "importance": round(importance, 3),
            "score": score,
        })))
    return sorted(scored, key=lambda item: (-item[1].score, item[0].teaching_time))


def _sample_frames(
    context: analysis_pipeline.VideoContext, moment: script_stages.ScriptMoment,
    planner: script_stages.ScriptFirstPlanner, config: StagedConfig, warnings: list[str],
) -> list[script_stages.SampledFrame]:
    sampled = planner.sample_frames(context, moment, config.frames_per_moment)
    kept: list[script_stages.SampledFrame] = []
    for frame in sampled:
        try:
            path = analysis_pipeline._frame_path(context, frame.file)
            available = path.is_file() and path.stat().st_size > 0
        except Exception as error:
            warnings.append(
                f"moment {moment.title!r}: frame {frame.file} unavailable: {str(error)[:160]}")
            continue
        if not available:
            warnings.append(f"moment {moment.title!r}: frame {frame.file} not on disk")
            continue
        kept.append(frame)
    return kept


def _proposal_visual(visual: script_stages.VisualBrief) -> str:
    return _json_block(visual.model_dump(mode="json"))


def _attempt_report(
    attempt: widget_proposals.ProposalAttempt,
) -> dict[str, Any]:
    decision = attempt.decision
    return {
        "pattern": attempt.proposal.pattern.value,
        "teaching_idea": attempt.proposal.teaching_idea,
        "verdict": decision.verdict.value,
        "accept_probability": round(decision.accept_probability, 4),
        "failed": [criterion.value for criterion in decision.failed],
        "scores": {
            criterion.value: round(score, 4)
            for criterion, score in decision.scores.items()},
    }


def _propose(
    moment: script_stages.ScriptMoment, chapter: str,
    visual: script_stages.VisualBrief, existing: Sequence[str],
    backends: StageBackends, config: StagedConfig, warnings: list[str],
) -> tuple[widget_proposals.WidgetProposal | None, dict[str, Any]]:
    writer = widget_proposals.ProposalWriter(backends.designer)
    client = backends.decision
    if client is None or not client.available:
        try:
            proposal = writer.write(
                chapter=chapter, visual_brief=_proposal_visual(visual), existing=existing)
        except widget_proposals.ProposalWriteError as error:
            warnings.append(f"moment {moment.title!r}: proposal failed: {str(error)[:160]}")
            return None, {"gated": False, "error": str(error)[:200]}
        return proposal, {"gated": False, "attempts": 1}
    loop = widget_proposals.ProposalLoop(
        writer, widget_proposals.ProposalGate(client), max_attempts=config.proposal_attempts)
    try:
        outcome = loop.propose(
            chapter=chapter, visual_brief=_proposal_visual(visual), existing=existing)
    except (widget_proposals.ProposalWriteError, decisions.DecisionUnavailable) as error:
        warnings.append(f"moment {moment.title!r}: proposal gate failed: {str(error)[:160]}")
        return None, {"gated": True, "error": str(error)[:200]}
    info: dict[str, Any] = {
        "gated": True,
        "accepted": outcome.accepted,
        "attempts": len(outcome.history),
        "history": [_attempt_report(attempt) for attempt in outcome.history],
    }
    if outcome.proposal is None:
        warnings.append(
            f"moment {moment.title!r}: no proposal accepted after {len(outcome.history)} "
            "attempt(s)")
    return outcome.proposal, info


def _existing_summaries(
    candidates: Sequence[analysis_pipeline.Candidate],
) -> list[str]:
    summaries: list[str] = []
    for item in analysis_pipeline.existing_widgets(list(candidates)):
        title = item["title"] or item["widget"] or "widget"
        summary = item["summary"] or ""
        summaries.append(f"{title}: {summary}" if summary else str(title))
    return summaries


def _author_prompt(staged: StagedMoment) -> str:
    pattern = widget_proposals.PATTERN_CATALOG[staged.proposal.pattern]
    moment = staged.moment
    return "\n\n".join([
        f"Moment: {moment.title} ({moment.start:.1f}-{moment.end:.1f}s, widget appears at "
        f"{moment.teaching_time:.1f}s)",
        "Chapter transcript:\n" + staged.chapter,
        staged.difficulty,
        "Grounded visual brief:\n" + _proposal_visual(staged.visual),
        "Accepted widget proposal (author exactly this idea):\n"
        + staged.proposal.prompt_payload(),
        "Teaching pattern: " + pattern.prompt_line(),
        "Existing widgets to avoid duplicating:\n" + _json_block(list(staged.existing)),
        "Write the complete concept spec JSON "
        '{"has_concept": true, "widget": "...", "title": "...", '
        '"explanation": "...", "params": {...}}. If this moment genuinely cannot be made '
        "interactive, return has_concept false with widget none.",
    ])


def _place_candidate(
    candidate: analysis_pipeline.Candidate, context: analysis_pipeline.VideoContext,
) -> None:
    """Re-anchor a widget to the first frame after its teach moment completes.

    The chapter window and difficulty note follow the emitted frame so review and repair
    judge the widget against the context it will actually appear in.
    """
    spec = candidate.spec
    completion = widget_checks.teach_completion_time(spec, context.cues)
    if completion is None:
        return
    desired = max(widget_checks.MIN_WIDGET_TIME_S, completion + widget_checks.TEACH_SETTLE_S)
    if candidate.frame["time"] >= desired:
        return
    later = [frame for frame in context.frames if frame["time"] >= desired]
    if not later:
        return
    nearest = min(later, key=lambda frame: frame["time"])
    if nearest["time"] - desired > 30.0:
        return
    candidate.frame = nearest
    anchor = nearest["time"]
    candidate.context = _chapter_at(context, anchor)
    candidate.difficulty = analysis_pipeline._difficulty_note(context, anchor)


def _author_spec(
    context: analysis_pipeline.VideoContext, staged: StagedMoment, frame: Frame,
    backend: widget_proposals.TextBackend, config: StagedConfig, source: str,
    author_system: str = AUTHOR_SYSTEM,
) -> tuple[analysis_pipeline.Candidate | None, dict[str, Any]]:
    try:
        raw_spec = _complete_json(
            backend, _author_prompt(staged), author_system,
            schema=analyze.CONCEPT_SCHEMA,
            max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000))
    except Exception as error:
        return None, {"stage": "author", "accepted": False, "error": str(error)[:200]}
    if not isinstance(raw_spec, dict) or analysis_pipeline._is_no_concept(raw_spec):
        return None, {"stage": "author", "accepted": False, "error": "no usable spec"}
    candidate = analysis_pipeline.Candidate(
        frame=frame, context=staged.chapter, spec=dict(raw_spec),
        source=source, difficulty=staged.difficulty)
    _place_candidate(candidate, context)
    diagnostics = analysis_pipeline._verify_candidate(candidate, 0, context)
    attempts: list[dict[str, Any]] = []
    for round_number in range(1, config.max_repairs + 1):
        if not contracts.has_errors(diagnostics):
            break
        repair_prompt = "\n\n".join([
            "Fix this widget spec so it passes every deterministic diagnostic. Return the "
            "complete replacement concept spec JSON only.",
            "Chapter transcript:\n" + candidate.context,
            candidate.difficulty,
            "Grounded visual brief:\n" + _proposal_visual(staged.visual),
            "Accepted widget proposal:\n" + staged.proposal.prompt_payload(),
            "Current spec:\n" + _json_block(candidate.spec),
            "Diagnostics:\n" + _json_block(
                analysis_pipeline._compact_diagnostics(diagnostics)),
        ])
        try:
            fixed = _complete_json(
                backend, repair_prompt, author_system, schema=analyze.CONCEPT_SCHEMA,
                max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000))
        except Exception as error:
            attempts.append({"stage": "staged_repair", "round": round_number,
                             "accepted": False, "error": str(error)[:160]})
            continue
        if not isinstance(fixed, dict) or analysis_pipeline._is_no_concept(fixed):
            attempts.append({"stage": "staged_repair", "round": round_number,
                             "accepted": False, "error": "unusable repair response"})
            continue
        trial = analysis_pipeline.Candidate(
            frame=candidate.frame, context=candidate.context, spec=dict(fixed),
            source="staged_repair", difficulty=candidate.difficulty)
        _place_candidate(trial, context)
        trial_diagnostics = analysis_pipeline._verify_candidate(trial, 0, context)
        accepted = not contracts.has_errors(trial_diagnostics)
        attempts.append({
            "stage": "staged_repair", "round": round_number,
            "accepted": accepted,
            "codes": [str(item.get("code")) for item in trial_diagnostics[:8]],
        })
        candidate = trial
        diagnostics = trial_diagnostics
        if accepted:
            break
    if contracts.has_errors(diagnostics):
        return None, {"stage": "verify", "accepted": False,
                      "codes": [str(item.get("code")) for item in diagnostics[:8]],
                      "attempts": attempts}
    return candidate, {"stage": "verify", "accepted": True, "attempts": attempts}


def _review_questions(subject: str = "the widget") -> dict[str, decisions.Question]:
    return {
        "correct": decisions.score(
            f"Is {subject} technically/mathematically correct and faithful to the "
            "lecture's claim?",
            ["Incorrect", "Major errors", "Minor errors", "Mostly correct", "Correct"]),
        "useful": decisions.score(
            f"Would a learner understand the concept better by manipulating {subject} "
            "than by reading the slide?",
            ["Hindering", "Trivial", "Serviceable", "Strong intuition",
             "Excellent, better than reading"]),
        "grounded": decisions.noul(
            f"Does {subject} use only numbers, terms, and claims present in the brief, "
            "frame, or transcript (or plainly define any added term)?",
            "all grounded or plainly defined",
            "invents numbers, terms, visuals, or misstates the claim"),
        "bounds": decisions.noul(
            f"Does every control/output in {subject} respect the numeric bounds or limits "
            "stated in the video?",
            "consistent with the stated claim bounds",
            "contradicts a stated bound or limit"),
        "difficulty": decisions.noul(
            f"Does {subject} match the difficulty and vocabulary of this transcript "
            "section?",
            "matches the section level",
            "too advanced or introduces unexplained jargon"),
        "faithful": decisions.noul(
            f"Is the visual/calculation in {subject} faithful to the frame or something "
            "the speaker actually showed/described?",
            "recreates or extends the lecture's visual/calculation",
            "invents an unrelated or unfaithful visualization"),
        "copy": decisions.noul(
            f"Is the title/explanation of {subject} concept-focused and addressed to the "
            "learner as 'you' (no widget advertising, no self-justifying copy, no false "
            "attribution to the teacher, no third-person 'student'/'learner')?",
            "explains the concept directly in second person",
            "advertises the widget, misattributes the claim, or addresses the learner in "
            "third person"),
        "interactive": decisions.noul(
            f"Do the controls of {subject} produce a meaningful change that demonstrates "
            "the point (not cosmetic, dead, or always-true)?",
            "meaningful change tied to the concept",
            "cosmetic, dead, decorative, or always-true control"),
    }


def _decision_review(
    staged: StagedMoment, candidate: analysis_pipeline.Candidate,
    client: DecisionBackend,
) -> tuple[dict[str, float], float]:
    state: list[dict[str, Any]] = [{
        "type": "text",
        "text": "\n\n".join([
            "Lecture moment brief:\n" + _proposal_visual(staged.visual),
            "Transcript window:\n" + candidate.context,
            candidate.difficulty,
            "Widget spec:\n" + _json_block(candidate.spec),
        ]),
    }]
    answers = client.ask(state, _review_questions())
    probs = {
        "correct": round(answers.fraction("correct"), 4),
        "useful": round(answers.fraction("useful"), 4),
        "grounded": round(answers.noul("grounded"), 4),
        "bounds": round(answers.noul("bounds"), 4),
        "difficulty": round(answers.noul("difficulty"), 4),
        "faithful": round(answers.noul("faithful"), 4),
        "copy": round(answers.noul("copy"), 4),
        "interactive": round(answers.noul("interactive"), 4),
    }
    score = round(0.30 * probs["useful"] + 0.25 * probs["correct"]
                  + 0.10 * probs["grounded"] + 0.10 * probs["bounds"]
                  + 0.10 * probs["faithful"] + 0.05 * probs["difficulty"]
                  + 0.05 * probs["copy"] + 0.05 * probs["interactive"], 4)
    return probs, score


def _review_passes(probs: Mapping[str, float], score: float) -> bool:
    return (
        score >= 0.68 and probs["grounded"] >= 0.6 and probs["bounds"] >= 0.6
        and probs["difficulty"] >= 0.6 and probs["faithful"] >= 0.6
        and probs["copy"] >= 0.6 and probs["interactive"] >= 0.6
        and probs["useful"] >= 0.5
    )


def _review_feedback(probs: Mapping[str, float]) -> list[str]:
    messages = {
        "grounded": "Ground every number, term, visual and claim in the brief/transcript; "
                    "remove anything invented.",
        "bounds": "Make every control/output respect the numeric bounds or limits stated "
                  "in the transcript.",
        "difficulty": "Match the section difficulty and define or remove unexplained terms.",
        "faithful": "Recreate or extend the lecture's actual visual/calculation instead of "
                    "inventing an unrelated one.",
        "copy": "Write concept-focused second-person copy ('you'); no widget advertising, "
                "false attribution, or third-person 'student'/'learner'.",
        "interactive": "Make controls produce a meaningful change that demonstrates the "
                       "point; remove cosmetic or dead controls.",
    }
    out: list[str] = []
    for key, text in messages.items():
        if float(probs.get(key, 0.0)) < 0.6:
            out.append(f"- {key} ({probs.get(key, 0.0):.2f}): {text}")
    if float(probs.get("useful", 0.0)) < 0.6:
        out.append("- useful: choose a richer interaction that teaches better than reading.")
    if float(probs.get("correct", 0.0)) < 0.7:
        out.append("- correct: fix technical/claim errors so the widget is faithful.")
    return out


def _maybe_review_repair(
    context: analysis_pipeline.VideoContext, staged: StagedMoment,
    candidate: analysis_pipeline.Candidate, backend: widget_proposals.TextBackend,
    client: DecisionBackend | None, config: StagedConfig,
    author_system: str = AUTHOR_SYSTEM,
) -> tuple[analysis_pipeline.Candidate, dict[str, Any]]:
    if client is None or not client.available:
        return candidate, {}
    try:
        probs, score = _decision_review(staged, candidate, client)
    except decisions.DecisionUnavailable as error:
        return candidate, {"error": str(error)}
    info: dict[str, Any] = {"probs": probs, "score": score}
    passes = _review_passes(probs, score)
    info["passes"] = passes
    if passes:
        return candidate, info
    feedback = _review_feedback(probs)
    for round_number in range(1, config.max_review_repairs + 1):
        if not feedback:
            break
        prompt = "\n\n".join([
            "Improve this widget spec based on the review. Keep what works, fix every "
            "flagged problem, and return the complete replacement concept spec JSON only.",
            "Review feedback:\n" + "\n".join(feedback),
            "Chapter transcript:\n" + candidate.context,
            candidate.difficulty,
            "Grounded visual brief:\n" + _proposal_visual(staged.visual),
            "Accepted widget proposal:\n" + staged.proposal.prompt_payload(),
            "Current spec:\n" + _json_block(candidate.spec),
        ])
        try:
            raw = _complete_json(
                backend, prompt, author_system, schema=analyze.CONCEPT_SCHEMA,
                max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000))
        except Exception as error:
            info.setdefault("repair_errors", []).append(str(error)[:160])
            break
        if not isinstance(raw, dict) or analysis_pipeline._is_no_concept(raw):
            break
        trial = analysis_pipeline.Candidate(
            frame=candidate.frame, context=candidate.context, spec=dict(raw),
            source="review_repair", difficulty=candidate.difficulty)
        _place_candidate(trial, context)
        diagnostics = analysis_pipeline._verify_candidate(trial, 0, context)
        if contracts.has_errors(diagnostics):
            info.setdefault("repair_rounds", []).append({
                "round": round_number, "accepted": False,
                "codes": [str(item.get("code")) for item in diagnostics[:8]],
            })
            continue
        try:
            new_probs, new_score = _decision_review(staged, trial, client)
        except decisions.DecisionUnavailable as error:
            info.setdefault("repair_errors", []).append(str(error)[:160])
            break
        improved = new_score > score + 0.02
        info.setdefault("repair_rounds", []).append({
            "round": round_number, "accepted": improved,
            "old_score": score, "new_score": new_score,
        })
        if not improved:
            break
        candidate = trial
        probs, score = new_probs, new_score
        info["probs"], info["score"] = probs, score
        info["passes"] = _review_passes(probs, score)
        feedback = [] if info["passes"] else _review_feedback(probs)
        if not feedback:
            break
    return candidate, info


def _verification_report(
    result: widget_verification.VerificationResult,
) -> dict[str, Any]:
    return {
        "widget": result.widget,
        "passed": result.passed,
        "model_checked": result.model_checked,
        "errors": [issue.describe() for issue in result.error_issues][:6],
        "warnings": [issue.describe() for issue in result.warning_issues][:6],
        "notes": list(result.notes)[:6],
        "scenarios": len(result.scenarios),
    }


def _verify_widget(
    context: analysis_pipeline.VideoContext, staged: StagedMoment,
    candidate: analysis_pipeline.Candidate, backend: widget_proposals.TextBackend,
    config: StagedConfig, warnings: list[str],
    author_system: str = AUTHOR_SYSTEM,
) -> tuple[analysis_pipeline.Candidate | None, dict[str, Any]]:
    verifier = widget_verification.WidgetVerifier()
    summary = staged.proposal.summary()
    # verifier protocol takes **kwargs
    audit_backend = cast(widget_verification.JsonBackend, backend)
    result = verifier.verify(candidate.spec, staged.chapter, summary, audit_backend,
                             run_code=True)
    rounds: list[dict[str, Any]] = [_verification_report(result)]
    repairs: list[dict[str, Any]] = []
    attempt = 0
    while not result.passed and attempt < config.verification_repairs:
        attempt += 1
        prompt = "\n\n".join([
            "Strict verification found defects in this widget spec. Fix every listed issue "
            "and return the complete replacement concept spec JSON only.",
            "Verification issues:\n" + "\n".join(
                f"- {item}" for item in result.repair_issues()[:6]),
            "Chapter transcript:\n" + staged.chapter,
            staged.difficulty,
            "Grounded visual brief:\n" + _proposal_visual(staged.visual),
            "Accepted widget proposal:\n" + staged.proposal.prompt_payload(),
            "Current spec:\n" + _json_block(candidate.spec),
        ])
        try:
            raw = _complete_json(
                backend, prompt, author_system, schema=analyze.CONCEPT_SCHEMA,
                max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000))
        except Exception as error:
            repairs.append({"round": attempt, "accepted": False,
                            "error": str(error)[:160]})
            break
        if not isinstance(raw, dict) or analysis_pipeline._is_no_concept(raw):
            repairs.append({"round": attempt, "accepted": False,
                            "error": "unusable repair response"})
            break
        trial = analysis_pipeline.Candidate(
            frame=candidate.frame, context=candidate.context, spec=dict(raw),
            source="verification_repair", difficulty=candidate.difficulty)
        _place_candidate(trial, context)
        diagnostics = analysis_pipeline._verify_candidate(trial, 0, context)
        if contracts.has_errors(diagnostics):
            repairs.append({
                "round": attempt, "accepted": False,
                "codes": [str(item.get("code")) for item in diagnostics[:8]],
            })
            continue
        candidate = trial
        result = verifier.verify(
            candidate.spec, staged.chapter, summary, audit_backend, run_code=True)
        repairs.append({"round": attempt, "accepted": result.passed})
        rounds.append(_verification_report(result))
    info: dict[str, Any] = {
        "passed": result.passed,
        "model_checked": result.model_checked,
        "rounds": rounds,
        "repairs": repairs,
    }
    if not result.passed:
        errors = result.repair_issues()
        warnings.append(
            f"moment {staged.moment.title!r} rejected by verification: "
            + (errors[0][:160] if errors else "unknown issue"))
        return None, info
    return candidate, info


def _finish_moment(
    entry: dict[str, Any], ledger: UsageLedger, before: StageUsage,
    metadata: dict[str, Any], started_at: float,
) -> None:
    elapsed_ms = int((time.perf_counter() - started_at) * 1000)
    timings = entry.get("timing_ms")
    if isinstance(timings, dict):
        timings["total"] = elapsed_ms
    entry["usage"] = {
        **ledger.totals.difference(before).as_dict(), "elapsed_ms": elapsed_ms}
    metadata["stage_log"].append(entry)


def generate_staged_candidates(
    context: analysis_pipeline.VideoContext, backends: StageBackends,
    config: StagedConfig, *, author_system: str = AUTHOR_SYSTEM,
) -> StagedResult:
    warnings: list[str] = []
    started = time.perf_counter()
    ledger = UsageLedger()
    metered = _metered_backends(backends, ledger)
    review_backend = MeteredTextBackend(backends.author, "review", ledger)
    verifier_backend = MeteredTextBackend(
        backends.verifier or backends.author, "verification", ledger)
    planner = script_stages.ScriptFirstPlanner()
    plan = _plan_moments(context, planner, metered, config, warnings)
    ranked = _rank_moments(context, plan.moments, metered, config, warnings)
    metadata: dict[str, Any] = {
        "prompt_version": PROMPT_VERSION,
        "models": {
            "planner": config.planner_model,
            "vision": config.vision_model,
            "proposal": config.designer_model,
            "author": config.author_model,
            "verification": config.verifier_model or config.author_model,
            "decision": (backends.decision.model if backends.decision is not None
                         else None),
        },
        "flags": {
            "decision_ranking": bool(config.use_decision_ranking),
            "decision_review": bool(config.use_decision_review),
            "parallel_review_verify": bool(config.parallel_review_verify),
        },
        "budget": {
            "candidate_moments": config.candidate_moments,
            "frames_per_moment": config.frames_per_moment,
            "proposal_attempts": config.proposal_attempts,
            "verification_repairs": config.verification_repairs,
            "widget_deadline_s": config.widget_deadline_s,
            "time_budget_s": config.time_budget_s,
            "token_budget": config.token_budget,
        },
        "warnings": warnings,
        "moments": [_moment_report(moment, rank) for moment, rank in ranked],
        "stage_log": [],
    }
    candidates: list[analysis_pipeline.Candidate] = []
    counts = {"frames_missing": 0, "proposal_rejected": 0, "verification_rejected": 0,
              "widget_timeouts": 0}
    processed = 0
    stop_reason = "moments_exhausted"
    for moment, rank in ranked:
        if len(candidates) >= config.min_widgets:
            stop_reason = "min_widgets"
            break
        if processed > 0 and config.time_budget_s > 0 \
                and time.perf_counter() - started >= config.time_budget_s:
            stop_reason = "time_budget"
            warnings.append(
                f"time budget {config.time_budget_s:.0f}s reached after {processed} "
                f"moments ({len(candidates)}/{config.min_widgets} widgets)")
            break
        if processed > 0 and config.token_budget > 0 \
                and ledger.totals.tokens >= config.token_budget:
            stop_reason = "token_budget"
            warnings.append(
                f"token budget {config.token_budget} reached after {processed} moments "
                f"({ledger.totals.tokens} tokens, "
                f"{len(candidates)}/{config.min_widgets} widgets)")
            break
        processed += 1
        usage_before = ledger.totals
        moment_started = time.perf_counter()
        deadline = WidgetDeadline.start(config.widget_deadline_s)
        timings: dict[str, int] = {}
        entry: dict[str, Any] = {
            "start": moment.start,
            "end": moment.end,
            "teaching_time": moment.teaching_time,
            "title": moment.title,
            "key_idea": moment.key_idea,
            "importance": moment.importance,
            "key_terms": list(moment.key_terms),
            "suggested_pattern": moment.suggested_pattern,
            "rank_score": rank.score,
            "decision_rank": dict(rank.decision),
            "accepted": False,
        }
        stage = "sample"
        try:
            sample_started = time.perf_counter()
            sampled = _sample_frames(context, moment, planner, config, warnings)
            timings["sample"] = int((time.perf_counter() - sample_started) * 1000)
            if not sampled:
                counts["frames_missing"] += 1
                entry.update({"stage": "sample", "skip": "no sampled frames",
                              "timing_ms": timings})
                _finish_moment(entry, ledger, usage_before, metadata, moment_started)
                continue
            entry["frames"] = [frame.model_dump(mode="json") for frame in sampled]
            stage = "brief"
            brief_started = time.perf_counter()
            try:
                visual = _within_deadline(
                    deadline, "vision brief",
                    partial(
                        planner.build_visual_brief, context, moment, sampled,
                        metered.vision,
                        max_px=config.max_px or script_stages.DEFAULT_MAX_PX))
            except script_stages.ScriptStageError as error:
                warnings.append(
                    f"moment {moment.title!r}: visual brief failed: {str(error)[:160]}")
                timings["brief"] = int((time.perf_counter() - brief_started) * 1000)
                entry.update({"stage": "brief", "skip": "visual brief failed",
                              "error": str(error)[:200], "timing_ms": timings})
                _finish_moment(entry, ledger, usage_before, metadata, moment_started)
                continue
            timings["brief"] = int((time.perf_counter() - brief_started) * 1000)
            entry["visual_brief"] = visual.model_dump(mode="json")
            if not visual.manipulable:
                entry.update({"stage": "brief", "skip": "not manipulable",
                              "timing_ms": timings})
                _finish_moment(entry, ledger, usage_before, metadata, moment_started)
                continue
            chapter = script_stages.chapter_text(context, moment)
            difficulty = analysis_pipeline._difficulty_note(context, moment.teaching_time)
            existing = _existing_summaries(candidates)
            stage = "proposal"
            propose_started = time.perf_counter()
            proposal, proposal_info = _within_deadline(
                deadline, "proposal",
                partial(
                    _propose, moment, chapter, visual, existing, metered, config,
                    warnings))
            timings["proposal"] = int((time.perf_counter() - propose_started) * 1000)
            entry["proposal"] = proposal_info
            if proposal is None:
                counts["proposal_rejected"] += 1
                entry.update({"stage": "proposal", "skip": "no accepted proposal",
                              "timing_ms": timings})
                _finish_moment(entry, ledger, usage_before, metadata, moment_started)
                continue
            entry["pattern"] = proposal.pattern.value
            entry["proposal_fields"] = proposal.model_dump(mode="json")
            frame = _primary_frame(sampled, visual)
            if frame is None:
                entry.update({"stage": "brief", "skip": "primary frame not sampled",
                              "timing_ms": timings})
                _finish_moment(entry, ledger, usage_before, metadata, moment_started)
                continue
            entry["primary_frame"] = frame["file"]
            staged = StagedMoment(
                moment=moment, chapter=chapter, difficulty=difficulty, visual=visual,
                proposal=proposal, existing=tuple(existing))
            stage = "author"
            author_started = time.perf_counter()
            candidate, author_info = _within_deadline(
                deadline, "author",
                partial(
                    _author_spec, context, staged, frame, metered.author, config,
                    "staged", author_system=author_system))
            timings["author"] = int((time.perf_counter() - author_started) * 1000)
            entry["author"] = author_info
            skip: str | None = None if candidate is not None else "author rejected the spec"
            verification_info: dict[str, Any] | None = None
            if candidate is not None:
                stage = "review"
                review_started = time.perf_counter()
                client = metered.decision if config.use_decision_review else None
                parallel = (
                    config.parallel_review_verify and client is not None
                    and client.available)
                if parallel:
                    original = candidate
                    review_timing: dict[str, int] = {}
                    verify_timing: dict[str, int] = {}

                    def run_review() -> tuple[analysis_pipeline.Candidate, dict[str, Any]]:
                        started = time.perf_counter()
                        try:
                            return _maybe_review_repair(
                                context, staged, original, review_backend, client,
                                config, author_system=author_system)
                        finally:
                            review_timing["ms"] = int(
                                (time.perf_counter() - started) * 1000)

                    def run_verify() -> tuple[analysis_pipeline.Candidate | None, dict[str, Any]]:
                        started = time.perf_counter()
                        try:
                            return _verify_widget(
                                context, staged, original, verifier_backend, config,
                                warnings, author_system=author_system)
                        finally:
                            verify_timing["ms"] = int(
                                (time.perf_counter() - started) * 1000)

                    outcomes = _within_deadline_parallel(
                        deadline, {"review": run_review, "verification": run_verify})
                    timings["review"] = review_timing.get(
                        "ms", int((time.perf_counter() - review_started) * 1000))
                    timings["verify"] = verify_timing.get("ms", 0)
                    reviewed, review_info = outcomes["review"]
                    verified, verification_info = outcomes["verification"]
                    candidate = reviewed
                    entry["review"] = review_info
                    if candidate is not original:
                        # review rewrote the spec, so verification must audit the new one
                        verify_started = time.perf_counter()
                        candidate, verification_info = _within_deadline(
                            deadline, "verification",
                            partial(
                                _verify_widget, context, staged, candidate,
                                verifier_backend, config, warnings,
                                author_system=author_system))
                        timings["verify"] = int(
                            (time.perf_counter() - verify_started) * 1000)
                    else:
                        candidate = verified
                    entry["verification"] = verification_info
                    if candidate is None:
                        counts["verification_rejected"] += 1
                        skip = "rejected by verification"
                else:
                    candidate, review_info = _within_deadline(
                        deadline, "review",
                        partial(
                            _maybe_review_repair, context, staged, candidate,
                            review_backend, client, config,
                            author_system=author_system))
                    timings["review"] = int(
                        (time.perf_counter() - review_started) * 1000)
                    entry["review"] = review_info
                if candidate is not None:
                    diagnostics = analysis_pipeline._verify_candidate(
                        candidate, len(candidates), context)
                    if contracts.has_errors(diagnostics):
                        author_info["final_codes"] = [
                            str(item.get("code")) for item in diagnostics[:8]]
                        candidate = None
                        skip = "rejected after review"
                    else:
                        duplicate = analysis_pipeline._duplicate_diagnostic(
                            candidates, candidate.spec)
                        if duplicate is not None:
                            author_info["duplicate"] = True
                            candidate = None
                            skip = "duplicate widget"
            if candidate is not None and verification_info is None:
                stage = "verify"
                verify_started = time.perf_counter()
                candidate, verification_info = _within_deadline(
                    deadline, "verification",
                    partial(
                        _verify_widget, context, staged, candidate, verifier_backend,
                        config, warnings, author_system=author_system))
                timings["verify"] = int((time.perf_counter() - verify_started) * 1000)
                entry["verification"] = verification_info
                if candidate is None:
                    counts["verification_rejected"] += 1
                    skip = "rejected by verification"
        except WidgetTimeout as error:
            counts["widget_timeouts"] += 1
            entry.update({"stage": error.stage or stage, "skip": WIDGET_TIMEOUT,
                          "error": str(error)[:200], "timing_ms": timings})
            _finish_moment(entry, ledger, usage_before, metadata, moment_started)
            warnings.append(
                f"moment {moment.title!r}: {WIDGET_TIMEOUT} at {error.stage or stage}: "
                f"{str(error)[:160]}")
            continue
        entry["stage"] = stage
        if skip is not None:
            entry["skip"] = skip
        entry["accepted"] = candidate is not None
        if candidate is not None:
            entry["frame"] = candidate.frame["file"]
        entry["timing_ms"] = timings
        _finish_moment(entry, ledger, usage_before, metadata, moment_started)
        if candidate is not None:
            candidates.append(candidate)
    if stop_reason == "moments_exhausted" and not candidates and processed \
            and counts["widget_timeouts"] == processed:
        stop_reason = "widget_timeout"
    metadata["warnings"] = warnings
    metadata["counts"] = {
        "planned": len(plan.moments),
        "ranked": len(ranked),
        "processed": processed,
        "accepted": len(candidates),
        **counts,
        "stop_reason": stop_reason,
    }
    elapsed_s = time.perf_counter() - started
    metadata["elapsed_ms"] = int(elapsed_s * 1000)
    metadata["usage"] = ledger.report(elapsed_s)
    return StagedResult(candidates=candidates, metadata=metadata)


def resolve_staged_config(
    pipeline_config: analysis_pipeline.PipelineConfig,
    config: StagedConfig | None = None,
) -> StagedConfig:
    if config is None:
        config = StagedConfig.from_env(StagedConfig(
            min_widgets=pipeline_config.min_widgets,
            max_px=pipeline_config.max_px or 768))
    return config


def run_staged_pipeline(
    video_id: str,
    data_dir: Path | str = "data",
    *,
    config: StagedConfig | None = None,
    pipeline_config: analysis_pipeline.PipelineConfig | None = None,
    backends: StageBackends | None = None,
    judge: Any | None = None,
    genre: analyze.Genre | str | None = None,
) -> dict[str, Any]:
    base = Path(data_dir)
    # Staged generation always spends on the OpenCode cloud route, whatever `backends`
    # says, so the guard lives here where no library caller can skip it.
    analyze.require_cloud_allowed("openrouter")
    if pipeline_config is None:
        pipeline_config = analysis_pipeline.config_from_env(
            video_id, base, backend_name="openrouter",
            genre=genre or analyze.Genre.AUTO)
    cfg = resolve_staged_config(pipeline_config, config)
    pipeline_config = replace(
        pipeline_config, repair_rounds=0, min_widgets=cfg.min_widgets)
    if pipeline_config.genre == analyze.Genre.AUTO and genre is not None:
        pipeline_config = replace(pipeline_config, genre=genre)
    context, readiness = analysis_pipeline.prepare_analysis_inputs(
        video_id, base, skip_readiness=pipeline_config.skip_readiness)
    if context is None:
        return analysis_pipeline.invalid_inputs_result(
            video_id, base, readiness, pipeline_config, system=analyze.SYSTEM)
    chosen_genre = pipeline_config.genre
    if chosen_genre == analyze.Genre.AUTO:
        chosen_genre = analyze.detect_genre(context.cues)
    system = analyze.compose_system(chosen_genre)
    author_system = resolve(context.metadata).system_prompt(AUTHOR_SYSTEM)
    if backends is None:
        backends = make_stage_backends(cfg)
    staged = generate_staged_candidates(
        context, backends, cfg, author_system=author_system)
    outcome = analysis_pipeline.finalize_analysis(
        video_id, data_dir=base, candidates=staged.candidates,
        backend=backends.vision, config=pipeline_config, context=context, system=system,
        judge=judge, prompt_version=PROMPT_VERSION,
        extra_report={"genre": chosen_genre, "staged": staged.metadata})
    outcome["staged"] = staged.metadata
    return outcome


def _cli_overrides(args: argparse.Namespace) -> dict[str, Any]:
    pairs = (
        ("min_widgets", args.min_widgets),
        ("candidate_moments", args.candidate_moments),
        ("planner_model", args.planner_model),
        ("vision_model", args.vision_model),
        ("designer_model", args.designer_model),
        ("author_model", args.author_model),
        ("reasoning_effort", args.reasoning_effort),
        ("max_px", args.max_px),
        ("frames_per_moment", args.frames_per_moment),
        ("proposal_attempts", args.proposal_attempts),
        ("verification_repairs", args.verification_repairs),
        ("widget_deadline_s", args.widget_deadline_s),
        ("time_budget_s", args.time_budget_s),
        ("token_budget", args.token_budget),
    )
    return {name: value for name, value in pairs if value is not None}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m agent.staged_pipeline")
    parser.add_argument("--video", required=True)
    parser.add_argument("--data", default="data")
    parser.add_argument("--min-widgets", type=int, default=None)
    parser.add_argument("--candidate-moments", type=int, default=None)
    parser.add_argument("--planner-model", default=None)
    parser.add_argument("--vision-model", default=None)
    parser.add_argument("--designer-model", default=None)
    parser.add_argument("--author-model", default=None)
    parser.add_argument("--reasoning-effort", default=None)
    parser.add_argument("--max-px", type=int, default=None)
    parser.add_argument("--frames-per-moment", type=int, default=None)
    parser.add_argument("--proposal-attempts", type=int, default=None)
    parser.add_argument("--verification-repairs", type=int, default=None)
    parser.add_argument("--widget-deadline-s", type=float, default=None)
    parser.add_argument("--time-budget-s", type=float, default=None)
    parser.add_argument("--token-budget", type=int, default=None)
    parser.add_argument("--no-decision-rank", action="store_true")
    parser.add_argument("--no-decision-review", action="store_true")
    parser.add_argument("--judge-repair-rounds", type=int, default=None)
    parser.add_argument("--genre", default=analyze.Genre.AUTO.value)
    args = parser.parse_args(argv)
    cfg = replace(
        StagedConfig.from_env(),
        **_cli_overrides(args),
        use_decision_ranking=not args.no_decision_rank,
        use_decision_review=not args.no_decision_review,
    )
    pipeline_config = analysis_pipeline.config_from_env(
        args.video, args.data, backend_name="openrouter", genre=args.genre)
    if args.judge_repair_rounds is not None:
        pipeline_config = replace(
            pipeline_config, judge_repair_rounds=max(0, args.judge_repair_rounds))
    outcome = run_staged_pipeline(
        args.video, data_dir=args.data, config=cfg,
        pipeline_config=pipeline_config, genre=args.genre)
    print(json.dumps({
        "ok": outcome.get("ok"),
        "status": outcome.get("status"),
        "video_id": outcome.get("video_id"),
        "counts": outcome.get("counts"),
        "eval": {
            "score": (outcome.get("eval") or {}).get("score"),
            "edu_meter": (outcome.get("eval") or {}).get("edu_meter"),
            "subscores": (outcome.get("eval") or {}).get("subscores"),
            "issues": (outcome.get("eval") or {}).get("issues", [])[:8],
        },
        "staged_counts": (outcome.get("staged") or {}).get("counts"),
        "staged_elapsed_ms": (outcome.get("staged") or {}).get("elapsed_ms"),
        "warnings": (outcome.get("staged") or {}).get("warnings"),
    }, indent=2, default=str))
    return 0 if outcome.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
