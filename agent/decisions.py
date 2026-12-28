"""Typed decision calls to OpenCode Go's System One endpoint (gemini-decision-2)."""
from __future__ import annotations

import base64
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import analyze

DEFAULT_DECISION_MODEL = "gemini-decision-2"
DEFAULT_DECISION_BASE_URL = "https://opencode.ai/inference/go/systemone/v1/systemone"
DEFAULT_DECISION_TIMEOUT_S = 60.0
_SESSION_HEADER = "x-opencode-session"


class DecisionUnavailable(RuntimeError):
    """The decision endpoint is not configured or did not return usable answers."""


@dataclass(frozen=True)
class DecisionAnswer:
    kind: str
    raw: Mapping[str, Any]

    @property
    def noul(self) -> float:
        value = self.raw.get("noul")
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0

    def probability(self, label: str) -> float:
        probabilities = self.raw.get("probabilities")
        if isinstance(probabilities, Mapping):
            value = probabilities.get(label)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return float(value)
        choice = self.raw.get("choice")
        if isinstance(choice, str) and choice == label:
            return self.confidence
        return 0.0

    def choice(self) -> str:
        value = self.raw.get("choice")
        return value if isinstance(value, str) else ""

    def expected_level(self) -> float:
        probabilities = self.raw.get("probabilities")
        if isinstance(probabilities, Mapping) and probabilities:
            total = 0.0
            measured = 0.0
            for key, value in probabilities.items():
                try:
                    index = float(key)
                except (TypeError, ValueError):
                    continue
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    total += index * float(value)
                    measured += float(value)
            if measured > 0:
                return total / measured
        score = self.raw.get("score")
        return float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else 0.0

    @property
    def confidence(self) -> float:
        value = self.raw.get("confidence")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        return 0.0


def _decision_key() -> str:
    return (os.environ.get("OPENCODE_API_KEY", "").strip()
            or os.environ.get("OPENCODE_API_KEY_SHARED", "").strip())


class DecisionClient:
    """Small client for the OpenAI-Go System One decision endpoint."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        timeout: float | None = None,
        session: str | None = None,
    ) -> None:
        self.api_key = api_key if api_key is not None else _decision_key()
        self.model = model or (os.environ.get("KEDU_DECISION_MODEL", "").strip()
                               or DEFAULT_DECISION_MODEL)
        self.base_url = (base_url
                         or os.environ.get("KEDU_DECISION_BASE_URL", "").strip()
                         or DEFAULT_DECISION_BASE_URL)
        self.timeout = float(timeout if timeout is not None
                             else os.environ.get("KEDU_DECISION_TIMEOUT_S",
                                                 str(DEFAULT_DECISION_TIMEOUT_S)))
        self.session = session or os.environ.get("OPENCODE_SESSION_ID", "8kedu-analysis")
        self._lock = threading.Lock()
        self.calls = 0
        self.usage: list[dict[str, Any]] = []

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def ask(
        self,
        state: str | dict[str, Any] | list[Any],
        questions: Mapping[str, Mapping[str, Any]],
        *,
        assets: Mapping[str, Any] | None = None,
    ) -> dict[str, DecisionAnswer]:
        if not self.api_key:
            raise DecisionUnavailable(
                "decision model needs OPENCODE_API_KEY_SHARED or OPENCODE_API_KEY")
        if not questions:
            raise DecisionUnavailable("decision request has no questions")
        body: dict[str, Any] = {
            "model": self.model,
            "state": state,
            "questions": dict(questions),
        }
        if assets is not None:
            body["assets"] = dict(assets)
        payload = json.dumps(body, ensure_ascii=False, default=str).encode()
        request = urllib.request.Request(
            self.base_url,
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "User-Agent": "8kEdu-analysis/1.0",
                _SESSION_HEADER: self.session,
            },
        )
        last_error: BaseException | None = None
        for attempt in range(3):
            try:
                with self._lock:
                    self.calls += 1
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read().decode()
                break
            except urllib.error.HTTPError as error:
                detail = error.read().decode(errors="replace")[:300]
                last_error = RuntimeError(f"HTTP {error.code}: {detail}")
                if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise DecisionUnavailable(str(last_error)) from error
            except (urllib.error.URLError, TimeoutError, OSError) as error:
                last_error = error
                if attempt == 2:
                    raise DecisionUnavailable(f"decision request failed: {error}") from error
            time.sleep(0.5 * (2 ** attempt))
        else:
            raise DecisionUnavailable(str(last_error))
        try:
            parsed = json.loads(raw)
        except ValueError as error:
            raise DecisionUnavailable("decision endpoint returned invalid JSON") from error
        if not isinstance(parsed, dict):
            raise DecisionUnavailable("decision endpoint returned a non-object response")
        answers_raw = parsed.get("answers")
        if not isinstance(answers_raw, dict):
            raise DecisionUnavailable("decision response has no answers")
        usage = parsed.get("usage")
        if isinstance(usage, dict):
            with self._lock:
                self.usage.append(usage)
        answers: dict[str, DecisionAnswer] = {}
        for name, value in answers_raw.items():
            if not isinstance(value, dict):
                continue
            kind = value.get("type")
            answers[str(name)] = DecisionAnswer(
                kind=kind if isinstance(kind, str) else "",
                raw=value,
            )
        return answers


def image_block(frame: Path | str, max_px: int | None = 768) -> dict[str, Any]:
    data = analyze._jpeg_bytes(Path(frame), max_px)
    encoded = base64.standard_b64encode(data).decode()
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


def noul(instructions: str, true_description: str, false_description: str) -> dict[str, Any]:
    return {
        "type": "noul",
        "instructions": instructions,
        "criteria": {
            "true": true_description,
            "false": false_description,
        },
    }


def score(instructions: str, criteria: Sequence[str]) -> dict[str, Any]:
    return {
        "type": "score",
        "instructions": instructions,
        "criteria": list(criteria),
    }


def choice(instructions: str, criteria: Mapping[str, str]) -> dict[str, Any]:
    return {
        "type": "choice",
        "instructions": instructions,
        "criteria": dict(criteria),
    }


def default_client() -> DecisionClient | None:
    client = DecisionClient()
    return client if client.available else None
