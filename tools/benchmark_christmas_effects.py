"""Reproducible offscreen effect-paint benchmark, not a whole-app CPU profile."""
import os
from pathlib import Path
import statistics
import sys
import time

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'FTHR_UI')]
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtGui import QPixmap
from plugins.christmas.effects import SeasonalEdge

app = QApplication([])
host = QWidget()
host.resize(1440, 900)
host.show()
for outdoors in (True, False):
    edge = SeasonalEdge(host, outdoors)
    target = QPixmap(edge.size())
    samples = []
    for _ in range(150):
        start = time.perf_counter()
        edge.advance(.033)
        edge.render(target)
        samples.append((time.perf_counter() - start) * 1000)
    print('outside' if outdoors else 'inside', 'median_ms',
          round(statistics.median(samples[10:]), 3))
    edge.hide()
    edge.deleteLater()
    app.processEvents()
