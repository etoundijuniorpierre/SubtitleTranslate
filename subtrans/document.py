"""Modèle commun : un document est une suite de répliques et sait se réécrire."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from .markup import Marked, Syntax, rebuild, visible


class SubtitleError(Exception):
    """Fichier illisible ou non pris en charge ; le message est affiché tel quel."""


@dataclass
class Cue:
    marked: Marked
    start: int | None = None  # millisecondes
    end: int | None = None
    speaker: str = ""
    skip: bool = False
    span: tuple[int, int] = (0, 0)

    @property
    def text(self) -> str:
        return self.marked.text

    @property
    def translatable(self) -> bool:
        return not self.skip and any(c.isalpha() for c in visible(self.text))


@dataclass
class Document:
    cues: list[Cue] = field(default_factory=list)
    format: str = ""
    multiline: bool = True
    out_ext: str | None = None  # None : même extension que la source

    def render(self, translations: dict[int, str]) -> bytes:
        raise NotImplementedError

    def to_srt(self, translations: dict[int, str]) -> bytes:
        blocks = []
        for index, cue in enumerate(self.cues):
            text = visible(translations.get(index, cue.text))
            if not text or cue.start is None:
                continue
            end = cue.end if cue.end is not None else cue.start + 3000
            blocks.append(f"{len(blocks) + 1}\n{_srt_time(cue.start)} --> {_srt_time(end)}\n{text}\n")
        return "\n".join(blocks).encode("utf-8")


@dataclass
class TextDocument(Document):
    """Format texte : seul le texte des répliques est remplacé dans la source."""

    source: str = ""
    syntax: Syntax = field(default_factory=Syntax)
    bom: bool = False
    crlf: bool = False

    def render(self, translations: dict[int, str]) -> bytes:
        out, position = [], 0
        for index, cue in enumerate(self.cues):  # les répliques suivent l'ordre du fichier
            if index not in translations:
                continue
            start, end = cue.span
            out.append(self.source[position:start])
            out.append(rebuild(cue.marked, translations[index], self.syntax))
            position = end
        out.append(self.source[position:])
        text = re.sub(
            r"(<\?xml[^>]*encoding=[\"'])[\w.-]+", r"\g<1>UTF-8", "".join(out), count=1
        )
        if self.crlf:
            text = text.replace("\n", "\r\n")
        return text.encode("utf-8-sig" if self.bom else "utf-8")


@dataclass
class ObjectDocument(Document):
    """Format structuré (JSON) : chaque réplique sait se réécrire en place."""

    setters: list[Callable[[str], None]] = field(default_factory=list)
    dump: Callable[[], bytes] = bytes

    def render(self, translations: dict[int, str]) -> bytes:
        for index, text in translations.items():
            self.setters[index](rebuild(self.cues[index].marked, text, Syntax()))
        return self.dump()


def _srt_time(ms: int) -> str:
    seconds, ms = divmod(max(0, ms), 1000)
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02},{ms:03}"


def fill_missing_ends(cues: list[Cue]) -> None:
    for cue, following in zip(cues, cues[1:]):
        if cue.end is None and cue.start is not None and following.start is not None:
            cue.end = following.start
