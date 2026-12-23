"""Review a clip without changing history or typing into another window."""

import threading
import uuid

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .polish import LocalPolisher, PolishResult
from .writer import WriterBridge, WriterError


class ClipReview(QDialog):
    corrected = pyqtSignal(object)
    written = pyqtSignal(str)

    def __init__(self, config, text, parent=None):
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("Review dictation")
        self.resize(510, 392)
        self.setStyleSheet("""
            QDialog { background: #1d1232; }
            QLabel { color: #e8dfef; font-size: 13px; }
            QPlainTextEdit { background: #100b1b; color: white; border: 1px solid #553579;
                             border-radius: 6px; padding: 8px; font-size: 14px; }
            QPushButton { background: #35254a; color: white; padding: 8px 14px;
                          border: 1px solid #61428a; border-radius: 5px; }
            QPushButton:hover { background: #4c326b; }
            QPushButton:disabled { color: #978ba7; }
            QPushButton#copy { background: #84cc16; color: black; font-weight: bold; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(9)
        self.original = QPlainTextEdit()
        self.original.setPlainText(text)
        self.original.setReadOnly(True)
        self.draft = QPlainTextEdit()
        self.draft.setPlainText(text)
        layout.addWidget(QLabel("Original clip"))
        layout.addWidget(self.original)
        layout.addWidget(QLabel("Editable draft"))
        layout.addWidget(self.draft)
        self.status = QLabel("Your original clip stays in Recent Clips.")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.actions = QHBoxLayout()
        layout.addLayout(self.actions)
        self.polish = QPushButton("Polish locally")
        self.polish.clicked.connect(self._polish)
        self.polish.setVisible(bool(config.options.polish_model))
        self.actions.addWidget(self.polish)
        self.bridge = WriterBridge()
        self.writer_id = uuid.uuid4().hex
        self.inserted = False
        self.writing = False
        self.writer = QPushButton("Insert in Writer")
        self.writer.setAutoDefault(False)
        self.writer.setToolTip("Use the caret in the active LibreOffice Writer document.")
        self.writer.setVisible(config.options.writer_enabled is True)
        self.writer.clicked.connect(self._write)
        self.actions.addWidget(self.writer)
        self.written.connect(self._written)
        self.finished.connect(lambda: self.bridge.close())
        self.actions.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        self.actions.addWidget(close)
        self.copy = QPushButton("Copy draft")
        self.copy.setObjectName("copy")
        self.copy.clicked.connect(self._copy)
        self.actions.addWidget(self.copy)
        self.corrected.connect(self._show_result)

    def _copy(self):
        QApplication.clipboard().setText(self.draft.toPlainText())
        self.status.setText("Draft copied.")

    def _busy(self, busy):
        self.writer.setEnabled(not busy)
        self.polish.setEnabled(not busy)
        self.draft.setReadOnly(busy)
        self.copy.setEnabled(not busy)

    def _polish(self):
        options = self.config.options
        text = self.draft.toPlainText()
        language = self.config.language
        self._busy(True)
        self.status.setText("Checking grammar with your local model…")

        def run():
            try:
                client = LocalPolisher(options.polish_url, options.polish_model)
                result = client.polish(text, language)
            except Exception:
                result = PolishResult(text, "review", "Check your local model and loopback URL.")
            try:
                self.corrected.emit(result)
            except RuntimeError:
                pass  # The dialog closed while the model was running.

        threading.Thread(target=run, daemon=True).start()

    def _show_result(self, result):
        # Keep user edits recoverable with Undo, even after a successful correction.
        if result.text.strip() and result.text != self.draft.toPlainText():
            cursor = self.draft.textCursor()
            cursor.select(cursor.SelectionType.Document)
            cursor.insertText(result.text)
        self.status.setText(result.message)
        self._busy(False)

    def reject(self):
        if not self.writing:
            super().reject()

    def _write(self):
        text = self.draft.toPlainText()
        if not text.strip():
            self.status.setText("Enter some text before inserting it.")
            return
        self._busy(True)
        self.writing = True
        self.status.setText("Checking the Writer document…")
        first = not self.inserted

        def run():
            try:
                if first:
                    self.bridge.call("begin", id=self.writer_id)
                self.bridge.call("replace", id=self.writer_id, text=text)
            except WriterError as error:
                message = str(error)
            except Exception:
                message = "Could not update Writer. Check the document before retrying."
            else:
                message = ""
            self.written.emit(message)

        threading.Thread(target=run, daemon=True).start()

    def _written(self, error):
        self.writing = False
        self._busy(False)
        if error:
            self.status.setText(error)
            # Never rebind an uncertain write to a different document.
            self.writer.setEnabled(False)
            self.writer.hide()
            return
        self.inserted = True
        self.writer.setText("Update Writer")
        self.status.setText("Inserted. Updates apply only to this unchanged Writer range.")
