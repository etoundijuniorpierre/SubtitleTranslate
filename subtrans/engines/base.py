"""Contrat commun aux moteurs de traduction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Protocol


class EngineError(Exception):
    """Erreur affichable. « fatal » : inutile d'essayer les fichiers suivants."""

    def __init__(self, message: str, fatal: bool = False) -> None:
        super().__init__(message)
        self.fatal = fatal


@dataclass(frozen=True)
class Item:
    """Un morceau de texte à traduire ; « id » suit l'ordre du fichier."""

    id: int
    text: str
    start: int | None = None
    end: int | None = None
    speaker: str = ""


@dataclass(frozen=True)
class Request:
    target: str  # code de langues.LANGUAGES
    source: str = "auto"
    title: str = ""
    instructions: str = ""


class Engine(Protocol):
    async def translate(
        self,
        items: list[Item],
        request: Request,
        progress: Callable[[int], None],
        status: Callable[[str], None],
    ) -> dict[int, str]:
        """Renvoie les traductions trouvées ; un id absent n'a pas pu être traduit."""

    async def close(self) -> None: ...
