"""Recherche des fichiers de sous-titres dans les dossiers."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Iterator

from .formats import EXTENSIONS, IMAGE_EXTENSIONS

# Extensions trop courantes ailleurs : acceptées si on choisit le fichier, pas en fouillant un dossier.
_AMBIGUOUS = {".txt", ".json", ".xml", ".tsv", ".tmp"}
_SCANNED = {*EXTENSIONS, *IMAGE_EXTENSIONS} - _AMBIGUOUS


def expand(paths: Iterable[Path], excluded: Path | None = None) -> Iterator[Path]:
    """Fichiers donnés tels quels, dossiers fouillés en profondeur sauf « excluded »."""
    excluded = excluded.resolve() if excluded else None
    for path in paths:
        if not path.is_dir():
            yield path
            continue
        for root, folders, names in os.walk(path):
            folders[:] = sorted(f for f in folders if Path(root, f).resolve() != excluded)
            for name in sorted(names):
                if os.path.splitext(name)[1].lower() in _SCANNED:
                    yield Path(root, name)
