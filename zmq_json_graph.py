import sys
import time
import json
import numpy as np
from PyQt5.QtWidgets import (QApplication, QScrollArea, QWidget, QVBoxLayout,
                             QHBoxLayout, QLabel, QPushButton)
from PyQt5.QtCore import QTimer, QMutex, Qt
import pyqtgraph as pg
import zmq

# ---------------- CONFIG ----------------
ZMQ_PORT = 5555
SAMPLES = 4096

TIME_AXIS_MS = np.arange(SAMPLES) / 4096 * 1000

pg.setConfigOptions(antialias=True)
pg.setConfigOption('background', 'w')
pg.setConfigOption('foreground', 'k')


class ZMQJsonScope:
    def __init__(self):
        self.app = QApplication(sys.argv)

        self.scroll = QScrollArea()
        self.scroll.resize(1800, 1200)
        self.scroll.setWindowTitle("ZeroMQ JSON PyQtGraph Scope - Real-time")

        self.central = QWidget()
        self.layout = QVBoxLayout(self.central)
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(self.central)

        self.plots = []
        self.curves = []
        self.plot_widgets = []

        for i in range(12):
            channel_widget = QWidget()
            channel_layout = QVBoxLayout(channel_widget)

            if i < 10:
                title = QLabel(f"Analog Channel {i+1} (mil units)")
                title.setStyleSheet("font-weight: bold; color: #0066cc; background-color: #f0f0f0; padding: 5px;")
            elif i == 10:
                title = QLabel("Tacho Channel 1 - Frequency (Hz)")
                title.setStyleSheet("font-weight: bold; color: #00aa00; background-color: #f0f0f0; padding: 5px;")
            else:
                title = QLabel("Tacho Channel 2 - Trigger")
                title.setStyleSheet("font-weight: bold; color: #cc0000; background-color: #f0f0f0; padding: 5px;")

            channel_layout.addWidget(title)

            plot_widget = pg.PlotWidget()
            plot_widget.setMinimumHeight(280)
            plot_widget.setLabel('left', self.get_y_label(i))
            plot_widget.setLabel('bottom', 'Time (ms)')
            plot_widget.showGrid(x=True, y=True, alpha=0.3)

            pen = pg.mkPen('#0066cc' if i < 10 else '#00aa00' if i == 10 else '#cc0000', width=2)
            curve = plot_widget.plot(TIME_AXIS_MS, np.zeros(SAMPLES), pen=pen)

            if i < 10:
                plot_widget.setYRange(-0.6, 0.6)
            elif i == 10:
                plot_widget.setYRange(0, 50)
            else:
                plot_widget.setYRange(0, 1.2)

            plot_widget.setXRange(0, TIME_AXIS_MS[-1])

            # Auto Range Button
            auto_btn = QPushButton("Auto Range")
            auto_btn.clicked.connect(lambda checked, ch=i: self.auto_range_single(ch))

            btn_layout = QHBoxLayout()
            btn_layout.addStretch()
            btn_layout.addWidget(auto_btn)
            channel_layout.addLayout(btn_layout)
            channel_layout.addWidget(plot_widget)

            self.layout.addWidget(channel_widget)

            if i < 11:
                sep = QLabel("")
                sep.setStyleSheet("border-top: 1px solid #ccc;")
                sep.setMaximumHeight(1)
                self.layout.addWidget(sep)

            self.plots.append(plot_widget)
            self.curves.append(curve)
            self.plot_widgets.append(plot_widget)

        # Control Panel
        control_widget = QWidget()
        control_layout = QHBoxLayout(control_widget)
        control_widget.setStyleSheet("background-color: #f8f8f8; padding: 8px;")

        reset_btn = QPushButton("Reset All Zooms")
        reset_btn.clicked.connect(self.reset_all_zooms)
        control_layout.addWidget(reset_btn)

        auto_all_btn = QPushButton("Auto Range All")
        auto_all_btn.clicked.connect(self.auto_range_all)
        control_layout.addWidget(auto_all_btn)

        self.paused = False
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self.toggle_pause)
        control_layout.addWidget(self.pause_btn)

        self.status_label = QLabel("Status: Connecting to ZeroMQ (JSON)...")
        control_layout.addWidget(self.status_label)
        control_layout.addStretch()

        self.layout.addWidget(control_widget)

        self.latest = None
        self.mutex = QMutex()
        self.frame_count = 0
        self.last_update_time = time.time()

        # ZeroMQ SUB
        self.context = zmq.Context()
        self.socket = self.context.socket(zmq.SUB)
        self.socket.connect(f"tcp://127.0.0.1:{ZMQ_PORT}")
        self.socket.setsockopt_string(zmq.SUBSCRIBE, "")
        self.socket.setsockopt(zmq.RCVHWM, 5)        # Prevent queue buildup
        self.socket.setsockopt(zmq.CONFLATE, 1)      # Keep only latest message (recommended for scopes)

        print(f"Subscribed to ZeroMQ JSON on tcp://127.0.0.1:{ZMQ_PORT}")

        # Fast polling timer (checks every 10ms)
        self.timer = QTimer()
        self.timer.timeout.connect(self.receive_and_update)
        self.timer.start(10)   # Very responsive

        self.scroll.show()
        sys.exit(self.app.exec_())

    def get_y_label(self, ch):
        if ch < 10:
            return "Amplitude (mil)"
        elif ch == 10:
            return "Frequency (Hz)"
        else:
            return "Trigger (V)"

    def receive_and_update(self):
        if self.paused:
            return

        try:
            # Non-blocking receive - process immediately when data arrives
            while True:  # Drain all available messages (keep only latest)
                data_json = self.socket.recv_json(flags=zmq.NOBLOCK)

                analog_list = data_json["analog"]
                tacho_freq = np.array(data_json["tacho_freq"], dtype=np.float32)
                tacho_trig = np.array(data_json["tacho_trigger"], dtype=np.float32)

                analog = np.array(analog_list, dtype=np.float32)   # shape (4096, 10)

                self.mutex.lock()
                self.latest = (analog, tacho_freq, tacho_trig)
                self.mutex.unlock()

                # Update plot immediately
                self.update_plot()

        except zmq.Again:
            # No data available - small sleep to prevent high CPU
            time.sleep(0.001)
        except Exception as e:
            if self.frame_count % 100 == 0:
                print(f"JSON receive error: {e}")

    def update_plot(self):
        self.mutex.lock()
        data = self.latest
        self.mutex.unlock()

        if data is None:
            return

        analog, tacho_freq, tacho_trig = data
        self.frame_count += 1

        try:
            # Update all curves
            for ch in range(10):
                self.curves[ch].setData(TIME_AXIS_MS, analog[:, ch])

            self.curves[10].setData(TIME_AXIS_MS, tacho_freq)
            self.curves[11].setData(TIME_AXIS_MS, tacho_trig)

            # Update status less frequently to avoid GUI lag
            if self.frame_count % 20 == 0:
                freq_val = np.mean(tacho_freq)
                trig_min = np.min(tacho_trig)
                trig_max = np.max(tacho_trig)
                fps = 1.0 / (time.time() - self.last_update_time + 1e-9)
                self.last_update_time = time.time()

                self.status_label.setText(
                    f"Status: JSON via ZeroMQ | Freq: {freq_val:.1f} Hz | "
                    f"Trigger: [{trig_min:.2f}-{trig_max:.2f}] | "
                    f"Frames: {self.frame_count} | FPS: {fps:.1f}"
                )

        except Exception as e:
            print(f"Plot update error: {e}")

    def toggle_pause(self):
        self.paused = not self.paused
        if self.paused:
            self.pause_btn.setText("Resume")
            self.pause_btn.setStyleSheet("background-color: #66cc66;")
        else:
            self.pause_btn.setText("Pause")
            self.pause_btn.setStyleSheet("background-color: #ffaa66;")

    def reset_all_zooms(self):
        for i, plot in enumerate(self.plots):
            if i < 10:
                plot.setYRange(-0.6, 0.6)
            elif i == 10:
                plot.setYRange(0, 50)
            else:
                plot.setYRange(0, 1.2)
            plot.setXRange(0, TIME_AXIS_MS[-1])

    def auto_range_single(self, channel):
        self.mutex.lock()
        data = self.latest
        self.mutex.unlock()
        if data is None:
            return

        analog, tacho_freq, tacho_trig = data
        try:
            if channel < 10:
                y = analog[:, channel]
                padding = (y.max() - y.min()) * 0.1 or 0.1
                self.plots[channel].setYRange(y.min() - padding, y.max() + padding)
            elif channel == 10:
                padding = (tacho_freq.max() - tacho_freq.min()) * 0.1 or 1.0
                self.plots[10].setYRange(max(0, tacho_freq.min() - padding), tacho_freq.max() + padding)
            else:
                padding = (tacho_trig.max() - tacho_trig.min()) * 0.1 or 0.1
                self.plots[11].setYRange(max(0, tacho_trig.min() - padding), tacho_trig.max() + padding)
        except Exception as e:
            print(f"Auto-range error: {e}")

    def auto_range_all(self):
        if self.latest is None:
            return
        self.auto_range_single(10)
        self.auto_range_single(11)
        for i in range(10):
            self.auto_range_single(i)


if __name__ == "__main__":
    ZMQJsonScope()