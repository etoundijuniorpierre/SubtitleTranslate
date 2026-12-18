"""Traduction gratuite et sans clé, par l'accès public de Google Traduction.

Cet accès n'est pas officiel : Google peut le ralentir ou le fermer. En cas de
saturation, toutes les requêtes marquent une pause commune puis reprennent.
"""

from __future__ import annotations

import asyncio
import random
import time
from dataclasses import dataclass
from typing import Callable

import httpx2

from ..layout import distribute, is_dialogue
from ..markup import MARK
from .base import EngineError, Item, Request

URL = "https://translate.googleapis.com/translate_a/single"
CODES = {"he": "iw", "pt-BR": "pt"}
BATCH_CHARS = 4000
BATCH_LINES = 90
PATIENCE = 15 * 60  # secondes de saturation continue avant d'abandonner un fichier
_SENTENCE_END = (".", "!", "?", "…", ":", '"', "”", "»", ")", "]", "♪", "-", "—")


@dataclass
class Unit:
    """Une phrase (parfois étalée sur plusieurs répliques) ou un dialogue."""

    items: list[Item]
    lines: list[str]


def continues(first: Item, second: Item) -> bool:
    """La phrase de « first » se poursuit-elle dans « second » ?"""
    if first.speaker != second.speaker or second.id != first.id + 1:
        return False
    if first.start is None or (second.start or 0) - (first.end or 0) > 1000:
        return False
    if any(MARK.search(i.text) or is_dialogue(i.text) for i in (first, second)):
        return False
    return not first.text.rstrip().endswith(_SENTENCE_END) and second.text[:1].islower()


def build_units(items: list[Item]) -> list[Unit]:
    units: list[Unit] = []
    for item in items:
        if units:
            previous = units[-1]
            if len(previous.items) < 4 and len(previous.lines[0]) < 600 and continues(previous.items[-1], item):
                previous.items.append(item)
                previous.lines[0] += " " + item.text.replace("\n", " ")
                continue
        units.append(single(item))
    return units


def single(item: Item) -> Unit:
    lines = item.text.split("\n")
    return Unit([item], lines if is_dialogue(item.text) else [" ".join(lines)])


def batches(units: list[Unit]) -> list[list[Unit]]:
    result: list[list[Unit]] = [[]]
    size = count = 0
    for unit in units:
        length = sum(len(line) + 1 for line in unit.lines)
        if result[-1] and (size + length > BATCH_CHARS or count + len(unit.lines) > BATCH_LINES):
            result.append([])
            size = count = 0
        result[-1].append(unit)
        size += length
        count += len(unit.lines)
    return result


class GoogleEngine:
    def __init__(self, concurrency: int = 6, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._client = httpx2.AsyncClient(timeout=30, transport=transport)
        self._slots = asyncio.Semaphore(concurrency)
        self._resume_at = 0.0

    async def close(self) -> None:
        await self._client.aclose()

    async def translate(self, items: list[Item], request: Request,
                        progress: Callable[[int], None], status: Callable[[str], None]) -> dict[int, str]:
        status("Traduction")
        done: dict[int, str] = {}

        async def run(units: list[Unit]) -> None:
            await self._batch(units, request, done, status)
            progress(len(done))

        async with asyncio.TaskGroup() as tasks:
            for units in batches(build_units(items)):
                tasks.create_task(run(units))
        return done

    async def _batch(self, units: list[Unit], request: Request, done: dict[int, str],
                     status: Callable[[str], None]) -> None:
        sent = [line for unit in units for line in unit.lines]
        received = (await self._send("\n".join(sent), request, status)).split("\n")
        if len(received) != len(sent):
            if len(units) > 1:  # lignes fusionnées par le service : on isole le coupable
                middle = len(units) // 2
                await self._batch(units[:middle], request, done, status)
                await self._batch(units[middle:], request, done, status)
                return
            received = [" ".join(received)] + [""] * (len(sent) - 1)
        separate: list[Unit] = []
        position = 0
        for unit in units:
            lines = received[position:position + len(unit.lines)]
            position += len(unit.lines)
            if len(unit.items) == 1:
                text = "\n".join(line.strip() for line in lines if line.strip())
                if text:
                    done[unit.items[0].id] = text
                continue
            parts = distribute(lines[0], [len(i.text) for i in unit.items], request.target)
            if parts:
                done.update((item.id, part) for item, part in zip(unit.items, parts))
            else:  # traduction trop courte pour être répartie
                separate += [single(item) for item in unit.items]
        if separate:
            await self._batch(separate, request, done, status)

    async def _send(self, text: str, request: Request, status: Callable[[str], None]) -> str:
        params = {
            "client": "gtx", "dt": "t",
            "sl": CODES.get(request.source, request.source),
            "tl": CODES.get(request.target, request.target),
        }
        delay, saturated_since, failures = 2.0, None, 0
        while True:
            paused = False
            while (wait := self._resume_at - time.monotonic()) > 0:
                paused = True
                status("Service saturé, reprise automatique")
                await asyncio.sleep(wait + random.random())
            if paused:
                status("Traduction")
            try:
                async with self._slots:
                    response = await self._client.post(URL, params=params, data={"q": text})
            except httpx2.TransportError as error:
                failures += 1
                if failures >= 6:
                    raise EngineError("Connexion impossible. Vérifiez votre accès à Internet.") from error
                await asyncio.sleep(2 ** failures)
                continue
            if response.status_code == 429 or response.status_code >= 500:
                now = time.monotonic()
                saturated_since = saturated_since or now
                if now - saturated_since > PATIENCE:
                    raise EngineError("Le service gratuit est saturé depuis 15 minutes. Relancez plus tard.")
                self._resume_at = max(self._resume_at, now + delay)
                delay = min(delay * 2, 60)
                continue
            if response.status_code != 200:
                raise EngineError(f"Le service gratuit a refusé la demande ({response.status_code}).")
            try:
                return "".join(part[0] for part in response.json()[0] if part and part[0])
            except (ValueError, TypeError, IndexError, KeyError) as error:
                raise EngineError("Réponse illisible du service gratuit.") from error
