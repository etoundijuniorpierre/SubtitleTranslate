"""Traduction d'un document : préparation des textes, appel du moteur, mise en forme."""

from __future__ import annotations

import re
from typing import Callable

from .document import Document
from .engines.base import Engine, Item, Request
from .layout import fit
from .languages import UNSPACED
from .markup import repair_marks

LONG_TEXT = 1500  # caractères ; au-delà, un texte est traduit par morceaux


def split_long(text: str, limit: int = LONG_TEXT) -> list[str]:
    """Coupe un texte trop long entre deux phrases, sinon entre deux mots."""
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for sentence in re.findall(r".+?(?:[.!?…]+[\s\"”»)]+|[。！？]|\n|$)", text, re.S):
        while len(sentence) > limit:
            if current:
                parts.append(current)
                current = ""
            cut = sentence.rfind(" ", limit // 2, limit)
            cut = cut + 1 if cut > 0 else limit
            parts.append(sentence[:cut])
            sentence = sentence[cut:]
        if current and len(current) + len(sentence) > limit:
            parts.append(current)
            current = ""
        current += sentence
    if current:
        parts.append(current)
    return [part.strip() for part in parts if part.strip()]


def prepare(doc: Document) -> tuple[list[Item], dict[int, list[int]]]:
    """Renvoie les textes à traduire et, pour chaque réplique, les textes qui la composent."""
    items: list[Item] = []
    sources: dict[int, list[int]] = {}
    recent: dict[tuple[str, str], tuple[int, int | None]] = {}
    for index, cue in enumerate(doc.cues):
        if not cue.translatable:
            continue
        # Panneaux animés image par image : même texte, sans interruption.
        key = (cue.speaker, cue.text)
        twin = recent.get(key)
        if twin and twin[1] is not None and cue.start is not None and cue.start - twin[1] <= 100:
            sources[index] = sources[twin[0]]
        else:
            sources[index] = []
            for part in split_long(cue.text):
                sources[index].append(len(items))
                items.append(Item(len(items), part, cue.start, cue.end, cue.speaker))
        recent[key] = (index, cue.end)
    return items, sources


async def translate_document(
    doc: Document,
    engine: Engine,
    request: Request,
    progress: Callable[[float], None] = lambda share: None,
    status: Callable[[str], None] = lambda text: None,
) -> tuple[bytes, int]:
    """Renvoie le fichier traduit et le nombre de répliques restées en version originale."""
    items, sources = prepare(doc)
    found = await engine.translate(
        items, request, lambda done: progress(min(1.0, done / len(items))), status
    )
    glue = "" if request.target in UNSPACED else " "
    translations: dict[int, str] = {}
    for index, parts in sources.items():
        if all(part in found for part in parts):
            source = doc.cues[index].text
            text = glue.join(repair_marks(items[part].text, found[part]) for part in parts)
            translations[index] = fit(text, source, request.target, doc.multiline)
    return doc.render(translations), len(sources) - len(translations)
