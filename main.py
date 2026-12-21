import ctypes
import io
import math
import sys
import wave
import winsound
import threading
from dataclasses import dataclass

from collections import deque
from PyQt6.QtCore import Qt, QTimer, QRectF, QPointF, pyqtSignal
from PyQt6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap, QPolygonF

import numpy as np
import sounddevice as sd
from PyQt6.QtCore import Qt, QTimer, QRectF
from PyQt6.QtGui import QAction, QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)


@dataclass
class Config:
    yellow_db: float = -22.0      # Umbral de alerta amarilla (dBFS)
    red_db: float = -12.0         # Umbral crítico / rojo (dBFS)
    lock_seconds: float = 5.0     # Segundos acumulados en rojo para bloquear
    enable_lock: bool = False     # Bloqueo opcional
    enable_sound: bool = True     # Alerta sonora opcional


def make_tone_wav(freq_hz: float, duration_s: float = 0.14, volume: float = 0.25, sr: int = 44100) -> bytes:
    """Genera un tono senoidal suave (con fade-in/out) en memoria para reproducir sin bloquear."""
    t = np.linspace(0, duration_s, int(sr * duration_s), endpoint=False)
    wave_data = np.sin(2 * np.pi * freq_hz * t) * volume

    # Envolvente suave para evitar clicks molestos
    fade_len = int(sr * 0.015)
    fade_in = np.linspace(0, 1, fade_len)
    fade_out = np.linspace(1, 0, fade_len)
    wave_data[:fade_len] *= fade_in
    wave_data[-fade_len:] *= fade_out

    pcm = (wave_data * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def make_tray_icon(color_hex: str) -> QIcon:
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.GlobalColor.transparent)
    p = QPainter(pixmap)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QBrush(QColor(color_hex)))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(4, 4, 24, 24)
    p.end()
    return QIcon(pixmap)


class MicMonitor:
    """Lee el micrófono en segundo plano y mantiene el nivel suavizado en dBFS."""

    def __init__(self, samplerate: int = 44100, blocksize: int = 2048):
        self.current_db = -80.0
        self._alpha = 0.35  # Suavizado exponencial (EMA) para filtrar picos de 1 frame
        self._stream = sd.InputStream(
            channels=1,
            samplerate=samplerate,
            blocksize=blocksize,
            callback=self._callback,
        )

    def _callback(self, indata, frames, time_info, status):
        rms = float(np.sqrt(np.mean(indata ** 2)))
        db = 20.0 * math.log10(max(rms, 1e-6))
        self.current_db = self._alpha * db + (1.0 - self._alpha) * self.current_db

    def start(self):
        self._stream.start()

    def stop(self):
        self._stream.stop()
        self._stream.close()


class ConfigDialog(QDialog):
    """Ventana inicial con gráfico dBFS en vivo y umbrales arrastrables."""

    def __init__(self, mic: MicMonitor, cfg: Config, parent=None):
        super().__init__(parent)
        self.mic = mic
        self.cfg = cfg
        self.setWindowTitle("Configurar Monitor de Volumen")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)

        # Encabezado con lectura en vivo
        self.db_label = QLabel("Nivel actual: -80.0 dBFS — Arrastra las pestañas para ajustar")
        layout.addWidget(self.db_label)

        # Gráfico interactivo
        self.graph = VolumeGraphWidget(cfg.yellow_db, cfg.red_db)
        layout.addWidget(self.graph)

        # Persistencia para bloqueo
        form = QFormLayout()
        self.lock_spin = QSpinBox()
        self.lock_spin.setRange(2, 60)
        self.lock_spin.setValue(int(cfg.lock_seconds))
        self.lock_spin.setSuffix(" s")
        form.addRow("Tiempo en rojo para bloquear:", self.lock_spin)
        layout.addLayout(form)

        # Opciones
        self.sound_chk = QCheckBox("Activar alerta sonora sincronizada")
        self.sound_chk.setChecked(cfg.enable_sound)
        layout.addWidget(self.sound_chk)

        self.lock_chk = QCheckBox("Bloquear el PC si el nivel rojo persiste")
        self.lock_chk.setChecked(cfg.enable_lock)
        layout.addWidget(self.lock_chk)

        # Botones
        btns = QHBoxLayout()
        start_btn = QPushButton("Iniciar")
        start_btn.clicked.connect(self._save_and_accept)
        cancel_btn = QPushButton("Cancelar")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(start_btn)
        btns.addWidget(cancel_btn)
        layout.addLayout(btns)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._update_meter)
        self._timer.start(50)  # 20 Hz

    def _update_meter(self):
        db = self.mic.current_db
        self.db_label.setText(
            f"Actual: {db:.1f} dBFS  |  Amarillo: {int(self.graph.yellow_db)} dB  |  Rojo: {int(self.graph.red_db)} dB"
        )
        self.graph.push_sample(db)

    def _save_and_accept(self):
        self.cfg.yellow_db = float(self.graph.yellow_db)
        self.cfg.red_db = float(self.graph.red_db)
        self.cfg.lock_seconds = float(self.lock_spin.value())
        self.cfg.enable_sound = self.sound_chk.isChecked()
        self.cfg.enable_lock = self.lock_chk.isChecked()
        self._timer.stop()
        self.accept()

    def reject(self):
        self._timer.stop()
        super().reject()
class OverlayWindow(QWidget):
    """Overlay transparente a pantalla completa que ignora foco y clics."""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        screen_geo = QApplication.primaryScreen().geometry()
        self.setGeometry(screen_geo)

        self.state = "NORMAL"   # NORMAL | YELLOW | RED
        self.pulse = 0.0        # 0.0 a 1.0 (pico al sonar la alarma)
        self.message = ""

    def set_visual(self, state: str, pulse: float, message: str):
        self.state = state
        self.pulse = pulse
        self.message = message
        if state == "NORMAL":
            if self.isVisible():
                self.hide()
        else:
            if not self.isVisible():
                self.show()
            self.update()

    def paintEvent(self, event):
        if self.state == "NORMAL":
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        base_color = QColor(255, 195, 0) if self.state == "YELLOW" else QColor(235, 45, 45)

        # 1. Borde pulsante en la pantalla
        alpha = int(45 + 175 * self.pulse)
        border_color = QColor(base_color.red(), base_color.green(), base_color.blue(), alpha)
        thickness = int(8 + 10 * self.pulse)

        pen = QPen(border_color, thickness)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        half = thickness // 2
        painter.drawRect(half, half, self.width() - thickness, self.height() - thickness)

        # 2. Pequeño texto en la parte superior central
        if self.message:
            font = QFont("Segoe UI", 12, QFont.Weight.DemiBold)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            text_w = metrics.horizontalAdvance(self.message)
            text_h = metrics.height()

            pad_x, pad_y = 20, 10
            box_w = text_w + pad_x * 2
            box_h = text_h + pad_y * 2
            box_x = (self.width() - box_w) / 2
            box_y = 24

            bg_alpha = int(170 + 60 * self.pulse)
            painter.setPen(QPen(border_color, 2))
            painter.setBrush(QBrush(QColor(18, 18, 22, bg_alpha)))
            painter.drawRoundedRect(QRectF(box_x, box_y, box_w, box_h), 10, 10)

            painter.setPen(QColor(255, 255, 255, 240))
            painter.drawText(
                QRectF(box_x, box_y, box_w, box_h),
                Qt.AlignmentFlag.AlignCenter,
                self.message,
            )


class VolumeGuardController:
    """Máquina de estados que coordina audio, overlay, pulsos y bloqueo."""

    def __init__(self, app: QApplication):
        self.app = app
        self.cfg = Config()
        self.mic = MicMonitor()
        self.overlay = OverlayWindow()

        self.wav_yellow = make_tone_wav(520.0, duration_s=0.12, volume=0.18)
        self.wav_red = make_tone_wav(840.0, duration_s=0.15, volume=0.28)

        self.paused = False
        self.state = "NORMAL"
        self.red_accum = 0.0
        self.hold_timer = 0.0
        self.pulse_timer = 0.0
        self.lock_cooldown = 0.0

        self.dt = 0.033  # ~30 FPS
        self.timer = QTimer()
        self.timer.timeout.connect(self._tick)

        self._setup_tray()

    def _setup_tray(self):
        self.tray = QSystemTrayIcon(make_tray_icon("#2ecc71"))
        self.tray.setToolTip("Monitor de Volumen")

        menu = QMenu()
        self.pause_action = QAction("Pausar", menu)
        self.pause_action.triggered.connect(self._toggle_pause)
        menu.addAction(self.pause_action)

        cfg_action = QAction("Configurar...", menu)
        cfg_action.triggered.connect(self.open_config)
        menu.addAction(cfg_action)

        menu.addSeparator()
        quit_action = QAction("Salir", menu)
        quit_action.triggered.connect(self.quit)
        menu.addAction(quit_action)

        self.tray.setContextMenu(menu)
        self.tray.show()

    def start(self) -> bool:
        self.mic.start()
        if not self.open_config():
            self.mic.stop()
            return False
        self.timer.start(int(self.dt * 1000))
        return True

    def open_config(self) -> bool:
        was_running = self.timer.isActive()
        self.timer.stop()
        self.overlay.set_visual("NORMAL", 0.0, "")

        dlg = ConfigDialog(self.mic, self.cfg)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        if accepted or was_running:
            self.timer.start(int(self.dt * 1000))
        return accepted

    def _toggle_pause(self):
        self.paused = not self.paused
        self.pause_action.setText("Reanudar" if self.paused else "Pausar")
        if self.paused:
            self.overlay.set_visual("NORMAL", 0.0, "")
            self.tray.setIcon(make_tray_icon("#95a5a6"))

    def _play_beep(self, wav_bytes: bytes):
        if self.cfg.enable_sound:
            threading.Thread(
                target=winsound.PlaySound,
                args=(wav_bytes, winsound.SND_MEMORY),
                daemon=True,
            ).start()
            
    def _tick(self):
        if self.paused:
            return

        if self.lock_cooldown > 0:
            self.lock_cooldown -= self.dt
            self.overlay.set_visual("NORMAL", 0.0, "")
            return

        db = self.mic.current_db

        # Determinar estado instantáneo con un pequeño hold para no parpadear
        if db >= self.cfg.red_db:
            new_state = "RED"
            self.hold_timer = 0.6
        elif db >= self.cfg.yellow_db:
            new_state = "YELLOW" if self.hold_timer <= 0 or self.state != "RED" else "RED"
            if new_state == "YELLOW":
                self.hold_timer = 0.5
        else:
            if self.hold_timer > 0:
                self.hold_timer -= self.dt
                new_state = self.state
            else:
                new_state = "NORMAL"

        # Acumulador con decaimiento para el bloqueo
        if db >= self.cfg.red_db:
            self.red_accum += self.dt
        else:
            self.red_accum = max(0.0, self.red_accum - self.dt * 1.5)

        # Disparar bloqueo si persiste en rojo
        if self.cfg.enable_lock and self.red_accum >= self.cfg.lock_seconds:
            self.red_accum = 0.0
            self.hold_timer = 0.0
            self.lock_cooldown = 5.0
            self.overlay.set_visual("NORMAL", 0.0, "")
            ctypes.windll.user32.LockWorkStation()
            return

        # Sincronizar pulso visual y alarma sonora
        if new_state == "NORMAL":
            self.pulse_timer = 0.0
            if self.state != "NORMAL":
                self.tray.setIcon(make_tray_icon("#2ecc71"))
            self.state = "NORMAL"
            self.overlay.set_visual("NORMAL", 0.0, "")
            return

        period = 1.2 if new_state == "YELLOW" else 0.55
        entered_new_alert = new_state != self.state

        if entered_new_alert:
            self.state = new_state
            self.pulse_timer = 0.0
            self.tray.setIcon(make_tray_icon("#f1c40f" if new_state == "YELLOW" else "#e74c3c"))
            self._play_beep(self.wav_yellow if new_state == "YELLOW" else self.wav_red)
        else:
            self.pulse_timer += self.dt
            if self.pulse_timer >= period:
                self.pulse_timer -= period
                self._play_beep(self.wav_yellow if new_state == "YELLOW" else self.wav_red)

        # Decaimiento exponencial: el destello pega justo con el beep y se suaviza
        phase = self.pulse_timer / period
        pulse_intensity = math.exp(-3.5 * phase)

        if new_state == "YELLOW":
            msg = f"Volumen alto ({db:.0f} dBFS) — baja un poco la voz"
        else:
            if self.cfg.enable_lock:
                remaining = max(0.0, self.cfg.lock_seconds - self.red_accum)
                msg = f"¡Volumen crítico! Bloqueando en {remaining:.1f}s"
            else:
                msg = f"¡Volumen demasiado alto! ({db:.0f} dBFS)"

        self.overlay.set_visual(new_state, pulse_intensity, msg)

    def quit(self):
        self.timer.stop()
        self.overlay.close()
        self.tray.hide()
        self.mic.stop()
        self.app.quit()
class VolumeGraphWidget(QWidget):
    """Gráfico en vivo de dBFS vs. tiempo con umbrales arrastrables en el borde."""

    thresholds_changed = pyqtSignal(float, float)  # (yellow_db, red_db)

    def __init__(self, yellow_db: float, red_db: float, min_db: float = -60.0, max_db: float = 0.0, parent=None):
        super().__init__(parent)
        self.min_db = min_db
        self.max_db = max_db
        self.yellow_db = yellow_db
        self.red_db = red_db

        self.history = deque([-80.0] * 200, maxlen=200)  # ~10 s a 20 Hz
        self._dragging = None  # "yellow" | "red" | None

        # Márgenes internos del área de dibujo
        self.pad_left = 42
        self.pad_right = 64  # Espacio para las etiquetas arrastrables
        self.pad_top = 14
        self.pad_bottom = 14

        self.setMinimumSize(420, 210)
        self.setMouseTracking(True)

    def push_sample(self, db: float):
        self.history.append(db)
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(
            self.pad_left,
            self.pad_top,
            max(10, self.width() - self.pad_left - self.pad_right),
            max(10, self.height() - self.pad_top - self.pad_bottom),
        )

    def _db_to_y(self, db: float) -> float:
        r = self._plot_rect()
        clamped = max(self.min_db, min(self.max_db, db))
        ratio = (clamped - self.min_db) / (self.max_db - self.min_db)
        return r.bottom() - ratio * r.height()

    def _y_to_db(self, y: float) -> float:
        r = self._plot_rect()
        ratio = (r.bottom() - y) / r.height()
        db = self.min_db + ratio * (self.max_db - self.min_db)
        return max(self.min_db, min(self.max_db, db))

    def _hit_test(self, pos: QPointF) -> str | None:
        """Detecta si el cursor está cerca de la línea o pestaña amarilla/roja."""
        y_red = self._db_to_y(self.red_db)
        y_yel = self._db_to_y(self.yellow_db)
        dist_red = abs(pos.y() - y_red)
        dist_yel = abs(pos.y() - y_yel)

        tol = 10.0
        if dist_red <= tol and dist_red <= dist_yel:
            return "red"
        if dist_yel <= tol:
            return "yellow"
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = self._hit_test(event.position())

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._dragging is None:
            hit = self._hit_test(pos)
            self.setCursor(
                Qt.CursorShape.SizeVerCursor if hit else Qt.CursorShape.ArrowCursor
            )
            return

        new_db = round(self._y_to_db(pos.y()))
        if self._dragging == "red":
            self.red_db = max(self.yellow_db + 2.0, min(self.max_db, float(new_db)))
        elif self._dragging == "yellow":
            self.yellow_db = max(self.min_db, min(self.red_db - 2.0, float(new_db)))

        self.thresholds_changed.emit(self.yellow_db, self.red_db)
        self.update()

    def mouseReleaseEvent(self, event):
        self._dragging = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        r = self._plot_rect()
        y_red = self._db_to_y(self.red_db)
        y_yel = self._db_to_y(self.yellow_db)

        # Fondo del gráfico
        p.fillRect(self.rect(), QColor(24, 24, 28))
        p.fillRect(r, QColor(16, 16, 20))

        # Zonas sutiles de color (rojo arriba, amarillo en medio)
        p.fillRect(QRectF(r.left(), r.top(), r.width(), y_red - r.top()), QColor(235, 45, 45, 28))
        p.fillRect(QRectF(r.left(), y_red, r.width(), y_yel - y_red), QColor(255, 195, 0, 22))

        # Grilla horizontal y eje Y (dBFS)
        font_axis = QFont("Segoe UI", 8)
        p.setFont(font_axis)
        for db_tick in range(int(self.min_db), int(self.max_db) + 1, 10):
            y = self._db_to_y(db_tick)
            p.setPen(QPen(QColor(255, 255, 255, 25), 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))

            p.setPen(QColor(160, 160, 170))
            p.drawText(
                QRectF(2, y - 8, self.pad_left - 8, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{db_tick}",
            )

        # Curva de audio en tiempo real
        n = len(self.history)
        if n > 1:
            pts = []
            step_x = r.width() / (n - 1)
            for i, val in enumerate(self.history):
                pts.append(QPointF(r.left() + i * step_x, self._db_to_y(val)))

            # Relleno suave bajo la curva
            fill_poly = QPolygonF(pts + [QPointF(r.right(), r.bottom()), QPointF(r.left(), r.bottom())])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(46, 204, 113, 45)))
            p.drawPolygon(fill_poly)

            # Línea principal
            p.setPen(QPen(QColor(46, 204, 113), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolyline(QPolygonF(pts))

        # Borde del área del gráfico
        p.setPen(QPen(QColor(70, 70, 80), 1))
        p.drawRect(r)

        # Líneas de umbral y pestañas arrastrables en el borde derecho
        self._draw_threshold(p, r, y_yel, self.yellow_db, QColor(255, 195, 0), self._dragging == "yellow")
        self._draw_threshold(p, r, y_red, self.red_db, QColor(235, 45, 45), self._dragging == "red")

    def _draw_threshold(self, p: QPainter, r: QRectF, y: float, db: float, color: QColor, active: bool):
        pen = QPen(color, 2 if active else 1.5, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))

        # Pestaña (handle) en el borde derecho
        tag_w, tag_h = 54, 20
        tag_rect = QRectF(r.right() + 5, y - tag_h / 2, tag_w, tag_h)

        p.setPen(QPen(Qt.GlobalColor.white if active else color, 1.5))
        p.setBrush(QBrush(color))
        p.drawRoundedRect(tag_rect, 4, 4)

        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.setPen(QColor(15, 15, 18))
        p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, f"{int(db)} dB")

def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    controller = VolumeGuardController(app)
    if not controller.start():
        sys.exit(0)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()