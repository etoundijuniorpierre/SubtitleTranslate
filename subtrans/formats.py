"""Reconnaissance et lecture des formats de sous-titres.

Le format est reconnu d'après le contenu : beaucoup de fichiers portent une
extension trompeuse (.sub et .txt recouvrent à eux seuls cinq formats).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Callable

from . import binary
from .document import Cue, Document, ObjectDocument, SubtitleError, TextDocument, fill_missing_ends
from .encoding import decode
from .markup import Syntax, extract

EXTENSIONS = (
    ".srt", ".vtt", ".webvtt", ".ass", ".ssa", ".sub", ".sbv", ".lrc", ".smi", ".sami",
    ".ttml", ".ttml2", ".dfxp", ".itt", ".xml", ".usf", ".stl", ".scc", ".rt", ".psb",
    ".pjs", ".aqt", ".mpl", ".mpl2", ".tmp", ".json", ".json3", ".srv1", ".srv2", ".srv3",
    ".tsv", ".txt",
)
IMAGE_EXTENSIONS = (".sup", ".idx")

_HTML_TAG = r"</?[a-zA-Z][^<>\n]*>"
_BR = re.compile(r"\s*<br\s*/?>\s*", re.I)
_SRT = Syntax(tag=re.compile(_HTML_TAG + r"|\{\\[^{}]*\}"))
_VTT = Syntax(tag=re.compile(r"</?[a-zA-Z][^<>]*>"), entities=True,
              drop=re.compile(r"<\d[\d:.]*>(?:<c>)?|</c>(?=\s*(?:<\d|$))"))
_ASS = Syntax(tag=re.compile(r"\{[^{}]*\}"), newline_in=re.compile(r"\\[Nn]"),
              newline_out="\\N", literal=(("\\h", "\u00a0"),))
_PIPE = Syntax(tag=re.compile(r"\{[a-zA-Z]:[^{}]*\}|" + _HTML_TAG + r"|^/", re.M),
               newline_in=re.compile(r"[ \t]*\|[ \t]*"), newline_out="|")
_SUBVIEWER = Syntax(tag=re.compile(_HTML_TAG), newline_in=re.compile(r"\[br\]|\n", re.I),
                    newline_out="[br]")
_LRC = Syntax(drop=re.compile(r"<\d+:\d+[.:]?\d*>"))
_XML = Syntax(tag=re.compile(r"<[^<>]+>"), newline_in=_BR, newline_out="<br/>",
              entities=True, collapse=True)
_HTML = Syntax(tag=re.compile(r"<[^<>]+>"), newline_in=_BR, newline_out="<br>",
               entities=True, collapse=True)
_SPRUCE = Syntax(tag=re.compile(r"\^[BIU]"), newline_in=re.compile(r"[ \t]*\|[ \t]*"), newline_out="|")
_PLAIN = Syntax()


def _ms(value: str) -> int | None:
    """« 1:02:03,450 », « 02:03.45 », « 12.5s », « 900ms » -> millisecondes."""
    value = value.strip().replace(",", ".")
    if match := re.fullmatch(r"(\d*\.?\d+)(ms|s|m|h)?", value):
        scale = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000, None: 1000}[match[2]]
        return int(float(match[1]) * scale)
    try:
        numbers = [float(part) for part in value.replace(";", ":").split(":")]
    except ValueError:
        return None
    frames = numbers.pop() / 25 if len(numbers) == 4 else 0.0
    total = 0.0
    for number in numbers:
        total = total * 60 + number
    return round((total + frames) * 1000)


def _add(doc: TextDocument, start: int, end: int, begins: int | None = None,
         ends: int | None = None, speaker: str = "", skip: bool = False) -> None:
    while start < end and doc.source[start] in "\n\r":
        start += 1
    while end > start and doc.source[end - 1].isspace():
        end -= 1
    marked = extract(doc.source[start:end], doc.syntax)
    doc.cues.append(Cue(marked, begins, ends, speaker, skip, (start, end)))


# --- Formats par blocs --------------------------------------------------------

_SRT_TIME = re.compile(
    r"^[ \t]*(\d+:\d+:\d+(?:[,.:]\d+)?)[ \t]*-+[ \t]*>[ \t]*(\d+:\d+:\d+(?:[,.:]\d+)?)[^\n]*$", re.M
)
_VTT_TIME = re.compile(
    r"^[ \t]*((?:\d+:)?\d+:\d+[.,]\d+)[ \t]+-->[ \t]+((?:\d+:)?\d+:\d+[.,]\d+)[^\n]*$", re.M
)
_SBV_TIME = re.compile(r"^(\d+:\d+:\d+\.\d{3}),(\d+:\d+:\d+\.\d{3})[ \t]*$", re.M)
_SUBVIEWER_TIME = re.compile(r"^(\d+:\d+:\d+\.\d+),(\d+:\d+:\d+\.\d+)", re.M)
_AQT_TIME = re.compile(r"^-->>[ \t]*(\d+)[ \t]*$", re.M)

Parser = Callable[[TextDocument], None]


def _regions(pattern: re.Pattern[str], source: str):
    """Chaque minutage, le suivant, et la fin du texte qui les sépare."""
    matches = list(pattern.finditer(source))
    for match, following in zip(matches, [*matches[1:], None]):
        yield match, following, following.start() if following else len(source)


def _srt(doc: TextDocument) -> None:
    doc.format, doc.syntax = "SubRip", _SRT
    for match, following, end in _regions(_SRT_TIME, doc.source):
        if following:  # retire le numéro de la réplique suivante
            number = re.search(r"\n[ \t]*\d+[ \t]*\n\s*$", doc.source[match.end():end])
            if number:
                end = match.end() + number.start()
        _add(doc, match.end(), end, _ms(match[1]), _ms(match[2]))


def _vtt(doc: TextDocument) -> None:
    doc.format, doc.syntax = "WebVTT", _VTT
    blank = re.compile(r"\n[ \t]*(?=\n|$)")
    for match in _VTT_TIME.finditer(doc.source):
        stop = blank.search(doc.source, match.end())
        end = stop.start() if stop else len(doc.source)
        voice = re.search(r"<v(?:\.[^ >]*)?\s+([^>]+)>", doc.source[match.end():end])
        _add(doc, match.end(), end, _ms(match[1]), _ms(match[2]), voice[1] if voice else "")


def _blocks(name: str, pattern: re.Pattern[str], syntax: Syntax) -> Parser:
    def parse(doc: TextDocument) -> None:
        doc.format, doc.syntax = name, syntax
        for match, _, end in _regions(pattern, doc.source):
            _add(doc, match.end(), end, _ms(match[1]), _ms(match[2]))
    return parse


def _aqt(doc: TextDocument) -> None:
    doc.format, doc.syntax = "AQTitle", _PLAIN
    for match, following, end in _regions(_AQT_TIME, doc.source):
        if doc.source[match.end():end].strip():
            _add(doc, match.end(), end, int(match[1]) * 40,
                 int(following[1]) * 40 if following else None)


# --- Formats ligne à ligne ----------------------------------------------------

def _lines(name: str, pattern: str, syntax: Syntax, unit: Callable[[str], int | None] = _ms,
           multiline: bool = True) -> tuple[re.Pattern[str], Parser]:
    """Motif avec les groupes « a » (début), « b » (fin, facultatif) et « t » (texte)."""
    compiled = re.compile(pattern, re.M)

    def parse(doc: TextDocument) -> None:
        doc.format, doc.syntax, doc.multiline = name, syntax, multiline
        for match in compiled.finditer(doc.source):
            ends = match.groupdict().get("b")
            _add(doc, match.start("t"), match.end("t"), unit(match["a"]), unit(ends) if ends else None)
        fill_missing_ends(doc.cues)
    return compiled, parse


def _frames(value: str) -> int:
    return round(int(value) * 1000 / 23.976)


def _tenths(value: str) -> int:
    return int(value) * 100


_LINE_FORMATS = (
    _lines("MicroDVD", r"^\{(?P<a>\d+)\}\{(?P<b>\d*)\}(?P<t>[^\n]*)$", _PIPE, _frames),
    _lines("PowerDivX", r"^\{(?P<a>\d+:\d+:\d+)\}\{(?P<b>\d+:\d+:\d+)\}(?P<t>[^\n]*)$", _PIPE),
    _lines("MPL2", r"^\[(?P<a>\d+)\]\[(?P<b>\d*)\][ \t]*(?P<t>[^\n]*)$", _PIPE, _tenths),
    _lines("Spruce STL", r"^[ \t]*(?P<a>\d+:\d+:\d+[:;.]\d+)[ \t]*,[ \t]*(?P<b>\d+:\d+:\d+[:;.]\d+)"
           r"[ \t]*,[ \t]*(?P<t>[^\n]*)$", _SPRUCE),
    _lines("Phoenix PJS", r"^[ \t]*(?P<a>\d+)[ \t]*,[ \t]*(?P<b>\d+)[ \t]*,[ \t]*\"(?P<t>[^\n]*)\"[ \t]*$",
           _PIPE, _tenths),
    _lines("TSV", r"^(?P<a>\d+(?:\.\d+)?)\t(?P<b>\d+(?:\.\d+)?)\t(?P<t>[^\n]*)$", _PLAIN,
           lambda value: _ms(value) if "." in value else int(value), multiline=False),
    _lines("TMPlayer", r"^(?P<a>\d+:\d\d:\d\d)(?:,\d)?[:=][ \t]*(?P<t>[^\n]*)$", _PIPE),
    _lines("LRC", r"^(?:\[(?P<a>\d+:\d+(?:[.:]\d+)?)\][ \t]*)+(?P<t>[^\n]*)$", _LRC, multiline=False),
)


# --- ASS / SSA ----------------------------------------------------------------

def _ass(doc: TextDocument) -> None:
    doc.format, doc.syntax = "ASS/SSA", _ASS
    fields = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"]
    events = False
    for line in re.finditer(r"[^\n]+", doc.source):
        content = line[0]
        if content.startswith("["):
            events = content.strip().lower() == "[events]"
        elif events and content.lower().startswith("format:"):
            fields = [name.strip().lower() for name in content[7:].split(",")]
        elif events and content.lower().startswith("dialogue:"):
            parts = content[9:].split(",", len(fields) - 1)
            if len(parts) < len(fields):
                continue
            values = dict(zip(fields, parts))
            raw = values.get("text", "")
            # Dessins vectoriels et karaoké syllabe par syllabe : à ne pas toucher.
            skip = bool(re.search(r"\\p[1-9]|\\[kK][fot]?\d", raw))
            _add(doc, line.end() - len(raw), line.end(), _ms(values.get("start", "")),
                 _ms(values.get("end", "")), values.get("name", values.get("actor", "")).strip(), skip)


# --- Formats à balises ----------------------------------------------------------

_XML_CUE = re.compile(
    r"<(?P<tag>(?:[\w-]+:)?(?:p|text))(?P<attrs>(?:\s[^<>]*)?)(?<!/)>(?P<t>.*?)</(?P=tag)\s*>",
    re.S | re.I,
)
_SAMI_SYNC = re.compile(r"<sync\b[^>]*?start\s*=\s*[\"']?(\d+)[^>]*>", re.I)
_SAMI_PARAGRAPH = re.compile(r"<p\b[^>]*>", re.I)
_RT_TIME = re.compile(
    r"<time\s+begin\s*=\s*[\"']?([\d:.]+)[\"']?(?:\s+end\s*=\s*[\"']?([\d:.]+))?[^>]*>", re.I
)


def _attribute(attrs: str, *names: str) -> int | None:
    for name in names:
        if match := re.search(rf"(?:^|\s){name}=[\"']([^\"']*)", attrs):
            value = match[1]
            if name in ("t", "d"):  # YouTube srv3, en millisecondes
                return int(value) if value.isdigit() else None
            if value.endswith("t") and value[:-1].isdigit():  # Netflix, en « ticks »
                return int(value[:-1]) // 10_000
            return _ms(value)
    return None


def _xml(doc: TextDocument) -> None:
    doc.format, doc.syntax = "XML (TTML, DFXP, USF, YouTube)", _XML
    for match in _XML_CUE.finditer(doc.source):
        attrs = match["attrs"]
        begins = _attribute(attrs, "begin", "start", "t")
        if begins is None:  # USF : le minutage est sur l'élément parent
            parent = doc.source.rfind("<subtitle", 0, match.start())
            if parent >= 0:
                attrs = doc.source[parent:doc.source.find(">", parent)]
                begins = _attribute(attrs, "start")
        ends = _attribute(attrs, "end", "stop")
        duration = _attribute(attrs, "dur", "d")
        if ends is None and begins is not None and duration is not None:
            ends = begins + duration
        _add(doc, match.start("t"), match.end("t"), begins, ends)


def _sami(doc: TextDocument) -> None:
    doc.format, doc.syntax = "SAMI", _HTML
    closing = re.compile(r"</body>|</sami>", re.I)
    for match, following, end in _regions(_SAMI_SYNC, doc.source):
        if not following and (close := closing.search(doc.source, match.end())):
            end = close.start()
        ends = int(following[1]) if following else None
        # Un bloc peut contenir un paragraphe par langue.
        paragraphs = list(_SAMI_PARAGRAPH.finditer(doc.source, match.end(), end))
        starts = [p.end() for p in paragraphs] or [match.end()]
        stops = [p.start() for p in paragraphs[1:]] + [end]
        for start, stop in zip(starts, stops):
            _add(doc, start, stop, int(match[1]), ends)


def _realtext(doc: TextDocument) -> None:
    doc.format, doc.syntax = "RealText", _HTML
    closing = re.compile(r"</window>", re.I)
    for match, _, end in _regions(_RT_TIME, doc.source):
        if close := closing.search(doc.source, match.end(), end):
            end = close.start()
        _add(doc, match.end(), end, _ms(match[1]), _ms(match[2]) if match[2] else None)
    fill_missing_ends(doc.cues)


# --- JSON -----------------------------------------------------------------------

def _json_time(value: object) -> int | None:
    if isinstance(value, (int, float)):
        return int(value * 1000)
    return _ms(value) if isinstance(value, str) else None


def _first(entry: dict, *keys: str):
    return next((entry[key] for key in keys if key in entry), None)


def _json(source: str) -> ObjectDocument:
    try:
        data = json.loads(source)
    except json.JSONDecodeError as error:
        raise SubtitleError(f"Fichier JSON invalide (ligne {error.lineno}).") from error
    doc = ObjectDocument(format="JSON")

    def add(entry: dict, key: str, start: int | None, end: int | None) -> None:
        def write(text: str) -> None:
            entry[key] = text
            entry.pop("words", None)  # minutage mot à mot de la langue d'origine
        doc.cues.append(Cue(extract(entry[key], Syntax()), start, end))
        doc.setters.append(write)

    entries: list[dict] = []
    if isinstance(data, dict) and isinstance(data.get("events"), list):  # YouTube json3
        for event in data["events"]:
            segments = [s["utf8"] for s in event.get("segs") or [] if isinstance(s.get("utf8"), str)]
            if segments:
                merged = {"utf8": "".join(segments)}
                event["segs"] = [merged]
                begins = event.get("tStartMs", 0)
                add(merged, "utf8", begins, begins + event.get("dDurationMs", 0))
    else:
        found = data
        if isinstance(data, dict):
            found = _first(data, "segments", "body", "subtitles", "captions", "cues", "transcript")
        entries = [e for e in found if isinstance(e, dict)] if isinstance(found, list) else []
        for entry in entries:
            key = next((k for k in ("text", "content", "caption") if isinstance(entry.get(k), str)), None)
            if key:
                add(entry, key, _json_time(_first(entry, "start", "from", "startTime", "begin")),
                    _json_time(_first(entry, "end", "to", "endTime")))

    def dump() -> bytes:
        if entries and isinstance(data, dict) and isinstance(data.get("text"), str):
            # Whisper répète toute la transcription dans « text ».
            data["text"] = " ".join(str(e.get("text", "")).strip() for e in entries)
        return json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")

    doc.dump = dump
    return doc


def _plain(doc: TextDocument) -> None:
    doc.format, doc.syntax, doc.multiline = "Texte", _PLAIN, False
    for line in re.finditer(r"[^\n]+", doc.source):
        _add(doc, line.start(), line.end())


# --- Reconnaissance ---------------------------------------------------------------

_ASS_SECTION = re.compile(r"^\[(Script Info|V4\+? Styles|Events)\]", re.M | re.I)

_SNIFFERS: list[tuple[Callable[[str], object], Parser]] = [
    (lambda s: s.lstrip().startswith("WEBVTT"), _vtt),
    (_ASS_SECTION.search, _ass),
    (_SAMI_SYNC.search, _sami),
    (lambda s: "<window" in s[:2000].lower() and _RT_TIME.search(s), _realtext),
    (lambda s: s.lstrip().startswith("<") and _XML_CUE.search(s), _xml),
    (_SRT_TIME.search, _srt),
    (_VTT_TIME.search, _vtt),
    (_SBV_TIME.search, _blocks("YouTube SBV", _SBV_TIME, _PLAIN)),
    (_SUBVIEWER_TIME.search, _blocks("SubViewer", _SUBVIEWER_TIME, _SUBVIEWER)),
    (_AQT_TIME.search, _aqt),
    *((pattern.search, parse) for pattern, parse in _LINE_FORMATS),
]


def load(path: Path) -> Document:
    """Lit un fichier ; lève SubtitleError avec un message affichable."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise SubtitleError(f"Lecture impossible : {error.strerror or error}") from error
    extension = path.suffix.lower()
    if not data.strip():
        raise SubtitleError("Le fichier est vide.")
    if extension in IMAGE_EXTENSIONS or data[:2] == b"PG" or data[:4] == b"\x00\x00\x01\xba":
        raise SubtitleError(
            "Sous-titres en images (VobSub, PGS) : il n'y a pas de texte à traduire. "
            "Convertissez-les d'abord en SRT par OCR, par exemple avec Subtitle Edit."
        )
    doc = binary.parse_ebu_stl(data) if data[3:6] == b"STL" and len(data) > 1024 else _load_text(data, extension)
    if not any(cue.translatable for cue in doc.cues):
        raise SubtitleError("Aucune réplique à traduire dans ce fichier.")
    return doc


def _load_text(data: bytes, extension: str) -> Document:
    source, bom = decode(data)
    crlf = "\r\n" in source
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    if source.lstrip().startswith("Scenarist_SCC"):
        return binary.parse_scc(source)
    if extension.startswith(".json"):
        return _json(source)
    doc = TextDocument(source=source, bom=bom, crlf=crlf)
    for matches, parse in _SNIFFERS:
        if matches(source):
            parse(doc)
            break
    else:
        if extension != ".txt":
            raise SubtitleError("Format de sous-titres non reconnu.")
        _plain(doc)
    if doc.format.startswith(("WebVTT", "XML")):
        doc.bom = False  # toujours en UTF-8 par définition
    return doc
