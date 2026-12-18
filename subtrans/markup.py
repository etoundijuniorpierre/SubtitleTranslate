"""Passage entre le texte brut d'un format et le texte envoyé au traducteur.

Le traducteur ne voit que du texte, des retours à la ligne « \\n » et des
repères <x1>, <x2>… à la place des balises situées au milieu de la réplique.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

MARK = re.compile(r"<\s*[xX]\s*(\d+)\s*/?\s*>")
_NEUTRAL = re.compile(r"</(i|b|u|font|span)>(\s*)<\1>", re.I)


@dataclass(frozen=True)
class Syntax:
    """Ce qui distingue le texte d'un format du texte d'un autre."""

    tag: re.Pattern[str] | None = None
    drop: re.Pattern[str] | None = None  # balises de minutage par mot
    newline_in: re.Pattern[str] = re.compile(r"\n")
    newline_out: str = "\n"
    entities: bool = False  # &amp; &lt; …
    collapse: bool = False  # espaces non significatifs (XML, HTML)
    literal: tuple[tuple[str, str], ...] = ()  # (écrit dans le fichier, sens)


@dataclass
class Marked:
    text: str
    tags: list[str] = field(default_factory=list)
    prefix: str = ""
    suffix: str = ""


def extract(raw: str, syntax: Syntax) -> Marked:
    if syntax.collapse:
        raw = re.sub(r"\s+", " ", raw)
    if syntax.drop:
        raw = syntax.drop.sub("", raw)
    raw = _NEUTRAL.sub(r"\2", raw)
    raw = syntax.newline_in.sub("\n", raw)
    pieces: list[tuple[bool, str]] = []
    position = 0
    if syntax.tag:
        for match in syntax.tag.finditer(raw):
            pieces.append((False, raw[position:match.start()]))
            pieces.append((True, match[0]))
            position = match.end()
    pieces.append((False, raw[position:]))
    pieces = [p for p in pieces if p[1]]

    def is_edge(piece: tuple[bool, str]) -> bool:
        return piece[0] or not piece[1].strip()

    prefix, suffix = "", ""
    while pieces and is_edge(pieces[0]):
        tagged, value = pieces.pop(0)
        prefix += value if tagged else value.replace("\n", syntax.newline_out)
    while pieces and is_edge(pieces[-1]):
        tagged, value = pieces.pop()
        suffix = (value if tagged else value.replace("\n", syntax.newline_out)) + suffix

    text, tags = "", []
    for tagged, value in pieces:
        if tagged:
            tags.append(value)
            text += f"<x{len(tags)}>"
            continue
        for written, meaning in syntax.literal:
            value = value.replace(written, meaning)
        text += html.unescape(value) if syntax.entities else value
    text = "\n".join(line.strip() for line in text.split("\n"))
    return Marked(text.strip(), tags, prefix, suffix)


def rebuild(marked: Marked, translated: str, syntax: Syntax) -> str:
    out, position = "", 0
    for match in MARK.finditer(translated):
        out += _write(translated[position:match.start()], syntax)
        number = int(match[1])
        if 1 <= number <= len(marked.tags):
            out += marked.tags[number - 1]
        position = match.end()
    out += _write(translated[position:], syntax)
    return marked.prefix + out + marked.suffix


def _write(text: str, syntax: Syntax) -> str:
    if syntax.entities:
        text = html.escape(text, quote=False)
    for written, meaning in syntax.literal:
        text = text.replace(meaning, written)
    return text.replace("\n", syntax.newline_out)


def repair_marks(source: str, translated: str) -> str:
    """Garantit que chaque repère de la source figure une fois, dans l'ordre."""
    expected = [int(m[1]) for m in MARK.finditer(source)]
    found = [int(m[1]) for m in MARK.finditer(translated)]
    if found == expected:
        return MARK.sub(lambda m: f"<x{int(m[1])}>", translated)
    bare = re.sub(r"[ \t]{2,}", " ", MARK.sub("", translated)).strip()
    if not expected:
        return bare
    # Repli : on replace les balises au même endroit relatif, entre deux mots.
    source_length = len(MARK.sub("", source)) or 1
    slots = [0] + [m.start() for m in re.finditer(r"\s", bare)] + [len(bare)]
    inserts: list[tuple[int, int]] = []
    removed, floor = 0, 0
    for match in MARK.finditer(source):
        ratio = (match.start() - removed) / source_length
        removed += len(match[0])
        slot = min(slots, key=lambda s: abs(s - ratio * len(bare)))
        floor = max(floor, slot)
        inserts.append((floor, int(match[1])))
    for position, number in reversed(inserts):
        bare = bare[:position] + f"<x{number}>" + bare[position:]
    return bare


def visible(text: str) -> str:
    return MARK.sub("", text)
