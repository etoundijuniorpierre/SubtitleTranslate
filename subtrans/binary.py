"""Formats non textuels : EBU STL (binaire) et Scenarist SCC (codes hexadécimaux)."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .document import Cue, Document, SubtitleError
from .markup import Syntax, extract, rebuild

# --- ISO 6937, l'alphabet latin des fichiers EBU STL ------------------------

_SINGLES = {
    0xA1: "¡", 0xA2: "¢", 0xA3: "£", 0xA4: "$", 0xA5: "¥", 0xA7: "§", 0xA8: "¤", 0xA9: "‘",
    0xAA: "“", 0xAB: "«", 0xAC: "←", 0xAD: "↑", 0xAE: "→", 0xAF: "↓", 0xB0: "°", 0xB1: "±",
    0xB2: "²", 0xB3: "³", 0xB4: "×", 0xB5: "µ", 0xB6: "¶", 0xB7: "·", 0xB8: "÷", 0xB9: "’",
    0xBA: "”", 0xBB: "»", 0xBC: "¼", 0xBD: "½", 0xBE: "¾", 0xBF: "¿", 0xD0: "―", 0xD1: "¹",
    0xD2: "®", 0xD3: "©", 0xD4: "™", 0xD5: "♪", 0xDC: "⅛", 0xDD: "⅜", 0xDE: "⅝", 0xDF: "⅞",
    0xE0: "Ω", 0xE1: "Æ", 0xE2: "Đ", 0xE3: "ª", 0xE4: "Ħ", 0xE6: "Ĳ", 0xE7: "Ŀ", 0xE8: "Ł",
    0xE9: "Ø", 0xEA: "Œ", 0xEB: "º", 0xEC: "Þ", 0xED: "Ŧ", 0xEE: "Ŋ", 0xEF: "ŉ", 0xF0: "ĸ",
    0xF1: "æ", 0xF2: "đ", 0xF3: "ð", 0xF4: "ħ", 0xF5: "ı", 0xF6: "ĳ", 0xF7: "ŀ", 0xF8: "ł",
    0xF9: "ø", 0xFA: "œ", 0xFB: "ß", 0xFC: "þ", 0xFD: "ŧ", 0xFE: "ŋ",
}
_ACCENTS = {
    0xC1: "\u0300", 0xC2: "\u0301", 0xC3: "\u0302", 0xC4: "\u0303", 0xC5: "\u0304",
    0xC6: "\u0306", 0xC7: "\u0307", 0xC8: "\u0308", 0xCA: "\u030a", 0xCB: "\u0327",
    0xCD: "\u030b", 0xCE: "\u0328", 0xCF: "\u030c",
}
_SINGLES_OUT = {char: code for code, char in _SINGLES.items()}
_ACCENTS_OUT = {char: code for code, char in _ACCENTS.items()}
_PLAIN = str.maketrans({"\u00a0": " ", "\u202f": " ", "…": "...", "–": "-", "—": "-", "\u200b": ""})


def decode_iso6937(data: bytes) -> str:
    out, accent = "", ""
    for byte in data:
        if byte in _ACCENTS:
            accent = _ACCENTS[byte]
            continue
        char = chr(byte) if byte < 0x80 else _SINGLES.get(byte, "")
        out += unicodedata.normalize("NFC", char + accent) if accent else char
        accent = ""
    return out


def encode_iso6937(text: str) -> bytes:
    out = bytearray()
    for char in text.translate(_PLAIN):
        if ord(char) < 0x80:
            out.append(ord(char))
        elif char in _SINGLES_OUT:
            out.append(_SINGLES_OUT[char])
        else:
            parts = unicodedata.normalize("NFD", char)
            if len(parts) != 2 or ord(parts[0]) >= 0x80 or parts[1] not in _ACCENTS_OUT:
                raise UnicodeEncodeError("iso6937", char, 0, 1, "caractère absent")
            out += bytes([_ACCENTS_OUT[parts[1]], ord(parts[0])])
    return bytes(out)


# --- EBU STL ----------------------------------------------------------------

_TABLES = {b"01": "iso8859_5", b"02": "iso8859_6", b"03": "iso8859_7", b"04": "iso8859_8"}
# Les octets de contrôle (italique, couleurs, lignes) passent par la zone privée Unicode.
_CONTROL = re.compile("([\ue000-\ue0ff])")
_BREAK = re.compile("(?:\ue08a)+")
_EBU_SYNTAX = Syntax(tag=_CONTROL, newline_in=_BREAK, newline_out="\ue08a")


def _ebu_decode(data: bytes, table: bytes) -> str:
    out = ""
    for control, run in re.findall(rb"([\x00-\x1f\x80-\x9f])|([^\x00-\x1f\x80-\x9f]+)", data):
        if control:
            out += "" if control == b"\x8f" else chr(0xE000 + control[0])
        elif table in _TABLES:
            out += run.decode(_TABLES[table], "replace")
        else:
            out += decode_iso6937(run)
    return out


def _ebu_encode(text: str, table: bytes) -> bytes:
    out = bytearray()
    for part in _CONTROL.split(text):
        if _CONTROL.fullmatch(part):
            out.append(ord(part) - 0xE000)
        elif table in _TABLES:
            out += part.translate(_PLAIN).encode(_TABLES[table])
        else:
            out += encode_iso6937(part)
    return bytes(out)


@dataclass
class EbuStlDocument(Document):
    header: bytes = b""
    blocks: list[bytes] = field(default_factory=list)  # premier bloc TTI de chaque réplique
    raws: list[str] = field(default_factory=list)
    table: bytes = b"00"

    def render(self, translations: dict[int, str]) -> bytes:
        texts = [
            rebuild(cue.marked, translations[i], _EBU_SYNTAX) if i in translations else self.raws[i]
            for i, cue in enumerate(self.cues)
        ]
        for table in dict.fromkeys([self.table, b"00", *_TABLES]):
            try:
                encoded = [_ebu_encode(text, table) for text in texts]
                break
            except UnicodeEncodeError:
                continue
        else:
            # Aucun alphabet EBU ne convient (japonais, chinois…).
            self.out_ext = ".srt"
            return self.to_srt(translations)
        body, count = bytearray(), 0
        for block, data, text, raw in zip(self.blocks, encoded, texts, self.raws):
            # La position verticale suit le nombre de lignes.
            height = 2 if "\ue00d" in raw else 1
            added = len(_BREAK.findall(text)) - len(_BREAK.findall(raw))
            chunks = [data[i:i + 112] for i in range(0, len(data), 112)] or [b""]
            for number, chunk in enumerate(chunks):
                tti = bytearray(block[:16])
                tti[3] = 0xFF if number == len(chunks) - 1 else number
                if added:
                    tti[13] = min(max(1, tti[13] - added * height), 23)
                body += bytes(tti) + chunk.ljust(112, b"\x8f")
                count += 1
        header = bytearray(self.header)
        header[12:14] = table
        header[238:243] = b"%05d" % min(count, 99999)
        return bytes(header + body)


def parse_ebu_stl(data: bytes) -> EbuStlDocument:
    header, body = data[:1024], data[1024:]
    table = header[12:14]
    fps = 30 if header[6:8] == b"30" else 25

    def time(tc: bytes) -> int:
        return ((tc[0] * 60 + tc[1]) * 60 + tc[2]) * 1000 + tc[3] * 1000 // fps

    document = EbuStlDocument(format="EBU STL", header=header, table=table)
    pending: bytes | None = None
    text = b""
    for offset in range(0, len(body) - 127, 128):
        tti = body[offset:offset + 128]
        if tti[3] == 0xFE:  # données utilisateur
            continue
        pending = pending or tti
        text += tti[16:].rstrip(b"\x8f")
        if tti[3] != 0xFF:
            continue
        raw = _ebu_decode(text, table)
        document.cues.append(Cue(
            extract(raw, _EBU_SYNTAX), time(pending[5:9]), time(pending[9:13]),
            skip=pending[15] == 1,
        ))
        document.blocks.append(pending)
        document.raws.append(raw)
        pending, text = None, b""
    return document


# --- Scenarist SCC (CEA-608) ------------------------------------------------

_SPECIAL = "®°½¿™¢£♪à èâêîôû"
_EXTENDED = {
    0x12: "ÁÉÓÚÜü‘¡*'—©℠•“”ÀÂÇÈÊËëÎÏïÔÙùÛ«»",
    0x13: "ÃãÍÌìÒòÕõ{}\\^_|~ÄäÖöß¥¤│ÅåØø┌┐└┘",
}
_BASIC = {0x2A: "á", 0x5C: "é", 0x5E: "í", 0x5F: "ó", 0x60: "ú", 0x7B: "ç", 0x7C: "÷",
          0x7D: "Ñ", 0x7E: "ñ", 0x7F: "█"}
_SCC_LINE = re.compile(r"^(\d\d):(\d\d):(\d\d)[:;](\d\d)[ \t]+([0-9a-fA-F \t]+)$", re.M)


@dataclass
class SccDocument(Document):
    def render(self, translations: dict[int, str]) -> bytes:
        return self.to_srt(translations)


def parse_scc(source: str) -> SccDocument:
    document = SccDocument(format="Scenarist SCC", out_ext=".srt")
    buffer, shown = "", ""
    shown_at, now = 0, 0
    roll_up, last = False, None

    def close(at: int) -> None:
        nonlocal shown
        lines = (" ".join(line.split()) for line in shown.split("\n"))
        if text := "\n".join(filter(None, lines)):
            document.cues.append(Cue(extract(text, Syntax()), shown_at, at))
        shown = ""

    for match in _SCC_LINE.finditer(source):
        hours, minutes, seconds, frames = (int(match[i]) for i in range(1, 5))
        base = ((hours * 60 + minutes) * 60 + seconds) * 1000 + frames * 1001 / 30
        for position, word in enumerate(match[5].split()):
            if len(word) != 4:
                continue
            now = int(base + position * 1001 / 30)
            value = int(word, 16) & 0x7F7F
            high, low = value >> 8, value & 0xFF
            if not 0x10 <= high <= 0x1F:
                last = None
                buffer += "".join(_BASIC.get(c, chr(c)) for c in (high, low) if c >= 0x20)
                continue
            if value == last:  # les codes de contrôle sont envoyés deux fois
                last = None
                continue
            last = value
            if high & 0x08:  # second canal
                continue
            if high in (0x14, 0x15) and 0x20 <= low <= 0x2F:
                if low == 0x20:
                    roll_up = False
                elif low in (0x25, 0x26, 0x27, 0x29):
                    roll_up = True
                elif low == 0x21:
                    buffer = buffer[:-1]
                elif low == 0x2C:
                    close(now)
                elif low == 0x2E:
                    buffer = ""
                elif low == 0x2F or (low == 0x2D and roll_up):  # affichage
                    close(now)
                    shown, shown_at, buffer = buffer, now, ""
            elif low >= 0x40:
                buffer += "\n"
            elif high == 0x11 and low >= 0x30:
                buffer += _SPECIAL[low - 0x30]
            elif high == 0x11:
                buffer += " "
            elif high in _EXTENDED and low >= 0x20:
                buffer = buffer[:-1] + _EXTENDED[high][low - 0x20]
    close(now)
    shown, shown_at = buffer, now
    close(now + 3000)
    if not document.cues:
        raise SubtitleError("Aucune réplique lisible dans ce fichier SCC.")
    return document
