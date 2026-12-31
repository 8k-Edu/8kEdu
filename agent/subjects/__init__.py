"""Subject registry. A subject is a video-type pipeline (e.g. general, language_lesson)."""
from __future__ import annotations

from agent.subjects.general import General
from agent.subjects.types import Detector, Subject, SubjectHooks
from agent.video_meta import VideoMeta

__all__ = [
    "Detector",
    "SUBJECTS",
    "Subject",
    "SubjectHooks",
    "General",
    "register",
    "resolve",
]

SUBJECTS: dict[str, Subject] = {General.name: General}


def register(subject: Subject) -> None:
    SUBJECTS[subject.name] = subject


def resolve(meta: VideoMeta) -> Subject:
    key = meta.subject.strip()
    if key:
        subject = SUBJECTS.get(key)
        if subject is not None:
            return subject
    return General
