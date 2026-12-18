"""Parcours complet dans la vraie fenêtre, avec un moteur factice."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from subtrans import gui  # noqa: E402
from subtrans.batch import State  # noqa: E402
from tests.test_engines import SlowEngine, srt  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path, monkeypatch):
    monkeypatch.setattr(gui, "create", lambda *args: SlowEngine())
    monkeypatch.setattr(gui, "load_key", lambda: "")
    monkeypatch.setattr(gui, "store_key", lambda key: True)
    monkeypatch.setattr("subtrans.engines.claude_ready", lambda: False)
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat)
    settings.setValue("output", str(tmp_path / "sortie"))
    window = gui.Window(settings)
    yield window
    window._timer.stop()


def wait(condition, seconds=30):
    limit = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < limit, "délai dépassé"
        QApplication.processEvents()
        time.sleep(0.005)


def test_one_file_at_a_time_by_default(window):
    assert window.parallel.value() == 1
    assert window.engine.currentData() == "google" and window.target.currentData() == "fr"


def test_claude_without_key_uses_the_free_engine(window, tmp_path, monkeypatch):
    used = []
    monkeypatch.setattr(gui, "create", lambda name, *rest: used.append(name) or SlowEngine())
    (tmp_path / "a.srt").write_text(srt(1))
    window.engine.setCurrentIndex(window.engine.findData("claude"))
    assert "prendra le relais" in window.privacy.text()
    window.add_paths([tmp_path / "a.srt"])
    wait(lambda: window.model.jobs)
    window.start_button.click()
    wait(lambda: window.worker is None)
    assert used == ["google"] and window.model.jobs[0].state is State.DONE
    assert "Google" in window.summary.text()
    window.key.setText("sk-ant-test")
    assert "Anthropic" in window.privacy.text() and window._engine_used() == "claude"


def test_folder_to_output(window, tmp_path):
    source = tmp_path / "films" / "saison 1"
    source.mkdir(parents=True)
    for n in range(1200):
        (source / f"e{n:04}.srt").write_text(srt(2))
    (source / "notes.txt").write_text("pas un sous-titre")
    window.add_paths([tmp_path / "films"])
    wait(lambda: len(window.model.jobs) == 1200)
    window.add_paths([source / "e0000.srt"])  # déjà présent
    window.parallel.setValue(50)
    window.start_button.click()
    assert not window.target.isEnabled() and window.parallel.isEnabled()
    wait(lambda: window.worker is None, 60)
    assert {job.state for job in window.model.jobs} == {State.DONE}
    assert len(list((tmp_path / "sortie").iterdir())) == 1200
    assert SlowEngine.peak <= 50 and not window.start_button.isEnabled()


def test_files_added_while_running(window, tmp_path):
    paths = []
    for n in range(6):
        paths.append(tmp_path / f"f{n}.srt")
        paths[-1].write_text(srt(1))
    window.add_paths(paths[:3])
    wait(lambda: len(window.model.jobs) == 3)
    window.start_button.click()
    window.add_paths(paths[3:])
    wait(lambda: len(window.model.jobs) == 6 and window.worker is None)
    assert {job.state for job in window.model.jobs} == {State.DONE}


def test_stop_then_resume(window, tmp_path):
    for n in range(40):
        (tmp_path / f"f{n}.srt").write_text(srt(1))
    window.add_paths(sorted(tmp_path.glob("f*.srt")))
    wait(lambda: len(window.model.jobs) == 40)
    window.start_button.click()
    wait(lambda: any(job.state is State.DONE for job in window.model.jobs))
    window.stop_button.click()
    wait(lambda: window.worker is None)
    states = {job.state for job in window.model.jobs}
    assert states == {State.DONE, State.CANCELLED}
    window.start_button.click()
    wait(lambda: window.worker is None)
    assert {job.state for job in window.model.jobs} == {State.DONE}
    assert len(list((tmp_path / "sortie").iterdir())) == 40
