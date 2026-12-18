"""Détection de l'encodage des fichiers texte."""

from __future__ import annotations

import codecs
import re

_BOMS = [
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
]
_CANDIDATES = [
    "cp1252", "cp1250", "cp1251", "cp1253", "cp1254", "cp1255", "cp1256",
    "cp1257", "cp874", "cp932", "gb18030", "big5", "cp949", "euc_jp", "koi8_r",
]
_HIGH_RUN = re.compile(rb"[^\x00-\x7f]+")


def decode(data: bytes) -> tuple[str, bool]:
    """Renvoie (texte, marque BOM à écrire en sortie).

    La sortie est toujours en UTF-8. Une BOM est ajoutée quand la source en
    avait une, ou quand elle n'était pas en UTF-8 : les lecteurs anciens
    reconnaissent alors l'UTF-8 au lieu de supposer l'encodage d'origine.
    """
    for bom, name in _BOMS:
        if data.startswith(bom):
            return data[len(bom):].decode(name, errors="replace"), True
    sample = data[:4000]
    if sample.count(0) > len(sample) // 5:
        little = sample[1::2].count(0) > sample[0::2].count(0)
        name = "utf-16-le" if little else "utf-16-be"
        return data.decode(name, errors="replace"), True
    try:
        return data.decode("utf-8"), False
    except UnicodeDecodeError:
        pass
    declared = re.search(rb"<\?xml[^>]*encoding=[\"']([\w.-]+)", data[:300])
    if declared:
        try:
            return data.decode(declared[1].decode("ascii")), True
        except (LookupError, UnicodeDecodeError):
            pass
    return _decode_legacy(data), True


def _decode_legacy(data: bytes) -> str:
    # Minutage et numéros sont en ASCII et diluent le signal : on ne garde que
    # les lignes qui contiennent des octets accentués.
    sample = b"\n".join(line for line in data.splitlines() if _HIGH_RUN.search(line))[:60000]
    runs = _HIGH_RUN.findall(sample)
    high = sum(map(len, runs))
    letters = sum(1 for byte in sample if byte > 127 or chr(byte).isalpha())
    if high / letters < 0.4 and high / len(runs) < 1.5:
        # Quelques lettres accentuées isolées : alphabet latin.
        name = max(_LATIN, key=lambda profile: _latin_score(sample, *profile))[0]
    else:
        from charset_normalizer import from_bytes  # lent à charger, rarement utile

        match = from_bytes(sample, cp_isolation=_CANDIDATES).best()
        name = match.encoding if match else "cp1252"
        if name in ("cp1251", "koi8_r"):
            # Lu avec l'autre table, le russe sort en majuscules et minuscules inversées.
            name = max(("cp1251", "koi8_r"), key=lambda n: _lowercase(sample.decode(n, "replace")))
    return data.decode(name, errors="replace")


# Lettres accentuées de chaque langue ; à égalité, la première l'emporte.
_LATIN = [
    ("cp1252", "àâæçéèêëîïôœùûüÿ"),
    ("cp1252", "áéíóúüñ¿¡"),
    ("cp1252", "áàâãçéêíóôõú"),
    ("cp1252", "äöüß"),
    ("cp1252", "àèéìíòóùú"),
    ("cp1252", "åäöæøé"),
    ("cp1252", "áæðéíóöþúý"),
    ("cp1250", "ąćęłńóśźż"),
    ("cp1250", "áäčďéěíĺľňóôŕřšťúůýž"),
    ("cp1250", "áéíóöőúüű"),
    ("cp1250", "ăâîşţ"),
    ("cp1250", "čćđšž"),
    ("cp1254", "âçğıîöşüİ"),
    ("cp1257", "ąčęėįšųūž"),
    ("cp1257", "āčēģīķļņšūž"),
    ("cp1257", "äõöüšž"),
]


def _latin_score(sample: bytes, name: str, alphabet: str) -> int:
    text = sample.decode(name, errors="replace")
    return sum(1 for char in text if char in alphabet or char.lower() in alphabet)


def _lowercase(text: str) -> int:
    return sum(map(str.islower, text))
