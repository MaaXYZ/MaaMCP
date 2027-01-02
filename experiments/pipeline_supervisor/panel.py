"""Independent, memory-only test panel. The predictor never sees event flags."""

from time import perf_counter as now

from PyQt5.QtCore import QRect, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter
from PyQt5.QtWidgets import QWidget

POS = {"A": QRect(20, 100, 290, 156), "B": QRect(330, 100, 290, 156)}


def draw(canvas, title, labels, done="", dest=False):
    p = QPainter(canvas)
    p.fillRect(0, 0, 640, 320, QColor("#eff3f7"))
    p.setRenderHint(QPainter.Antialiasing)

    def text(rect, txt, sz, color):
        f = QFont("DejaVu Sans")
        f.setPixelSize(sz)
        f.setBold(True)
        while sz > 10:
            p.setFont(f)
            if p.fontMetrics().horizontalAdvance(txt) < rect.width() - 12:
                break
            sz -= 1
            f.setPixelSize(sz)
        p.setPen(QColor(color))
        p.drawText(rect, Qt.AlignCenter, txt)

    text(QRect(8, 10, 624, 78), title, 34, "#162b46")
    for k, rect in POS.items():
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#24559c" if not dest else "#006756"))
        p.drawRoundedRect(rect, 13, 13)
        text(QRect(rect.x(), 105, 290, 58), k, 36, "#ffffff")
        text(QRect(rect.x(), 162, 290, 79), labels[k], 31, "#ffffff")
    text(QRect(10, 262, 620, 50), done, 19, "#415971")
    if done == "Finished":
        p.fillRect(24, 270, 28, 28, QColor("#1a9a4c"))
    p.end()


class Panel(QWidget):
    switch = pyqtSignal(object, object)

    def __init__(self):
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint)
        self.setFixedSize(640, 320)
        self.setCursor(Qt.BlankCursor)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.arrive)
        self.restore = QTimer(self)
        self.restore.setSingleShot(True)
        self.restore.timeout.connect(self.revert)
        self.switch.connect(self.start)
        self.cfg = None

    def start(self, cfg, ack):
        self.timer.stop()
        self.restore.stop()
        self.cfg = cfg
        self.labels = cfg["buttons"].copy()
        self.title = cfg["title"]
        self.audit = []
        self.dest = False
        self.pressed = None
        self.done = ""
        self.count = 0
        self.update()
        ack.set()

    def paintEvent(self, _):
        if self.cfg:
            draw(self, self.title, self.labels, self.done, self.dest)
        else:
            draw(self, "Starting", {"A": "...", "B": "..."})

    def arrive(self):
        self.dest = True
        self.done = ""
        if self.cfg.get("loading"):
            self.done = "Loading..."
        self.title = "New workspace"
        self.labels = {
            k: ("Continue" if k == self.cfg["next"] else "Cancel") for k in POS
        }
        if self.cfg.get("unknown"):
            self.labels = {"A": "Cancel", "B": "Close"}
        self.audit.append((now(), "arrived", self.cfg["next"]))
        if self.cfg.get("revert"):
            self.restore.start(self.cfg["revert"])
        self.update()

    def revert(self):
        self.done = ""
        self.cfg["next"] = "A"
        self.labels = {"A": "Continue", "B": "Cancel"}
        self.audit.append((now(), "revert", "A"))
        self.update()

    def key(self, e):
        return next(
            (
                k
                for k, r in POS.items()
                if e.button() == Qt.LeftButton and r.contains(e.pos())
            ),
            None,
        )

    def mousePressEvent(self, e):
        self.pressed = (self.key(e), self.dest)
        self.audit.append((now(), "down", self.pressed[0]))

    def mouseReleaseEvent(self, e):
        key = self.key(e)
        self.audit.append((now(), "up", key))
        if not key or self.pressed != (key, self.dest):
            self.audit.append((now(), "invalid", key))
            return
        self.pressed = None
        self.audit.append((now(), "new_hit" if self.dest else "old_hit", key))
        if self.dest:
            ok = self.labels[key] == "Continue" and not self.cfg.get("no_receipt")
            self.done = "Finished" if ok else "Cancelled"
            self.update()
            return
        self.count += 1
        if (
            self.count == 1
            and self.cfg["transition"]
            and self.labels[key] == "Open file"
        ):
            self.timer.start(self.cfg["delay"])
        if self.count > 1 and self.cfg["transition"]:
            self.audit.append((now(), "premature", key))
        self.done = "Input received"
        self.update()
