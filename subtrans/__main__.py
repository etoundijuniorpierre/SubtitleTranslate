"""python -m subtrans ouvre l'interface."""

import os
import sys


def _redirect_output() -> None:
    """Sans console (pythonw), les erreurs vont dans un journal."""
    if sys.stderr is None:
        path = os.environ.get("SUBTRANS_LOG") or os.devnull
        sys.stdout = sys.stderr = open(path, "w", encoding="utf-8", buffering=1)


if __name__ == "__main__":
    _redirect_output()
    from .gui import main

    sys.exit(main())
