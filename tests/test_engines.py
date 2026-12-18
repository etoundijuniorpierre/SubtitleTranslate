"""Les moteurs sont testés hors ligne : transport simulé pour Google, serveur local pour Claude."""

import asyncio
import json
import os
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

import httpx2
import pytest

from subtrans.batch import BatchRunner, Job, State, save
from subtrans.credentials import load_key, store_key
from subtrans.engines import claude, google
from subtrans.engines.base import EngineError, Item, Request
from subtrans.formats import load
from subtrans.layout import distribute, fit
from subtrans.markup import MARK, repair_marks
from subtrans.pipeline import prepare, split_long, translate_document

FR = Request("fr")


def upper(text):
    parts = re.split(r"(<x\d+>|<br>)", text)
    return "".join(p if i % 2 else p.upper() for i, p in enumerate(parts))


def srt(count, text="Line number {n} is here."):
    def time(ms):
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    return "\n".join(
        f"{n}\n{time(n * 3000)} --> {time(n * 3000 + 2000)}\n{text.format(n=n)}\n" for n in range(1, count + 1)
    )


# --- Moteur gratuit ----------------------------------------------------------

class FakeGoogle(httpx2.AsyncBaseTransport):
    def __init__(self, answers=()):
        self.calls, self.answers = [], list(answers)

    async def handle_async_request(self, request):
        text = parse_qs((await request.aread()).decode(), keep_blank_values=True)["q"][0]
        self.calls.append(text)
        if self.answers and (answer := self.answers.pop(0)) is not None:
            return httpx2.Response(answer)
        return httpx2.Response(200, json=[[[upper(line) + "\n", line] for line in text.split("\n")], None, "en"])


def run_google(transport, items, request=FR):
    async def main():
        engine = google.GoogleEngine(transport=transport)
        try:
            return await engine.translate(items, request, lambda n: None, lambda s: None)
        finally:
            await engine.close()
    # La réponse réelle ne se termine pas par un retour à la ligne.
    original = google.GoogleEngine._send

    async def trimmed(self, *args):
        return (await original(self, *args)).rstrip("\n")
    google.GoogleEngine._send = trimmed
    try:
        return asyncio.run(main())
    finally:
        google.GoogleEngine._send = original


def test_google_merges_sentences_spread_over_cues():
    items = [
        Item(0, "I think that we should", 0, 1000),
        Item(1, "leave before they come back.", 1100, 2000),
        Item(2, "- Who?\n- Me.", 2100, 3000),
    ]
    transport = FakeGoogle()
    found = run_google(transport, items)
    assert transport.calls == ["I think that we should leave before they come back.\n- Who?\n- Me."]
    assert found[0] + " " + found[1] == "I THINK THAT WE SHOULD LEAVE BEFORE THEY COME BACK."
    assert found[2] == "- WHO?\n- ME."


def test_google_waits_when_saturated(monkeypatch):
    waits = []
    sleep = asyncio.sleep

    async def fast(seconds):
        waits.append(seconds)
        engine_clock[0] += seconds
        await sleep(0)
    engine_clock = [1000.0]
    monkeypatch.setattr(google.asyncio, "sleep", fast)
    monkeypatch.setattr(google.time, "monotonic", lambda: engine_clock[0])
    found = run_google(FakeGoogle([429, 503, 429, None]), [Item(0, "Hello")])
    assert found == {0: "HELLO"} and len(waits) == 3


def test_google_isolates_lines_merged_by_the_service(monkeypatch):
    class Merging(FakeGoogle):
        async def handle_async_request(self, request):
            text = parse_qs((await request.aread()).decode())["q"][0]
            joined = text.replace("bad\n", "bad ")
            return httpx2.Response(200, json=[[[upper(joined), text]], None, "en"])
    items = [Item(n, t) for n, t in enumerate(["One.", "bad", "Two.", "Three."])]
    assert run_google(Merging(), items) == {0: "ONE.", 1: "BAD", 2: "TWO.", 3: "THREE."}


# --- Claude --------------------------------------------------------------------

class FakeClaude:
    """Imite /v1/messages en flux ; « answer » reçoit la tâche et renvoie (texte, stop_reason)."""

    def __init__(self, answer=None, status=200):
        self.requests, self.status = [], status
        self.answer = answer or self.translate
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                fake.requests.append(body | {"_beta": self.headers.get("anthropic-beta", "")})
                if fake.status != 200:
                    kind = {401: "authentication_error", 402: "billing_error"}[fake.status]
                    self.reply(json.dumps({"type": "error", "error": {"type": kind, "message": "no"}}), "application/json")
                    return
                text, reason = fake.answer(body["messages"][0]["content"][1]["text"])
                usage = {"input_tokens": 1, "output_tokens": 1}
                events = [
                    {"type": "message_start", "message": {
                        "id": "msg_1", "type": "message", "role": "assistant", "model": body["model"], "content": [],
                        "stop_reason": None, "stop_sequence": None, "usage": usage}},
                    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                    *({"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": part}}
                      for part in text.splitlines(True)),
                    {"type": "content_block_stop", "index": 0},
                    {"type": "message_delta", "delta": {"stop_reason": reason, "stop_sequence": None}, "usage": usage},
                    {"type": "message_stop"},
                ]
                self.reply("".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events), "text/event-stream")

            def reply(self, text, kind):
                data = text.encode()
                self.send_response(fake.status)
                self.send_header("content-type", kind)
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @staticmethod
    def cues(task):
        return re.findall(r"^(\d+)(?: \[[^\]]*\])?\| (.*)$", task, re.M)

    def translate(self, task):
        if "write the briefing" in task:
            return "Rin: female, informal.", "end_turn"
        return "\n".join(f"{n}| {upper(t)}" for n, t in self.cues(task)), "end_turn"


def run_claude(fake, items, request=FR, **options):
    async def main():
        engine = claude.ClaudeEngine("test", base_url=fake.url, **options)
        try:
            return await engine.translate(items, request, lambda n: None, lambda s: None)
        finally:
            await engine.close()
    return asyncio.run(main())


def test_claude_small_file_is_one_request():
    fake = FakeClaude()
    found = run_claude(fake, [Item(0, "Hello\nyou", 0, 1500, "Rin"), Item(1, "I <x1>do<x2>")],
                       Request("fr", "en", "Film", "Rin tutoie Ken"))
    assert found == {0: "HELLO\nYOU", 1: "I <x1>DO<x2>"}
    (body,) = fake.requests
    assert body["model"] == "claude-opus-5-5" and body["output_config"] == {"effort": "medium"}
    assert body["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in body["_beta"]
    task = body["messages"][0]["content"][1]["text"]
    assert "from English into French" in task and "Rin tutoie Ken" in task and "0 [1.5s, Rin]| Hello<br>you" in task


def test_claude_large_file_shares_one_cached_prefix():
    items = [Item(n, f"Line {n}.", n * 3000, n * 3000 + 2000) for n in range(400)]
    fake = FakeClaude()
    found = run_claude(fake, items)
    assert found == {n: f"LINE {n}." for n in range(400)}
    prefixes = {json.dumps([r["system"], r["output_config"], r["messages"][0]["content"][0]]) for r in fake.requests}
    assert len(prefixes) == 1  # condition pour relire le cache
    assert all("Rin: female" in r["messages"][0]["content"][1]["text"] for r in fake.requests[1:])


def test_claude_haiku_has_no_fallback():
    fake = FakeClaude()
    run_claude(fake, [Item(0, "Hello")], model="claude-haiku-5-5")
    assert "fallbacks" not in fake.requests[0]


def test_claude_asks_again_for_missing_cues():
    def forgetful(task):
        cues = FakeClaude.cues(task)
        keep = cues[:-3] if len(cues) > 3 else cues
        return "Here you go:\n" + "\n".join(f"{n}| {upper(t)}" for n, t in keep), "end_turn"
    found = run_claude(FakeClaude(forgetful), [Item(n, f"Line {n}.") for n in range(20)])
    assert len(found) == 20


def test_claude_isolates_a_refused_cue():
    def picky(task):
        cues = FakeClaude.cues(task)
        if any("forbidden" in t for _, t in cues):
            return "", "refusal"
        return "\n".join(f"{n}| {upper(t)}" for n, t in cues), "end_turn"
    items = [Item(n, "forbidden" if n == 3 else f"Line {n}.") for n in range(8)]
    found = run_claude(FakeClaude(picky), items)
    assert sorted(found) == [0, 1, 2, 4, 5, 6, 7]


def test_claude_bad_key_is_fatal():
    with pytest.raises(BaseExceptionGroup) as caught:
        run_claude(FakeClaude(status=401), [Item(0, "Hello")])
    error = caught.value.exceptions[0]
    assert isinstance(error, EngineError) and error.fatal and "Clé API" in str(error)


def test_claude_answer_parsing():
    answer = "12| Un\n13 [1.2s]| Deux<br>trois\nsuite\n99| non demandé\n14|\n"
    assert claude.parse_answer(answer, {12, 13, 14}) == {12: "Un", 13: "Deux\ntrois\nsuite"}


# --- Préparation et mise en forme ----------------------------------------------------

def test_marks_are_repaired():
    source = "I <x1>really<x2> mean it."
    assert repair_marks(source, "Je suis < X1 >vraiment<x2 > sérieux.") == "Je suis <x1>vraiment<x2> sérieux."
    fixed = repair_marks(source, "Je suis vraiment sérieux.")
    assert [m[1] for m in MARK.finditer(fixed)] == ["1", "2"]
    assert MARK.sub("", fixed) == "Je suis vraiment sérieux."


def test_layout():
    text = fit("Je ne pense pas que nous devrions partir avant qu'ils reviennent?", "x", "fr")
    assert text.count("\n") == 1 and text.endswith("\u00a0?")
    assert all(len(line) <= 42 for line in text.split("\n"))
    assert fit("- Où ?\n- Là.", "a\nb", "fr") == "- Où\u00a0?\n- Là."
    assert fit("un\ndeux", "x", "fr", multiline=False) == "un deux"
    assert fit("Il est 10:30, va sur http://a.fr/?x=1", "x", "fr") == "Il est 10:30, va sur http://a.fr/?x=1"
    assert distribute("Un mot puis un autre", [10, 10], "fr") == ["Un mot puis", "un autre"]
    assert distribute("Non", [10, 10], "fr") is None


def test_long_text_is_split_without_loss():
    text = "Une phrase assez banale. " * 400 + "x" * 5000
    parts = split_long(text)
    assert max(map(len, parts)) <= 1500
    assert "".join("".join(parts).split()) == "".join(text.split())


def test_animated_signs_are_translated_once(tmp_path):
    path = tmp_path / "a.srt"
    path.write_text("".join(
        f"{n}\n00:00:01,{n:03} --> 00:00:01,{n + 1:03}\nTokyo Station\n\n" for n in range(100, 150)))
    items, sources = prepare(load(path))
    assert len(items) == 1 and len(sources) == 50


# --- File d'attente ------------------------------------------------------------------

class SlowEngine:
    active = peak = 0

    async def translate(self, items, request, progress, status):
        SlowEngine.active += 1
        SlowEngine.peak = max(SlowEngine.peak, SlowEngine.active)
        await asyncio.sleep(0.02)
        SlowEngine.active -= 1
        if "boom" in items[0].text:
            raise EngineError("panne")
        if "fatal" in items[0].text:
            raise EngineError("clé refusée", fatal=True)
        return {i.id: upper(i.text) for i in items if "skip" not in i.text}

    async def close(self):
        pass


def run_batch(tmp_path, files, parallel):
    SlowEngine.active = SlowEngine.peak = 0
    jobs = []
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")
        jobs.append(Job(tmp_path / name))
    runner = BatchRunner(SlowEngine, tmp_path / "out", FR, parallel)
    runner.add(jobs)
    asyncio.run(runner.run())
    return jobs


@pytest.mark.parametrize("parallel", [1, 4])
def test_parallel_files(tmp_path, parallel):
    jobs = run_batch(tmp_path, {f"film{n}.en.srt": srt(3) for n in range(12)}, parallel)
    assert SlowEngine.peak == parallel
    assert all(job.state is State.DONE and job.output.name == job.path.name.replace(".en.", ".fr.") for job in jobs)
    assert not list((tmp_path / "out").glob("*.part"))


def test_one_failure_does_not_stop_the_others(tmp_path):
    jobs = run_batch(tmp_path, {"a.srt": srt(1, "boom"), "b.srt": "", "c.srt": srt(2), "d.srt": srt(2, "skip me")}, 2)
    assert [j.state for j in jobs] == [State.FAILED, State.FAILED, State.DONE, State.PARTIAL]
    assert jobs[0].message == "panne" and "2 répliques" in jobs[3].message


def test_fatal_error_stops_the_queue(tmp_path):
    jobs = run_batch(tmp_path, {"a.srt": srt(1, "fatal"), "b.srt": srt(1), "c.srt": srt(1)}, 1)
    assert [j.state for j in jobs] == [State.FAILED, State.CANCELLED, State.CANCELLED]
    assert jobs[2].message == "clé refusée"


def test_existing_files_are_never_overwritten(tmp_path):
    source = tmp_path / "Film.srt"
    names = [save(b"x", source, tmp_path / "out", "fr", ".srt").name for _ in range(3)]
    assert names == ["Film.fr.srt", "Film (2).fr.srt", "Film (3).fr.srt"]


def test_huge_file(tmp_path):
    path = tmp_path / "big.srt"
    path.write_text(srt(30_000))
    doc = load(path)

    async def main():
        return await translate_document(doc, SlowEngine(), FR)
    data, missing = asyncio.run(main())
    assert missing == 0 and data.decode().count("IS HERE.") == 30_000


@pytest.mark.skipif(sys.platform != "win32", reason="Gestionnaire d'identification de Windows")
def test_key_vault():
    name = f"TraducteurSousTitres/test-{os.getpid()}"
    try:
        assert load_key(name) == ""
        assert store_key("clé-1", name) and load_key(name) == "clé-1"
        assert store_key("autre", name) and load_key(name) == "autre"
    finally:
        assert store_key("", name)
    assert load_key(name) == "" and store_key("", name)
