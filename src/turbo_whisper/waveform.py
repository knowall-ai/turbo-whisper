"""Waveform visualization widget - OpenAI/ElevenLabs style."""

import math
from collections import deque

from PyQt6.QtCore import QPointF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QCursor, QPainter, QPainterPath, QPen, QRadialGradient
from PyQt6.QtWidgets import QApplication, QWidget


class WaveformWidget(QWidget):
    """Organic blob-style audio visualization that responds to sound."""

    def __init__(self, parent=None, color="#84cc16", bg_color="#1a1a2e"):
        super().__init__(parent)
        self.recording_color = QColor(color)  # Green when recording
        self.idle_color = QColor("#f97316")  # Orange when idle
        self.base_color = self.idle_color  # Start with idle color
        self.bg_color = QColor(bg_color)

        # Audio state
        self.current_level = 0.0
        # Only the recorder appends. Keep recent peaks without building a UI backlog.
        self.levels: deque[float] = deque(maxlen=4)
        self.is_recording = False

        # Animation state
        self.phase = 0.0
        self.blob_points = 32  # Points around the blob (fewer = smoother curves)

        # Smooth animation timer
        self.animation_timer = QTimer(self)
        self.animation_timer.timeout.connect(self._animate)
        self.animation_timer.setInterval(16)  # ~60 FPS

        self.sensitivity = 100
        self.silence_threshold = 0.03
        self.setMinimumHeight(130)

    def set_recording(self, recording: bool) -> None:
        """Set recording state."""
        self.is_recording = recording
        self.base_color = self.recording_color if recording else self.idle_color
        self.current_level = 0.0
        self.phase = 0.0

        if self.isVisible():
            self.animation_timer.start()
        self.update()

    def showEvent(self, event):
        self.animation_timer.start()
        super().showEvent(event)

    def hideEvent(self, event):
        self.animation_timer.stop()
        super().hideEvent(event)

    def _animate(self) -> None:
        """Consume new levels on the paint clock, without replaying old samples."""
        if self.is_recording:
            peak = max((self.levels.popleft() for _ in range(len(self.levels))), default=0.0)
            # Map speech from -50 to -10 dBFS onto the full visual range.
            amplitude = peak * self.sensitivity / 100
            db = 20 * math.log10(max(0.001, amplitude))
            target = min(1.0, max(0.0, (db + 50) / 40))
            # Follow syllables quickly, easing back down between them.
            attack = target > self.current_level
            self.current_level += (target - self.current_level) * (0.85 if attack else 0.22)

        # Advance phase for organic movement (slower when quiet)
        if self.current_level > self.silence_threshold:
            self.phase += 0.08 + self.current_level * 0.1
        else:
            self.phase += 0.02  # Very slow idle drift

        self.update()

    def paintEvent(self, event) -> None:
        """Paint the organic blob visualization."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Transparent background
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)

        width = self.width()
        height = self.height()
        center_x = width / 2
        center_y = height / 2

        # Base radius scales with widget size - keep within bounds
        base_radius = min(width, height) * 0.40  # Fit within widget bounds

        # Calculate if we're in silence
        is_silent = self.current_level < self.silence_threshold

        # Draw multiple layered blobs for depth
        for layer in range(3):
            layer_factor = 1.0 - layer * 0.2
            layer_alpha = 255 - layer * 60

            # Build blob path
            path = QPainterPath()
            points = []

            for i in range(self.blob_points):
                angle = (i / self.blob_points) * 2 * math.pi

                if is_silent and self.is_recording:
                    # Subtle breathing when silent but recording
                    breath = math.sin(self.phase * 0.5) * 0.03
                    noise = math.sin(angle * 3 + self.phase * 0.3) * 0.02
                    radius_mod = 1.0 + breath + noise
                elif not self.is_recording:
                    # Processing state - gentle pulse
                    pulse = math.sin(self.phase) * 0.1
                    noise = math.sin(angle * 4 + self.phase * 2) * 0.05
                    radius_mod = 1.0 + pulse + noise
                else:
                    # Active sound - responsive blob
                    # Multiple frequency components for organic feel
                    wave1 = math.sin(angle * 2 + self.phase) * self.current_level * 0.4
                    wave2 = math.sin(angle * 3 - self.phase * 1.3) * self.current_level * 0.3
                    wave3 = math.sin(angle * 5 + self.phase * 0.7) * self.current_level * 0.2

                    radius_mod = 1.0 + wave1 + wave2 + wave3

                radius = base_radius * min(radius_mod, 1.18) * layer_factor
                x = center_x + math.cos(angle) * radius
                y = center_y + math.sin(angle) * radius
                points.append(QPointF(x, y))

            # Close the path smoothly using bezier curves
            if points:
                path.moveTo(points[0])
                for i in range(len(points)):
                    p0 = points[i]
                    p1 = points[(i + 1) % len(points)]

                    # Control points for smooth curves
                    ctrl_len = 0.3
                    angle0 = math.atan2(p0.y() - center_y, p0.x() - center_x) + math.pi / 2
                    angle1 = math.atan2(p1.y() - center_y, p1.x() - center_x) + math.pi / 2

                    dist0 = (
                        math.sqrt((p0.x() - center_x) ** 2 + (p0.y() - center_y) ** 2) * ctrl_len
                    )
                    dist1 = (
                        math.sqrt((p1.x() - center_x) ** 2 + (p1.y() - center_y) ** 2) * ctrl_len
                    )

                    cp1 = QPointF(
                        p0.x() + math.cos(angle0) * dist0, p0.y() + math.sin(angle0) * dist0
                    )
                    cp2 = QPointF(
                        p1.x() - math.cos(angle1) * dist1, p1.y() - math.sin(angle1) * dist1
                    )

                    path.cubicTo(cp1, cp2, p1)

            # Color with glow effect
            if layer == 0:
                # Outer glow
                glow_color = QColor(self.base_color)
                glow_color.setAlpha(30 + int(self.current_level * 50))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(glow_color))
            elif layer == 1:
                # Mid layer
                mid_color = QColor(self.base_color)
                mid_color.setAlpha(layer_alpha)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(mid_color))
            else:
                # Inner bright core
                # Radial gradient for depth
                gradient = QRadialGradient(center_x, center_y, base_radius * layer_factor)

                core_color = QColor(self.base_color).lighter(150)
                core_color.setAlpha(200)
                gradient.setColorAt(0, core_color)

                edge_color = QColor(self.base_color)
                edge_color.setAlpha(layer_alpha)
                gradient.setColorAt(1, edge_color)

                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(gradient))

            painter.drawPath(path)

        # Draw subtle ring around blob when actively listening
        if self.is_recording and self.current_level > self.silence_threshold:
            ring_radius = base_radius * (1.1 + self.current_level * 0.1)
            ring_color = QColor(self.base_color)
            ring_color.setAlpha(int(30 + self.current_level * 40))

            pen = QPen(ring_color)
            pen.setWidth(2)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(center_x, center_y), ring_radius, ring_radius)

        painter.end()


class DictationOrb(QWidget):
    """A click-through recording indicator, independent of the settings window."""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.WindowTransparentForInput
        )
        if QApplication.platformName() == "xcb":
            # The click-through indicator must never become a separate task.
            self.setWindowFlag(Qt.WindowType.X11BypassWindowManagerHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.waveform = WaveformWidget(self)
        self.waveform.setFixedSize(144, 144)

    def listen(self, sensitivity: int):
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        self.setScreen(screen)
        self.waveform.sensitivity = sensitivity
        self.waveform.set_recording(True)
        if QApplication.platformName().startswith("wayland"):
            # Wayland does not allow positioning top-level windows. Position the
            # small child on a transparent, input-transparent surface instead.
            self.showFullScreen()
        else:
            bounds = screen.geometry()
            self.setFixedSize(self.waveform.size())
            self.move(
                bounds.x() + (bounds.width() - self.width()) // 2,
                bounds.y() + round(bounds.height() * 2 / 3) - self.height() // 2,
            )
            self.show()
            self.raise_()

    def resizeEvent(self, event):
        if QApplication.platformName().startswith("wayland"):
            self.waveform.move(
                (self.width() - self.waveform.width()) // 2,
                round(self.height() * 2 / 3) - self.waveform.height() // 2,
            )
        super().resizeEvent(event)
