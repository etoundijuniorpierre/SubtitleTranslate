"""Interface graphique."""

from __future__ import annotations

import ctypes
import importlib
import os
import sys
import threading
from collections import deque
from pathlib import Path

from PySide6.QtCore import (
    QAbstractTableModel, QModelIndex, QRectF, QSettings, QSize, QStandardPaths, Qt, QThread, QTimer, QUrl,
)
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox,
    QStyledItemDelegate, QTableView, QVBoxLayout, QWidget,
)

from . import APP_NAME
from .batch import BatchRunner, Job, State
from .credentials import load_key, store_key
from .engines import EFFORTS, ENGINES, MODELS, available, create
from .engines.base import Request
from .files import expand
from .formats import EXTENSIONS
from .languages import LANGUAGES

ACCENT = "#2f6fde"
COLORS = {
    State.WAITING: "#7a8190", State.RUNNING: ACCENT, State.DONE: "#2c8a57",
    State.PARTIAL: "#b26a00", State.FAILED: "#c43d3d", State.CANCELLED: "#7a8190",
}
STYLE = f"""
QWidget {{ font-size: 10pt; }}
QLabel#title {{ font-size: 16pt; font-weight: 600; }}
QLabel#hint, QLabel#summary {{ color: palette(placeholder-text); }}
QLabel#empty {{ font-size: 12pt; color: palette(placeholder-text); border: 2px dashed palette(mid); border-radius: 10px; }}
QTableView {{ border: 1px solid palette(mid); border-radius: 6px; }}
QPushButton {{ padding: 6px 14px; }}
QProgressBar {{ border: none; border-radius: 3px; background: palette(mid); }}
QProgressBar::chunk {{ border-radius: 3px; background: {ACCENT}; }}
QPushButton#primary {{ background: {ACCENT}; color: white; border: none; border-radius: 5px; font-weight: 600;
    padding: 9px 22px; }}
QPushButton#primary:hover {{ background: #2560c8; }}
QPushButton#primary:disabled {{ background: palette(mid); color: palette(placeholder-text); }}
QPushButton#primary:focus {{ border: 2px solid palette(text); padding: 7px 20px; }}
"""


class JobModel(QAbstractTableModel):
    """Table légère : supporte des dizaines de milliers de fichiers."""

    HEADERS = ("Fichier", "État", "Progression")

    def __init__(self) -> None:
        super().__init__()
        self.jobs: list[Job] = []
        self._rows: dict[Job, int] = {}
        self._paths: set[Path] = set()

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.jobs)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.HEADERS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.HEADERS[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        job = self.jobs[index.row()]
        if role == Qt.DisplayRole:
            if index.column() == 0:
                return job.path.name
            if index.column() == 1:
                return f"{job.state.value} : {job.message}" if job.message else job.state.value
        elif role == Qt.ToolTipRole:
            return job.message if index.column() == 1 and job.message else str(job.output or job.path)
        elif role == Qt.ForegroundRole and index.column() == 1:
            return QColor(COLORS[job.state])
        elif role == Qt.UserRole:
            return job
        return None

    def add(self, paths: list[Path]) -> list[Job]:
        fresh = [Job(path) for path in dict.fromkeys(paths) if path not in self._paths]
        if fresh:
            first = len(self.jobs)
            self.beginInsertRows(QModelIndex(), first, first + len(fresh) - 1)
            self.jobs += fresh
            self._rows.update((job, first + n) for n, job in enumerate(fresh))
            self._paths.update(job.path for job in fresh)
            self.endInsertRows()
        return fresh

    def remove(self, jobs: set[Job]) -> None:
        self.beginResetModel()
        self.jobs = [job for job in self.jobs if job not in jobs]
        self._rows = {job: n for n, job in enumerate(self.jobs)}
        self._paths = {job.path for job in self.jobs}
        self.endResetModel()

    def refresh(self, jobs: set[Job]) -> None:
        for job in jobs:
            if (row := self._rows.get(job)) is not None:
                self.dataChanged.emit(self.index(row, 0), self.index(row, 2))


class ProgressDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option, index) -> None:
        super().paint(painter, option, index)
        job: Job = index.data(Qt.UserRole)
        if job.state is State.WAITING:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        area = QRectF(option.rect).adjusted(8, 0, -50, 0)
        track = QRectF(area.left(), area.center().y() - 3, area.width(), 6)
        groove = QColor(option.palette.color(QPalette.Text))
        groove.setAlpha(35)
        painter.setPen(Qt.NoPen)
        painter.setBrush(groove)
        painter.drawRoundedRect(track, 3, 3)
        if job.progress > 0:
            track.setWidth(max(6.0, track.width() * job.progress))
            painter.setBrush(QColor(COLORS[job.state]))
            painter.drawRoundedRect(track, 3, 3)
        painter.setPen(option.palette.color(QPalette.Text))
        label = QRectF(area.right() + 4, option.rect.top(), 42, option.rect.height())
        painter.drawText(label, Qt.AlignRight | Qt.AlignVCenter, f"{int(job.progress * 100)} %")
        painter.restore()


class Worker(QThread):
    """Fait tourner la file dans son propre fil ; l'interface reste fluide."""

    def __init__(self, runner: BatchRunner) -> None:
        super().__init__()
        self.runner = runner
        self.error = ""

    def run(self) -> None:
        import asyncio

        try:
            asyncio.run(self.runner.run())
        except Exception as error:
            self.error = str(error) or repr(error)


class Window(QMainWindow):
    def __init__(self, settings: QSettings | None = None) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.resize(1080, 740)
        self.settings = settings or QSettings("TraducteurSousTitres", "app")
        self.worker: Worker | None = None
        self._dirty: set[Job] = set()
        self._engine_label = ""  # moteur de la dernière traduction
        self._found: deque[list[Path]] = deque()
        self._build()
        self._restore()
        self._timer = QTimer(self, interval=120)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self._refresh()

    # --- Construction -----------------------------------------------------------

    def _build(self) -> None:
        title = QLabel(APP_NAME, objectName="title")
        add_files = QPushButton("Ajouter des fichiers")
        add_files.clicked.connect(self._pick_files)
        add_folder = QPushButton("Ajouter un dossier")
        add_folder.clicked.connect(self._pick_folder)
        self.clear_button = QPushButton("Vider la liste")
        self.clear_button.clicked.connect(self._clear)
        top = QHBoxLayout()
        top.addWidget(title)
        top.addStretch()
        for button in (add_files, add_folder, self.clear_button):
            top.addWidget(button)

        self.model = JobModel()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegateForColumn(2, ProgressDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(34)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 190)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.table.doubleClicked.connect(lambda index: self._open(self.model.jobs[index.row()]))
        remove = QAction("Retirer de la liste", self.table, shortcut=Qt.Key_Delete)
        remove.setShortcutContext(Qt.WidgetShortcut)
        remove.triggered.connect(self._remove_selected)
        self.table.addAction(remove)
        self.empty = QLabel(
            "Déposez ici vos fichiers ou vos dossiers de sous-titres\n\nSRT, ASS, VTT, SUB, TTML, SMI, STL, LRC…",
            objectName="empty", alignment=Qt.AlignCenter,
        )

        self.summary = QLabel(objectName="summary")
        self.total = QProgressBar(textVisible=False, maximum=1000)
        self.total.setFixedHeight(6)
        self.start_button = QPushButton("Traduire", objectName="primary")
        self.start_button.clicked.connect(self._start)
        self.stop_button = QPushButton("Arrêter")
        self.stop_button.clicked.connect(self._stop)
        bottom = QHBoxLayout()
        status = QVBoxLayout()
        status.addWidget(self.summary)
        status.addWidget(self.total)
        bottom.addLayout(status, 1)
        bottom.addSpacing(12)
        bottom.addWidget(self.stop_button)
        bottom.addWidget(self.start_button)

        left = QVBoxLayout()
        left.addWidget(self.table, 1)
        left.addWidget(self.empty, 1)
        middle = QHBoxLayout()
        middle.setSpacing(18)
        middle.addLayout(left, 1)
        middle.addWidget(self._build_settings())

        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(14)
        layout.addLayout(top)
        layout.addLayout(middle, 1)
        layout.addLayout(bottom)
        self.setCentralWidget(root)

    def _build_settings(self) -> QWidget:
        panel = QFrame()
        panel.setFixedWidth(330)
        form = QFormLayout(panel)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(6)
        form.setRowWrapPolicy(QFormLayout.WrapAllRows)

        names = sorted(LANGUAGES.items(), key=lambda pair: pair[1][0].replace("É", "E"))
        self.target = QComboBox()
        self.source = QComboBox()
        self.source.addItem("Détection automatique", "auto")
        for code, (name, _) in names:
            self.target.addItem(name, code)
            self.source.addItem(name, code)
        self.output = QLineEdit()
        browse = QPushButton("Choisir")
        browse.clicked.connect(self._pick_output)
        folder = QHBoxLayout()
        folder.addWidget(self.output, 1)
        folder.addWidget(browse)
        self.parallel = QSpinBox(minimum=1, maximum=9999, value=1)
        self.parallel.setToolTip("Modifiable pendant la traduction")
        self.parallel.valueChanged.connect(self._parallel_changed)

        self.engine = QComboBox()
        for code, label in ENGINES.items():
            self.engine.addItem(label, code)
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self.key = QLineEdit(echoMode=QLineEdit.Password)
        self.key.setPlaceholderText("sk-ant-…")
        self.key.editingFinished.connect(self._key_edited)
        self.key.textChanged.connect(self._explain_engine)
        self.quality_model = QComboBox()
        for code, label in MODELS.items():
            self.quality_model.addItem(label, code)
        self.effort = QComboBox()
        for code, label in EFFORTS.items():
            self.effort.addItem(label, code)
        self.instructions = QPlainTextEdit(tabChangesFocus=True)
        self.instructions.setPlaceholderText("Ex. : Rin tutoie Ken. « Hunter » reste en anglais.")
        self.instructions.setMinimumHeight(60)
        self.privacy = QLabel(objectName="hint", wordWrap=True)
        self.privacy.setFixedHeight(self.privacy.fontMetrics().lineSpacing() * 2 + 12)

        form.addRow("Traduire en", self.target)
        form.addRow("Langue d'origine", self.source)
        form.addRow("Dossier de sortie", folder)
        form.addRow("Fichiers traduits en même temps", self.parallel)
        form.addRow("Moteur", self.engine)
        form.addRow(self.privacy)
        form.addRow("Clé API Claude", self.key)
        form.addRow("Modèle", self.quality_model)
        form.addRow("Soin apporté", self.effort)
        form.addRow("Consignes et glossaire", self.instructions)
        self.form = form
        self._locked = [self.target, self.source, self.output, browse, self.engine, self.key,
                        self.quality_model, self.effort, self.instructions]
        return panel

    def _restore(self) -> None:
        documents = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        value = self.settings.value
        self.output.setText(value("output", str(Path(documents, "Sous-titres traduits"))))
        self.parallel.setValue(int(value("parallel", 1)))
        self._saved_key = load_key()
        self.key.setText(self._saved_key)
        choices = {
            self.target: value("target", "fr"),
            self.source: value("source", "auto"),
            self.engine: value("engine", available("claude")),
            self.quality_model: value("model", "claude-opus-5-5"),
            self.effort: value("effort", "medium"),
        }
        for box, code in choices.items():
            box.setCurrentIndex(max(0, box.findData(code)))
        self.instructions.setPlainText(value("instructions", ""))
        if geometry := value("geometry"):
            self.restoreGeometry(geometry)
        self._engine_changed()

    def _store(self) -> None:
        for name, setting in {
            "target": self.target.currentData(), "source": self.source.currentData(),
            "engine": self.engine.currentData(), "model": self.quality_model.currentData(),
            "effort": self.effort.currentData(), "output": self.output.text().strip(),
            "parallel": self.parallel.value(), "instructions": self.instructions.toPlainText(),
            "geometry": self.saveGeometry(),
        }.items():
            self.settings.setValue(name, setting)

    # --- Réglages ---------------------------------------------------------------

    def _engine_changed(self) -> None:
        claude = self.engine.currentData() == "claude"
        for field in (self.key, self.quality_model, self.effort, self.instructions):
            self.form.setRowVisible(field, claude)
        # Bibliothèques longues à charger : on prend de l'avance une fois la fenêtre affichée.
        module = f"subtrans.engines.{self._engine_used()}"
        preload = threading.Thread(target=importlib.import_module, args=(module,), daemon=True)
        QTimer.singleShot(300, preload.start)
        self._explain_engine()

    def _explain_engine(self) -> None:
        if self.engine.currentData() == "google":
            text = "Le texte des sous-titres est envoyé à Google. Pour une traduction professionnelle, choisissez Claude."
        elif self._engine_used() == "google":
            text = "Aucune clé Claude : le moteur gratuit de Google prendra le relais."
        else:
            text = "Le texte des sous-titres est envoyé à Anthropic. La clé reste dans le coffre de Windows."
        self.privacy.setText(text)

    def _engine_used(self) -> str:
        return available(self.engine.currentData(), self.key.text().strip())

    def _key_edited(self) -> None:
        key = self.key.text().strip()
        if key == self._saved_key:
            return
        if store_key(key):
            self._saved_key = key
        else:
            QMessageBox.warning(self, APP_NAME, "Windows n'a pas pu enregistrer la clé. Elle servira jusqu'à la fermeture.")

    def _parallel_changed(self, value: int) -> None:
        if self.worker:
            self.worker.runner.parallel = value

    def _pick_output(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, "Dossier de sortie", self.output.text()):
            self.output.setText(str(Path(folder)))

    # --- Liste --------------------------------------------------------------------

    def _pick_files(self) -> None:
        patterns = " ".join(f"*{extension}" for extension in EXTENSIONS)
        files, _ = QFileDialog.getOpenFileNames(
            self, "Ajouter des fichiers", self.settings.value("last", ""),
            f"Sous-titres ({patterns});;Tous les fichiers (*)",
        )
        if files:
            self.settings.setValue("last", str(Path(files[0]).parent))
            self.add_paths([Path(file) for file in files])

    def _pick_folder(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, "Ajouter un dossier", self.settings.value("last", "")):
            self.settings.setValue("last", folder)
            self.add_paths([Path(folder)])

    def add_paths(self, paths: list[Path]) -> None:
        """Parcourt les dossiers hors de l'interface, par paquets."""
        output = self.output.text().strip()

        def scan() -> None:
            block: list[Path] = []
            try:
                for path in expand(paths, Path(output) if output else None):
                    block.append(path)
                    if len(block) == 500:
                        self._found.append(block)
                        block = []
            finally:
                self._found.append(block)
        threading.Thread(target=scan, daemon=True).start()

    def _clear(self) -> None:
        self.model.remove({job for job in self.model.jobs if not self._busy(job)})
        self._refresh()

    def _busy(self, job: Job) -> bool:
        return self.worker is not None and job.state in (State.WAITING, State.RUNNING)

    def _selected(self) -> list[Job]:
        return [self.model.jobs[index.row()] for index in self.table.selectionModel().selectedRows()]

    def _remove_selected(self) -> None:
        self.model.remove({job for job in self._selected() if not self._busy(job)})
        self._refresh()

    def _again(self) -> None:
        jobs = [job for job in self._selected() if job.state not in (State.WAITING, State.RUNNING)]
        for job in jobs:
            job.state, job.progress, job.message = State.WAITING, 0.0, ""
        if self.worker:
            self.worker.runner.add(jobs)
        self.model.refresh(set(jobs))
        self._refresh()

    def _menu(self, position) -> None:
        jobs = self._selected()
        if not jobs:
            return
        menu = QMenu(self)
        if len(jobs) == 1 and jobs[0].output:
            menu.addAction("Ouvrir la traduction", lambda: self._open(jobs[0]))
        menu.addAction("Traduire à nouveau", self._again)
        menu.addAction("Retirer de la liste", self._remove_selected)
        menu.exec(self.table.viewport().mapToGlobal(position))

    def _open(self, job: Job) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(job.output or job.path)))

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.add_paths(paths)
            event.acceptProposedAction()

    # --- Traduction -----------------------------------------------------------------

    def _start(self) -> None:
        if self.worker:
            return
        output = self.output.text().strip()
        if not output:
            QMessageBox.information(self, APP_NAME, "Choisissez d'abord le dossier de sortie.")
            return
        self._key_edited()
        self._store()
        # Les fichiers en échec ou arrêtés repartent avec les nouveaux.
        jobs = [job for job in self.model.jobs if job.state not in (State.DONE, State.PARTIAL)]
        if not jobs:
            return
        for job in jobs:
            job.state, job.progress, job.message = State.WAITING, 0.0, ""
        engine = self._engine_used()
        self._engine_label = ENGINES[engine]
        model, effort = self.quality_model.currentData(), self.effort.currentData()
        key = self.key.text().strip()
        request = Request(self.target.currentData(), self.source.currentData(),
                          instructions=self.instructions.toPlainText().strip())
        runner = BatchRunner(lambda: create(engine, model, effort, key), Path(output), request,
                             self.parallel.value(), self._dirty.add)
        runner.add(jobs)
        self.worker = Worker(runner)
        self.worker.finished.connect(self._finished)
        self.worker.start()
        self.model.refresh(set(jobs))
        self._refresh()

    def _stop(self) -> None:
        if self.worker:
            self.worker.runner.stop()
            self.stop_button.setEnabled(False)

    def _finished(self) -> None:
        worker, self.worker = self.worker, None
        self._tick()
        self._refresh()
        # Des fichiers ajoutés à l'instant où la file se terminait repartent aussitôt.
        late = [job for job in self.model.jobs if job.state is State.WAITING]
        if worker.error:
            QMessageBox.critical(self, APP_NAME, worker.error)
        elif late and not worker.runner.stopped:
            self._start()
        else:
            QApplication.alert(self)

    def _tick(self) -> None:
        changed = False
        while self._found:
            jobs = self.model.add(self._found.popleft())
            if jobs and self.worker:
                self.worker.runner.add(jobs)
            changed = True
        if self._dirty:
            jobs = self._dirty.copy()
            self._dirty -= jobs
            self.model.refresh(jobs)
            changed = True
        if changed:
            self._refresh()

    def _refresh(self) -> None:
        jobs = self.model.jobs
        counts = dict.fromkeys(State, 0)
        progress = 0.0
        for job in jobs:
            counts[job.state] += 1
            settled = job.state in (State.DONE, State.PARTIAL, State.FAILED)
            progress += 1.0 if settled else job.progress
        running = self.worker is not None
        done = counts[State.DONE] + counts[State.PARTIAL]
        todo = len(jobs) - done
        self.empty.setVisible(not jobs)
        self.table.setVisible(bool(jobs))
        self.total.setVisible(bool(jobs))
        self.total.setValue(int(1000 * progress / len(jobs)) if jobs else 0)

        def plural(count: int, word: str) -> str:
            return f"{count} {word}{'s' if count > 1 else ''}"
        parts = [plural(len(jobs), "fichier")] if jobs else ["Aucun fichier"]
        if done:
            parts.append(plural(done, "traduit"))
        if counts[State.RUNNING]:
            parts.append(f"{counts[State.RUNNING]} en cours")
        if counts[State.FAILED]:
            parts.append(f"{counts[State.FAILED]} en échec")
        text = ", ".join(parts)
        if self._engine_label and (running or done):
            text += f"   |   Moteur : {self._engine_label}"
        self.summary.setText(text)
        self.start_button.setText("Traduction en cours" if running else
                                  f"Traduire {plural(todo, 'fichier')}" if todo else "Traduire")
        self.start_button.setEnabled(not running and todo > 0)
        self.stop_button.setVisible(running)
        self.stop_button.setEnabled(running and not self.worker.runner.stopped)
        self.clear_button.setEnabled(bool(jobs))
        for widget in self._locked:
            widget.setEnabled(not running)

    def closeEvent(self, event) -> None:
        if self.worker:
            answer = QMessageBox.question(self, APP_NAME, "Une traduction est en cours. Arrêter et quitter ?")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            worker = self.worker
            worker.finished.disconnect(self._finished)
            worker.runner.stop()
            worker.wait(8000)
        self._key_edited()
        self._store()
        event.accept()

    def sizeHint(self) -> QSize:
        return QSize(1080, 740)


def icon() -> QIcon:
    result = QIcon()
    for size in (16, 32, 48, 256):
        picture = QPixmap(size, size)
        picture.fill(Qt.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.scale(size / 32, size / 32)
        painter.setBrush(QColor(ACCENT))
        painter.drawRoundedRect(QRectF(1, 4, 30, 24), 5, 5)
        painter.setBrush(QColor("white"))
        for x, y, width in ((6, 16, 8), (16, 16, 10), (6, 21, 13), (21, 21, 5)):
            painter.drawRoundedRect(QRectF(x, y, width, 2.6), 1.3, 1.3)
        painter.end()
        result.addPixmap(picture)
    return result


def _tell_launcher() -> None:
    """Prévient l'exécutable que la fenêtre est affichée."""
    if sys.platform == "win32" and (name := os.environ.pop("SUBTRANS_READY", "")):
        kernel = ctypes.windll.kernel32
        kernel.OpenEventW.restype = ctypes.c_void_p
        if handle := kernel.OpenEventW(0x0002, False, name):  # EVENT_MODIFY_STATE
            kernel.SetEvent(ctypes.c_void_p(handle))
            kernel.CloseHandle(ctypes.c_void_p(handle))


def main() -> int:
    if sys.platform == "win32":  # icône propre dans la barre des tâches
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TraducteurSousTitres")
    application = QApplication(sys.argv)
    application.setApplicationName(APP_NAME)
    application.setWindowIcon(icon())
    application.setStyleSheet(STYLE)
    window = Window()
    window.show()
    QTimer.singleShot(0, _tell_launcher)
    if len(sys.argv) > 1:
        window.add_paths([Path(argument) for argument in sys.argv[1:]])
    return application.exec()


if __name__ == "__main__":
    sys.exit(main())
