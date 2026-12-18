"""Mise en forme finale : typographie française et coupure des lignes."""

from __future__ import annotations

import math
import re

from .languages import UNSPACED
from .markup import visible

_DASH = re.compile(r"^(?:<x\d+>)*\s*[-–—‐]")
_WEAK = set(
    "le la les l' un une des du de d' à au aux et ou où que qui ne n' se s' je tu il elle on "
    "nous vous ils elles mon ma mes ton ta tes son sa ses ce cet cette ces en dans sur pour par "
    "avec sans the a an of to in on at and or but for with my your his her its our their i you "
    "he she we they el la los las un una y o que der die das ein eine und".split()
)


def is_dialogue(text: str) -> bool:
    return sum(bool(_DASH.match(line)) for line in text.split("\n")) >= 2


def french_typography(text: str) -> str:
    nbsp = "\u00a0"
    text = text.replace("\u202f", nbsp)
    text = re.sub(r"[ \u00a0]+(?=[?!;:»])", nbsp, text)
    text = re.sub(r"(?<=[\w%)\]’'\"])(?=[?!]+(?:[\s<\"»)]|$))", nbsp, text)
    text = re.sub(r"«[ \u00a0]*(?=\S)", "«" + nbsp, text)
    return re.sub(r"(?<=[^\s\u00a0«])»", nbsp + "»", text)


def fit(text: str, source: str, language: str, multiline: bool = True) -> str:
    """Coupe la réplique en lignes équilibrées si la traduction déborde."""
    if language == "fr":
        text = french_typography(text)
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    glue = "" if language in UNSPACED else " "
    if not multiline:
        return " ".join(lines)
    if is_dialogue("\n".join(lines)):
        return "\n".join(lines)
    source_lines = source.split("\n")
    limit = 22 if language in UNSPACED else 42
    limit = max(limit, min(60, max(len(visible(line)) for line in source_lines)))
    allowed = max(2, len(source_lines))
    if len(lines) <= allowed and all(len(visible(line)) <= limit for line in lines):
        return "\n".join(lines)
    joined = glue.join(lines)
    count = min(allowed, max(1, math.ceil(len(visible(joined)) / limit)))
    return "\n".join(_split(joined, count, language in UNSPACED))


def _split(text: str, count: int, unspaced: bool) -> list[str]:
    if count <= 1:
        return [text]
    cut = _cut(text, len(visible(text)) / count, unspaced)
    if cut is None:
        return [text]
    return [text[:cut].strip(), *_split(text[cut:].strip(), count - 1, unspaced)]


def distribute(text: str, weights: list[int], language: str) -> list[str] | None:
    """Répartit une phrase traduite sur plusieurs répliques, selon leur longueur d'origine."""
    parts = []
    for position in range(len(weights) - 1):
        share = weights[position] / (sum(weights[position:]) or 1)
        cut = _cut(text, len(text) * share, language in UNSPACED)
        if cut is None:
            return None
        parts.append(text[:cut].strip())
        text = text[cut:].strip()
    return [*parts, text]


def _cut(text: str, target: float, unspaced: bool) -> int | None:
    """Meilleur endroit où couper près de « target » caractères visibles."""
    spots = [m.end() for m in re.finditer(r"[、。，！？… ]" if unspaced else r"[ \n]", text)]
    if unspaced and not any(abs(spot - target) < target / 2 for spot in spots):
        spots = [i for i in range(1, len(text)) if not re.match(r"[^<]*>", text[i:])]
    spots = [spot for spot in spots if text[:spot].strip() and text[spot:].strip()]

    def cost(spot: int) -> float:
        head = text[:spot].rstrip()
        value = abs(len(visible(head)) - target)
        if head.endswith((".", "!", "?", "…", ",", ";", ":", "。", "、", "，", "！", "？")):
            value -= 6
        if head.split(" ")[-1].lower() in _WEAK:
            value += 8
        return value

    return min(spots, key=cost) if spots else None
