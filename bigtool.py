import os
import re
import sys
import shlex
import shutil
import tempfile
import subprocess
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, pyqtSignal, QSize
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QFileDialog, QLineEdit,
    QComboBox, QCheckBox, QPlainTextEdit, QVBoxLayout, QHBoxLayout,
    QFrame, QProgressBar, QSizePolicy, QGridLayout, QTreeWidget,
    QTreeWidgetItem, QMessageBox, QHeaderView
)

def _app_dir() -> Path:
    # When frozen by PyInstaller, sys.executable points to the unpacked .exe location.
    # bigfile.exe and icon.png must live beside it.
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _resource(name: str) -> Path:
    # Look beside the exe/script first; fall back to PyInstaller's _MEIPASS for bundled assets.
    p = _app_dir() / name
    if p.exists():
        return p
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / name
        if bundled.exists():
            return bundled
    return p


APP_DIR = _app_dir()
BIGFILE_EXE = _resource("bigfile.exe")
ICON_PATH = _resource("icon.png")
ICO_PATH = _resource("icon.ico")

DARK_QSS = """
* { font-family: 'Segoe UI', Arial, sans-serif; color: #d8d4e0; }
QWidget#root { background: #07060a; }
QFrame#card { background: #0d0a12; border: 1px solid #1f1828; border-radius: 10px; }
QFrame#drop { background: #0a0810; border: 2px dashed #5a3eaf; border-radius: 12px; }
QFrame#dropHot { background: #120c1c; border: 2px dashed #bb86fc; border-radius: 12px; }
QLabel#title { font-size: 18px; font-weight: 600; color: #d6c4ff; }
QLabel#dropText { font-size: 14px; color: #a896c4; }
QLabel#hint { color: #6e6286; font-size: 11px; }
QLabel.section { color: #b893ff; font-weight: 600; font-size: 12px; letter-spacing: 1px; }

QLineEdit, QComboBox, QPlainTextEdit {
    background: #050309; border: 1px solid #1f1828; border-radius: 6px;
    padding: 6px 8px; selection-background-color: #6f4ec9; color: #d8d4e0;
}
QLineEdit:focus, QComboBox:focus { border: 1px solid #bb86fc; }
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView { background: #050309; border: 1px solid #2a2138; selection-background-color: #6f4ec9; color: #d8d4e0; }

QPushButton {
    background: #1a1322; border: 1px solid #2a2138; color: #d8d4e0;
    border-radius: 6px; padding: 8px 14px; font-weight: 500;
}
QPushButton:hover { background: #241830; border: 1px solid #6f4ec9; }
QPushButton:pressed { background: #0d0a12; }
QPushButton#primary {
    background: #6f4ec9; border: 1px solid #8a64e8; color: #ffffff; font-weight: 600;
}
QPushButton#primary:hover { background: #8a64e8; }
QPushButton#primary:pressed { background: #5a3eaf; }
QPushButton#primary:disabled { background: #1a1322; color: #4e4660; border: 1px solid #1a1322; }

QCheckBox { spacing: 6px; color: #d8d4e0; }
QCheckBox::indicator { width: 14px; height: 14px; border-radius: 3px; border: 1px solid #2a2138; background: #050309; }
QCheckBox::indicator:checked { background: #bb86fc; border: 1px solid #bb86fc; }

QProgressBar { background: #050309; border: 1px solid #1f1828; border-radius: 4px; text-align: center; color: #d6c4ff; height: 14px; }
QProgressBar::chunk { background: #bb86fc; border-radius: 3px; }

QPlainTextEdit { font-family: 'Cascadia Code', 'Consolas', monospace; font-size: 11px; color: #a896c4; }

QTreeWidget {
    background: #050309; border: 1px solid #1f1828; border-radius: 6px;
    color: #d8d4e0; alternate-background-color: #08060e;
}
QTreeWidget::item { padding: 2px 4px; }
QTreeWidget::item:selected { background: #6f4ec9; color: #ffffff; }
QHeaderView::section {
    background: #0d0a12; color: #b893ff; padding: 4px 6px;
    border: none; border-right: 1px solid #1f1828; font-weight: 600; font-size: 11px;
}

QScrollBar:vertical { background: #07060a; width: 10px; }
QScrollBar::handle:vertical { background: #2a2138; border-radius: 5px; min-height: 20px; }
QScrollBar::handle:vertical:hover { background: #6f4ec9; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""

COMPRESS_OPTS = [
    ("0 - None (fastest)", 0),
    ("1 - RefPack (standard)", 1),
    ("2 - Chunked RefPack", 2),
    ("3 - Chunked zlib", 3),
    ("4 - LZX (Xbox 360 only)", 4),
    ("FEData preset (-r -compress1 -sortIndex0 -fat)", "fedata"),
]


_LIST_ROW_RE = re.compile(
    r"^\s*([0-9A-Fa-f]{8})\s+(\d+)\s+(\d+)\s+(\d+)\s+(.+?)\s*$"
)


def run_bigfile_capture(big_exe: Path, args, cwd=None) -> tuple[int, str]:
    """Run bigfile.exe and return (rc, combined_output). Used for synchronous helpers (list)."""
    try:
        p = subprocess.run(
            [str(big_exe), *args], cwd=cwd,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return p.returncode, p.stdout
    except Exception as e:
        return -1, f"[ERROR] {e}"


def parse_list_output(text: str) -> list[dict]:
    """Parse the table emitted by `bigfile.exe foo.big -l`."""
    rows = []
    for line in text.splitlines():
        if line.lstrip().startswith("Hash-32"):
            continue
        m = _LIST_ROW_RE.match(line)
        if not m:
            continue
        rows.append({
            "hash": m.group(1),
            "offset": int(m.group(2)),
            "size": int(m.group(3)),
            "packed": int(m.group(4)),
            "name": m.group(5),
        })
    return rows


def fmt_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n/1024:.1f} KB"
    if n < 1024 * 1024 * 1024:
        return f"{n/1024/1024:.2f} MB"
    return f"{n/1024/1024/1024:.2f} GB"


class Worker(QThread):
    line = pyqtSignal(str)
    done = pyqtSignal(int)

    def __init__(self, args, cwd):
        super().__init__()
        self.args = args
        self.cwd = cwd

    def run(self):
        try:
            self.line.emit(f"> {' '.join(shlex.quote(a) for a in self.args)}")
            self.line.emit(f"  (cwd: {self.cwd})")
            p = subprocess.Popen(
                self.args, cwd=self.cwd,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, bufsize=1,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            for ln in p.stdout:
                s = ln.rstrip()
                # bigfile.exe spuriously emits this when -r expands a glob and hits a subdir entry; harmless.
                if s.startswith("bigfile: failed to open ") and s.endswith(" for reading"):
                    continue
                self.line.emit(s)
            p.wait()
            self.done.emit(p.returncode)
        except Exception as e:
            self.line.emit(f"[ERROR] {e}")
            self.done.emit(-1)


class FuncWorker(QThread):
    """Generic worker that runs a Python callable on a thread.
    callable receives a `log(str)` callback. Emits done(rc, finalize_payload).
    """
    line = pyqtSignal(str)
    done = pyqtSignal(int, object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            payload = self.fn(self.line.emit)
            self.done.emit(0, payload)
        except Exception as e:
            self.line.emit(f"[ERROR] {e}")
            self.done.emit(-1, None)


class DropZone(QFrame):
    pathDropped = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("drop")
        self.setAcceptDrops(True)
        self.setMinimumHeight(110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 14, 12, 14)
        lay.setSpacing(4)
        self.label = QLabel("Drop .big file or folder here")
        self.label.setObjectName("dropText")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint = QLabel(".big → extract beside source • folder → pack into .big")
        self.hint.setObjectName("hint")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.label)
        lay.addWidget(self.hint)

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData().hasUrls():
            self.setObjectName("dropHot")
            self.setStyleSheet("")  # force re-poly
            self.style().unpolish(self); self.style().polish(self)
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self.setObjectName("drop")
        self.style().unpolish(self); self.style().polish(self)

    def dropEvent(self, e: QDropEvent):
        self.setObjectName("drop")
        self.style().unpolish(self); self.style().polish(self)
        urls = e.mimeData().urls()
        if urls:
            self.pathDropped.emit(urls[0].toLocalFile())


class BigTool(QWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("root")
        self.setWindowTitle("DotBig — BIG Packer / Unpacker / Editor")
        self.setMinimumSize(QSize(620, 680))
        self.worker: Worker | None = None
        self.func_worker: FuncWorker | None = None
        self.mode = "idle"  # extract | pack
        self.source_path: Path | None = None
        self.entries: list[dict] = []
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        title = QLabel("DotBig")
        title.setObjectName("title")
        root.addWidget(title)

        # Drop zone
        self.drop = DropZone()
        self.drop.pathDropped.connect(self.on_path)
        root.addWidget(self.drop)

        # Browse buttons row
        row = QHBoxLayout()
        b1 = QPushButton("Select .big…")
        b1.clicked.connect(self.browse_big)
        b2 = QPushButton("Select folder…")
        b2.clicked.connect(self.browse_folder)
        row.addWidget(b1); row.addWidget(b2)
        root.addLayout(row)

        # Source label
        self.source_label = QLabel("No source selected.")
        self.source_label.setObjectName("hint")
        self.source_label.setWordWrap(True)
        root.addWidget(self.source_label)

        # Pack options card
        self.pack_card = QFrame(); self.pack_card.setObjectName("card")
        pg = QGridLayout(self.pack_card); pg.setContentsMargins(12, 10, 12, 12); pg.setVerticalSpacing(8); pg.setHorizontalSpacing(8)
        sec = QLabel("PACK OPTIONS"); sec.setProperty("class", "section"); sec.setObjectName("hint")
        pg.addWidget(sec, 0, 0, 1, 3)

        pg.addWidget(QLabel("Output:"), 1, 0)
        self.out_name = QLineEdit(); self.out_name.setPlaceholderText("output.big")
        pg.addWidget(self.out_name, 1, 1, 1, 2)

        pg.addWidget(QLabel("Compression:"), 2, 0)
        self.compress = QComboBox()
        for label, _ in COMPRESS_OPTS:
            self.compress.addItem(label)
        self.compress.currentIndexChanged.connect(self._on_compress_changed)
        pg.addWidget(self.compress, 2, 1, 1, 2)

        self.fat = QCheckBox("Include FAT (hierarchical filesystem info)")
        pg.addWidget(self.fat, 3, 0, 1, 3)
        self.recurse = QCheckBox("Recurse subdirectories")
        self.recurse.setChecked(True)
        pg.addWidget(self.recurse, 4, 0, 1, 3)
        root.addWidget(self.pack_card)

        # Browse card (visible when a .big is loaded)
        self.browse_card = QFrame(); self.browse_card.setObjectName("card")
        bg = QVBoxLayout(self.browse_card); bg.setContentsMargins(12, 10, 12, 12); bg.setSpacing(8)
        bsec_row = QHBoxLayout()
        bsec = QLabel("CONTENTS"); bsec.setProperty("class", "section"); bsec.setObjectName("hint")
        bsec_row.addWidget(bsec); bsec_row.addStretch(1)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter…")
        self.filter_edit.setMaximumWidth(220)
        self.filter_edit.textChanged.connect(self._apply_filter)
        bsec_row.addWidget(self.filter_edit)
        bg.addLayout(bsec_row)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Name", "Size", "Packed"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.setUniformRowHeights(True)
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        h.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.setMinimumHeight(180)
        bg.addWidget(self.tree, 1)

        repack_row = QHBoxLayout()
        repack_row.addWidget(QLabel("Repack as:"))
        self.repack_combo = QComboBox()
        for label, _ in COMPRESS_OPTS:
            self.repack_combo.addItem(label)
        # Mirror into self.compress so replace_selected() reads one source of truth.
        self.repack_combo.currentIndexChanged.connect(self.compress.setCurrentIndex)
        self.compress.currentIndexChanged.connect(self.repack_combo.setCurrentIndex)
        repack_row.addWidget(self.repack_combo, 1)
        bg.addLayout(repack_row)

        action_row = QHBoxLayout()
        self.extract_one_btn = QPushButton("Extract selected…")
        self.extract_one_btn.clicked.connect(self.extract_selected)
        self.replace_one_btn = QPushButton("Replace selected…")
        self.replace_one_btn.clicked.connect(self.replace_selected)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_tree)
        action_row.addWidget(self.extract_one_btn)
        action_row.addWidget(self.replace_one_btn)
        action_row.addStretch(1)
        action_row.addWidget(self.refresh_btn)
        bg.addLayout(action_row)
        self.browse_card.hide()
        root.addWidget(self.browse_card, 1)

        # Run button + progress
        self.run_btn = QPushButton("Run")
        self.run_btn.setObjectName("primary")
        self.run_btn.setEnabled(False)
        self.run_btn.clicked.connect(self.run_action)
        root.addWidget(self.run_btn)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.hide()
        root.addWidget(self.progress)

        # Log
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(140)
        self.log.setMaximumHeight(220)
        root.addWidget(self.log)

        self.set_mode("idle")

    # ---------- mode / source handling ----------
    def set_mode(self, mode):
        self.mode = mode
        if mode == "pack":
            self.run_btn.setText("Pack into .big")
            self.run_btn.setEnabled(True)
            self.pack_card.show()
            self.browse_card.hide()
            self.drop.setMinimumHeight(110)
            self.log.setMinimumHeight(140)
        elif mode == "extract":
            self.run_btn.setText("Extract all")
            self.run_btn.setEnabled(True)
            # Hide pack_card to free vertical space; repack settings stay in self.compress and apply on Replace.
            self.pack_card.hide()
            self.browse_card.show()
            self.drop.setMinimumHeight(70)
            self.log.setMinimumHeight(80)
        else:
            self.run_btn.setText("Run")
            self.run_btn.setEnabled(False)
            self.pack_card.show()
            self.browse_card.hide()
            self.drop.setMinimumHeight(110)
            self.log.setMinimumHeight(140)

    def on_path(self, p: str):
        path = Path(p)
        if not path.exists():
            self._log(f"[!] Path does not exist: {p}")
            return
        self.source_path = path
        if path.is_file() and path.suffix.lower() == ".big":
            self.source_label.setText(f"BIG: {path}")
            # Auto-pick FEData preset if filename matches the canonical fedata.big.
            if path.name.lower() == "fedata.big":
                fedata_idx = next((i for i, (_, v) in enumerate(COMPRESS_OPTS) if v == "fedata"), 0)
                self.compress.setCurrentIndex(fedata_idx)
            self.set_mode("extract")
            self.refresh_tree()
        elif path.is_dir():
            self.source_label.setText(f"Folder: {path}")
            self.out_name.setText(f"{path.name}.big")
            self.set_mode("pack")
        else:
            self._log(f"[!] Unsupported drop: {p}")
            self.set_mode("idle")

    def browse_big(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select .big file", "", "BIG files (*.big);;All files (*.*)")
        if p:
            self.on_path(p)

    def browse_folder(self):
        p = QFileDialog.getExistingDirectory(self, "Select folder to pack")
        if p:
            self.on_path(p)

    def _on_compress_changed(self, idx):
        val = COMPRESS_OPTS[idx][1]
        if val == "fedata":
            # Lock checkboxes to preset values; FEData fixed recipe from PACKBIGFEDATA.txt.
            self.fat.setChecked(True)
            self.recurse.setChecked(True)
            self.fat.setEnabled(False)
            self.recurse.setEnabled(False)
            if self.source_path and self.source_path.is_dir():
                self.out_name.setText("fedata.big")
            self._log("[i] FEData preset selected: bigfile.exe fedata.big <folder>/* -r -compress1 -sortIndex0 -fat")
        else:
            self.fat.setEnabled(True)
            self.recurse.setEnabled(True)

    # ---------- run ----------
    def run_action(self):
        if not BIGFILE_EXE.exists():
            self._log(f"[!] bigfile.exe not found at {BIGFILE_EXE}")
            return
        if self.worker and self.worker.isRunning():
            return
        if self.mode == "extract":
            self._do_extract()
        elif self.mode == "pack":
            self._do_pack()

    def _do_extract(self):
        big = self.source_path
        dest = big.parent / big.stem
        dest.mkdir(parents=True, exist_ok=True)
        args = [str(BIGFILE_EXE), str(big), "-x"]
        self._log(f"[i] Extracting to: {dest}")
        self._start(args, cwd=str(dest))

    def _do_pack(self):
        folder = self.source_path
        compress_val = COMPRESS_OPTS[self.compress.currentIndex()][1]

        if compress_val == "fedata":
            # Exact command from PACKBIGFEDATA.txt:
            # bigfile.exe fedata.big data/* -r -compress1 -sortIndex0 -fat
            out_name = self.out_name.text().strip() or "fedata.big"
            if not out_name.lower().endswith(".big"):
                out_name += ".big"
            out_path = folder.parent / out_name
            args = [
                str(BIGFILE_EXE), str(out_path),
                f"{folder.name}/*",
                "-r", "-compress1", "-sortIndex0", "-fat",
            ]
        else:
            out_name = self.out_name.text().strip() or f"{folder.name}.big"
            if not out_name.lower().endswith(".big"):
                out_name += ".big"
            out_path = folder.parent / out_name
            args = [str(BIGFILE_EXE), str(out_path)]
            if self.recurse.isChecked():
                args.append("-r")
            args.append(f"-compress{compress_val}")
            args.append("-sortIndex0")
            if self.fat.isChecked():
                args.append("-fat")
            args.append(f"{folder.name}/*")

        self._log(f"[i] Packing → {out_path}")
        self._start(args, cwd=str(folder.parent))

    def _start(self, args, cwd):
        self.run_btn.setEnabled(False)
        self.progress.show()
        self.worker = Worker(args, cwd)
        self.worker.line.connect(self._log)
        self.worker.done.connect(self._finished)
        self.worker.start()

    def _finished(self, code):
        self.progress.hide()
        self.run_btn.setEnabled(True)
        if code == 0:
            self._log("[✓] Done.")
        else:
            self._log(f"[x] Exited with code {code}.")

    def _log(self, s):
        self.log.appendPlainText(s)

    # ---------- browse / edit ----------
    def refresh_tree(self):
        self.tree.clear()
        self.entries = []
        if not self.source_path or not self.source_path.is_file():
            return
        if not BIGFILE_EXE.exists():
            self._log(f"[!] bigfile.exe not found at {BIGFILE_EXE}")
            return
        rc, out = run_bigfile_capture(BIGFILE_EXE, [str(self.source_path), "-l"], cwd=str(self.source_path.parent))
        if rc != 0:
            self._log(f"[!] List failed (rc={rc}):")
            self._log(out)
            return
        self.entries = parse_list_output(out)
        self._log(f"[i] {len(self.entries)} entries in {self.source_path.name}")
        self._populate_tree(self.entries)

    def _populate_tree(self, entries: list[dict]):
        self.tree.clear()
        nodes: dict[str, QTreeWidgetItem] = {}

        def folder_node(parts: tuple) -> QTreeWidgetItem | None:
            if not parts:
                return None
            key = "/".join(parts)
            if key in nodes:
                return nodes[key]
            parent = folder_node(parts[:-1])
            item = QTreeWidgetItem([parts[-1], "", ""])
            item.setData(0, Qt.ItemDataRole.UserRole, ("dir", key))
            if parent is None:
                self.tree.addTopLevelItem(item)
            else:
                parent.addChild(item)
            nodes[key] = item
            return item

        for e in entries:
            parts = e["name"].replace("\\", "/").split("/")
            parent = folder_node(tuple(parts[:-1]))
            leaf = QTreeWidgetItem([parts[-1], fmt_size(e["size"]), fmt_size(e["packed"])])
            leaf.setData(0, Qt.ItemDataRole.UserRole, ("file", e["name"]))
            if parent is None:
                self.tree.addTopLevelItem(leaf)
            else:
                parent.addChild(leaf)

    def _apply_filter(self, text: str):
        needle = text.strip().lower()

        def filter_item(item: QTreeWidgetItem) -> bool:
            kind, key = item.data(0, Qt.ItemDataRole.UserRole) or ("", "")
            any_child_visible = False
            for i in range(item.childCount()):
                if filter_item(item.child(i)):
                    any_child_visible = True
            if kind == "file":
                visible = (needle in key.lower()) if needle else True
            else:
                visible = any_child_visible or (needle and needle in key.lower())
                if needle and needle in key.lower():
                    # When the folder itself matches, show all descendants.
                    def show_all(it):
                        it.setHidden(False)
                        for j in range(it.childCount()):
                            show_all(it.child(j))
                    for i in range(item.childCount()):
                        show_all(item.child(i))
                    visible = True
            item.setHidden(not visible)
            return visible

        for i in range(self.tree.topLevelItemCount()):
            filter_item(self.tree.topLevelItem(i))

    def _selected_file_entries(self) -> list[str]:
        out = []
        for it in self.tree.selectedItems():
            data = it.data(0, Qt.ItemDataRole.UserRole)
            if data and data[0] == "file":
                out.append(data[1])
        return out

    def extract_selected(self):
        files = self._selected_file_entries()
        if not files:
            QMessageBox.information(self, "Extract", "Select one or more files in the tree.")
            return
        if len(files) == 1:
            default_name = Path(files[0]).name
            p, _ = QFileDialog.getSaveFileName(self, "Save extracted file as", default_name)
            if not p:
                return
            dest_paths = [Path(p)]
        else:
            d = QFileDialog.getExistingDirectory(self, "Choose destination folder")
            if not d:
                return
            dest_paths = [Path(d) / Path(f).name for f in files]

        big = self.source_path
        big_exe = BIGFILE_EXE

        def job(log):
            with tempfile.TemporaryDirectory(prefix="dotbig_x_") as td:
                log(f"[i] Extracting to temp: {td}")
                rc, out = run_bigfile_capture(big_exe, [str(big), "-x"], cwd=td)
                if out.strip():
                    for ln in out.splitlines():
                        s = ln.rstrip()
                        if s.startswith("bigfile: failed to open ") and s.endswith(" for reading"):
                            continue
                        log(s)
                if rc != 0:
                    raise RuntimeError(f"bigfile.exe exited with code {rc}")
                copied = 0
                for src_rel, dst in zip(files, dest_paths):
                    src = Path(td) / src_rel
                    if not src.exists():
                        log(f"[!] Missing in extract: {src_rel}")
                        continue
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    log(f"[+] {src_rel} -> {dst}")
                    copied += 1
                log(f"[✓] Extracted {copied}/{len(files)} file(s).")
            return None

        self._start_func(job)

    def replace_selected(self):
        files = self._selected_file_entries()
        if len(files) != 1:
            QMessageBox.information(self, "Replace", "Select exactly one file to replace.")
            return
        target_rel = files[0]
        src_path, _ = QFileDialog.getOpenFileName(self, f"Choose replacement for {Path(target_rel).name}")
        if not src_path:
            return
        src_path = Path(src_path)
        if not src_path.is_file():
            self._log(f"[!] Not a file: {src_path}")
            return

        big = self.source_path
        big_exe = BIGFILE_EXE
        compress_val = COMPRESS_OPTS[self.compress.currentIndex()][1]
        use_fat = self.fat.isChecked()
        recurse = self.recurse.isChecked()

        # Confirm — this rewrites the BIG.
        confirm = QMessageBox.question(
            self, "Replace inside BIG",
            f"Replace '{target_rel}' inside '{big.name}'?\n\n"
            f"The original will be backed up to '{big.name}.bak'.\n"
            f"Repack settings: "
            + ("FEData preset" if compress_val == "fedata" else
               f"compress{compress_val}, sortIndex0, {'fat' if use_fat else 'no-fat'}, {'recurse' if recurse else 'no-recurse'}"),
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
        )
        if confirm != QMessageBox.StandardButton.Ok:
            return

        def job(log):
            with tempfile.TemporaryDirectory(prefix="dotbig_r_") as td_str:
                td = Path(td_str)
                stage = td / "stage"
                stage.mkdir()
                log(f"[i] Extracting full archive to: {stage}")
                rc, out = run_bigfile_capture(big_exe, [str(big), "-x"], cwd=str(stage))
                for ln in (out or "").splitlines():
                    s = ln.rstrip()
                    if s.startswith("bigfile: failed to open ") and s.endswith(" for reading"):
                        continue
                    log(s)
                if rc != 0:
                    raise RuntimeError(f"Extract failed (rc={rc})")

                target_abs = stage / target_rel
                if not target_abs.exists():
                    raise RuntimeError(f"Target not found after extract: {target_rel}")
                shutil.copy2(src_path, target_abs)
                log(f"[+] Swapped {target_rel} <- {src_path}")

                # Determine top-level dir to pass on command line ("data" for fedata.big).
                top_dirs = [p for p in stage.iterdir() if p.is_dir()]
                top_files = [p for p in stage.iterdir() if p.is_file()]
                if len(top_dirs) == 1 and not top_files:
                    pack_root = top_dirs[0]
                    pack_arg = f"{pack_root.name}/*"
                    pack_cwd = stage
                else:
                    pack_root = stage
                    pack_arg = "*"
                    pack_cwd = stage

                out_tmp = td / f"{big.name}.new"
                if compress_val == "fedata":
                    args = [str(big_exe), str(out_tmp), pack_arg, "-r", "-compress1", "-sortIndex0", "-fat"]
                else:
                    args = [str(big_exe), str(out_tmp)]
                    if recurse:
                        args.append("-r")
                    args.append(f"-compress{compress_val}")
                    args.append("-sortIndex0")
                    if use_fat:
                        args.append("-fat")
                    args.append(pack_arg)

                log(f"> {' '.join(shlex.quote(a) for a in args)}")
                log(f"  (cwd: {pack_cwd})")
                rc, out = run_bigfile_capture(big_exe, args[1:], cwd=str(pack_cwd))
                for ln in (out or "").splitlines():
                    s = ln.rstrip()
                    if s.startswith("bigfile: failed to open ") and s.endswith(" for reading"):
                        continue
                    log(s)
                if rc != 0 or not out_tmp.exists():
                    raise RuntimeError(f"Repack failed (rc={rc})")

                bak = big.with_suffix(big.suffix + ".bak")
                if bak.exists():
                    bak.unlink()
                shutil.move(str(big), str(bak))
                shutil.move(str(out_tmp), str(big))
                log(f"[✓] Replaced. Backup: {bak.name}")
            return "refresh"

        self._start_func(job)

    def _start_func(self, fn):
        if self.func_worker and self.func_worker.isRunning():
            self._log("[!] A background job is already running.")
            return
        if self.worker and self.worker.isRunning():
            self._log("[!] A background job is already running.")
            return
        self.run_btn.setEnabled(False)
        self.extract_one_btn.setEnabled(False)
        self.replace_one_btn.setEnabled(False)
        self.refresh_btn.setEnabled(False)
        self.progress.show()
        self.func_worker = FuncWorker(fn)
        self.func_worker.line.connect(self._log)
        self.func_worker.done.connect(self._func_finished)
        self.func_worker.start()

    def _func_finished(self, code, payload):
        self.progress.hide()
        self.run_btn.setEnabled(True)
        self.extract_one_btn.setEnabled(True)
        self.replace_one_btn.setEnabled(True)
        self.refresh_btn.setEnabled(True)
        if code == 0:
            self._log("[✓] Job done.")
            if payload == "refresh":
                self.refresh_tree()
        else:
            self._log(f"[x] Job failed with code {code}.")


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(DARK_QSS)
    f = QFont("Segoe UI", 9)
    app.setFont(f)

    # AppUserModelID so Windows taskbar uses our icon, not python.exe's.
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DotBig.BigTool.1")
        except Exception:
            pass

    icon = QIcon()
    for p in (ICO_PATH, ICON_PATH):
        if p.exists():
            icon.addFile(str(p))
    if not icon.isNull():
        app.setWindowIcon(icon)

    w = BigTool()
    if not icon.isNull():
        w.setWindowIcon(icon)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
