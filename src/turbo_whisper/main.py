"""Main application entry point for Turbo Whisper."""

import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from datetime import datetime
from importlib.resources import files

import httpx

# Platform-specific imports for single-instance locking
if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

from PyQt6.QtCore import QObject, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSlider,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .api import WhisperAPIError, WhisperClient
from .config import Config
from .hold import HOLD_KEYS, EvdevHotkeyManager, HoldShortcut
from .hotkey import create_hotkey_manager, is_wayland
from .icons import (
    get_check_icon,
    get_chevron_down_icon,
    get_chevron_up_icon,
    get_close_icon,
    get_copy_icon,
    get_eye_icon,
    get_eye_off_icon,
    get_minimize_icon,
    get_play_icon,
    get_stop_icon,
    get_tray_icon,
)
from .live import LiveRecording
from .recorder import AudioRecorder
from .sessions import SerialWorker
from .typer import Typer
from .waveform import DictationOrb, WaveformWidget
from .window import WindowDetector


class SignalBridge(QObject):
    """Bridge for thread-safe Qt signals."""

    toggle_recording = pyqtSignal()
    focused_window_detected = pyqtSignal(str, int)
    transcription_complete = pyqtSignal(str, object)
    transcription_error = pyqtSignal(str)
    show_status = pyqtSignal(str)


class TickMarksWidget(QWidget):
    """Widget that draws tick mark notches for a slider."""

    def __init__(self, num_ticks: int = 11, parent=None):
        super().__init__(parent)
        self.num_ticks = num_ticks  # 0%, 20%, 40%... 200% = 11 ticks
        self.setFixedHeight(6)

    def paintEvent(self, event):
        from PyQt6.QtGui import QColor, QPainter, QPen

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        pen = QPen(QColor("#666"))
        pen.setWidth(1)
        painter.setPen(pen)

        width = self.width()
        # Account for slider handle padding (roughly 8px on each side)
        padding = 8
        usable_width = width - 2 * padding

        for i in range(self.num_ticks):
            x = padding + int(i * usable_width / (self.num_ticks - 1))
            # Draw shorter tick for non-100% marks, taller for 100% (middle)
            if i == 5:  # 100% mark (middle)
                painter.drawLine(x, 0, x, 5)
            else:
                painter.drawLine(x, 2, x, 5)

        painter.end()


class RecordingWindow(QWidget):
    """Main window, opened explicitly from the tray."""

    # Signal emitted when ESC is pressed to cancel
    cancel_requested = pyqtSignal()
    api_test_finished = pyqtSignal(bool, str)
    shortcut_changed = pyqtSignal(str)

    def __init__(self, config: Config):
        super().__init__()
        self.config = config
        self.unsaved_clips: list[str] = []
        # Keep new shortcut preferences out of the legacy JSON schema.
        self.shortcuts = QSettings(
            str(config.get_config_path().with_name("shortcuts.ini")), QSettings.Format.IniFormat
        )
        self._drag_pos = None  # For dragging support
        self._setup_ui()

        # Timer to refresh Claude status while settings panel is open
        self._claude_status_timer = QTimer()
        self._claude_status_timer.timeout.connect(self._update_claude_status)
        self._claude_status_timer.setInterval(1000)  # Update every second

    def _setup_ui(self) -> None:
        """Set up the recording window UI."""
        # Set window icon for taskbar (orange = idle)
        self.setWindowIcon(get_tray_icon(128, recording=False))

        # Frameless, always on top, floating window that doesn't steal focus
        # Store base flags for toggling focus behavior
        self._base_window_flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setWindowFlags(self._base_window_flags | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)  # Don't steal focus
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Never accept keyboard focus
        # Allow resize via mouse
        self._resize_edge = None

        # Main container with rounded corners and purple gradient
        container = QWidget(self)
        container.setObjectName("container")
        container.setStyleSheet("""
            #container {
                background: qlineargradient(
                    x1:0, y1:0, x2:1, y2:1,
                    stop:0 #2d1b4e,
                    stop:0.5 #1a1033,
                    stop:1 #0f0a1a
                );
                border-radius: 12px;
                border: 1px solid #4a3070;
            }
        """)

        # Use a stacked layout - waveform behind, controls on top
        from PyQt6.QtWidgets import QFrame

        # Container layout
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)

        # Create a frame for the main content
        content_frame = QFrame()
        content_frame.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(content_frame)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(4)
        container_layout.addWidget(content_frame)

        # Waveform - use the bright KnowAll lime green (#84cc16)
        self.waveform = WaveformWidget(
            color="#84cc16",  # Same bright green as buttons
            bg_color=self.config.background_color,
        )
        self.waveform.setMinimumHeight(160)  # Bigger orb
        layout.addWidget(self.waveform, stretch=2)  # Give it more priority

        # Status row - transparent background so orb shows through
        status_widget = QWidget()
        status_widget.setStyleSheet("background: transparent;")
        status_layout = QHBoxLayout(status_widget)
        status_layout.setContentsMargins(4, 0, 4, 0)

        self.status_label = QLabel("Listening...")
        self.status_label.setStyleSheet("""
            color: #888;
            font-size: 11px;
        """)
        status_layout.addWidget(self.status_label)

        status_layout.addStretch()

        shortcut_label = QLabel("Start")
        shortcut_label.setStyleSheet("color: #c4b5d8; font-size: 11px;")
        status_layout.addWidget(shortcut_label)
        self.shortcut_combo = QComboBox()
        self.shortcut_combo.setAccessibleName("Dictation shortcut")
        self.shortcut_combo.setStyleSheet("""
            QComboBox {
                background: #2b2041;
                border: 1px solid #624886;
                border-radius: 5px;
                padding: 5px 24px 5px 9px;
                color: #fff;
                font-size: 11px;
            }
            QComboBox:hover { border-color: #84cc16; }
            QComboBox::drop-down { width: 22px; border: 0; }
            QComboBox QAbstractItemView {
                color: #fff;
                background: #1a1033;
                selection-background-color: #49356a;
                font-size: 11px;
            }
        """)
        toggle = "+".join(self.config.hotkey)
        for combo in dict.fromkeys((toggle, "ctrl+shift+space", "ctrl+alt+space")):
            self.shortcut_combo.addItem(f"{combo.title()}  ·  Start / stop", combo)
        for key, label in HOLD_KEYS.items():
            suffix = " (also types spaces)" if key == "space" else ""
            self.shortcut_combo.addItem(f"Hold {label}{suffix}", f"hold:{key}")
        self.shortcut_combo.addItem(f"Hold {toggle.title()}", "hold:combo")
        self.shortcut_combo.setToolTip(
            "Start / stop: press once to record and again to finish. "
            "Hold: press alone for half a second and release to transcribe. "
            "Space also reaches the focused app. Changes apply immediately."
        )
        self.shortcut_combo.setMinimumWidth(222)
        arrow = QLabel(self.shortcut_combo)
        arrow.setPixmap(get_chevron_down_icon(16, "#a3e635").pixmap(16, 16))
        arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        arrow_layout = QHBoxLayout(self.shortcut_combo)
        arrow_layout.setContentsMargins(0, 0, 6, 0)
        arrow_layout.addWidget(arrow, alignment=Qt.AlignmentFlag.AlignRight)
        saved = self.shortcuts.value("hold_key", "", type=str)
        if not self.shortcuts.contains("hold_key") and self.config.options.push_to_talk is True:
            saved = "combo"
        if saved in HOLD_KEYS or saved == "combo":
            self.shortcut_combo.setCurrentIndex(self.shortcut_combo.findData(f"hold:{saved}"))
        self.shortcut_combo.activated.connect(
            lambda index: self.shortcut_changed.emit(self.shortcut_combo.itemData(index))
        )
        status_layout.addWidget(self.shortcut_combo)

        # Animated status timer
        self._status_dots = 0
        self._status_timer = QTimer()
        self._status_timer.timeout.connect(self._animate_status)
        self._status_timer.setInterval(400)

        layout.addWidget(status_widget)

        # More toggle button - chevron icon
        self.settings_btn = QPushButton()
        self.settings_btn.setIcon(get_chevron_down_icon(20, "#84cc16"))
        self.settings_btn.setFixedSize(40, 28)
        self.settings_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Prevent SPACE triggering
        self.settings_btn.setStyleSheet("""
            QPushButton {
                background: rgba(132, 204, 22, 0.1);
                border: 1px solid rgba(132, 204, 22, 0.3);
                border-radius: 6px;
            }
            QPushButton:hover {
                background: rgba(132, 204, 22, 0.2);
            }
        """)
        self.settings_btn.clicked.connect(self._toggle_settings)
        layout.addWidget(self.settings_btn, alignment=Qt.AlignmentFlag.AlignCenter)

        # Collapsible settings panel
        self.settings_panel = QWidget()
        self.settings_panel.setStyleSheet("""
            QWidget {
                background-color: rgba(0, 0, 0, 0.3);
                border-radius: 8px;
            }
            QLabel {
                color: #888;
                font-size: 10px;
            }
            QLineEdit {
                background-color: rgba(255, 255, 255, 0.1);
                border: 1px solid #4a3070;
                border-radius: 4px;
                color: #fff;
                padding: 6px;
                font-size: 11px;
            }
            QSlider::groove:horizontal {
                background: #333;
                height: 6px;
                border-radius: 3px;
            }
            QSlider::handle:horizontal {
                background: #84cc16;
                width: 14px;
                margin: -4px 0;
                border-radius: 7px;
            }
        """)
        settings_layout = QVBoxLayout(self.settings_panel)
        settings_layout.setContentsMargins(12, 8, 12, 8)
        settings_layout.setSpacing(8)

        # API URL
        url_label = QLabel("API URL")
        url_row = QHBoxLayout()
        self.api_url_input = QLineEdit(self.config.api_url)
        self.api_url_input.setPlaceholderText("https://api.openai.com/v1/audio/transcriptions")
        self.url_copy_btn = QPushButton()
        self.url_copy_btn.setIcon(get_copy_icon(16, "#888888"))
        self.url_copy_btn.setFixedSize(28, 28)
        self.url_copy_btn.setToolTip("Copy to clipboard")
        self.url_copy_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 0.1);
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: rgba(132, 204, 22, 0.2);
                border-color: rgba(132, 204, 22, 0.3);
            }
        """)
        self.url_copy_btn.clicked.connect(
            lambda: self._copy_to_clipboard(self.api_url_input.text(), self.url_copy_btn)
        )
        url_row.addWidget(self.api_url_input)
        url_row.addWidget(self.url_copy_btn)
        settings_layout.addWidget(url_label)
        settings_layout.addLayout(url_row)

        # API Key - store actual value separately and display asterisks
        key_label = QLabel("API Key")
        key_row = QHBoxLayout()
        self._actual_api_key = self.config.api_key
        self._key_origin = self._api_origin()
        self.api_key_input = QLineEdit()
        self._key_visible = False
        self._update_api_key_display()
        self.api_key_input.setPlaceholderText("sk-...")
        self.api_key_input.textChanged.connect(self._on_api_key_changed)
        # Style to ensure asterisks show clearly
        self.api_key_input.setStyleSheet("""
            QLineEdit {
                background-color: rgba(255, 255, 255, 0.1);
                border: 1px solid #4a3070;
                border-radius: 4px;
                color: #fff;
                padding: 6px;
                font-size: 12px;
                font-family: monospace;
            }
        """)
        # Eye icon button for show/hide
        self.key_visible_btn = QPushButton()
        self.key_visible_btn.setIcon(get_eye_icon(16, "#888888"))
        self.key_visible_btn.setFixedSize(28, 28)
        self.key_visible_btn.setToolTip("Show/hide API key")
        self.key_visible_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 0.1);
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: rgba(132, 204, 22, 0.2);
                border-color: rgba(132, 204, 22, 0.3);
            }
        """)
        self.key_visible_btn.clicked.connect(self._toggle_key_visibility)
        # Copy icon button
        self.key_copy_btn = QPushButton()
        self.key_copy_btn.setIcon(get_copy_icon(16, "#888888"))
        self.key_copy_btn.setFixedSize(28, 28)
        self.key_copy_btn.setToolTip("Copy to clipboard")
        self.key_copy_btn.setStyleSheet("""
            QPushButton {
                background-color: rgba(255, 255, 255, 0.1);
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: rgba(132, 204, 22, 0.2);
                border-color: rgba(132, 204, 22, 0.3);
            }
        """)
        self.key_copy_btn.clicked.connect(
            lambda: self._copy_to_clipboard(self._actual_api_key, self.key_copy_btn)
        )
        key_row.addWidget(self.api_key_input)
        key_row.addWidget(self.key_visible_btn)
        key_row.addWidget(self.key_copy_btn)
        settings_layout.addWidget(key_label)
        settings_layout.addLayout(key_row)

        model_header = QHBoxLayout()
        model_header.addWidget(QLabel("Model"))
        self.test_result = QLabel()
        self.test_result.setTextFormat(Qt.TextFormat.PlainText)
        model_header.addWidget(self.test_result, 1, Qt.AlignmentFlag.AlignRight)
        settings_layout.addLayout(model_header)

        model_row = QHBoxLayout()
        self.model_input = QLineEdit(self.config.api_model)
        self.model_input.setPlaceholderText("whisper-1")
        model_row.addWidget(self.model_input)
        self.test_btn = QPushButton("Test")
        self.test_btn.setToolTip(
            "Test the selected offline model with a bundled sample."
            if not self.config.uses_remote_api()
            else "Send a short synthetic speech sample using these settings. "
            "Does not record your microphone or save changes."
        )
        self.test_btn.setStyleSheet("""
            QPushButton {
                color: #a3e635;
                background-color: rgba(132, 204, 22, 0.1);
                border: 1px solid rgba(132, 204, 22, 0.4);
                border-radius: 4px;
                padding: 6px 16px;
                font-size: 11px;
                font-weight: bold;
            }
            QPushButton:hover { background-color: rgba(132, 204, 22, 0.2); }
            QPushButton:disabled { color: #aaa; }
        """)
        self.test_btn.clicked.connect(self._test_api)
        self.api_test_finished.connect(self._show_api_test_result)
        for field in (self.api_url_input, self.api_key_input, self.model_input):
            field.textChanged.connect(self._clear_api_test)
        model_row.addWidget(self.test_btn)
        settings_layout.addLayout(model_row)

        # Microphone selection
        mic_label = QLabel("Microphone")
        self.mic_combo = QComboBox()
        self.mic_combo.setStyleSheet("""
            QComboBox {
                background-color: rgba(255, 255, 255, 0.1);
                border: 1px solid #4a3070;
                border-radius: 4px;
                color: #fff;
                padding: 6px;
                font-size: 11px;
            }
            QComboBox::drop-down {
                border: none;
            }
            QComboBox::down-arrow {
                image: none;
                border-left: 5px solid transparent;
                border-right: 5px solid transparent;
                border-top: 5px solid #888;
                margin-right: 8px;
            }
            QComboBox QAbstractItemView {
                background-color: #1a1033;
                border: 1px solid #4a3070;
                color: #fff;
                selection-background-color: rgba(132, 204, 22, 0.3);
            }
        """)
        self._populate_mic_dropdown()
        settings_layout.addWidget(mic_label)
        settings_layout.addWidget(self.mic_combo)

        # This adjusts the orb only, leaving recorded samples unchanged.
        # 0-200% range, with 100% (1.0x) in the middle
        gain_row = QHBoxLayout()
        self.gain_label = QLabel("Orb sensitivity")
        self.gain_value_label = QLabel("100%")
        self.gain_value_label.setStyleSheet("color: #84cc16; font-weight: bold;")
        gain_row.addWidget(self.gain_label)
        gain_row.addStretch()
        gain_row.addWidget(self.gain_value_label)
        self.sensitivity_slider = QSlider(Qt.Orientation.Horizontal)
        self.sensitivity_slider.setRange(0, 200)
        self.sensitivity_slider.setValue(100)  # 100% = no gain adjustment
        self.sensitivity_slider.setSingleStep(20)  # Arrow keys move by 20%
        self.sensitivity_slider.setPageStep(20)  # Page up/down move by 20%
        self.sensitivity_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.sensitivity_slider.setTickInterval(20)  # Tick every 20% (20 units = 20%)
        self.sensitivity_slider.valueChanged.connect(self._on_sensitivity_changed)
        self._update_sensitivity_style()
        settings_layout.addLayout(gain_row)
        settings_layout.addWidget(self.sensitivity_slider)

        # Tick marks below slider (visual notches at 20% intervals)
        tick_marks = TickMarksWidget(num_ticks=11)  # 0%, 20%, 40%... 200%
        settings_layout.addWidget(tick_marks)

        # History section
        history_label = QLabel("Recent Clips")
        settings_layout.addWidget(history_label)

        self.history_list = QListWidget()
        self.history_list.setMinimumHeight(120)
        self.history_list.setMaximumHeight(320)  # ~10 items at 32px each
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.history_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.history_list.setStyleSheet("""
            QListWidget {
                background-color: rgba(255, 255, 255, 0.05);
                border: 1px solid #4a3070;
                border-radius: 4px;
                color: #ccc;
                font-size: 11px;
            }
            QListWidget::item {
                padding: 2px;
                border-bottom: 1px solid rgba(255, 255, 255, 0.1);
            }
            QListWidget::item:hover {
                background-color: rgba(132, 204, 22, 0.1);
            }
        """)
        self._refresh_history()
        settings_layout.addWidget(self.history_list)

        # Claude integration status
        claude_row = QHBoxLayout()
        claude_row.setSpacing(8)
        claude_label = QLabel("Claude Code")
        claude_label.setStyleSheet("color: #888; font-size: 11px;")
        self.claude_status = QLabel()
        self.claude_status.setStyleSheet("font-size: 11px;")
        self._update_claude_status()
        claude_row.addWidget(claude_label)
        claude_row.addWidget(self.claude_status)
        claude_row.addStretch()
        settings_layout.addLayout(claude_row)

        # Save button - at the bottom, vibrant green
        self.save_btn = QPushButton("Save Settings")
        self.save_btn.setStyleSheet("""
            QPushButton {
                background-color: #84cc16;
                color: #000;
                border: none;
                border-radius: 4px;
                font-size: 11px;
                font-weight: bold;
                padding: 8px 16px;
            }
            QPushButton:hover {
                background-color: #9ae62a;
            }
        """)
        self.save_btn.clicked.connect(self._save_settings)
        settings_layout.addWidget(self.save_btn)

        self.settings_panel.hide()  # Hidden by default
        layout.addWidget(self.settings_panel)

        # Main layout
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.addWidget(container)

        # Overlay the window controls without taking space from the orb.
        def window_button(label, icon, right_offset):
            button = QPushButton(container)
            button.setFixedSize(24, 24)
            button.setToolTip(label)
            button.setAccessibleName(label)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            button.setStyleSheet("background: transparent; border: none;")
            button.setIcon(icon(16, "#b4a9c8"))
            button.enterEvent = lambda event: button.setIcon(icon(16, "#84cc16"))
            button.leaveEvent = lambda event: button.setIcon(icon(16, "#b4a9c8"))
            button.move(self.config.window_width - right_offset, 6)
            button.raise_()
            return button

        self.minimize_btn = window_button("Minimize to tray", get_minimize_icon, 58)
        self.minimize_btn.clicked.connect(self.hide)
        self.close_btn = window_button("Close", get_close_icon, 30)
        self.close_btn.clicked.connect(self._close_window)

        # Version label - overlaid in top-left corner (not in layout)
        self.version_label = QLabel(f"v{__version__}", container)
        self.version_label.setStyleSheet("""
            color: #666;
            font-size: 10px;
        """)
        self.version_label.move(12, 8)

        # Size
        self.setFixedSize(self.config.window_width, self.config.window_height)

    def update_icon(self, recording: bool) -> None:
        """Update window icon based on recording state."""
        self.setWindowIcon(get_tray_icon(128, recording=recording))

    def keyPressEvent(self, event) -> None:
        """Handle key presses - ESC cancels recording."""
        if event.key() == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
        else:
            super().keyPressEvent(event)

    def set_status(self, text: str, animate: bool = False) -> None:
        """Update status label."""
        self._base_status = text
        self._status_dots = 0
        self.status_label.setText(text)
        if animate:
            self._status_timer.start()
        else:
            self._status_timer.stop()

    def _animate_status(self) -> None:
        """Animate the status text with dots."""
        self._status_dots = (self._status_dots + 1) % 4
        dots = "." * self._status_dots
        self.status_label.setText(f"{self._base_status}{dots}")

    def _toggle_settings(self) -> None:
        """Toggle settings panel visibility."""
        if self.settings_panel.isVisible():
            self.settings_panel.hide()
            self.settings_btn.setIcon(get_chevron_down_icon(20, "#84cc16"))
            # Shrink window
            self.setFixedSize(self.config.window_width, self.config.window_height)
            # Restore no-focus behavior for recording
            self.setWindowFlags(self._base_window_flags | Qt.WindowType.WindowDoesNotAcceptFocus)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.show()  # setWindowFlags hides the window, so re-show it
        else:
            self.settings_panel.show()
            self.settings_btn.setIcon(get_chevron_up_icon(20, "#84cc16"))
            # Expand window - make it tall enough for all settings + taller history
            self.setFixedSize(self.config.window_width, self.config.window_height + 520)
            self._update_claude_status()
            # Allow focus so user can edit settings
            self.setWindowFlags(self._base_window_flags)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.show()  # setWindowFlags hides the window, so re-show it
            self.activateWindow()  # Bring to front and activate

    def _update_api_key_display(self) -> None:
        """Update the API key display based on visibility."""
        # Block signals to prevent textChanged from firing
        self.api_key_input.blockSignals(True)
        if self._key_visible:
            self.api_key_input.setText(self._actual_api_key)
            self.api_key_input.setReadOnly(False)
        else:
            # Show asterisks for each character (use bullet character for better display)
            mask = "●" * len(self._actual_api_key) if self._actual_api_key else ""
            self.api_key_input.setText(mask)
            self.api_key_input.setReadOnly(True)  # Can't edit while hidden
        self.api_key_input.blockSignals(False)

    def _on_api_key_changed(self, text: str) -> None:
        """Handle API key text changes."""
        if self._key_visible:
            # A whitespace-only edit must not authorize the same credential
            # for a different server.
            if self._actual_api_key.strip() != text.strip():
                self._key_origin = self._api_origin()
            self._actual_api_key = text

    def _toggle_key_visibility(self) -> None:
        """Toggle API key visibility."""
        self._key_visible = not self._key_visible
        self._update_api_key_display()
        if self._key_visible:
            self.key_visible_btn.setIcon(get_eye_off_icon(16, "#888888"))
        else:
            self.key_visible_btn.setIcon(get_eye_icon(16, "#888888"))

    def _copy_to_clipboard(self, text: str, button: QPushButton = None) -> None:
        """Copy text to clipboard and show feedback on button."""
        clipboard = QApplication.clipboard()
        clipboard.setText(text)

        # Show "Copied" feedback on button if provided
        if button:
            original_icon = button.icon()
            button.setIcon(get_check_icon(16, "#84cc16"))
            QTimer.singleShot(1500, lambda: button.setIcon(original_icon))

    def _on_sensitivity_changed(self, value: int) -> None:
        """Handle gain slider change - update in real-time with 20% snapping."""
        # Snap to nearest 20% increment
        snapped = round(value / 20) * 20
        if snapped != value:
            self.sensitivity_slider.blockSignals(True)
            self.sensitivity_slider.setValue(snapped)
            self.sensitivity_slider.blockSignals(False)
            value = snapped

        self.waveform.sensitivity = value
        self.gain_value_label.setText(f"{value}%")

    def _update_sensitivity_style(self) -> None:
        self.sensitivity_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                background: #333;
                height: 8px;
                border-radius: 4px;
            }
            QSlider::handle:horizontal {
                background: #fff;
                width: 16px;
                height: 16px;
                margin: -5px 0;
                border-radius: 8px;
                border: 2px solid #84cc16;
            }
            QSlider::sub-page:horizontal {
                background: #84cc16;
                border-radius: 4px;
            }
            QSlider::add-page:horizontal {
                background: transparent;
            }
            QSlider {
                height: 24px;
            }
        """)

    def _populate_mic_dropdown(self) -> None:
        """Populate the microphone dropdown with available devices."""
        import sys

        from .recorder import get_pipewire_sources

        self.mic_combo.clear()
        self.mic_combo.addItem("System Default", None)

        # Get input devices - use PipeWire on Linux, PyAudio elsewhere
        if sys.platform.startswith("linux"):
            pw_sources = get_pipewire_sources()
            if pw_sources:
                for src in pw_sources:
                    idx = src["id"]  # PipeWire source ID
                    name = src["description"]
                    display = f"{name} (48000Hz)"
                    self.mic_combo.addItem(display, idx)
                return

        # Fallback to PyAudio device enumeration
        import pyaudio

        try:
            audio = pyaudio.PyAudio()
            for i in range(audio.get_device_count()):
                try:
                    info = audio.get_device_info_by_index(i)
                    if info["maxInputChannels"] > 0 and info["maxOutputChannels"] == 0:
                        name = info["name"]
                        rate = int(info["defaultSampleRate"])
                        self.mic_combo.addItem(f"{name} ({rate}Hz)", i)
                except Exception:
                    pass
            audio.terminate()
        except Exception as e:
            print(f"Could not enumerate audio devices: {e}")

        # Select the saved device
        if self.config.input_device_index is not None:
            for i in range(self.mic_combo.count()):
                if self.mic_combo.itemData(i) == self.config.input_device_index:
                    self.mic_combo.setCurrentIndex(i)
                    break

    def _api_origin(self) -> tuple[str, str, int | None] | None:
        try:
            url = httpx.URL(self.api_url_input.text().strip())
        except httpx.InvalidURL:
            return None
        if url.scheme not in ("http", "https") or not url.host:
            return None
        return url.scheme, url.host, url.port

    def _apply_api_settings(self, config: Config) -> bool:
        origin = self._api_origin()
        if not origin or (self._actual_api_key and origin != self._key_origin):
            self.test_result.setStyleSheet("color: #fca5a5;")
            self.test_result.setText(
                "Enter a full HTTP or HTTPS API URL"
                if not origin
                else "Server changed. Clear the API key, then re-enter it if needed."
            )
            return False
        config.api_url = self.api_url_input.text().strip()
        config.api_key = self._actual_api_key.strip()
        config.api_model = self.model_input.text().strip() or Config.api_model
        return True

    def _clear_api_test(self) -> None:
        self._test_current = False
        self.test_result.clear()

    def _test_api(self) -> None:
        """Test the draft settings independently of recording and auto-typing."""
        config = replace(self.config, language="en")
        if config.uses_remote_api() and not self._apply_api_settings(config):
            return
        self._test_current = True
        self.test_btn.setEnabled(False)
        self.test_btn.setText("Testing…")
        self.test_result.setStyleSheet("color: #ccc;")
        self.test_result.setText(
            "Transcribing sample…" if config.uses_remote_api() else "Testing offline model…"
        )

        def run_test():
            try:
                # Synthesized with Flite (slt voice): "Testing one, two, three."
                sample = files("turbo_whisper").joinpath("test-phrase.wav").read_bytes()
                text = WhisperClient(config).transcribe_sync(sample)
                if not text:
                    raise WhisperAPIError("The server returned an empty transcript")
            except WhisperAPIError as e:
                self.api_test_finished.emit(False, str(e))
            except Exception:
                self.api_test_finished.emit(False, "Could not run the transcription test")
            else:
                self.api_test_finished.emit(
                    True,
                    (
                        "Sample transcribed successfully"
                        if config.uses_remote_api()
                        else "Offline sample transcribed successfully"
                    ),
                )

        threading.Thread(target=run_test, daemon=True).start()

    def _show_api_test_result(self, success: bool, message: str) -> None:
        self.test_btn.setEnabled(True)
        self.test_btn.setText("Test")
        # Ignore a reply for settings that were edited while the request was in flight.
        if self._test_current:
            color = "#a3e635" if success else "#fca5a5"
            self.test_result.setStyleSheet(f"color: {color};")
            self.test_result.setText(message)

    def _save_settings(self) -> None:
        """Save settings to config."""
        if not self._apply_api_settings(self.config):
            return
        # Save selected microphone
        self.config.input_device_index = self.mic_combo.currentData()
        self.config.input_device_name = self.mic_combo.currentText()
        self.config.save()
        # Brief confirmation
        self.save_btn.setText("✓ Saved!")
        QTimer.singleShot(1500, lambda: self.save_btn.setText("Save Settings"))

    def _update_claude_status(self) -> None:
        """Update the Claude integration status indicator."""
        if not self.config.claude_integration:
            self.claude_status.setText("Disabled")
            self.claude_status.setStyleSheet("color: #666; font-size: 11px;")
            return

        # Check integration server status - simple Ready/Busy display
        try:
            import json
            import urllib.request

            req = urllib.request.Request(
                f"http://127.0.0.1:{self.config.claude_integration_port}/status",
                method="GET",
            )
            with urllib.request.urlopen(req, timeout=0.5) as resp:
                data = json.loads(resp.read().decode())
                age = data.get("last_signal_age", 999)
                # Ready if signal within last 30 seconds (matches typing logic)
                if age < 30:
                    self.claude_status.setText("Ready")
                    self.claude_status.setStyleSheet("color: #84cc16; font-size: 11px;")
                else:
                    self.claude_status.setText("Busy")
                    self.claude_status.setStyleSheet("color: #f59e0b; font-size: 11px;")
        except Exception:
            self.claude_status.setText("Server error")
            self.claude_status.setStyleSheet("color: #f59e0b; font-size: 11px;")

    def _refresh_history(self) -> None:
        """Refresh the history list from config."""
        self.history_list.clear()
        for index, entry in enumerate([*self.unsaved_clips, *self.config.history]):
            # Handle both old (string) and new (dict) formats
            if isinstance(entry, dict):
                text = entry.get("text", "")
                timestamp = entry.get("timestamp", "")
                audio_file = entry.get("audio_file", "")
            else:
                text = entry
                timestamp = ""
                audio_file = ""

            # Format timestamp for display (date and time)
            time_str = "Unsaved  " if index < len(self.unsaved_clips) else ""
            if timestamp:
                try:
                    dt = datetime.fromisoformat(timestamp)
                    time_str = dt.strftime("%b %d %H:%M") + " "  # "Dec 30 14:35"
                except ValueError:
                    pass

            # Create custom widget for this entry
            widget = QWidget()
            layout = QHBoxLayout(widget)
            layout.setContentsMargins(4, 2, 4, 2)
            layout.setSpacing(4)

            # Text label (truncated)
            display = text[:40] + "..." if len(text) > 40 else text
            display = f"{time_str}{display}"
            label = QLabel(display)
            label.setStyleSheet("color: #ccc; font-size: 11px;")
            label.setToolTip(text)  # Full text on hover
            layout.addWidget(label, stretch=1)

            # Copy button
            copy_btn = QPushButton()
            copy_btn.setIcon(get_copy_icon(14, "#888"))
            copy_btn.setFixedSize(24, 24)
            copy_btn.setToolTip("Copy to clipboard")
            copy_btn.setStyleSheet("""
                QPushButton {
                    background: transparent;
                    border: none;
                    border-radius: 4px;
                }
                QPushButton:hover {
                    background: rgba(132, 204, 22, 0.2);
                }
            """)
            copy_btn.clicked.connect(lambda checked, t=text: self._copy_history_item(t))
            layout.addWidget(copy_btn)

            # Play button (only if audio file exists)
            if audio_file:
                play_btn = QPushButton()
                play_btn.setIcon(get_play_icon(14, "#888"))
                play_btn.setFixedSize(24, 24)
                play_btn.setToolTip("Play recording")
                play_btn.setStyleSheet("""
                    QPushButton {
                        background: transparent;
                        border: none;
                        border-radius: 4px;
                    }
                    QPushButton:hover {
                        background: rgba(132, 204, 22, 0.2);
                    }
                """)
                play_btn.clicked.connect(
                    lambda checked, f=audio_file, b=play_btn: self._play_audio(f, b)
                )
                layout.addWidget(play_btn)

            # Add item to list
            item = QListWidgetItem()
            item.setSizeHint(widget.sizeHint())
            self.history_list.addItem(item)
            self.history_list.setItemWidget(item, widget)

    def _copy_history_item(self, text: str) -> None:
        """Copy a history item to clipboard."""
        self._copy_to_clipboard(text)
        # Show brief status update
        self.set_status("Copied!")

    def _play_audio(self, filename: str, button: QPushButton) -> None:
        """Play or stop an audio recording."""
        from PyQt6.QtCore import QUrl
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

        # If already playing this file, stop it
        if hasattr(self, "_playing_button") and self._playing_button == button:
            self._media_player.stop()
            button.setIcon(get_play_icon(14, "#888"))
            button.setToolTip("Play recording")
            self._playing_button = None
            return

        audio_path = self.config.get_recordings_dir() / filename
        if not audio_path.exists():
            self.set_status("Audio file not found")
            return

        # Create or reuse media player
        if not hasattr(self, "_media_player"):
            self._media_player = QMediaPlayer()
            self._audio_output = QAudioOutput()
            self._media_player.setAudioOutput(self._audio_output)
            # Connect to playback state changes
            self._media_player.playbackStateChanged.connect(self._on_playback_state_changed)

        # Stop any current playback and reset previous button
        if hasattr(self, "_playing_button") and self._playing_button:
            self._playing_button.setIcon(get_play_icon(14, "#888"))
            self._playing_button.setToolTip("Play recording")
        self._media_player.stop()

        # Update button to stop icon
        button.setIcon(get_stop_icon(14, "#888"))
        button.setToolTip("Stop playback")
        self._playing_button = button

        # Play the file
        self._media_player.setSource(QUrl.fromLocalFile(str(audio_path)))
        self._audio_output.setVolume(1.0)
        self._media_player.play()

    def _on_playback_state_changed(self, state) -> None:
        """Handle media player state changes."""
        from PyQt6.QtMultimedia import QMediaPlayer

        if state == QMediaPlayer.PlaybackState.StoppedState:
            # Reset button icon when playback stops
            if hasattr(self, "_playing_button") and self._playing_button:
                self._playing_button.setIcon(get_play_icon(14, "#888"))
                self._playing_button.setToolTip("Play recording")
                self._playing_button = None

    def hideEvent(self, event) -> None:
        self._claude_status_timer.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self.settings_panel.isHidden():
            self._claude_status_timer.start()

    def _close_window(self) -> None:
        """Close the window (emits cancel if recording)."""
        self.cancel_requested.emit()
        self.hide()

    def center_on_screen(self) -> None:
        """Center window on the screen."""
        screen = QApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        y = int(screen.height() * 0.3)  # Upper third of screen
        self.move(x, y)

    def mousePressEvent(self, event) -> None:
        """Handle mouse press for dragging."""
        if event.button() == Qt.MouseButton.LeftButton:
            # Use startSystemMove for Wayland compatibility
            if hasattr(self.windowHandle(), "startSystemMove"):
                self.windowHandle().startSystemMove()
            else:
                # Fallback for X11
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        """Handle mouse move for dragging (X11 fallback)."""
        if event.buttons() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        """Handle mouse release."""
        self._drag_pos = None


class TurboWhisper:
    """Main application class."""

    def __init__(self):
        self.config = Config.load()
        # Native Wayland can activate a fullscreen overlay despite the no-focus
        # flag. Prefer a small, precisely positioned XWayland window if available.
        if is_wayland() and os.getenv("DISPLAY"):
            os.environ.setdefault("QT_QPA_PLATFORM", "xcb;wayland")
        self.app = QApplication(sys.argv)
        self.app.setDesktopFileName("turbo-whisper")
        self.app.setQuitOnLastWindowClosed(False)
        self.app.setWindowIcon(get_tray_icon(128, recording=False))  # Orange when idle

        # Components
        self.recorder = AudioRecorder(self.config)
        self.client = WhisperClient(self.config)
        self.typer = Typer(
            typing_delay_ms=self.config.typing_delay_ms,
            paste_hotkey=self.config.options.x11_paste_hotkey,
        )
        self.signals = SignalBridge()
        self.window_detector = WindowDetector()
        self._recording_token = 0
        self.signals.focused_window_detected.connect(self._on_focused_window_detected)

        # UI
        self.window = RecordingWindow(self.config)
        self.orb = DictationOrb()
        self._setup_tray()

        # State
        self.is_recording = False
        self._held_recording = False
        self._live = None
        self._processing = False
        self._queue = SerialWorker() if self.config.options.rapid_recordings is True else None
        self._pending = 0
        self._batch_size = 0
        self._overlap = False

        # Connect signals
        self.signals.toggle_recording.connect(self._toggle_hotkey)
        self.signals.transcription_complete.connect(self._on_transcription_complete)
        self.signals.transcription_error.connect(self._on_transcription_error)
        self.signals.show_status.connect(self.window.set_status)
        self.window.cancel_requested.connect(self._cancel_recording)

        self.hotkey_manager = None
        self.hold = HoldShortcut()
        self.hold.started.connect(self._start_hold)
        self.hold.released.connect(self._release_hold)
        self.hold.cancelled.connect(self._cancel_hold)
        self.window.shortcut_changed.connect(self._choose_shortcut)

        # Integration server for Claude Code
        self.integration_server = None
        if self.config.claude_integration:
            from .integration_server import IntegrationServer

            self.integration_server = IntegrationServer(self.config.claude_integration_port)
            if not self.integration_server.start():
                self.integration_server = None

    def _setup_tray(self) -> None:
        """Set up system tray icon."""
        self.tray = QSystemTrayIcon(self.app)

        # Create simple icon (will use default if no icon available)
        self.tray.setIcon(get_tray_icon(64, recording=False))  # Orange when idle

        # Context menu
        menu = QMenu()

        show_action = QAction("Show Window", menu)
        show_action.triggered.connect(self._show_window)
        menu.addAction(show_action)

        self.toggle_action = QAction("Start Recording", menu)
        self.toggle_action.triggered.connect(self._toggle_recording)
        menu.addAction(self.toggle_action)
        self.cancel_action = QAction("Cancel Recording", menu)
        self.cancel_action.triggered.connect(self._cancel_recording)
        self.cancel_action.setVisible(False)
        menu.addAction(self.cancel_action)

        menu.addSeparator()

        settings_action = QAction("Settings...", menu)
        settings_action.triggered.connect(self._show_settings)
        menu.addAction(settings_action)

        menu.addSeparator()

        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(self._quit)
        menu.addAction(quit_action)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """Handle tray icon clicks."""
        # Trigger = left click, DoubleClick = double click
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._show_window()

    def _update_icons(self, recording: bool) -> None:
        """Update all icons based on recording state."""
        self.tray.setIcon(get_tray_icon(64, recording=recording))
        if not recording and self.config.options.show_focused_window is True:
            self.tray.setToolTip("Turbo Whisper — " + self._shortcut_hint())
        self.window.update_icon(recording=recording)

    def _show_window(self) -> None:
        """Show the window without starting recording (doesn't steal focus)."""
        if self.is_recording or self._processing:
            return
        self.window.waveform.set_recording(False)
        self._update_icons(recording=False)
        self.window.set_status("Ready", animate=False)
        self.window.center_on_screen()
        self.window.show()
        self.window.raise_()
        # Note: Don't call activateWindow() - keeps focus in user's original app

    def _show_settings(self) -> None:
        """Show the window with settings panel expanded (takes focus for editing)."""
        if self.is_recording or self._processing:
            return
        self._show_window()
        # Expand settings if not already visible
        if not self.window.settings_panel.isVisible():
            self.window._toggle_settings()
        # Take focus so user can edit settings fields
        self.window.activateWindow()

    def _choose_shortcut(self, choice: str) -> None:
        """Activate one shortcut, without saving any draft API settings."""
        key = choice.removeprefix("hold:") if choice.startswith("hold:") else ""
        combo = self.config.hotkey if key else choice.split("+")
        if self.hotkey_manager:
            self.hotkey_manager.stop()
        self.hotkey_manager = None
        self.hold.stop()
        if key and not self.hold.configure(key, combo):
            self.tray.showMessage(
                "Turbo Whisper",
                "Hold unavailable. Check keyboard access. Using the start / stop shortcut.",
                QSystemTrayIcon.MessageIcon.Warning,
            )
            key = ""
            picker = self.window.shortcut_combo
            picker.setCurrentIndex(picker.findData("+".join(combo)))
        if not key:
            if (
                self.config.options.wayland_evdev is True
                and sys.platform.startswith("linux")
                and is_wayland()
            ):
                try:
                    self.hotkey_manager = EvdevHotkeyManager(
                        combo, self.signals.toggle_recording.emit
                    )
                except (ImportError, OSError, ValueError):
                    pass  # Try the regular toggle backend without changing device permissions.
            try:
                if self.hotkey_manager is None:
                    self.hotkey_manager = create_hotkey_manager(
                        combo,
                        self.signals.toggle_recording.emit,
                        x11_grab=self.config.options.x11_grab,
                    )
                if self.hotkey_manager:
                    self.hotkey_manager.start()
            except (ValueError, ImportError, OSError):
                self.hotkey_manager = None
            if self.hotkey_manager is None:
                self.tray.showMessage(
                    "Turbo Whisper",
                    "Shortcut unavailable. Choose another or use the tray.",
                    QSystemTrayIcon.MessageIcon.Warning,
                )
            if combo != self.config.hotkey:
                self.config.hotkey = combo
                picker = self.window.shortcut_combo
                picker.setItemText(picker.findData("hold:combo"), "Hold " + "+".join(combo).title())
                self.config.save()
        self.window.shortcuts.setValue("hold_key", key)
        self.window.shortcuts.sync()
        self.tray.setToolTip("Turbo Whisper — " + self._shortcut_hint())

    def _toggle_hotkey(self) -> None:
        if not self.hold.key:
            self._toggle_recording()

    def _shortcut_hint(self) -> str:
        hotkey = "+".join(k.title() for k in self.config.hotkey)
        if self.hold.key:
            label = HOLD_KEYS.get(self.hold.key, hotkey)
            return f"Hold {label} to talk, release to transcribe"
        return f"Press {hotkey} to start or stop recording"

    def _start_hold(self) -> None:
        if not self.is_recording and (not self._processing or self._queue):
            self._held_recording = True
            self._start_recording()

    def _release_hold(self) -> None:
        if self._held_recording:
            self._stop_recording()

    def _cancel_hold(self) -> None:
        if self._held_recording:
            self._cancel_recording()

    def _toggle_recording(self) -> None:
        """Toggle recording state."""
        if self.is_recording:
            self._stop_recording()
        else:
            self._start_recording()

    def _start_recording(self) -> None:
        """Start recording audio."""
        if self.is_recording or (self._processing and not self._queue):
            return
        if self._queue and self._pending >= 20:
            self._held_recording = False
            self.tray.showMessage("Turbo Whisper", "20 clips pending. Wait for a result.")
            return

        # Overlapping clips have no safe automatic typing destination. Reserve
        # room for the entire batch, including results already delivered.
        if self._processing and self._batch_size >= self.config.history_max:
            self._held_recording = False
            self.tray.showMessage(
                "Turbo Whisper", "Recent Clips cannot hold another clip. Wait for this batch."
            )
            return

        if self.window.settings_panel.isVisible():
            self.window._toggle_settings()
        self.window.hide()
        levels = self.orb.waveform.levels
        levels.clear()
        self._live = None
        self.recorder.frame_callback = None
        if self.config.options.live_transcription is True:
            try:
                if self.config.options.transcription_backend != "local":
                    raise WhisperAPIError(
                        "Live transcription requires the local faster-whisper backend. "
                        "Check transcription_backend in options.json."
                    )
                self._live = LiveRecording(self.client, self.config)
            except (WhisperAPIError, RuntimeError) as error:
                self._held_recording = False
                self.tray.showMessage(
                    "Turbo Whisper", str(error), QSystemTrayIcon.MessageIcon.Warning
                )
                return
            self.recorder.frame_callback = self._live.feed
        try:
            self.recorder.start(level_callback=levels.append)
        except (OSError, ValueError, RuntimeError) as error:
            self.recorder.frame_callback = None
            if self._live:
                self._live.cancel()
                self._live = None
            self._held_recording = False
            self.tray.showMessage(
                "Turbo Whisper",
                f"Microphone unavailable: {error}",
                QSystemTrayIcon.MessageIcon.Warning,
            )
            return
        # Once capture overlaps another clip, no delayed result owns focus.
        if self._processing:
            self._overlap = True
            self._batch_size += 1
        else:
            self._batch_size = 1
        self.is_recording = True
        self.toggle_action.setText("Stop Recording")
        self.cancel_action.setVisible(True)
        self._update_icons(recording=True)
        self.orb.listen(self.window.waveform.sensitivity)

        if self.config.options.show_focused_window is True:
            self._recording_token += 1
            threading.Thread(
                target=self._detect_focused_window,
                args=(self._recording_token,),
                daemon=True,
            ).start()

    def _detect_focused_window(self, token: int) -> None:
        """Background worker: detect and report focused window name."""
        try:
            name = self.window_detector.get_focused_window_name()
        except Exception as e:
            print(f"Window detection failed: {e}")
            return
        if name:
            self.signals.focused_window_detected.emit(name, token)

    def _on_focused_window_detected(self, name: str, token: int) -> None:
        """Show which app will receive dictation if still recording current session."""
        if self.is_recording and token == self._recording_token:
            self.tray.setToolTip(f"Turbo Whisper — Recording started in {name}")

    def _cancel_recording(self) -> None:
        """Cancel recording without transcribing."""
        if not self.is_recording:
            return

        self.is_recording = False
        self._held_recording = False
        self.cancel_action.setVisible(False)
        self.toggle_action.setText("Start Recording")
        self._update_icons(recording=False)

        self.recorder.frame_callback = None
        if self._live:
            self._live.cancel()
            self._live = None
        # Stop recording and discard audio
        try:
            self.recorder.stop()
        except Exception:
            self.tray.showMessage("Turbo Whisper", "Microphone disconnected while cancelling.")
        self._batch_size -= 1
        if not self._pending:
            self._overlap = False
            self.orb.hide()
        else:
            self.orb.waveform.set_recording(False)

        self.tray.showMessage(
            "Turbo Whisper",
            "Recording cancelled",
            QSystemTrayIcon.MessageIcon.Information,
            1500,
        )

    def _stop_recording(self) -> None:
        """Stop recording and transcribe."""
        if not self.is_recording:
            return

        self.is_recording = False
        self._held_recording = False
        self._processing = True
        self._pending += 1
        self.cancel_action.setVisible(False)
        self.toggle_action.setEnabled(bool(self._queue))
        self.toggle_action.setText("Start Recording")
        self._update_icons(recording=False)

        # Update UI
        self.orb.waveform.set_recording(False)

        live, self._live = self._live, None
        # Stop recording and get audio
        try:
            audio_data = self.recorder.stop()
        except Exception:
            if live:
                live.cancel()
            self._on_transcription_error("Recording interrupted. Check your microphone and retry.")
            return
        finally:
            self.recorder.frame_callback = None
        if self.recorder.overflows:
            self.tray.showMessage(
                "Turbo Whisper",
                "Some audio was dropped. Check the transcript for missing words.",
                QSystemTrayIcon.MessageIcon.Warning,
            )

        # Keep each recording with its own request. Only persist clips with text.
        store_recording = self.config.store_recordings and self.config.history_max > 0
        recorded_at = datetime.now().strftime("%Y-%m-%d_%H%M%S_%f")

        def transcribe():
            text = live.result(audio_data) if live else self.client.transcribe_sync(audio_data)
            audio_filename = None
            if text and text.strip() and store_recording and audio_data:
                try:
                    path = self.config.get_recordings_dir() / f"{recorded_at}.wav"
                    # AudioRecorder.stop() already returns a complete WAV.
                    path.write_bytes(audio_data)
                    audio_filename = path.name
                except OSError as e:
                    print(f"Warning: Could not save audio: {e}")
            self.signals.transcription_complete.emit(text, audio_filename)

        def run():
            try:
                transcribe()
            except WhisperAPIError as e:
                self.signals.transcription_error.emit(str(e))
            except Exception:
                self.signals.transcription_error.emit("Transcription failed. Please retry.")

        try:
            if self._queue:
                self._queue.submit(run)
            else:
                threading.Thread(target=run, daemon=True).start()
        except RuntimeError:
            if live:
                live.cancel()
            self._on_transcription_error("Could not start transcription. Please retry.")

    def _is_claude_running(self) -> bool:
        """Check if Claude Code process is running."""
        try:
            result = subprocess.run(
                ["pgrep", "-x", "claude"],
                capture_output=True,
                timeout=1,
            )
            return result.returncode == 0
        except (subprocess.TimeoutExpired, FileNotFoundError):
            return False

    def _wait_for_claude_ready(self) -> bool:
        """Wait for Claude to signal ready, with timeout.

        Returns True if ready signal received or Claude not running.
        Returns False if timed out waiting.
        """
        if not self.config.claude_integration or not self.integration_server:
            return True

        # Only wait if Claude is actually running
        if not self._is_claude_running():
            return True

        from .integration_server import IntegrationServer

        # Accept signal from last 30 seconds (covers recording + transcription time)
        if IntegrationServer.is_ready(max_age=30.0):
            IntegrationServer.reset_ready()
            return True

        # Otherwise wait for a new signal
        timeout = self.config.claude_wait_timeout
        start = time.time()
        while (time.time() - start) < timeout:
            if IntegrationServer.is_ready(max_age=1.0):
                IntegrationServer.reset_ready()
                return True
            time.sleep(0.1)
        return False

    def _on_transcription_complete(self, text: str, audio_filename: str | None) -> None:
        """Handle completed transcription."""
        if (
            not self.is_recording
            and QApplication.platformName().startswith("wayland")
            and self.orb.isActiveWindow()
        ):
            # Some native Wayland compositors ignore WindowDoesNotAcceptFocus.
            self.orb.hide()
        try:
            self._deliver_text(text, audio_filename)
        finally:
            self._finish_processing()

    def _deliver_text(self, text: str, audio_filename: str | None) -> None:
        if text and text.strip():
            try:
                if self._overlap and self.config.history_max < 1:
                    raise OSError("History disabled")
                self.config.add_to_history(
                    text, audio_file=audio_filename, keep_duplicates=self._overlap
                )
            except OSError:
                if audio_filename:
                    try:
                        (self.config.get_recordings_dir() / audio_filename).unlink(missing_ok=True)
                    except OSError:
                        try:
                            self.config._queue_audio_cleanup(audio_filename)
                        except OSError:
                            pass  # The recording directory and profile may both be unavailable.
                if self.config.history_max > 0:
                    self.window.unsaved_clips.insert(0, text)
                    self.window._refresh_history()
                    message = (
                        "Could not save. Copy the unsaved text from Recent Clips before quitting."
                    )
                else:
                    message = "History disabled. This clip was not saved."
                self.tray.showMessage("Turbo Whisper", message, QSystemTrayIcon.MessageIcon.Warning)
                if self._overlap:
                    return
            else:
                self.window._refresh_history()
                if self._overlap:
                    self.tray.showMessage("Turbo Whisper", "Overlapping dictation in Recent Clips.")
                    return

            # Copy to clipboard
            allow_copy = self.config.copy_to_clipboard is True
            copied = allow_copy and self.typer.copy_to_clipboard(text)

            # Type into focused window (wait for Claude if running)
            if self.config.auto_paste:
                ready = self._wait_for_claude_ready()
                self.typer.paste_mode = allow_copy and self.config.options.x11_paste_mode is True
                if ready and self.typer.type_text(text):
                    return
                if copied or (allow_copy and ready and self.typer.copy_to_clipboard(text)):
                    self.tray.showMessage(
                        "Turbo Whisper",
                        (
                            "Copied to clipboard. Paste into your input."
                            if ready
                            else "Claude is busy. Copied to clipboard."
                        ),
                        QSystemTrayIcon.MessageIcon.Information,
                    )
                else:
                    self.tray.showMessage(
                        "Turbo Whisper",
                        (
                            "Could not enter text. Check Recent Clips."
                            if self.config.history_max > 0
                            else "Could not enter text. History is disabled."
                        ),
                        QSystemTrayIcon.MessageIcon.Warning,
                    )
            else:
                self.tray.showMessage(
                    "Turbo Whisper",
                    f"Transcribed: {text[:50]}..." if len(text) > 50 else f"Transcribed: {text}",
                    QSystemTrayIcon.MessageIcon.Information,
                    2000,
                )
        else:
            self._batch_size -= 1
            self.tray.showMessage(
                "Turbo Whisper",
                "No speech detected",
                QSystemTrayIcon.MessageIcon.Warning,
                2000,
            )

    def _finish_processing(self) -> None:
        self._pending = max(0, self._pending - 1)
        self._processing = self._pending > 0
        if not self.is_recording and not self._processing:
            self._overlap = False
            self.orb.hide()
        self.toggle_action.setEnabled(True)

    def _on_transcription_error(self, error: str) -> None:
        """Handle transcription error."""
        self._batch_size -= 1
        self._finish_processing()
        self.tray.showMessage(
            "Turbo Whisper - Error",
            error,
            QSystemTrayIcon.MessageIcon.Critical,
            3000,
        )

    def _quit(self) -> None:
        """Clean up and quit application."""
        self.hold.stop()
        if self.hotkey_manager:
            self.hotkey_manager.stop()
        if self.integration_server:
            self.integration_server.stop()
        self.recorder.frame_callback = None
        if self._live:
            self._live.cancel()
        if self._queue:
            self._queue.shutdown()
        self.recorder.cleanup()
        self.app.quit()

    def run(self) -> int:
        """Run the application."""
        self._choose_shortcut(self.window.shortcut_combo.currentData())
        self.tray.showMessage(
            "Turbo Whisper",
            self._shortcut_hint(),
            QSystemTrayIcon.MessageIcon.Information,
            3000,
        )

        return self.app.exec()


_lock_fd = None  # Global to keep lock file descriptor open


def ensure_single_instance():
    """Ensure only one instance of the app is running."""
    global _lock_fd

    if sys.platform == "win32":
        # Windows: use msvcrt.locking
        lock_path = os.path.join(tempfile.gettempdir(), "turbo-whisper.lock")
        try:
            # Open/create lock file (kept open to hold the lock)
            _lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
            # Try to acquire exclusive lock (non-blocking)
            msvcrt.locking(_lock_fd, msvcrt.LK_NBLCK, 1)
            # Write PID
            os.lseek(_lock_fd, 0, os.SEEK_SET)
            os.ftruncate(_lock_fd, 0)
            os.write(_lock_fd, str(os.getpid()).encode())
        except OSError:
            print("Turbo Whisper is already running.")
            sys.exit(0)
    else:
        # Unix: use fcntl.flock
        lock_path = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "turbo-whisper.lock")
        try:
            # Open with O_CREAT to create if doesn't exist (kept open to hold the lock)
            _lock_fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY, 0o644)
            # Try to acquire exclusive lock (non-blocking)
            fcntl.flock(_lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Write PID
            os.ftruncate(_lock_fd, 0)
            os.write(_lock_fd, str(os.getpid()).encode())
        except OSError:
            print("Turbo Whisper is already running.")
            sys.exit(0)


def main():
    """Application entry point."""
    ensure_single_instance()
    app = TurboWhisper()
    sys.exit(app.run())


if __name__ == "__main__":
    main()
