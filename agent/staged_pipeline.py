"""Staged widget generation: plan moments → rank → brief → design → author → review.

The pipeline is composed of small, model-matched stages instead of a one-shot frame sweep:
  1. planner (text) proposes teachable moments from the transcript;
  2. decision model ranks the moments (teachable / visual / importance / groundability);
  3. vision model extracts a grounded brief from the selected frame + transcript window;
  4. designer proposes distinct interaction approaches; decision model chooses one;
  5. author writes the widget spec from the brief + approach;
  6. deterministic checks + decision-model review gate and feed repairs.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

import analyze
from agent import analysis_pipeline, contracts, decisions, widget_checks
from agent.contracts import is_finite_number

PROMPT_VERSION = "staged-pipeline-v1"

MOMENTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "moments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start": {"type": "number"},
                    "end": {"type": "number"},
                    "label": {"type": "string"},
                    "claim": {"type": "string"},
                    "why_interactive": {"type": "string"},
                    "suggested_interaction": {"type": "string"},
                    "key_terms": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["start", "end", "label", "claim", "why_interactive"],
            },
        }
    },
    "required": ["moments"],
}

BRIEF_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "claim": {"type": "string"},
        "frame_visual": {"type": "string"},
        "on_screen_text": {"type": "string"},
        "numbers": {"type": "array", "items": {"type": "string"}},
        "bounds": {"type": "array", "items": {"type": "string"}},
        "terms_introduced": {"type": "array", "items": {"type": "string"}},
        "what_not_to_invent": {"type": "array", "items": {"type": "string"}},
        "best_interaction": {"type": "string"},
        "manipulable": {"type": "boolean"},
    },
    "required": ["claim", "frame_visual", "numbers", "bounds", "terms_introduced",
                 "what_not_to_invent", "best_interaction"],
}

APPROACHES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "approaches": {
            "type": "array",
            "minItems": 2,
            "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {
                    "widget_kind": {"type": "string"},
                    "mechanic": {"type": "string"},
                    "student_action": {"type": "string"},
                    "what_changes": {"type": "string"},
                    "why_better_than_reading": {"type": "string"},
                    "grounding": {"type": "string"},
                    "recommended": {"type": "boolean"},
                },
                "required": ["widget_kind", "mechanic", "student_action", "what_changes",
                             "why_better_than_reading", "grounding"],
            },
        }
    },
    "required": ["approaches"],
}

PLANNER_SYSTEM = (
    "You plan interactive learning moments for a lecture. You get a timestamped transcript "
    "and the video duration. Find distinct moments where the teacher finishes explaining a "
    "concrete, manipulable idea that a learner would understand better by exploring it "
    "interactively. Ignore intros, sponsors, small talk, admin, and purely verbal filler. "
    "For finance, real-estate, cooking, and how-to videos prefer the calculation or "
    "procedure behind the claim (numbers, quantities, tradeoffs). Give each moment a start "
    "and end time in seconds after the explanation is complete, a short label, the exact "
    "claim the video makes, why it is interactive, and a suggested interaction. Return "
    "JSON only with a list of the best moments spread across the video."
)

BRIEF_SYSTEM = (
    "You extract a grounded brief for one lecture moment from a frame image and the "
    "transcript window. Report only what is visible in the frame or stated in the "
    "transcript. Be precise about the on-screen visual, every number/unit/range/limit that "
    "is actually stated, terms the speaker has introduced, and anything a widget must NOT "
    "invent (for example a curve or formula that was never shown or said). Return JSON only."
)

DESIGNER_SYSTEM = (
    "You design genuinely interactive learning widgets for one lecture moment. Using the "
    "grounded brief and transcript, propose 2-4 distinct concrete approaches. Prefer a "
    "short interactive notebook (1-2 cells, Python numpy/matplotlib or custom HTML/JS via "
    "display_html) when computation, simulation, plotting, or a bespoke manipulation fits; "
    "prefer a simpler built-in widget when a single manipulable object fits. Do not default "
    "to slider templates: propose the interaction (direct manipulation, click-to-predict, "
    "drag diagram, animated exploration, calculation) that best makes the point click while "
    "staying faithful to the frame visual and the speaker's claim bounds. Match the "
    "section difficulty and introduce no unexplained terms. Order approaches best-first "
    "and mark one recommended. Return JSON only."
)

AUTHOR_SYSTEM = (
    "You turn a grounded brief and a chosen interaction approach into a complete concept "
    "widget spec. You do not see the frame image; rely on the brief and transcript and do "
    "not invent visuals, numbers, or terms absent from them. Follow the widget catalog and "
    "rules below. Reply with ONLY the JSON concept spec.\n\n"
    + analyze.SYSTEM
    + "\n\nSTAGED AUTHOR NOTE: The user message contains a structured brief of the frame "
    "and transcript plus the chosen interaction approach. Emit the complete spec for this "
    "moment; keep the title and explanation concept-focused (never advertise the widget), "
    "stay within the difficulty and claim bounds, and make every control materially change "
    "the output.\n\n"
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

REVIEW_SYSTEM = "You review an educational widget against its lecture moment."


@dataclass(frozen=True)
class StagedConfig:
    min_widgets: int = 5
    candidate_moments: int = 12
    planner_model: str = "glm-5.3"
    vision_model: str = "glm-5.3-flash"
    designer_model: str = "glm-5.3"
    author_model: str = analyze.OPENCODE_COMPLEX_MODEL
    alt_author_model: str | None = None
    author_fallbacks: tuple[str, ...] = ("deepseek-v4.1-flash-fast",)
    reasoning_effort: str = "low"
    max_px: int | None = 768
    use_decision_ranking: bool = True
    use_decision_approach: bool = True
    use_decision_review: bool = True
    use_decision_duel: bool = False
    max_repairs: int = 2
    max_review_repairs: int = 1
    max_moments: int = 0

    @property
    def moment_limit(self) -> int:
        return self.max_moments if self.max_moments > 0 else self.min_widgets + 3


@dataclass
class StageBackends:
    planner: Any
    vision: Any
    designer: Any
    author: Any
    alt_author: Any | None = None
    decision: decisions.DecisionClient | None = None


@dataclass
class StagedResult:
    candidates: list[analysis_pipeline.Candidate]
    metadata: dict[str, Any] = field(default_factory=dict)


def make_stage_backends(
    config: StagedConfig, *,
    decision: decisions.DecisionClient | None = None,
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
        key, chain(config.vision_model, "qwen3.8-flash", "glm-5.3-flash"),
        reasoning_effort=effort, max_tokens=max(analyze.KEDU_MAX_TOKENS, 3000),
        call_timeout=25.0)
    designer = analyze.OpenCodeBackend(
        key, chain(config.designer_model, "glm-5.3", "deepseek-v4.1-flash-fast"),
        reasoning_effort=effort, call_timeout=25.0)
    author = analyze.OpenCodeBackend(
        key, chain(config.author_model, *config.author_fallbacks),
        reasoning_effort=effort, max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000),
        call_timeout=55.0)
    alt_author = None
    if config.alt_author_model is not None:
        alt_author = analyze.OpenCodeBackend(
            key, chain(config.alt_author_model, *config.author_fallbacks),
            reasoning_effort=effort, max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000),
            call_timeout=55.0)
    if decision is None:
        decision = decisions.default_client()
    return StageBackends(
        planner=planner, vision=vision, designer=designer, author=author,
        alt_author=alt_author, decision=decision)


def _extract_json(raw: Any) -> dict[str, Any] | None:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    return analyze.extract_json(raw)


def _complete_json(
    backend: Any, prompt: str, system: str, *, schema: dict[str, Any] | None = None,
    max_tokens: int | None = None,
) -> dict[str, Any] | None:
    complete = getattr(backend, "complete_json", None)
    if callable(complete):
        try:
            raw = complete(prompt, system, schema=schema, max_tokens=max_tokens)
        except TypeError:
            raw = complete(prompt, system)
        return _extract_json(raw)
    ask_text = getattr(backend, "ask_text", None)
    if callable(ask_text):
        return _extract_json(ask_text(prompt, system=system))
    return None


def _vision_json(
    backend: Any, frame_path: Path, prompt: str, system: str, max_px: int | None,
    *, schema: dict[str, Any] | None = None, max_tokens: int | None = None,
) -> dict[str, Any] | None:
    ask_vision = getattr(backend, "ask_vision_json", None)
    if callable(ask_vision):
        try:
            raw = ask_vision(frame_path, prompt, system, max_px, schema=schema,
                             max_tokens=max_tokens)
        except TypeError:
            raw = ask_vision(frame_path, prompt, system, max_px)
        return _extract_json(raw)
    ask = getattr(backend, "ask", None)
    if callable(ask):
        try:
            raw = ask(frame_path, prompt, max_px=max_px, system=system)
        except TypeError:
            raw = ask(frame_path, prompt, system=system)
        return _extract_json(raw)
    return None


def _format_transcript(cues: Sequence[Mapping[str, Any]], limit: int = 40000) -> str:
    lines: list[str] = []
    for cue in cues:
        text = cue.get("text")
        start = cue.get("start")
        if not isinstance(text, str) or not text.strip() or not is_finite_number(start):
            continue
        end = cue.get("end", start)
        end_value = float(end) if is_finite_number(end) else float(start)
        lines.append(f"[{float(start):.1f}-{end_value:.1f}s] {text.strip()}")
        if sum(len(line) + 1 for line in lines) > limit:
            break
    return "\n".join(lines)


def _window(context: analysis_pipeline.VideoContext, start: float, end: float,
            radius: float = 45.0) -> str:
    center = (start + end) / 2.0 if end >= start else start
    return analyze.transcript_window(context.cues, center, radius=radius)


def _frame_for(context: analysis_pipeline.VideoContext, start: float, end: float,
               *, not_before: float | None = None) -> dict[str, Any] | None:
    if not context.frames:
        return None
    frames = [frame for frame in context.frames
              if is_finite_number(frame.get("time"))
              and float(frame["time"]) >= max(widget_checks.MIN_WIDGET_TIME_S,
                                             not_before or 0.0)]
    if not frames:
        return None
    target = end if end >= start else start
    return min(frames, key=lambda frame: (0.0 if start - 2 <= float(frame["time"]) <= end + 3
                                          else abs(float(frame["time"]) - target),
                                          abs(float(frame["time"]) - target)))


def _frame_path(context: analysis_pipeline.VideoContext, frame: Mapping[str, Any]) -> Path:
    return analysis_pipeline._frame_path(context, str(frame.get("file", "")))


def _planner_prompt(context: analysis_pipeline.VideoContext, count: int) -> str:
    return "\n\n".join([
        f"Video duration: {context.duration if context.duration is not None else 'unknown'}s",
        "Timestamped transcript:\n" + _format_transcript(context.cues),
        f"Return the {count} best distinct teachable moments as JSON "
        '{"moments": [{"start": s, "end": s, "label": "...", "claim": "...", '
        '"why_interactive": "...", "suggested_interaction": "...", "key_terms": [...]}]}. '
        "Start each moment after the teacher has finished explaining the claim; spread "
        "them across the lecture; never pick the opening or 0s.",
    ])


def _plan_moments(
    context: analysis_pipeline.VideoContext, backends: StageBackends, config: StagedConfig,
    *, warnings: list[str],
) -> list[dict[str, Any]]:
    count = max(config.candidate_moments, config.moment_limit)
    try:
        payload = _complete_json(
            backends.planner, _planner_prompt(context, count), PLANNER_SYSTEM,
            schema=MOMENTS_SCHEMA, max_tokens=4000)
    except Exception as error:
        warnings.append(f"planner failed: {str(error)[:160]}")
        payload = None
    raw_moments = payload.get("moments") if isinstance(payload, dict) else None
    moments: list[dict[str, Any]] = []
    if isinstance(raw_moments, list):
        for index, item in enumerate(raw_moments):
            if not isinstance(item, Mapping):
                continue
            start = item.get("start")
            end = item.get("end")
            if not is_finite_number(start):
                continue
            start_value = max(widget_checks.MIN_WIDGET_TIME_S, float(start))
            end_value = float(end) if is_finite_number(end) and float(end) >= start_value \
                else start_value + 15.0
            if context.duration is not None:
                if start_value >= context.duration:
                    continue
                end_value = min(end_value, context.duration)
            claim = str(item.get("claim") or item.get("label") or "").strip()
            if not claim:
                continue
            raw_terms = item.get("key_terms")
            key_terms = ([str(term)[:60] for term in raw_terms if isinstance(term, str)][:8]
                         if isinstance(raw_terms, list) else [])
            moments.append({
                "index": index,
                "start": start_value,
                "end": end_value,
                "label": str(item.get("label") or claim)[:120],
                "claim": claim[:600],
                "why_interactive": str(item.get("why_interactive") or "")[:500],
                "suggested_interaction": str(item.get("suggested_interaction") or "")[:500],
                "key_terms": key_terms,
            })
    if not moments:
        warnings.append("planner returned no usable moments")
    deduped: list[dict[str, Any]] = []
    for moment in sorted(moments, key=lambda item: float(item["start"])):
        if any(abs(float(moment["start"]) - float(other["start"])) < 12.0
               for other in deduped):
            continue
        deduped.append(moment)
    return deduped


def _rank_moments(
    context: analysis_pipeline.VideoContext, moments: list[dict[str, Any]],
    backends: StageBackends, config: StagedConfig, *, warnings: list[str],
) -> list[dict[str, Any]]:
    if not moments:
        return []
    for moment in moments:
        frame = _frame_for(context, float(moment["start"]), float(moment["end"]))
        moment["frame"] = frame
        moment["context"] = _window(context, float(moment["start"]), float(moment["end"]))
        moment["difficulty"] = analysis_pipeline._difficulty_note(context, float(moment["start"]))
        moment["score"] = 0.0
        moment["decision"] = {}
    ordered = list(moments)
    client = backends.decision if config.use_decision_ranking else None
    if client is not None and client.available:
        try:
            state: list[dict[str, Any]] = [{
                "type": "text",
                "text": (
                    "Rank candidate teaching moments for an interactive widget. For each "
                    "numbered moment you get the timestamp, claim, transcript excerpt, and "
                    "the lecture frame at that moment."
                ),
            }]
            questions: dict[str, dict[str, Any]] = {}
            for position, moment in enumerate(ordered):
                state.append({
                    "type": "text",
                    "text": (
                        f"Moment {position + 1} at {float(moment['start']):.1f}s: "
                        f"{moment['claim']}\nTranscript: {moment['context'][:900]}"
                    ),
                })
                frame = moment.get("frame")
                if frame is not None:
                    state.append(decisions.image_block(
                        _frame_path(context, frame), max_px=512))
                questions[f"m{position}_teach"] = decisions.noul(
                    f"Moment {position + 1}: does it teach a concrete manipulable idea a "
                    "learner could understand better by interacting with it?",
                    "concrete idea with a manipulable relationship or visual",
                    "filler, purely verbal, admin, or not yet explained")
                questions[f"m{position}_visual"] = decisions.noul(
                    f"Moment {position + 1}: is the frame/concept visual or numeric enough "
                    "for a faithful interactive widget?",
                    "diagram, equation, number, code, or concrete visual/calculation",
                    "talking head or abstract chatter with no visual anchor")
                questions[f"m{position}_ground"] = decisions.noul(
                    f"Moment {position + 1}: does the transcript contain enough specific "
                    "claims/numbers/bounds to ground a widget without inventing?",
                    "specific grounded claim or numbers are present",
                    "vague or missing details")
                questions[f"m{position}_importance"] = decisions.score(
                    f"Moment {position + 1}: how important is this idea to the lecture?",
                    ["Filler / skip", "Minor detail", "Useful supporting idea",
                     "Core concept of the lecture"])
            answers = client.ask(state, questions)
            for position, moment in enumerate(ordered):
                teach = answers.get(f"m{position}_teach")
                visual = answers.get(f"m{position}_visual")
                ground = answers.get(f"m{position}_ground")
                importance = answers.get(f"m{position}_importance")
                if teach is None or importance is None:
                    continue
                teach_p = teach.noul
                visual_p = visual.noul if visual else 0.5
                ground_p = ground.noul if ground else 0.5
                importance_level = importance.expected_level()
                moment["score"] = round(
                    teach_p * (0.35 + importance_level / 3.0) * (0.6 + 0.4 * visual_p)
                    * (0.7 + 0.3 * ground_p), 4)
                moment["decision"] = {
                    "teach": round(teach_p, 4),
                    "visual": round(visual_p, 4),
                    "ground": round(ground_p, 4),
                    "importance": round(importance_level, 3),
                    "score": moment["score"],
                }
            ordered.sort(key=lambda item: (-float(item["score"]), float(item["start"])))
        except decisions.DecisionUnavailable as error:
            warnings.append(f"decision ranking unavailable: {error}")
    return ordered


def _brief_prompt(context: analysis_pipeline.VideoContext, moment: Mapping[str, Any]) -> str:
    return "\n\n".join([
        f"Moment at {float(moment['start']):.1f}-{float(moment['end']):.1f}s: "
        f"{moment['claim']}",
        "Transcript window:\n" + str(moment.get("context") or _window(
            context, float(moment["start"]), float(moment["end"]))),
        str(moment.get("difficulty") or ""),
        "Extract the grounded brief. Report frame_visual literally (what objects, curves, "
        "labels, numbers, code or diagram appear), list numbers/units/bounds/terms actually "
        "stated, and list what must not be invented. Return JSON only.",
    ])


def _extract_brief(
    context: analysis_pipeline.VideoContext, moment: dict[str, Any], backends: StageBackends,
    config: StagedConfig, *, warnings: list[str],
) -> dict[str, Any]:
    frame = moment.get("frame")
    fallback = {
        "claim": moment.get("claim", ""),
        "frame_visual": "",
        "on_screen_text": "",
        "numbers": [],
        "bounds": [],
        "terms_introduced": list(moment.get("key_terms") or []),
        "what_not_to_invent": [],
        "best_interaction": moment.get("suggested_interaction", ""),
        "manipulable": True,
    }
    if frame is None:
        return fallback
    try:
        brief = _vision_json(
            backends.vision, _frame_path(context, frame),
            _brief_prompt(context, moment), BRIEF_SYSTEM, config.max_px,
            schema=BRIEF_SCHEMA, max_tokens=2500)
    except Exception as error:
        warnings.append(f"brief failed: {str(error)[:160]}")
        return fallback
    if not isinstance(brief, dict):
        warnings.append("brief returned invalid JSON")
        return fallback
    out = dict(fallback)
    for key in ("claim", "frame_visual", "on_screen_text", "best_interaction"):
        if isinstance(brief.get(key), str) and brief[key].strip():
            out[key] = brief[key].strip()
    for key in ("numbers", "bounds", "terms_introduced", "what_not_to_invent"):
        value = brief.get(key)
        if isinstance(value, list):
            out[key] = [str(item)[:200] for item in value if str(item).strip()][:12]
    if isinstance(brief.get("manipulable"), bool):
        out["manipulable"] = bool(brief["manipulable"])
    return out


def _design_prompt(moment: Mapping[str, Any], brief: Mapping[str, Any]) -> str:
    return "\n\n".join([
        "Grounded moment brief:\n" + json.dumps(brief, ensure_ascii=False, indent=1),
        "Transcript window:\n" + str(moment.get("context") or ""),
        str(moment.get("difficulty") or ""),
        "Widget catalog (choose the conceptually right one; notebook supports short "
        "numpy/matplotlib cells or a bespoke HTML/JS snippet via display_html):\n"
        + analyze.WIDGET_PROMPT,
        "Propose 2-4 distinct interaction approaches. Do not make every approach a generic "
        "slider; choose the interaction that best makes this idea click and stays faithful "
        "to the frame visual and stated claim bounds. Return JSON only.",
    ])


def _design_approaches(
    moment: dict[str, Any], brief: Mapping[str, Any], backends: StageBackends,
    config: StagedConfig, *, warnings: list[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    try:
        payload = _complete_json(
            backends.designer, _design_prompt(moment, brief), DESIGNER_SYSTEM,
            schema=APPROACHES_SCHEMA, max_tokens=2500)
    except Exception as error:
        warnings.append(f"designer failed: {str(error)[:160]}")
        payload = None
    raw = payload.get("approaches") if isinstance(payload, dict) else None
    approaches: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for item in raw[:4]:
            if not isinstance(item, Mapping):
                continue
            widget_kind = str(item.get("widget_kind") or "notebook").strip()
            mechanic = str(item.get("mechanic") or "").strip()
            if not mechanic:
                continue
            approaches.append({
                "widget_kind": widget_kind,
                "mechanic": mechanic[:400],
                "student_action": str(item.get("student_action") or "")[:300],
                "what_changes": str(item.get("what_changes") or "")[:300],
                "why_better_than_reading": str(item.get("why_better_than_reading") or "")[:300],
                "grounding": str(item.get("grounding") or "")[:300],
                "recommended": bool(item.get("recommended")),
            })
    if not approaches:
        warnings.append("designer returned no approaches; using planner suggestion")
        approaches = [{
            "widget_kind": "notebook",
            "mechanic": moment.get("suggested_interaction") or brief.get("best_interaction")
            or "interactive exploration of the claim",
            "student_action": "manipulate the key parameter",
            "what_changes": "the computed/plotted result changes",
            "why_better_than_reading": "shows how the claim depends on the input",
            "grounding": brief.get("frame_visual") or brief.get("claim") or "",
            "recommended": True,
        }]
    recommended = next((i for i, item in enumerate(approaches) if item["recommended"]), 0)
    selection: dict[str, Any] = {"recommended": recommended, "chosen": recommended,
                                 "decision": {}}
    client = backends.decision if config.use_decision_approach else None
    if client is not None and client.available:
        try:
            state: list[dict[str, Any]] = [{
                "type": "text",
                "text": (
                    "Choose the best interaction approach for this lecture moment.\n\n"
                    "Brief:\n" + json.dumps(brief, ensure_ascii=False)
                    + "\n\nApproaches:\n" + json.dumps(approaches, ensure_ascii=False)
                ),
            }]
            questions: dict[str, dict[str, Any]] = {}
            criteria: dict[str, str] = {}
            for position, approach in enumerate(approaches):
                key = f"a{position}"
                summary = (f"{approach['widget_kind']}: {approach['mechanic']} — "
                           f"{approach['student_action']} -> {approach['what_changes']}")[:220]
                criteria[key] = summary
                questions[f"{key}_useful"] = decisions.score(
                    f"Approach {position + 1}: how much would this help a learner "
                    "understand the concept better than reading the slide?",
                    ["Hindering", "Trivial", "Serviceable", "Strong intuition",
                     "Excellent, better than reading"])
                questions[f"{key}_grounded"] = decisions.noul(
                    f"Approach {position + 1}: is it grounded in the brief/transcript "
                    "without inventing visuals, numbers, or terms?",
                    "uses only grounded material or plainly defined additions",
                    "invents visuals/numbers/terms not in the lecture")
                questions[f"{key}_fit"] = decisions.noul(
                    f"Approach {position + 1}: does it match the section difficulty?",
                    "matches the level and vocabulary of the section",
                    "too advanced or introduces unexplained jargon")
                questions[f"{key}_faithful"] = decisions.noul(
                    f"Approach {position + 1}: is it faithful to the frame visual/lecture?",
                    "recreates or extends the actual diagram/number/calculation",
                    "invents an unrelated visualization")
                questions[f"{key}_variety"] = decisions.noul(
                    f"Approach {position + 1}: does it offer rich, non-monotonous "
                    "interaction rather than a generic slider?",
                    "meaningful direct manipulation / click / animation / calculation",
                    "generic slider-only or cosmetic control")
            questions["pick"] = decisions.choice(
                "Which approach is best overall?", criteria)
            answers = client.ask(state, questions)
            values: list[tuple[float, int]] = []
            detail: dict[str, Any] = {}
            for position, approach in enumerate(approaches):
                key = f"a{position}"
                useful = answers.get(f"{key}_useful")
                grounded = answers.get(f"{key}_grounded")
                fit = answers.get(f"{key}_fit")
                faithful = answers.get(f"{key}_faithful")
                variety = answers.get(f"{key}_variety")
                u = useful.expected_level() / 4.0 if useful else 0.5
                g = grounded.noul if grounded else 0.5
                f = fit.noul if fit else 0.5
                fa = faithful.noul if faithful else 0.5
                v = variety.noul if variety else 0.5
                composite = round(u * (0.4 * g + 0.3 * f + 0.3 * fa) * (0.85 + 0.15 * v), 4)
                values.append((composite, position))
                detail[key] = {
                    "useful": round(u, 4), "grounded": round(g, 4),
                    "fit": round(f, 4), "faithful": round(fa, 4),
                    "variety": round(v, 4), "composite": composite,
                }
            pick = answers.get("pick")
            picked = -1
            if pick is not None:
                choice = pick.choice()
                if choice.startswith("a") and choice[1:].isdigit():
                    index = int(choice[1:])
                    if 0 <= index < len(approaches):
                        picked = index
            if picked < 0 and values:
                picked = max(values, key=lambda item: (item[0], -item[1]))[1]
            selection["decision"] = detail
            if picked >= 0:
                selection["chosen"] = picked
                selection["decision_choice"] = (pick.choice() if pick is not None else "")
        except decisions.DecisionUnavailable as error:
            warnings.append(f"decision approach selection unavailable: {error}")
    return approaches, selection


def _author_prompt(
    context: analysis_pipeline.VideoContext, moment: Mapping[str, Any],
    brief: Mapping[str, Any], approach: Mapping[str, Any], existing: Sequence[Mapping[str, Any]],
) -> str:
    return "\n\n".join([
        f"Moment at {float(moment['start']):.1f}-{float(moment['end']):.1f}s",
        "Grounded brief:\n" + json.dumps(brief, ensure_ascii=False, indent=1),
        "Chosen interaction approach:\n" + json.dumps(approach, ensure_ascii=False, indent=1),
        "Transcript window:\n" + str(moment.get("context") or ""),
        str(moment.get("difficulty") or ""),
        "Existing widgets to avoid duplicating:\n"
        + json.dumps(list(existing), ensure_ascii=False),
        "Write the complete concept spec JSON "
        '{"has_concept": true, "widget": "...", "title": "...", '
        '"explanation": "...", "params": {...}}. If this moment genuinely cannot be made '
        "interactive, return has_concept false with widget none.",
    ])


def _place_candidate(
    candidate: analysis_pipeline.Candidate, context: analysis_pipeline.VideoContext,
) -> None:
    spec = candidate.spec
    if not isinstance(spec, dict):
        return
    completion = widget_checks.teach_completion_time(spec, context.cues)
    if completion is None:
        return
    desired = max(widget_checks.MIN_WIDGET_TIME_S, completion + widget_checks.TEACH_SETTLE_S)
    frame_time = candidate.frame.get("time")
    frame_value = float(frame_time) if is_finite_number(frame_time) else 0.0
    if frame_value >= desired:
        return
    later = [frame for frame in context.frames
             if is_finite_number(frame.get("time"))
             and float(frame["time"]) >= desired]
    if not later:
        return
    nearest = min(later, key=lambda frame: float(frame["time"]))
    if float(nearest["time"]) - desired <= 30.0:
        candidate.frame = nearest


def _author_spec(
    context: analysis_pipeline.VideoContext, moment: Mapping[str, Any],
    brief: Mapping[str, Any], approach: Mapping[str, Any], existing: Sequence[Mapping[str, Any]],
    backend: Any, config: StagedConfig, source: str,
) -> tuple[analysis_pipeline.Candidate | None, dict[str, Any]]:
    prompt = _author_prompt(context, moment, brief, approach, existing)
    try:
        raw_spec = _complete_json(
            backend, prompt, AUTHOR_SYSTEM, schema=analyze.CONCEPT_SCHEMA,
            max_tokens=max(analyze.KEDU_MAX_TOKENS, 8000))
    except Exception as error:
        return None, {"stage": "author", "accepted": False,
                      "error": str(error)[:200]}
    if not isinstance(raw_spec, dict) or analysis_pipeline._is_no_concept(raw_spec):
        return None, {"stage": "author", "accepted": False, "error": "no usable spec"}
    frame = moment.get("frame")
    if frame is None:
        return None, {"stage": "author", "accepted": False, "error": "no frame"}
    candidate = analysis_pipeline.Candidate(
        frame=frame, context=str(moment.get("context") or ""), spec=dict(raw_spec),
        source=source, difficulty=str(moment.get("difficulty") or ""))
    _place_candidate(candidate, context)
    diagnostics = analysis_pipeline._verify_candidate(candidate, 0, context)
    attempts: list[dict[str, Any]] = []
    for round_number in range(1, config.max_repairs + 1):
        if not contracts.has_errors(diagnostics):
            break
        repair_prompt = "\n\n".join([
            "Fix this widget spec so it passes every deterministic diagnostic. Return the "
            "complete replacement concept spec JSON only.",
            "Grounded brief:\n" + json.dumps(brief, ensure_ascii=False),
            "Chosen approach:\n" + json.dumps(approach, ensure_ascii=False),
            "Transcript window:\n" + str(moment.get("context") or ""),
            str(moment.get("difficulty") or ""),
            "Current spec:\n" + json.dumps(candidate.spec, ensure_ascii=False),
            "Diagnostics:\n" + json.dumps(
                analysis_pipeline._compact_diagnostics(diagnostics),
                ensure_ascii=False, default=str),
        ])
        try:
            fixed = _complete_json(
                backend, repair_prompt, AUTHOR_SYSTEM, schema=analyze.CONCEPT_SCHEMA,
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
            frame=frame, context=str(moment.get("context") or ""), spec=dict(fixed),
            source="staged_repair", difficulty=str(moment.get("difficulty") or ""))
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


def _review_questions() -> dict[str, dict[str, Any]]:
    return {
        "correct": decisions.score(
            "Is the widget technically/mathematically correct and faithful to the "
            "lecture's claim?",
            ["Incorrect", "Major errors", "Minor errors", "Mostly correct", "Correct"]),
        "useful": decisions.score(
            "Would a learner understand the concept better by manipulating this widget "
            "than by reading the slide?",
            ["Hindering", "Trivial", "Serviceable", "Strong intuition",
             "Excellent, better than reading"]),
        "grounded": decisions.noul(
            "Does the widget use only numbers, terms, and claims present in the brief, "
            "frame, or transcript (or plainly define any added term)?",
            "all grounded or plainly defined",
            "invents numbers, terms, visuals, or misstates the claim"),
        "bounds": decisions.noul(
            "Does every control/output respect the numeric bounds or limits stated in the "
            "video?",
            "consistent with the stated claim bounds",
            "contradicts a stated bound or limit"),
        "difficulty": decisions.noul(
            "Does the widget match the difficulty and vocabulary of this transcript "
            "section?",
            "matches the section level",
            "too advanced or introduces unexplained jargon"),
        "faithful": decisions.noul(
            "Is the visual/calculation faithful to the frame or something the speaker "
            "actually showed/described?",
            "recreates or extends the lecture's visual/calculation",
            "invents an unrelated or unfaithful visualization"),
        "copy": decisions.noul(
            "Is the title/explanation concept-focused (no widget advertising, no "
            "self-justifying copy, no false attribution to the teacher)?",
            "explains the concept directly and accurately",
            "advertises the widget or misattributes the claim"),
        "interactive": decisions.noul(
            "Do the controls produce a meaningful change that demonstrates the point "
            "(not cosmetic, dead, or always-true)?",
            "meaningful change tied to the concept",
            "cosmetic, dead, decorative, or always-true control"),
    }


def _decision_review(
    context: analysis_pipeline.VideoContext, moment: Mapping[str, Any],
    brief: Mapping[str, Any], candidate: analysis_pipeline.Candidate,
    client: decisions.DecisionClient,
) -> tuple[dict[str, Any], float]:
    frame = candidate.frame
    state: list[dict[str, Any]] = [{
        "type": "text",
        "text": "\n\n".join([
            "Lecture moment brief:\n" + json.dumps(brief, ensure_ascii=False),
            "Transcript window:\n" + str(moment.get("context") or ""),
            str(moment.get("difficulty") or ""),
            "Widget spec:\n" + json.dumps(candidate.spec, ensure_ascii=False),
        ]),
    }]
    try:
        state.append(decisions.image_block(_frame_path(context, frame), max_px=512))
    except Exception:
        pass
    answers = client.ask(state, _review_questions())
    correct = answers.get("correct")
    useful = answers.get("useful")
    grounded = answers.get("grounded")
    bounds = answers.get("bounds")
    difficulty = answers.get("difficulty")
    faithful = answers.get("faithful")
    copy_ok = answers.get("copy")
    interactive = answers.get("interactive")
    correct_level = correct.expected_level() if correct else 0.0
    useful_level = useful.expected_level() if useful else 0.0
    probs = {
        "correct": round(correct_level / 4.0, 4),
        "useful": round(useful_level / 4.0, 4),
        "grounded": round(grounded.noul if grounded else 0.0, 4),
        "bounds": round(bounds.noul if bounds else 0.0, 4),
        "difficulty": round(difficulty.noul if difficulty else 0.0, 4),
        "faithful": round(faithful.noul if faithful else 0.0, 4),
        "copy": round(copy_ok.noul if copy_ok else 0.0, 4),
        "interactive": round(interactive.noul if interactive else 0.0, 4),
    }
    score = round(0.30 * probs["useful"] + 0.25 * probs["correct"]
                  + 0.10 * probs["grounded"] + 0.10 * probs["bounds"]
                  + 0.10 * probs["faithful"] + 0.05 * probs["difficulty"]
                  + 0.05 * probs["copy"] + 0.05 * probs["interactive"], 4)
    return probs, score


def _review_feedback(probs: Mapping[str, float]) -> list[str]:
    messages = {
        "grounded": "Ground every number, term, visual and claim in the brief/transcript; "
                    "remove anything invented.",
        "bounds": "Make every control/output respect the numeric bounds or limits stated "
                  "in the transcript.",
        "difficulty": "Match the section difficulty and define or remove unexplained terms.",
        "faithful": "Recreate or extend the lecture's actual visual/calculation instead of "
                    "inventing an unrelated one.",
        "copy": "Write concept-focused copy; no widget advertising or false attribution.",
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
    context: analysis_pipeline.VideoContext, moment: Mapping[str, Any],
    brief: Mapping[str, Any], approach: Mapping[str, Any], candidate: analysis_pipeline.Candidate,
    existing: Sequence[Mapping[str, Any]], backend: Any,
    client: decisions.DecisionClient | None, config: StagedConfig,
) -> tuple[analysis_pipeline.Candidate, dict[str, Any]]:
    if client is None or not client.available:
        return candidate, {}
    try:
        probs, score = _decision_review(context, moment, brief, candidate, client)
    except decisions.DecisionUnavailable as error:
        return candidate, {"error": str(error)}
    info: dict[str, Any] = {"probs": probs, "score": score}
    passes = (
        score >= 0.68 and probs["grounded"] >= 0.6 and probs["bounds"] >= 0.6
        and probs["difficulty"] >= 0.6 and probs["faithful"] >= 0.6
        and probs["copy"] >= 0.6 and probs["interactive"] >= 0.6
        and probs["useful"] >= 0.5
    )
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
            "Grounded brief:\n" + json.dumps(brief, ensure_ascii=False),
            "Chosen approach:\n" + json.dumps(approach, ensure_ascii=False),
            "Transcript window:\n" + str(moment.get("context") or ""),
            str(moment.get("difficulty") or ""),
            "Current spec:\n" + json.dumps(candidate.spec, ensure_ascii=False),
        ])
        try:
            raw = _complete_json(
                backend, prompt, AUTHOR_SYSTEM, schema=analyze.CONCEPT_SCHEMA,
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
            new_probs, new_score = _decision_review(context, moment, brief, trial, client)
        except decisions.DecisionUnavailable as error:
            info.setdefault("repair_errors", []).append(str(error)[:160])
            break
        improved = new_score > score + 0.02
        info.setdefault("repair_rounds", []).append({
            "round": round_number, "accepted": improved,
            "old_score": score, "new_score": new_score,
        })
        if improved:
            candidate = trial
            probs, score = new_probs, new_score
            info["probs"], info["score"] = probs, score
            info["passes"] = (
                score >= 0.68 and probs["grounded"] >= 0.6 and probs["bounds"] >= 0.6
                and probs["difficulty"] >= 0.6 and probs["faithful"] >= 0.6
                and probs["copy"] >= 0.6 and probs["interactive"] >= 0.6
                and probs["useful"] >= 0.5
            )
            feedback = [] if info["passes"] else _review_feedback(probs)
            if not feedback:
                break
        else:
            break
    return candidate, info


def _duel_choice(
    context: analysis_pipeline.VideoContext, moment: Mapping[str, Any],
    brief: Mapping[str, Any], left: analysis_pipeline.Candidate,
    right: analysis_pipeline.Candidate, client: decisions.DecisionClient,
) -> tuple[int, dict[str, Any]]:
    state: list[dict[str, Any]] = [{
        "type": "text",
        "text": (
            "Compare two candidate educational widgets for this lecture moment and choose "
            "the one that better teaches the concept while staying grounded.\n\n"
            "Brief:\n" + json.dumps(brief, ensure_ascii=False)
            + "\n\nTranscript:\n" + str(moment.get("context") or "")
            + "\n\nWidget A:\n" + json.dumps(left.spec, ensure_ascii=False)
            + "\n\nWidget B:\n" + json.dumps(right.spec, ensure_ascii=False)
        ),
    }]
    frame = moment.get("frame")
    if frame is not None:
        try:
            state.append(decisions.image_block(_frame_path(context, frame), max_px=512))
        except Exception:
            pass
    questions: dict[str, dict[str, Any]] = {
        "pick": decisions.choice(
            "Which widget is better overall?",
            {"a": "Widget A", "b": "Widget B"}),
    }
    for label, candidate in (("a", left), ("b", right)):
        questions[f"{label}_useful"] = _review_questions()["useful"]
        questions[f"{label}_grounded"] = _review_questions()["grounded"]
        questions[f"{label}_faithful"] = _review_questions()["faithful"]
        questions[f"{label}_correct"] = _review_questions()["correct"]
    answers = client.ask(state, questions)
    pick = answers.get("pick")
    choice = pick.choice() if pick is not None else ""
    if choice not in ("a", "b"):
        scores: list[tuple[float, int]] = []
        for position, label in enumerate(("a", "b")):
            useful = answers.get(f"{label}_useful")
            grounded = answers.get(f"{label}_grounded")
            faithful = answers.get(f"{label}_faithful")
            correct = answers.get(f"{label}_correct")
            score = (0.4 * (useful.expected_level() / 4.0 if useful else 0.0)
                     + 0.3 * (correct.expected_level() / 4.0 if correct else 0.0)
                     + 0.2 * (grounded.noul if grounded else 0.0)
                     + 0.1 * (faithful.noul if faithful else 0.0))
            scores.append((score, position))
        winner = max(scores, key=lambda item: item[0])[1] if scores else 0
    else:
        winner = 0 if choice == "a" else 1
    detail: dict[str, Any] = {"pick": choice, "winner": "a" if winner == 0 else "b"}
    for label in ("a", "b"):
        detail[label] = {
            "useful": round(answers[f"{label}_useful"].expected_level(), 3)
            if f"{label}_useful" in answers else None,
            "correct": round(answers[f"{label}_correct"].expected_level(), 3)
            if f"{label}_correct" in answers else None,
            "grounded": round(answers[f"{label}_grounded"].noul, 4)
            if f"{label}_grounded" in answers else None,
            "faithful": round(answers[f"{label}_faithful"].noul, 4)
            if f"{label}_faithful" in answers else None,
        }
    return winner, detail


def generate_staged_candidates(
    context: analysis_pipeline.VideoContext, backends: StageBackends,
    config: StagedConfig,
) -> StagedResult:
    warnings: list[str] = []
    started = time.perf_counter()
    planned = _plan_moments(context, backends, config, warnings=warnings)
    ranked = _rank_moments(context, planned, backends, config, warnings=warnings)
    metadata: dict[str, Any] = {
        "prompt_version": PROMPT_VERSION,
        "models": {
            "planner": config.planner_model,
            "vision": config.vision_model,
            "designer": config.designer_model,
            "author": config.author_model,
            "alt_author": config.alt_author_model,
            "decision": (backends.decision.model if backends.decision is not None
                         else None),
        },
        "flags": {
            "decision_ranking": bool(config.use_decision_ranking),
            "decision_approach": bool(config.use_decision_approach),
            "decision_review": bool(config.use_decision_review),
            "decision_duel": bool(config.use_decision_duel),
        },
        "warnings": warnings,
        "moments": [{
            "index": moment.get("index"),
            "start": moment["start"], "end": moment["end"], "label": moment["label"],
            "claim": moment["claim"], "frame": (moment.get("frame") or {}).get("file"),
            "score": moment.get("score"), "decision": moment.get("decision"),
        } for moment in ranked],
        "stage_log": [],
    }
    candidates: list[analysis_pipeline.Candidate] = []
    used_frames: set[str] = set()
    for moment in ranked:
        if len(candidates) >= config.min_widgets:
            break
        frame = moment.get("frame")
        if frame is None:
            continue
        if str(frame.get("file")) in used_frames and len(ranked) > config.min_widgets:
            continue
        moment_started = time.perf_counter()
        brief_started = time.perf_counter()
        brief = _extract_brief(context, moment, backends, config, warnings=warnings)
        brief_ms = int((time.perf_counter() - brief_started) * 1000)
        if not brief.get("manipulable", True):
            metadata["stage_log"].append({
                "start": moment["start"], "stage": "brief", "skipped": "not manipulable"})
            continue
        design_started = time.perf_counter()
        approaches, selection = _design_approaches(
            moment, brief, backends, config, warnings=warnings)
        design_ms = int((time.perf_counter() - design_started) * 1000)
        chosen = int(selection.get("chosen") or 0)
        approach = approaches[min(chosen, len(approaches) - 1)]
        existing: list[dict[str, Any]] = []
        for item in candidates:
            spec = item.spec
            if isinstance(spec, dict):
                existing.append({
                    "widget": spec.get("widget"),
                    "title": spec.get("title"),
                    "summary": spec.get("explanation"),
                    "time": spec.get("time"),
                })
        author_started = time.perf_counter()
        candidate, author_info = _author_spec(
            context, moment, brief, approach, existing, backends.author, config,
            "staged")
        author_ms = int((time.perf_counter() - author_started) * 1000)
        duel_info: dict[str, Any] = {}
        if candidate is not None and config.use_decision_duel and backends.alt_author is not None:
            alt_candidate, alt_info = _author_spec(
                context, moment, brief, approach, existing, backends.alt_author, config,
                "staged_alt")
            if alt_candidate is not None and backends.decision is not None \
                    and backends.decision.available:
                try:
                    winner, duel_info = _duel_choice(
                        context, moment, brief, candidate, alt_candidate,
                        backends.decision)
                    if winner == 1:
                        alt_candidate.source = "staged_duel_alt"
                        candidate = alt_candidate
                except decisions.DecisionUnavailable as error:
                    duel_info = {"error": str(error)}
            duel_info["alt_accepted"] = alt_candidate is not None
            duel_info["alt"] = alt_info
        review_info: dict[str, Any] = {}
        review_started = time.perf_counter()
        if candidate is not None:
            client = (backends.decision if config.use_decision_review else None)
            candidate, review_info = _maybe_review_repair(
                context, moment, brief, approach, candidate, existing,
                backends.author, client, config)
        review_ms = int((time.perf_counter() - review_started) * 1000)
        accepted = candidate is not None
        if accepted and isinstance(candidate.spec, dict):
            diagnostics = analysis_pipeline._verify_candidate(candidate, len(candidates), context)
            if contracts.has_errors(diagnostics):
                accepted = False
                author_info["final_codes"] = [
                    str(item.get("code")) for item in diagnostics[:8]]
            duplicate = analysis_pipeline._duplicate_diagnostic(candidates, candidate.spec)
            if duplicate is not None:
                accepted = False
                author_info["duplicate"] = True
        entry: dict[str, Any] = {
            "start": moment["start"],
            "end": moment["end"],
            "label": moment["label"],
            "frame": frame.get("file"),
            "rank_score": moment.get("score"),
            "decision_rank": moment.get("decision"),
            "brief": brief,
            "approach": approach,
            "approach_selection": selection,
            "author": author_info,
            "review": review_info,
            "duel": duel_info or None,
            "accepted": accepted,
            "timing_ms": {
                "brief": brief_ms, "design": design_ms,
                "author": author_ms, "review": review_ms,
                "total": int((time.perf_counter() - moment_started) * 1000),
            },
            "elapsed_ms": int((time.perf_counter() - moment_started) * 1000),
        }
        metadata["stage_log"].append(entry)
        if accepted and candidate is not None and isinstance(candidate.spec, dict):
            candidates.append(candidate)
            used_frames.add(str(frame.get("file")))
    metadata["warnings"] = warnings
    metadata["counts"] = {
        "planned": len(planned), "ranked": len(ranked), "accepted": len(candidates),
    }
    metadata["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    return StagedResult(candidates=candidates, metadata=metadata)


def run_staged_pipeline(
    video_id: str,
    data_dir: Path | str = "data",
    *,
    config: StagedConfig | None = None,
    pipeline_config: analysis_pipeline.PipelineConfig | None = None,
    backends: StageBackends | None = None,
    judge: Any | None = None,
    genre: str | None = None,
) -> dict[str, Any]:
    base = Path(data_dir)
    if pipeline_config is None:
        pipeline_config = analysis_pipeline.config_from_env(
            video_id, base, backend_name="openrouter", genre=genre or "auto")
    cfg = config or StagedConfig(
        min_widgets=pipeline_config.min_widgets,
        max_px=pipeline_config.max_px or 768)
    pipeline_config = replace(
        pipeline_config,
        repair_rounds=0,
        judge_repair_rounds=pipeline_config.judge_repair_rounds,
        min_widgets=cfg.min_widgets,
        score=pipeline_config.score,
    )
    if pipeline_config.genre == "auto" and genre is not None:
        pipeline_config = replace(pipeline_config, genre=genre)
    context, readiness = analysis_pipeline.prepare_analysis_inputs(
        video_id, base, skip_readiness=pipeline_config.skip_readiness)
    if context is None:
        return analysis_pipeline.invalid_inputs_result(
            video_id, base, readiness, pipeline_config, system=analyze.SYSTEM)
    chosen_genre = pipeline_config.genre
    if chosen_genre == "auto":
        chosen_genre = analyze.detect_genre(context.cues)
    system = analyze.compose_system(chosen_genre)
    if backends is None:
        backends = make_stage_backends(cfg)
    staged = generate_staged_candidates(context, backends, cfg)
    outcome = analysis_pipeline.finalize_analysis(
        video_id, data_dir=base, candidates=staged.candidates,
        backend=backends.vision, config=pipeline_config, context=context, system=system,
        judge=judge, prompt_version=PROMPT_VERSION,
        extra_report={"genre": chosen_genre, "staged": staged.metadata})
    outcome["staged"] = staged.metadata
    return outcome


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m agent.staged_pipeline")
    parser.add_argument("--video", required=True)
    parser.add_argument("--data", default="data")
    parser.add_argument("--min-widgets", type=int, default=5)
    parser.add_argument("--candidate-moments", type=int, default=12)
    parser.add_argument("--planner-model", default="glm-5.3")
    parser.add_argument("--vision-model", default="glm-5.3-flash")
    parser.add_argument("--designer-model", default="glm-5.3")
    parser.add_argument("--author-model", default=analyze.OPENCODE_COMPLEX_MODEL)
    parser.add_argument("--alt-author-model", default="")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--max-px", type=int, default=768)
    parser.add_argument("--no-decision-rank", action="store_true")
    parser.add_argument("--no-decision-approach", action="store_true")
    parser.add_argument("--no-decision-review", action="store_true")
    parser.add_argument("--decision-duel", action="store_true")
    parser.add_argument("--judge-repair-rounds", type=int, default=None)
    parser.add_argument("--genre", default="auto")
    args = parser.parse_args(argv)
    cfg = StagedConfig(
        min_widgets=args.min_widgets,
        candidate_moments=args.candidate_moments,
        planner_model=args.planner_model,
        vision_model=args.vision_model,
        designer_model=args.designer_model,
        author_model=args.author_model,
        alt_author_model=args.alt_author_model or None,
        reasoning_effort=args.reasoning_effort,
        max_px=args.max_px or None,
        use_decision_ranking=not args.no_decision_rank,
        use_decision_approach=not args.no_decision_approach,
        use_decision_review=not args.no_decision_review,
        use_decision_duel=args.decision_duel,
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
