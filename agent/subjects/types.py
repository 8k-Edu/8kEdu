"""Subject (video-type pipeline) contracts.

A subject is the video-type strategy a pipeline stage consults: it names the subject and
supplies the prompt lens that turns a generic stage prompt into a subject-specific one.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from agent.video_meta import VideoMeta


class Subject(Protocol):
    @property
    def name(self) -> str: ...

    def system_prompt(self, base: str) -> str: ...


@dataclass(frozen=True)
class SubjectHooks:
    """Concrete callables backing a subject's prompt hooks."""

    name: str
    system_prompt: Callable[[str], str]


class Detector(Protocol):
    def __call__(self, meta: VideoMeta) -> VideoMeta: ...


Discriminator = Detector
