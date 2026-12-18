"""Construit dist/Traducteur de sous-titres.exe.

    .venv\\Scripts\\python packaging\\build.py

Il faut Windows et les dépendances « build » du projet (pip install -e .[build]).
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import uv

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"
LOCK = PACKAGING / "requirements.txt"
TARGET = ROOT / "dist" / "Traducteur de sous-titres.exe"
COMPILER = Path(os.environ["WINDIR"], "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe")


def lock() -> None:
    """Fige chaque bibliothèque avec son empreinte ; « --upgrade » prend les dernières versions."""
    if LOCK.exists() and "--upgrade" not in sys.argv:
        return
    subprocess.run([
        uv.find_uv_bin(), "pip", "compile", str(ROOT / "pyproject.toml"), "--generate-hashes", "--upgrade",
        "--universal", "--python-version", "3.11", "--no-header", "--quiet", "-o", str(LOCK),
    ], check=True)


def payload(target: Path) -> str:
    """Archive l'application et renvoie l'empreinte de son contenu."""
    files = {
        "uv.exe": Path(uv.find_uv_bin()),
        "requirements.txt": LOCK,
        **{path.relative_to(ROOT).as_posix(): path for path in sorted((ROOT / "subtrans").rglob("*.py"))},
    }
    digest = hashlib.sha256()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, path in files.items():
            data = path.read_bytes()
            digest.update(f"{name}\0{len(data)}\0".encode() + data)
            archive.writestr(name, data)
    return digest.hexdigest()


def write_icon(target: Path) -> None:
    """Dessine l'icône de l'application au format .ico."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    sys.path.insert(0, str(ROOT))
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtWidgets import QApplication

    from subtrans.gui import icon

    application = QApplication.instance() or QApplication([])
    images = []
    for size in (16, 32, 48, 256):
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QBuffer.WriteOnly)
        icon().pixmap(size, size).save(buffer, "PNG")
        images.append((size, bytes(data)))
    del application
    header = b"\0\0\1\0" + len(images).to_bytes(2, "little")
    offset = 6 + 16 * len(images)
    entries = b""
    for size, data in images:
        entries += bytes([size % 256, size % 256, 0, 0, 1, 0, 32, 0])
        entries += len(data).to_bytes(4, "little") + offset.to_bytes(4, "little")
        offset += len(data)
    target.write_bytes(header + entries + b"".join(data for _, data in images))


def main() -> None:
    lock()
    TARGET.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        identifier = payload(work / "payload.zip")
        (work / "build.txt").write_text(identifier, encoding="ascii")
        write_icon(work / "app.ico")
        subprocess.run([
            str(COMPILER), "/nologo", "/target:winexe", "/platform:anycpu", "/optimize+", "/codepage:65001",
            f"/out:{TARGET}", f"/win32icon:{work / 'app.ico'}", f"/win32manifest:{PACKAGING / 'Launcher.manifest'}",
            f"/resource:{work / 'payload.zip'},payload.zip", f"/resource:{work / 'build.txt'},build.txt",
            "/r:System.Windows.Forms.dll", "/r:System.Drawing.dll", "/r:System.IO.Compression.dll",
            "/r:System.IO.Compression.FileSystem.dll", str(PACKAGING / "Launcher.cs"),
        ], check=True)
    print(f"{TARGET} ({TARGET.stat().st_size / 1e6:.1f} Mo)")


if __name__ == "__main__":
    main()
