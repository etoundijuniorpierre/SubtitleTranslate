"""Ligne de commande : subtrans film.srt saison1/ -o sortie -t fr -j 4"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

from . import __version__
from .batch import BatchRunner, Job, State
from .engines import EFFORTS, MODELS, available, create
from .engines.base import Request
from .files import expand
from .languages import LANGUAGES


def main(arguments: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="subtrans", description="Traduit des fichiers de sous-titres par lots.")
    parser.add_argument("paths", nargs="+", type=Path, metavar="FICHIER_OU_DOSSIER")
    parser.add_argument("-o", "--output", required=True, type=Path, help="dossier de sortie")
    parser.add_argument("-t", "--to", default="fr", choices=LANGUAGES, metavar="LANGUE", help="langue cible (fr)")
    parser.add_argument("-s", "--from", dest="source", default="auto", choices=["auto", *LANGUAGES],
                        metavar="LANGUE", help="langue d'origine (détectée)")
    parser.add_argument("-j", "--parallel", type=int, default=1, help="fichiers traduits en même temps (1)")
    parser.add_argument("--engine", choices=["claude", "google"], help="claude si une clé est connue, sinon google")
    parser.add_argument("--model", default="claude-opus-5-5", choices=MODELS)
    parser.add_argument("--effort", default="medium", choices=EFFORTS)
    parser.add_argument("--instructions", default="", help="consignes : ton, glossaire, noms")
    parser.add_argument("--version", action="version", version=__version__)
    options = parser.parse_args(arguments)

    jobs = [Job(path) for path in dict.fromkeys(expand(options.paths, options.output))]
    if not jobs:
        print("Aucun fichier de sous-titres trouvé.", file=sys.stderr)
        return 1
    engine = available(options.engine or "claude")
    if options.engine == "claude" and engine == "google":
        print("Aucune clé API Claude : le moteur gratuit prend le relais.", file=sys.stderr)
    started = time.monotonic()
    finished = 0

    def changed(job: Job) -> None:
        nonlocal finished
        if job.state in (State.WAITING, State.RUNNING):
            return
        finished += 1
        detail = f" -> {job.output}" if job.output else ""
        detail += f" ({job.message})" if job.message else ""
        print(f"[{finished}/{len(jobs)}] {job.state.value} : {job.path.name}{detail}", flush=True)

    runner = BatchRunner(
        lambda: create(engine, options.model, options.effort), options.output,
        Request(options.to, options.source, instructions=options.instructions), options.parallel, changed,
    )
    runner.add(jobs)
    try:
        asyncio.run(runner.run())
    except KeyboardInterrupt:
        print("Interrompu.", file=sys.stderr)
        return 130
    print(f"Durée : {time.monotonic() - started:.1f} s")
    return 0 if all(job.state is State.DONE for job in jobs) else 1


if __name__ == "__main__":
    sys.exit(main())
