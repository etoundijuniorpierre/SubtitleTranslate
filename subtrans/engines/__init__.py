"""Choix du moteur.

Les moteurs ne sont importés qu'au moment de servir : la bibliothèque de Claude
compte des milliers de modules et retarderait l'ouverture de plusieurs secondes.
"""

from __future__ import annotations

import os
from pathlib import Path

from ..credentials import load_key
from .base import Engine

ENGINES = {
    "claude": "Claude (professionnel, clé API)",
    "google": "Google (gratuit, sans clé)",
}
MODELS = {
    "claude-opus-5-5": "Opus 5.5, meilleure qualité",
    "claude-sonnet-5-5": "Sonnet 5.5, deux fois moins cher",
    "claude-haiku-5-5": "Haiku 5.5, le plus économique",
}
EFFORTS = {"low": "Rapide", "medium": "Équilibré", "high": "Soigné"}


def available(name: str, api_key: str = "") -> str:
    """Moteur qui servira vraiment : sans clé Claude, le moteur gratuit prend le relais."""
    return "google" if name == "claude" and not (api_key or claude_ready()) else name


def create(name: str, model: str, effort: str, api_key: str | None = None) -> Engine:
    if name == "google":
        from .google import GoogleEngine

        return GoogleEngine()
    from .claude import ClaudeEngine

    return ClaudeEngine(api_key or load_key(), model, effort)


def claude_ready() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or load_key():
        return True
    # Session ouverte avec « ant auth login », que la bibliothèque sait utiliser seule.
    folder = os.environ.get("ANTHROPIC_CONFIG_DIR")
    profiles = Path(folder) if folder else Path(os.environ.get("APPDATA", Path.home() / ".config"), "Anthropic")
    return any(profiles.glob("credentials/*.json"))
