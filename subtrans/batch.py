"""File d'attente : autant de fichiers que l'on veut, N traduits en même temps.

asyncio est importé dans les fonctions qui s'en servent, pour ne pas retarder l'ouverture.
"""

from __future__ import annotations

import os
import re
import threading
from collections import deque
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable

from .document import SubtitleError
from .engines.base import Engine, EngineError, Request
from .formats import load
from .languages import LANGUAGES
from .pipeline import translate_document


class State(Enum):
    WAITING = "En attente"
    RUNNING = "En cours"
    DONE = "Terminé"
    PARTIAL = "Terminé, à vérifier"
    FAILED = "Échec"
    CANCELLED = "Arrêté"


@dataclass(eq=False)
class Job:
    path: Path
    state: State = State.WAITING
    progress: float = 0.0
    message: str = ""
    output: Path | None = None


_LANGUAGE_SUFFIX = re.compile(
    r"\.(?:" + "|".join([*(code.lower() for code in LANGUAGES), "eng", "fre", "fra", "spa", "ger", "deu",
                         "ita", "por", "jpn", "kor", "chi", "zho", "rus", "ara"]) + r")$", re.I
)
_write_lock = threading.Lock()


def save(data: bytes, source: Path, folder: Path, language: str, extension: str) -> Path:
    """Écrit « Film.en.srt » sous « Film.fr.srt », sans jamais écraser un fichier."""
    folder.mkdir(parents=True, exist_ok=True)
    stem = _LANGUAGE_SUFFIX.sub("", source.stem) or source.stem
    with _write_lock:
        number = 1
        while True:
            suffix = "" if number == 1 else f" ({number})"
            target = folder / f"{stem}{suffix}.{language}{extension}"
            if not target.exists():
                break
            number += 1
        # Le fichier n'apparaît dans le dossier qu'une fois complet.
        temporary = target.with_name(target.name + ".part")
        temporary.write_bytes(data)
        os.replace(temporary, target)
    return target


class BatchRunner:
    """Traduit les travaux ajoutés, y compris pendant l'exécution."""

    def __init__(self, engine_factory: Callable[[], Engine], folder: Path, request: Request,
                 parallel: int = 1, changed: Callable[[Job], None] = lambda job: None) -> None:
        self._engine_factory = engine_factory
        self._folder = folder
        self._request = request
        self._changed = changed
        self._queue: deque[Job] = deque()
        self._stopping = False
        self.parallel = parallel  # modifiable en cours de route

    def add(self, jobs: Iterable[Job]) -> None:
        self._queue.extend(jobs)

    def stop(self) -> None:
        self._stopping = True

    @property
    def stopped(self) -> bool:
        return self._stopping

    async def run(self) -> None:
        import asyncio

        engine = self._engine_factory()
        active: dict[asyncio.Task, Job] = {}
        fatal = ""
        try:
            while (self._queue and not self._stopping) or active:
                while self._queue and not self._stopping and len(active) < max(1, self.parallel):
                    job = self._queue.popleft()
                    active[asyncio.create_task(self._translate(job, engine))] = job
                finished, _ = await asyncio.wait(active, timeout=0.2, return_when=asyncio.FIRST_COMPLETED)
                for task in finished:
                    del active[task]
                    if error := task.result():
                        fatal, self._stopping = error, True
                if self._stopping:
                    for task in active:
                        task.cancel()
        finally:
            await engine.close()
            # Sans arrêt demandé, un fichier ajouté à l'instant reste « En attente ».
            while self._queue and self._stopping:
                self._update(self._queue.popleft(), State.CANCELLED, message=fatal)

    def _update(self, job: Job, state: State, **fields) -> None:
        job.state = state
        for name, value in fields.items():
            setattr(job, name, value)
        self._changed(job)

    async def _translate(self, job: Job, engine: Engine) -> str:
        """Renvoie un message si l'erreur concerne aussi tous les autres fichiers."""
        import asyncio

        self._update(job, State.RUNNING, progress=0.0, message="Lecture", output=None)
        request = Request(self._request.target, self._request.source, job.path.stem, self._request.instructions)
        try:
            doc = await asyncio.to_thread(load, job.path)
            data, missing = await translate_document(
                doc, engine, request,
                lambda share: self._update(job, State.RUNNING, progress=max(job.progress, share)),
                lambda text: self._update(job, State.RUNNING, message=text),
            )
            output = await asyncio.to_thread(
                save, data, job.path, self._folder, request.target, doc.out_ext or job.path.suffix.lower()
            )
        except asyncio.CancelledError:
            self._update(job, State.CANCELLED, message="")
        except Exception as error:  # l'échec d'un fichier n'arrête pas les autres
            while isinstance(error, ExceptionGroup):  # plusieurs lots ont échoué ensemble
                error = error.exceptions[0]
            if isinstance(error, (SubtitleError, EngineError)):
                message = str(error)
            elif isinstance(error, OSError):
                message = f"Écriture impossible : {error.strerror or error}"
            else:
                message = f"Erreur inattendue : {error!r}"
            self._update(job, State.FAILED, message=message)
            return message if isinstance(error, EngineError) and error.fatal else ""
        else:
            if missing:
                plural = "s" if missing > 1 else ""
                self._update(job, State.PARTIAL, progress=1.0, output=output,
                             message=f"{missing} réplique{plural} laissée{plural} en version originale")
            else:
                self._update(job, State.DONE, progress=1.0, message="", output=output)
        return ""
