import json
import re

import pytest

from subtrans import binary
from subtrans.document import SubtitleError
from subtrans.encoding import decode
from subtrans.formats import load
from subtrans.markup import MARK

# nom -> (extension, contenu, textes attendus, fragments attendus après mise en majuscules)
SAMPLES = {
    "srt": (".srt", "1\n00:00:01,000 --> 00:00:02,500\n<i>Hello</i>\n<i>world</i>\n\n"
                    "2\n00:00:03,000 --> 00:00:04,000 X1:10\n{\\an8}I <b>really</b> mean it.\n\n"
                    "3\n00:00:05,000 --> 00:00:06,000\n1984\n\n4\n00:00:07,000 --> 00:00:08,000\n<3 you\n",
            ["Hello\nworld", "I <x1>really<x2> mean it.", "1984", "<3 you"],
            ["<i>HELLO\nWORLD</i>", "{\\an8}I <b>REALLY</b> MEAN IT.", "X1:10", "\n1984\n"]),
    "vtt": (".vtt", "WEBVTT\n\nSTYLE\n::cue { color: red }\n\nNOTE do not touch\n\nintro\n"
                    "00:01.000 --> 00:02.000 align:start\n<v Rin>Tom &amp; me</v>\n\n"
                    "00:03.000 --> 00:04.000\nso<00:03.200><c> it</c><00:03.500><c> goes</c>\n",
            ["Tom & me", "so it goes"],
            ["<v Rin>TOM &amp; ME</v>", "NOTE do not touch", "align:start", "SO IT GOES"]),
    "ass": (".ass", "[Script Info]\nTitle: demo\n\n[Events]\n"
                    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                    "Comment: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,secret note\n"
                    "Dialogue: 0,0:00:01.00,0:00:02.00,Default,Rin,0,0,0,,{\\an8}Well, hello\\Nyou {\\i1}there{\\i0}!\n"
                    "Dialogue: 0,0:00:03.00,0:00:04.00,Sign,,0,0,0,,{\\p1}m 0 0 l 10 10{\\p0}\n"
                    "Dialogue: 0,0:00:05.00,0:00:06.00,Song,,0,0,0,,{\\k20}ki{\\k30}mi\n",
            ["Well, hello\nyou <x1>there<x2>!", "m 0 0 l 10 10", "ki<x1>mi"],
            ["{\\an8}WELL, HELLO\\NYOU {\\i1}THERE{\\i0}!", "m 0 0 l 10 10", "{\\k20}ki{\\k30}mi", "secret note"]),
    "microdvd": (".sub", "{1}{1}23.976\n{24}{48}{y:i}Hello|you\n{72}{96}Bye\n",
                 ["23.976", "Hello\nyou", "Bye"], ["{24}{48}{y:i}HELLO|YOU", "{1}{1}23.976"]),
    "mpl2": (".txt", "[10][20]/Hello|/you\n[30][40]Bye\n", ["Hello\n<x1>you", "Bye"], ["[10][20]/HELLO|/YOU"]),
    "tmplayer": (".txt", "00:00:01:Hello|you\n00:00:04:Bye\n", ["Hello\nyou", "Bye"], ["00:00:01:HELLO|YOU"]),
    "subviewer": (".sub", "[INFORMATION]\n[TITLE]x\n[SUBTITLE]\n00:00:01.00,00:00:02.00\nHello[br]you\n\n"
                          "00:00:03.00,00:00:04.00\nBye\n", ["Hello\nyou", "Bye"], ["HELLO[br]YOU", "[TITLE]x"]),
    "sbv": (".sbv", "0:00:01.000,0:00:02.000\nHello\nyou\n\n0:00:03.000,0:00:04.000\nBye\n",
            ["Hello\nyou", "Bye"], ["HELLO\nYOU"]),
    "lrc": (".lrc", "[ar:Someone]\n[00:01.00]Hello\n[00:02.00][00:08.00]Again\n[00:03.00]\n",
            ["Hello", "Again", ""], ["[ar:Someone]", "[00:02.00][00:08.00]AGAIN"]),
    "sami": (".smi", "<SAMI><BODY>\n<SYNC Start=1000><P Class=ENCC>Hello<br>you &amp; me\n"
                     "<SYNC Start=2000><P Class=ENCC>&nbsp;\n</BODY></SAMI>\n",
             ["Hello\nyou & me", ""], ["<P Class=ENCC>HELLO<br>YOU &amp; ME", "</BODY></SAMI>"]),
    "ttml": (".ttml", '<?xml version="1.0" encoding="UTF-8"?>\n<tt xmlns="http://www.w3.org/ns/ttml"><body><div>\n'
                      '<p begin="00:00:01.000" end="00:00:02.000">Hello<br/>\n   <span tts:fontStyle="italic">dear</span> you</p>\n'
                      '<p begin="3s" end="4s"/><p begin="5s" dur="1s">Bye</p></div></body></tt>\n',
             ["Hello\n<x1>dear<x2> you", "Bye"],
             ['HELLO<br/><span tts:fontStyle="italic">DEAR</span> YOU</p>', '<p begin="3s" end="4s"/>']),
    "usf": (".usf", '<USFSubtitles version="1.0"><subtitles><subtitle start="00:00:01.000" stop="00:00:02.000">'
                    '<text alignment="BottomCenter">Hello</text></subtitle></subtitles></USFSubtitles>',
            ["Hello"], ['<text alignment="BottomCenter">HELLO</text>']),
    "youtube_xml": (".srv3", '<timedtext format="3"><body><p t="1000" d="900">It&#39;s me</p></body></timedtext>',
                    ["It's me"], ['<p t="1000" d="900">IT\'S ME</p>']),
    "spruce": (".stl", "//Font select\n$FontName = Arial\n00:00:01:00 , 00:00:02:00 , ^IHello^I | you\n",
               ["Hello<x1>\nyou"], ["$FontName = Arial", "^IHELLO^I|YOU"]),
    "realtext": (".rt", '<window duration="10">\n<time begin="1"/><clear/>Hello\n<time begin="3"/><clear/>Bye\n</window>\n',
                 ["Hello", "Bye"], ["<clear/>HELLO", "</window>"]),
    "pjs": (".pjs", '  10,  20,"Hello|you"\n  30,  40,"Bye"\n', ["Hello\nyou", "Bye"], ['"HELLO|YOU"']),
    "aqt": (".aqt", "-->> 25\nHello\nyou\n\n-->> 50\n\n\n-->> 75\nBye\n", ["Hello\nyou", "Bye"], ["-->> 25\nHELLO\nYOU"]),
    "powerdivx": (".psb", "{0:00:01}{0:00:02}Hello|you\n", ["Hello\nyou"], ["{0:00:01}{0:00:02}HELLO|YOU"]),
    "tsv": (".tsv", "start\tend\ttext\n0\t1500\tHello you\n", ["Hello you"], ["0\t1500\tHELLO YOU"]),
    "texte": (".txt", "Chapter one\n\nHello you.\n", ["Chapter one", "Hello you."], ["CHAPTER ONE\n\nHELLO YOU."]),
}


def shout(text):
    """Faux traducteur : tout en majuscules, sauf les repères."""
    parts = MARK.split(text)
    return "".join(f"<x{p}>" if i % 2 else p.upper() for i, p in enumerate(parts))


def shout_all(doc):
    return {i: shout(c.text) for i, c in enumerate(doc.cues) if c.translatable}


@pytest.mark.parametrize("name", SAMPLES)
def test_text_formats(tmp_path, name):
    extension, source, texts, fragments = SAMPLES[name]
    path = tmp_path / f"demo{extension}"
    path.write_bytes(source.encode())
    doc = load(path)
    assert [c.text for c in doc.cues] == texts
    assert doc.render({}) == source.encode()  # rien d'autre que le texte n'est modifié
    out = doc.render(shout_all(doc)).decode()
    for fragment in fragments:
        assert fragment in out


@pytest.mark.parametrize("name", SAMPLES)
def test_translated_file_reads_back(tmp_path, name):
    extension, source, _, _ = SAMPLES[name]
    path = tmp_path / f"demo{extension}"
    path.write_bytes(source.encode())
    doc = load(path)
    path.write_bytes(doc.render(shout_all(doc)))
    again = load(path)
    assert [(c.start, c.end) for c in again.cues] == [(c.start, c.end) for c in doc.cues]
    assert [re.sub(MARK, "", c.text) for c in again.cues] == [
        re.sub(MARK, "", shout(c.text) if c.translatable else c.text) for c in doc.cues
    ]


def test_times(tmp_path):
    for name in ("srt", "vtt", "ass", "sbv", "ttml", "usf", "youtube_xml", "sami", "mpl2", "tmplayer", "lrc"):
        extension, source, _, _ = SAMPLES[name]
        path = tmp_path / f"{name}{extension}"
        path.write_bytes(source.encode())
        assert load(path).cues[0].start == 1000, name


def test_json_whisper(tmp_path):
    path = tmp_path / "a.json"
    path.write_text(json.dumps({"text": " Hello. Bye.", "language": "en", "segments": [
        {"id": 0, "start": 0.5, "end": 1.0, "text": " Hello.", "words": [{"word": "Hello"}]},
        {"id": 1, "start": 1.5, "end": 2.0, "text": " Bye."}]}))
    doc = load(path)
    assert doc.cues[0].start == 500
    out = json.loads(doc.render(shout_all(doc)))
    assert [s["text"].strip() for s in out["segments"]] == ["HELLO.", "BYE."]
    assert out["text"] == "HELLO. BYE." and "words" not in out["segments"][0]


def test_json_youtube(tmp_path):
    path = tmp_path / "a.json3"
    path.write_text(json.dumps({"events": [{"tStartMs": 10, "dDurationMs": 5}, {
        "tStartMs": 1000, "dDurationMs": 500, "segs": [{"utf8": "Hello"}, {"utf8": " you", "tOffsetMs": 9}]}]}))
    doc = load(path)
    out = json.loads(doc.render(shout_all(doc)))
    assert out["events"][1]["segs"] == [{"utf8": "HELLO YOU"}]


def make_ebu_stl(texts):
    header = bytearray(b" " * 1024)
    header[0:14] = b"437STL25.01100"
    header[238:248] = b"%05d%05d" % (len(texts), len(texts))
    body = b""
    for number, text in enumerate(texts):
        tti = bytes([0, number, 0, 0xFF, 0, 0, 0, number + 1, 0, 0, 0, number + 2, 0, 20, 2, 0])
        body += tti + text.ljust(112, b"\x8f")
    return bytes(header) + body


def test_ebu_stl(tmp_path):
    path = tmp_path / "a.stl"
    path.write_bytes(make_ebu_stl([b"\x80Caf\xc2e\x81\x8ahere", b"Bye"]))
    doc = load(path)
    assert [c.text for c in doc.cues] == ["Café<x1>\nhere", "Bye"]
    assert doc.cues[0].start == 1000
    assert doc.render({}) == path.read_bytes()
    long_text = "Où êtes-vous, ça va être très long à écrire ici. " * 4
    path.write_bytes(doc.render({0: "Déjà<x1>\nlà", 1: long_text.strip()}))
    again = load(path)
    assert again.cues[0].text == "Déjà<x1>\nlà"
    assert again.cues[1].text == long_text.strip()
    assert path.read_bytes()[238:243] == b"00003"


def test_ebu_stl_other_alphabets(tmp_path):
    path = tmp_path / "a.stl"
    path.write_bytes(make_ebu_stl([b"Hello", b"Bye"]))
    doc = load(path)
    path.write_bytes(doc.render({0: "Привет", 1: "Пока"}))
    assert [c.text for c in load(path).cues] == ["Привет", "Пока"]
    assert "こんにちは" in doc.render({0: "こんにちは", 1: "さようなら"}).decode()
    assert doc.out_ext == ".srt"


def test_iso6937_round_trip():
    text = "àâäçéèêëîïôöùûüÿœæßñ ÀÉÈÇŒ «ok» ’ ½ łŁøØ ăşţ"
    assert binary.decode_iso6937(binary.encode_iso6937(text)) == text


def test_scc(tmp_path):
    def odd(code):
        return code | (0 if bin(code).count("1") % 2 else 0x80)

    def words(text):
        data = [odd(ord(c)) for c in text]
        data += [0x80] if len(data) % 2 else []
        return " ".join(f"{a:02x}{b:02x}" for a, b in zip(data[::2], data[1::2]))

    path = tmp_path / "a.scc"
    path.write_text(
        "Scenarist_SCC V1.0\n\n"
        f"00:00:01:00\t9420 9420 9470 9470 {words('HELLO')} 94d0 94d0 {words('YOU')} 942f 942f\n\n"
        "00:00:04:00\t942c 942c\n\n"
        f"00:00:05:00\t9420 9420 9470 9470 {words('BYE')} 942f 942f\n")
    doc = load(path)
    assert [c.text for c in doc.cues] == ["HELLO\nYOU", "BYE"]
    out = doc.render({0: "BONJOUR", 1: "SALUT"}).decode()
    assert doc.out_ext == ".srt" and "BONJOUR" in out and "-->" in out


def test_crlf_and_bom_are_kept(tmp_path):
    path = tmp_path / "a.srt"
    source = b"\xef\xbb\xbf1\r\n00:00:01,000 --> 00:00:02,000\r\nHello\r\nyou\r\n"
    path.write_bytes(source)
    doc = load(path)
    assert doc.cues[0].text == "Hello\nyou"
    assert doc.render({}) == source


@pytest.mark.parametrize("encoding,text", [
    ("utf-16", "Où étiez-vous cette nuit ?"),
    ("utf-16-le", "Where were you last night? I was home."),
    ("cp1252", "Où étiez-vous cette nuit-là ? Ça m'étonne, le garçon était déjà là."),
    ("cp1252", "¿Dónde está el niño? ¡Mañana será otro día, señor!"),
    ("cp1250", "Gdzie byłeś wczoraj? Myślę, że pamiętam. Proszę, zostań ze mną, świat się kończy."),
    ("cp1251", "Где ты был вчера ночью? Я тебе говорил, никогда сюда не звони."),
    ("cp1253", "Πού ήσουν χθες το βράδυ; Σου είπα να μην τηλεφωνείς ποτέ εδώ."),
    ("cp1256", "أين كنت الليلة الماضية؟ قلت لك ألا تتصل بي هنا أبدا."),
    ("cp932", "昨日の夜どこにいたの？ここには電話しないでって言ったでしょう。"),
    ("gb18030", "你昨晚在哪里？我告诉过你不要打电话到这里来。我们必须马上离开。"),
    ("big5", "你昨晚在哪裡？我告訴過你不要打電話到這裡來。我們必須馬上離開。"),
    ("cp949", "어젯밤에 어디 있었어? 여기로 전화하지 말라고 했잖아. 빨리 가자."),
])
def test_encodings(encoding, text):
    source = "".join(f"{n}\n00:00:0{n},000 --> 00:00:0{n},900\n{text}\n\n" for n in range(1, 5))
    assert decode(source.encode(encoding))[0] == source


@pytest.mark.parametrize("name,data,message", [
    ("a.srt", b"", "vide"),
    ("a.sup", b"PG\x00\x00", "images"),
    ("a.sub", b"\x00\x00\x01\xba\x44", "images"),
    ("a.srt", b"nothing here", "non reconnu"),
    ("a.srt", b"1\n00:00:01,000 --> 00:00:02,000\n...\n", "Aucune"),
    ("a.json", b"{oops", "JSON invalide"),
])
def test_clear_errors(tmp_path, name, data, message):
    (tmp_path / name).write_bytes(data)
    with pytest.raises(SubtitleError, match=message):
        load(tmp_path / name)
