"""Blitz.gg-style automatic overlays for Null's Smite Assistant (SmiteBrain assistant).

Instead of one bulky panel, the assistant is a set of small independent overlays
that appear automatically, depending on what is on screen:

  * DRAFT  — during champion select / lobby: pick advice + tier list + counters;
  * ITEMS  — in game: recommended items, starter/relics/curio, build variants;
  * TIMERS — in game: wave timer, match-clock events, moonlight etc.;
  * JUNGLE — in game (Conquest, jungle role): farm route step by step.

All overlays are on by default; each one can be switched off in Settings →
"Помощник", in the in-game overlay manager (Alt+Shift, like Blitz) or via tray.
Positions are saved in config (`assistant_pos_<key>`).
"""
from __future__ import annotations

import threading
import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject, QRect
from PyQt6.QtGui import QCursor, QPainter, QColor, QPen, QPainterPath, QGuiApplication
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QListWidget, QListWidgetItem, QLineEdit, QDialog,
                             QDialogButtonBox, QAbstractItemView, QComboBox,
                             QTableWidget, QTableWidgetItem, QHeaderView, QMenu,
                             QApplication, QCheckBox)

from core.qol import QoL, fmt_countdown, fmt_clock

ROLES = ["jungle", "solo", "mid", "carry", "support"]

CARD_QSS = """
QLabel { color: #f1f5f9; font-size: 12px; }
QLabel#title { color: #E3B96A; font-size: 13px; font-weight: 800; }
QLabel#dim { color: #a9b6cc; }
QPushButton { background: rgba(197,160,89,0.20); color: #ffffff; border: 1px solid rgba(197,160,89,0.55);
              border-radius: 6px; padding: 2px 8px; font-size: 11px; }
QPushButton:hover { background: rgba(197,160,89,0.38); }
QCheckBox { color: #f1f5f9; font-size: 12px; }
"""


class _Async(QObject):
    """Run fn() in a daemon thread, deliver result to the GUI thread."""
    finished = pyqtSignal(str, object)

    def __init__(self, kind, fn, parent=None):
        super().__init__(parent)
        self.kind, self._fn = kind, fn

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            res = self._fn()
        except Exception:
            res = None
        try:
            self.finished.emit(self.kind, res)
        except RuntimeError:
            pass


# --------------------------------------------------------------------- dialogs

class _GodSelectDialog(QDialog):
    """Searchable single/multi select of SMITE 2 god names."""

    def __init__(self, names, initial=(), multi=True, title="Боги", parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.resize(320, 420)
        self.multi = multi
        self._all = sorted(set(names))
        lay = QVBoxLayout(self)
        self.search = QLineEdit(); self.search.setPlaceholderText("Поиск...")
        lay.addWidget(self.search)
        self.listw = QListWidget()
        self.listw.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection if multi
                                    else QAbstractItemView.SelectionMode.SingleSelection)
        lay.addWidget(self.listw)
        self._initial = {str(x).lower() for x in initial}
        self._fill("")
        self.search.textChanged.connect(self._fill)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.setStyleSheet("QDialog{background:#111827;} QLabel,QCheckBox{color:#e5e7eb;} "
                           "QLineEdit,QListWidget{background:#0b1220;color:#e5e7eb;border:1px solid #334155;} "
                           "QListWidget::item:selected{background:#C5A059;color:#111827;}")

    def _fill(self, text):
        text = (text or "").strip().lower()
        self.listw.clear()
        for n in self._all:
            if text and text not in n.lower():
                continue
            it = QListWidgetItem(n)
            self.listw.addItem(it)
            if n.lower() in self._initial:
                it.setSelected(True)

    def selected_names(self):
        return [it.text() for it in self.listw.selectedItems()]


class TierListDialog(QDialog):
    """Tier list (S..D by win rate) for a role/rank from SmiteBrain."""

    RANKS = ["master", "obsidian", "demigod"]

    def __init__(self, advisor, role=None, parent=None):
        super().__init__(parent)
        self.advisor = advisor
        self.setWindowTitle("Тир-лист — SmiteBrain")
        self.resize(480, 560)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setStyleSheet("QDialog{background:#111827;} QLabel{color:#e5e7eb;} "
                           "QComboBox,QTableWidget{background:#0b1220;color:#e5e7eb;border:1px solid #334155;} "
                           "QHeaderView::section{background:#1e293b;color:#C5A059;border:0;padding:4px;} "
                           "QTableWidget::item:selected{background:#C5A059;color:#111827;}")
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Роль:"))
        self.cmb_role = QComboBox(); self.cmb_role.addItems(["all"] + ROLES)
        self.cmb_role.setCurrentText(role if role in ROLES else "all")
        row.addWidget(self.cmb_role)
        row.addWidget(QLabel("Ранг:"))
        self.cmb_rank = QComboBox(); self.cmb_rank.addItems(self.RANKS); self.cmb_rank.setCurrentText("master")
        row.addWidget(self.cmb_rank)
        row.addStretch(1)
        lay.addLayout(row)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Тир", "Бог", "Винрейт", "Пикрейт", "Игры"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 44); self.table.setColumnWidth(2, 70)
        self.table.setColumnWidth(3, 70); self.table.setColumnWidth(4, 55)
        lay.addWidget(self.table)
        self.lbl_note = QLabel("ranked Conquest · окно 30д · ≥50 игр · данные SmiteBrain")
        self.lbl_note.setStyleSheet("color:#94a3b8; font-size:10px;")
        lay.addWidget(self.lbl_note)
        self.cmb_role.currentIndexChanged.connect(self.refresh)
        self.cmb_rank.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        role = self.cmb_role.currentText()
        rank = self.cmb_rank.currentText()
        role_arg = None if role == "all" else role
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            rows = self.advisor.tier_list(role=role_arg, rank=rank, limit=40, min_games=50, pool=80)
        finally:
            QApplication.restoreOverrideCursor()
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [r.get("tier", ""), r.get("name", ""),
                    f"{r['win_rate']*100:.1f}%" if isinstance(r.get("win_rate"), (int, float)) else "—",
                    f"{r['pick_rate']*100:.1f}%" if isinstance(r.get("pick_rate"), (int, float)) else "—",
                    str(r.get("games", ""))]
            for j, val in enumerate(vals):
                it = QTableWidgetItem(val)
                if j != 1:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(i, j, it)
        if not rows:
            self.lbl_note.setText("Нет данных (мало игр) — данные SmiteBrain")


# ----------------------------------------------------------------- overlay card

class OverlayCard(QWidget):
    """Small frameless always-on-top card (dark, opaque, draggable)."""

    def __init__(self, key, config, on_change=None, parent=None):
        super().__init__(parent)
        self.key = key
        self._cfg = config
        self._on_change = on_change
        self._drag = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(CARD_QSS)
        self.setFixedWidth(380)
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(10, 7, 10, 8)
        self._root.setSpacing(3)
        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(3)
        self._root.addLayout(self.body)

    def add_title(self, text=""):
        lbl = QLabel(text); lbl.setObjectName("title"); lbl.setWordWrap(True)
        self.body.addWidget(lbl)
        return lbl

    def _restore_pos(self):
        pos = self._cfg.get("assistant_pos_" + self.key)
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            try:
                self.move(int(pos[0]), int(pos[1]))
                return True
            except Exception:
                pass
        return False

    def place_default(self, anchor, y_off=0):
        """Place next to the main overlay if no saved position."""
        if self._restore_pos():
            return
        try:
            self.adjustSize()
            scr = QGuiApplication.primaryScreen().availableGeometry()
            x = anchor.right() + 12
            if x + self.width() > scr.right():
                x = anchor.left() - self.width() - 12
            x = max(scr.left(), min(x, scr.right() - self.width()))
            y = min(anchor.top() + y_off, scr.bottom() - self.height())
            y = max(scr.top(), y)
            self.move(x, y)
        except Exception:
            pass

    def _save_pos(self):
        self._cfg["assistant_pos_" + self.key] = [self.x(), self.y()]
        if self._on_change:
            try:
                self._on_change()
            except Exception:
                pass

    # drag
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton and self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag is not None:
            self._drag = None
            self._save_pos()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        r = self.rect()
        path.addRoundedRect(r.x() + 0.5, r.y() + 0.5, r.width() - 1.0, r.height() - 1.0, 9.0, 9.0)
        p.fillPath(path, QColor(10, 14, 20, 250))
        p.setPen(QPen(QColor(197, 160, 89, 210), 1.3))
        p.drawPath(path)
        p.end()


# --------------------------------------------------------------- overlay manager

class MinimapOverlay(QWidget):
    """Click-through overlay pinned over the in-game minimap: spawn/wave timers.

    Calibration (Alt+Shift manager → «Калибровать миникарту»): drag to move,
    drag the bottom-right corner to resize, Enter = save, Esc = cancel.
    Normal mode is transparent for mouse input, so minimap clicks work in game.
    """

    def __init__(self, ctx):
        super().__init__(None)
        self.ctx = ctx
        self.calibrating = False
        self._drag = None
        self._resizing = False
        self._drag_id = None
        self._orig_rect = None
        self._edit_points = {}
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._apply_rect_from_config()

    def _apply_rect_from_config(self):
        r = self.ctx._config.get("minimap_rect")
        scr = QGuiApplication.primaryScreen().availableGeometry()
        saved_size = self.ctx._config.get("minimap_screen")
        if isinstance(r, (list, tuple)) and len(r) == 4:
            try:
                x, y, w, h = (float(v) for v in r)
                # rescale if resolution changed since calibration
                if (isinstance(saved_size, (list, tuple)) and len(saved_size) == 2
                        and saved_size[0] and saved_size[1]):
                    kx = scr.width() / float(saved_size[0])
                    ky = scr.height() / float(saved_size[1])
                    if abs(kx - 1.0) > 0.01 or abs(ky - 1.0) > 0.01:
                        x, w = x * kx, w * kx
                        y, h = y * ky, h * ky
                w, h = max(80, int(w)), max(80, int(h))
                x = int(max(scr.left(), min(x, scr.right() - w)))
                y = int(max(scr.top(), min(y, scr.bottom() - h)))
                self.setGeometry(x, y, w, h)
                return
            except Exception:
                pass
        w = min(300, max(160, int(scr.width() * 0.16)))
        h = int(w * 0.92)
        self.setGeometry(scr.right() - w - 12, scr.top() + 80, w, h)

    def start_calibration(self):
        self._orig_rect = self.geometry()
        self._edit_points = {}
        self.calibrating = True
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, False)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        self.update()

    def finish_calibration(self, save=True):
        if not self.calibrating:
            return
        self.calibrating = False
        self._drag_id = None
        if save:
            g = self.geometry()
            scr = QGuiApplication.primaryScreen().availableGeometry()
            cfg = self.ctx._config
            cfg["minimap_rect"] = [g.x(), g.y(), g.width(), g.height()]
            cfg["minimap_screen"] = [scr.width(), scr.height()]
            if self._edit_points:
                pts = dict(cfg.get("minimap_points") or {})
                for k, v in self._edit_points.items():
                    pts[k] = [round(float(v[0]), 4), round(float(v[1]), 4)]
                cfg["minimap_points"] = pts
            self.ctx._save()
        elif self._orig_rect is not None:
            self.setGeometry(self._orig_rect)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
        self.show()
        self.update()
        self.ctx._apply_visibility()

    def _points(self):
        """Current marker points (config overrides + unsaved edits while calibrating)."""
        pts = dict(self.ctx._config.get("minimap_points") or {})
        if self.calibrating:
            pts.update(self._edit_points)
        return pts

    # ------------------------------------------------------------- painting

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if self.calibrating:
            p.setPen(QPen(QColor(227, 185, 106, 235), 2, Qt.PenStyle.DashLine))
            p.setBrush(QColor(197, 160, 89, 26))
            p.drawRoundedRect(1, 1, w - 2, h - 2, 8, 8)
            f = p.font(); f.setPointSize(8); f.setBold(True); p.setFont(f)
            fm = p.fontMetrics()
            # draggable marker handles (events + camps); labels alternate above/below
            _pts = self.ctx.qol.calibration_points(self._points())
            for _i, pt in enumerate(_pts):
                cx, cy = int(pt["pos"][0] * w), int(pt["pos"][1] * h)
                p.setPen(QPen(QColor(227, 185, 106, 240), 1))
                p.setBrush(QColor(227, 185, 106, 235) if pt["id"] == self._drag_id else QColor(10, 14, 20, 235))
                p.drawEllipse(cx - 7, cy - 7, 14, 14)
                lbl = pt["label"]
                tw = fm.horizontalAdvance(lbl) + 6
                tx = min(max(2, cx - tw // 2), w - tw - 2)
                ty = (cy - fm.height() - 12) if (_i % 2) else (cy + 9)
                ty = max(2, min(ty, h - fm.height() - 6))
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(10, 14, 20, 220))
                p.drawRoundedRect(tx, ty, tw, fm.height() + 3, 4, 4)
                p.setPen(QColor(241, 245, 249))
                p.drawText(tx + 3, ty + 1, tw - 6, fm.height() + 1, Qt.AlignmentFlag.AlignCenter, lbl)
            p.setPen(QColor(255, 255, 255, 235))
            p.drawText(self.rect().adjusted(8, 8, -8, -8),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       "Рамка на миникарту · тяни точки маркеров ·\nEnter — сохранить, Esc — отмена")
            p.fillRect(w - 14, h - 14, 12, 12, QColor(227, 185, 106, 220))
            p.end()
            return

        t = self.ctx.elapsed()
        if t is None:
            p.end()
            return
        f = p.font(); f.setPointSize(8); f.setBold(True); p.setFont(f)
        fm = p.fontMetrics()

        def pill(text, cx, cy, active=False):
            tw = fm.horizontalAdvance(text) + 12
            th = fm.height() + 6
            x = max(2, min(int(cx - tw / 2), w - tw - 2))
            y = max(2, min(int(cy - th / 2), h - th - 2))
            p.setPen(QPen(QColor(227, 185, 106, 210), 1))
            p.setBrush(QColor(227, 185, 106, 245) if active else QColor(10, 14, 20, 228))
            p.drawRoundedRect(x, y, tw, th, 6, 6)
            p.setPen(QColor(15, 20, 28) if active else QColor(241, 245, 249))
            p.drawText(x + 6, y + 3, tw - 12, th - 6, Qt.AlignmentFlag.AlignCenter, text)

        pts = self._points()
        if not self.ctx.no_roles:          # Conquest map markers (Joust map differs)
            # collapse markers at the same spot to the active / nearest upcoming one
            by_spot = {}
            for m in self.ctx.qol.minimap_markers(t, pts):
                key = (round(m["x"], 2), round(m["y"], 2))
                cur = by_spot.get(key)
                if cur is None:
                    by_spot[key] = m
                elif m.get("active") and not cur.get("active"):
                    by_spot[key] = m
                elif not cur.get("active") and m["in"] < cur["in"]:
                    by_spot[key] = m
            for m in by_spot.values():
                if m.get("active"):
                    pill(f"{m['label']} · СЕЙЧАС", m["x"] * w, m["y"] * h, active=True)
                else:
                    pill(f"{m['label']} {fmt_countdown(m['in'])}", m["x"] * w, m["y"] * h)
            now = time.time()
            for key, short, mx, my, _resp in self.ctx.qol.camp_points(pts):
                spawn_at = self.ctx._camp_timers.get(key)
                if not spawn_at:
                    continue
                left = spawn_at - now
                if left < -10:
                    continue
                if left <= 0:
                    pill(f"{short} · СЕЙЧАС", mx * w, my * h, active=True)
                else:
                    pill(f"{short} {fmt_countdown(left)}", mx * w, my * h)

        ws = self.ctx.qol.wave_state(t)
        if ws:
            text = f"Волна #{ws['wave_no']} · {fmt_countdown(ws['next_spawn_in'])}"
            tw = min(fm.horizontalAdvance(text) + 14, w - 8)
            th = fm.height() + 7
            x = max(2, (w - tw) // 2)
            y = h - th - 4
            p.setPen(QPen(QColor(227, 185, 106, 200), 1))
            p.setBrush(QColor(10, 14, 20, 225))
            p.drawRoundedRect(x, y, tw, th, 6, 6)
            p.setPen(QColor(241, 245, 249))
            p.drawText(x + 7, y + 3, tw - 14, th - 6, Qt.AlignmentFlag.AlignCenter, text)
        p.end()

    # ------------------------------------------------- calibration mouse/keys

    def mousePressEvent(self, event):
        if not self.calibrating or event.button() != Qt.MouseButton.LeftButton:
            return
        lp = event.position().toPoint()
        w, h = self.width(), self.height()
        # grab nearest marker handle?
        best, best_d = None, 15
        for pt in self.ctx.qol.calibration_points(self._points()):
            cx, cy = pt["pos"][0] * w, pt["pos"][1] * h
            d = ((lp.x() - cx) ** 2 + (lp.y() - cy) ** 2) ** 0.5
            if d <= best_d:
                best, best_d = pt["id"], d
        if best is not None:
            self._drag_id = best
            self.update()
            return
        gp = event.globalPosition().toPoint()
        if gp.x() >= self.geometry().right() - 16 and gp.y() >= self.geometry().bottom() - 16:
            self._resizing = True
            self._drag = gp
        else:
            self._drag = gp - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event):
        if not self.calibrating:
            return
        if self._drag_id is not None:
            w, h = max(1, self.width()), max(1, self.height())
            nx = min(1.0, max(0.0, event.position().x() / w))
            ny = min(1.0, max(0.0, event.position().y() / h))
            self._edit_points[self._drag_id] = [nx, ny]
            self.update()
            return
        if self._drag is None:
            return
        gp = event.globalPosition().toPoint()
        if self._resizing:
            g = self.geometry()
            g.setRight(max(g.left() + 80, gp.x()))
            g.setBottom(max(g.top() + 80, gp.y()))
            self.setGeometry(g)
        else:
            self.move(gp - self._drag)
        self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None
        self._resizing = False
        self._drag_id = None
        self.update()

    def keyPressEvent(self, event):
        if not self.calibrating:
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish_calibration(True)
        elif event.key() == Qt.Key.Key_Escape:
            self.finish_calibration(False)


class OverlayManagerCard(OverlayCard):
    """Alt+Shift in-game overlay manager (Blitz-style): switch overlays on/off."""

    ITEMS = (
        ("assistant_draft", "Драфт: совет по пику / тир-лист"),
        ("assistant_items", "Предметы, стартер, билды"),
        ("assistant_wave", "Таймеры (волна, фазы, события)"),
        ("assistant_jungle", "Маршрут леса (Conquest, лесник)"),
        ("assistant_minimap", "Миникарта: таймеры спаунов/волн (Alt+N)"),
    )

    def __init__(self, ctx, config, on_change=None):
        super().__init__("manager", config, on_change)
        self.ctx = ctx
        self.add_title("Оверлеи помощника · Alt+G")
        for key, text in self.ITEMS:
            cb = QCheckBox(text)
            cb.setChecked(bool(config.get(key, True)))
            cb.toggled.connect(lambda v, k=key: ctx.set_flag(k, v))
            self.body.addWidget(cb)
        row = QHBoxLayout()
        btn_tier = QPushButton("Тир-лист…")
        btn_tier.clicked.connect(ctx.open_tier_dialog)
        row.addWidget(btn_tier)
        btn_ref = QPushButton("Обновить")
        btn_ref.clicked.connect(ctx.refresh_all)
        row.addWidget(btn_ref)
        self.body.addLayout(row)
        row2 = QHBoxLayout()
        btn_cal = QPushButton("Калибровать миникарту")
        btn_cal.clicked.connect(ctx.start_minimap_calibration)
        row2.addWidget(btn_cal)
        btn_camp = QPushButton("Лагеря: зачистка…")
        btn_camp.clicked.connect(ctx.show_camp_menu)
        row2.addWidget(btn_camp)
        row2.addStretch(1)
        self.body.addLayout(row2)


# ------------------------------------------------------------ overlays controller

class AssistantOverlays(QObject):
    """Owns the Blitz-style assistant overlays and their automatic visibility."""

    def __init__(self, config, advisor, qol=None, on_change=None, anchor_provider=None, parent=None):
        super().__init__(parent)
        self._config = config
        self.advisor = advisor
        self.qol = qol or QoL()
        self._on_change = on_change
        self._anchor_provider = anchor_provider

        self.mode = "Conquest"
        self.no_roles = False
        self.phase = "idle"
        self.game_active = False
        self._clock_t0 = None
        self._allies = {}
        self._route_idx = 0
        self._last_advice = None
        self._camp_timers = {}
        self._async_jobs = []
        self._cards = {}
        self._manager = None

        self.role = config.get("assistant_role") or "jungle"
        if self.role not in ROLES:
            self.role = "jungle"
        self.enemies = list(config.get("assistant_enemies") or [])
        self.my_god = config.get("assistant_my_god") or ""

        self._build_draft()
        self._build_items()
        self._build_timers()
        self._build_jungle()
        self.minimap = MinimapOverlay(self)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        self._refresh_static_texts()
        self._apply_visibility()

    # ------------------------------------------------------------ build cards

    def _new_card(self, key):
        c = OverlayCard(key, self._config, self._on_change)
        self._cards[key] = c
        return c

    def _build_draft(self):
        c = self._new_card("draft")
        self.lbl_draft_title = c.add_title("Драфт")
        row = QHBoxLayout()
        self.btn_role = QPushButton("РОЛЬ: JUNGLE")
        self.btn_role.clicked.connect(self._cycle_role)
        row.addWidget(self.btn_role)
        self.btn_enemies = QPushButton("Враги: —")
        self.btn_enemies.clicked.connect(self._pick_enemies)
        row.addWidget(self.btn_enemies, 1)
        self.btn_tier = QPushButton("Тир-лист")
        self.btn_tier.clicked.connect(self.open_tier_dialog)
        row.addWidget(self.btn_tier)
        c.body.addLayout(row)
        self.lbl_mode_note = QLabel(""); self.lbl_mode_note.setObjectName("dim"); self.lbl_mode_note.setWordWrap(True)
        c.body.addWidget(self.lbl_mode_note)
        self.lbl_mygod = QLabel("Мой бог: —"); c.body.addWidget(self.lbl_mygod)
        self.lbl_allies = QLabel("Союзники: —"); self.lbl_allies.setObjectName("dim"); self.lbl_allies.setWordWrap(True)
        c.body.addWidget(self.lbl_allies)
        self.lbl_picks = QLabel("Совет по пику: —"); self.lbl_picks.setWordWrap(True)
        c.body.addWidget(self.lbl_picks)
        self.lbl_mymatch = QLabel(""); self.lbl_mymatch.setObjectName("dim"); self.lbl_mymatch.setWordWrap(True)
        c.body.addWidget(self.lbl_mymatch)
        self.lbl_tier = QLabel(""); self.lbl_tier.setObjectName("dim"); self.lbl_tier.setWordWrap(True)
        c.body.addWidget(self.lbl_tier)

    def _build_items(self):
        c = self._new_card("items")
        head = QHBoxLayout()
        self.lbl_items_title = QLabel("Предметы"); self.lbl_items_title.setObjectName("title")
        head.addWidget(self.lbl_items_title, 1)
        self.btn_items = QPushButton("Обновить")
        self.btn_items.clicked.connect(self.refresh_items)
        head.addWidget(self.btn_items)
        c.body.addLayout(head)
        self.lbl_items = QLabel("—"); self.lbl_items.setWordWrap(True); c.body.addWidget(self.lbl_items)
        self.lbl_items_src = QLabel(""); self.lbl_items_src.setObjectName("dim"); self.lbl_items_src.setWordWrap(True)
        c.body.addWidget(self.lbl_items_src)
        self.lbl_loadout = QLabel(""); self.lbl_loadout.setWordWrap(True); c.body.addWidget(self.lbl_loadout)
        self.lbl_builds = QLabel(""); self.lbl_builds.setObjectName("dim"); self.lbl_builds.setWordWrap(True)
        c.body.addWidget(self.lbl_builds)

    def _build_timers(self):
        c = self._new_card("timers")
        c.add_title("Таймеры")
        self.lbl_wave = QLabel("Волна: —"); self.lbl_wave.setWordWrap(True); c.body.addWidget(self.lbl_wave)
        self.lbl_events = QLabel("—"); self.lbl_events.setObjectName("dim"); self.lbl_events.setWordWrap(True)
        c.body.addWidget(self.lbl_events)

    def _build_jungle(self):
        c = self._new_card("jungle")
        c.add_title("Маршрут леса")
        nav = QHBoxLayout()
        self.btn_prev = QPushButton("◀"); self.btn_prev.setFixedWidth(28); self.btn_prev.clicked.connect(lambda: self._step_route(-1))
        nav.addWidget(self.btn_prev)
        self.lbl_route = QLabel("—"); self.lbl_route.setWordWrap(True); nav.addWidget(self.lbl_route, 1)
        self.btn_next = QPushButton("▶"); self.btn_next.setFixedWidth(28); self.btn_next.clicked.connect(lambda: self._step_route(1))
        nav.addWidget(self.btn_next)
        c.body.addLayout(nav)

    # -------------------------------------------------------------- visibility

    def _anchor_rect(self):
        try:
            if self._anchor_provider:
                r = self._anchor_provider()
                if isinstance(r, QRect) and r.width() > 0:
                    return r
        except Exception:
            pass
        scr = QGuiApplication.primaryScreen().availableGeometry()
        return QRect(scr.left() + 100, scr.top() + 100, 260, 320)

    def _apply_visibility(self):
        cfg = self._config
        base = bool(cfg.get("assistant_enabled", True)) and self.game_active
        draft_phase = base and self.phase == "draft"
        ingame = base and self.phase == "ingame"
        flags = {
            "draft": draft_phase and bool(cfg.get("assistant_draft", True)),
            "items": ingame and bool(cfg.get("assistant_items", True)) and bool(self.my_god),
            "timers": ingame and bool(cfg.get("assistant_wave", True)),
            "jungle": ingame and bool(cfg.get("assistant_jungle", True))
                      and (not self.no_roles) and self.role == "jungle",
        }
        anchor = self._anchor_rect()
        y_off = 0
        for key in ("draft", "items", "timers", "jungle"):
            c = self._cards[key]
            if flags[key]:
                if not c.isVisible():
                    c.adjustSize()
                    c.place_default(anchor, y_off)
                    c.show()
                c.raise_()
                y_off += max(c.height(), 40) + 8
            elif c.isVisible():
                c.hide()
        mm = ingame and bool(cfg.get("assistant_minimap", True))
        if mm:
            if not self.minimap.isVisible():
                self.minimap.show()
        elif self.minimap.isVisible() and not self.minimap.calibrating:
            self.minimap.hide()
        if not base and self._manager is not None and self._manager.isVisible():
            self._manager.hide()

    # --------------------------------------------------------- lifecycle API

    def set_game_active(self, active):
        self.game_active = bool(active)
        self._apply_visibility()
        if self.game_active:
            if self.phase == "draft":
                self.refresh_draft()
            elif self.phase == "ingame":
                self.refresh_items()
                self._tick()

    def set_phase(self, phase):
        """'idle' (menus) | 'draft' (champion select) | 'ingame' (match InProgress)."""
        phase = phase if phase in ("idle", "draft", "ingame") else "idle"
        self.phase = phase
        self._apply_visibility()
        if phase == "draft":
            self.refresh_draft()
        elif phase == "ingame":
            self.refresh_items()
            self._tick()

    def on_clock_start(self, epoch=None):
        try:
            self._clock_t0 = float(epoch) if epoch else time.time()
        except (TypeError, ValueError):
            self._clock_t0 = time.time()
        self._route_idx = 0
        self._camp_timers.clear()
        self.set_phase("ingame")
        self._tick()

    def on_clock_stop(self):
        self._clock_t0 = None
        self.set_phase("idle")

    def set_mode(self, mode):
        mode = str(mode or "Conquest")
        if mode == self.mode:
            return
        self.mode = mode
        self.no_roles = mode not in ("Conquest", "")
        self._refresh_static_texts()
        self._apply_visibility()
        self.refresh_draft()
        self.refresh_items()

    def set_my_god(self, god_name):
        if not god_name:
            return
        self.my_god = str(god_name)
        self._config["assistant_my_god"] = self.my_god
        self._save()
        self._refresh_static_texts()
        self._apply_visibility()
        self.refresh_items()

    def on_ally_picked(self, slot, god_name):
        try:
            slot = int(slot)
        except Exception:
            return
        self._allies[slot] = str(god_name)
        if slot == 0 and not self.my_god:
            self.set_my_god(god_name)
        self._refresh_allies()

    def set_draft_roster(self, allies, enemies):
        """Draft roster from game log (LogHWBanPickDraft locked lines): auto-fill enemies."""
        names = [str(g) for g in (enemies or []) if g][:5]
        if names == list(self.enemies):
            return
        self.enemies = names
        self._config["assistant_enemies"] = names
        self._save()
        self._refresh_static_texts()
        self.refresh_draft()
        self.refresh_items()

    def clear_draft(self):
        self._allies.clear()
        self._refresh_allies()

    def effective_role(self):
        return None if self.no_roles else self.role

    def refresh_all(self):
        self._refresh_static_texts()
        self.refresh_draft()
        self.refresh_items()
        self._tick()

    def set_flag(self, key, value):
        self._config[key] = bool(value)
        self._save()
        self._apply_visibility()
        if value:
            if key == "assistant_draft":
                self.refresh_draft()
            elif key == "assistant_items":
                self.refresh_items()
            elif key == "assistant_wave":
                self._tick()

    def apply_config(self, config):
        self._config = config
        # re-read persisted values (settings dialog may have changed them)
        self.role = config.get("assistant_role") or self.role
        if self.role not in ROLES:
            self.role = "jungle"
        self.enemies = list(config.get("assistant_enemies") or [])
        self.my_god = config.get("assistant_my_god") or self.my_god
        for c in self._cards.values():
            c._cfg = config
        self._refresh_static_texts()
        self._apply_visibility()
        self.refresh_draft()
        if config.get("assistant_items", True):
            self.refresh_items()

    # ------------------------------------------------------------ labels/text

    def _save(self):
        if self._on_change:
            try:
                self._on_change()
            except Exception:
                pass

    def _refresh_static_texts(self):
        if self.no_roles:
            self.btn_role.setText(f"РЕЖИМ: {self.mode.upper()} · БЕЗ РОЛЕЙ")
            self.btn_role.setToolTip("В этом режиме нет ролей — статистика без фильтра роли")
        else:
            self.btn_role.setText(f"РОЛЬ: {self.role.upper()}")
            self.btn_role.setToolTip("Клик — сменить роль")
        self.btn_enemies.setText("Враги: " + (", ".join(self.enemies) if self.enemies else "—"))
        note = f"Режим: {self.mode}"
        if self.no_roles:
            note += " · статистика: ranked Conquest (Joust-данных в API нет)"
        self.lbl_mode_note.setText(note)
        self.lbl_mygod.setText(f"Мой бог: {self.my_god or '—'}")
        self.lbl_items_title.setText(f"Предметы · {self.my_god or '—'} "
                                     f"({('все роли' if self.no_roles else self.role)})")
        self._refresh_allies()

    def _refresh_allies(self):
        if not self._allies:
            self.lbl_allies.setText("Союзники: —")
            return
        self.lbl_allies.setText("Союзники: " + ", ".join(f"{self._allies[k]} ({k})" for k in sorted(self._allies)))

    def _cycle_role(self):
        if self.no_roles:
            return
        i = (ROLES.index(self.role) + 1) % len(ROLES) if self.role in ROLES else 0
        self.role = ROLES[i]
        self._config["assistant_role"] = self.role
        self._save()
        self._refresh_static_texts()
        self._apply_visibility()
        self.refresh_draft()
        self.refresh_items()

    def _god_names(self):
        try:
            rows = self.advisor.client.names().get("rows") or []
            return sorted({r.get("name") for r in rows if r.get("type") == "god" and r.get("name")})
        except Exception:
            return []

    def _pick_enemies(self):
        names = self._god_names()
        if not names:
            return
        dlg = _GodSelectDialog(names, self.enemies, True, "Вражеские боги (до 5)", None)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.enemies = [n for n in dlg.selected_names()][:5]
            self._config["assistant_enemies"] = self.enemies
            self._save()
            self._refresh_static_texts()
            self.refresh_draft()
            self.refresh_items()

    def open_tier_dialog(self):
        if not self.advisor:
            return
        dlg = TierListDialog(self.advisor, None if self.no_roles else self.role, None)
        dlg.exec()

    def toggle_manager(self):
        if self._manager is None:
            self._manager = OverlayManagerCard(self, self._config, self._on_change)
        if self._manager.isVisible():
            self._manager.hide()
            return
        self._manager.adjustSize()
        cur = QCursor.pos()
        scr = QGuiApplication.primaryScreen().availableGeometry()
        x = max(scr.left(), min(cur.x() - 40, scr.right() - self._manager.width()))
        y = max(scr.top(), min(cur.y() - 20, scr.bottom() - self._manager.height()))
        self._manager.move(x, y)
        self._manager.show()
        self._manager.raise_()

    def toggle_minimap(self):
        """Hotkey: switch the minimap timers overlay on/off (persisted)."""
        self._config["assistant_minimap"] = not bool(self._config.get("assistant_minimap", True))
        self._save()
        self._apply_visibility()
        self._tick()

    def mark_camp(self, key, cleared_at=None):
        """Mark camp as cleared now → respawn countdown shown on the minimap."""
        resp = self.qol.respawn_for(key) or 180
        base = cleared_at if cleared_at is not None else time.time()
        self._camp_timers[key] = float(base) + float(resp)
        if self.minimap.isVisible():
            self.minimap.update()

    def reset_camps(self):
        self._camp_timers.clear()
        if self.minimap.isVisible():
            self.minimap.update()

    def show_camp_menu(self):
        """Popup menu: mark a camp as cleared / see respawn countdowns."""
        pts = self._config.get("minimap_points") or {}
        menu = QMenu()
        menu.setStyleSheet("QMenu{background:#111827;color:#e5e7eb;border:1px solid #C5A059;} "
                           "QMenu::item:selected{background:#C5A059;color:#111827;} "
                           "QMenu::separator{background:#334155;height:1px;margin:4px 8px;}")
        now = time.time()
        for key, short, _x, _y, resp in self.qol.camp_points(pts):
            left = (self._camp_timers.get(key) or 0.0) - now
            if left > 0:
                txt = f"{short} — осталось {fmt_countdown(left)} (клик — заново)"
            else:
                txt = f"{short} — зачищен → {fmt_countdown(resp or 180)}"
            act = menu.addAction(txt)
            act.triggered.connect(lambda checked=False, k=key: self.mark_camp(k))
        menu.addSeparator()
        menu.addAction("Сбросить таймеры лагерей").triggered.connect(self.reset_camps)
        menu.exec(QCursor.pos())

    def start_minimap_calibration(self):
        self.minimap.start_calibration()

    # ------------------------------------------------------------ draft fetch

    def refresh_draft(self):
        if not self.advisor:
            return
        role, enemies, my_god = self.effective_role(), list(self.enemies), self.my_god

        def job():
            tiers = self.advisor.tier_list(role=role, limit=80)
            picks = self.advisor.pick_recommendations(role, enemies, limit=3) if (enemies and role) else []
            tw = self.advisor.team_winrates(list(self._allies.values())) if self._allies else []
            mv = self.advisor.matchups_vs(my_god, enemies) if (my_god and enemies) else []
            return {"picks": picks, "allies": tw, "my_matchups": mv, "tiers": tiers}

        w = _Async("draft", job); w.finished.connect(self._on_draft); self._async_jobs.append(w); w.start()

    def _on_draft(self, kind, res):
        if not res:
            return
        tiers = res.get("tiers") or []
        picks = res.get("picks") or []
        role_word = "все роли" if self.no_roles else self.role.upper()
        if tiers:
            self.lbl_tier.setText("Тир-лист (" + role_word + "): " +
                                  " · ".join(f"{t['name']} {t['tier']} {t['win_rate']*100:.1f}%"
                                             for t in tiers[:4] if t.get("win_rate") is not None))
            if self.my_god:
                gid = self.advisor.client.resolve_id(self.my_god)
                mine = next((t for t in tiers if t.get("id") == gid), None)
                if mine:
                    self.lbl_mygod.setText(f"Мой бог: {self.my_god} — тир {mine['tier']}, "
                                           f"{mine['win_rate']*100:.1f}% ({mine['games']}и)")
        if picks:
            parts = []
            for p in picks:
                d = p.get("delta")
                ds = ("%+.1f%%" % (d * 100)) if isinstance(d, (int, float)) else ""
                parts.append(f"{p['name']} — {p['win_rate']*100:.1f}% ({p['games']}и {ds})")
            self.lbl_picks.setText("Против врагов брать: " + " · ".join(parts))
        elif tiers:
            top = [t for t in tiers[:3] if t.get("win_rate") is not None]
            self.lbl_picks.setText("Совет по пику: " +
                                   " · ".join(f"{t['name']} {t['win_rate']*100:.1f}% ({t['tier']})"
                                              for t in top))
        else:
            self.lbl_picks.setText("Совет по пику: нет данных")
        mm = []
        for m in res.get("my_matchups") or []:
            if isinstance(m.get("delta"), (int, float)):
                mm.append(f"{m['name']} {m['win_rate']*100:.1f}% ({m['delta']*100:+.1f}%)")
        self.lbl_mymatch.setText(("Мой бог против них: " + ", ".join(mm)) if mm else "")
        if self._cards["draft"].isVisible():
            self._cards["draft"].adjustSize()

    # ------------------------------------------------------------ items fetch

    def refresh_items(self):
        if not self.my_god:
            self.lbl_items.setText("— (выбери своего бога или дождись пика в драфте)")
            self.lbl_items_src.setText("")
            self.lbl_loadout.setText("")
            self.lbl_builds.setText("")
            return
        god, role, enemies = self.my_god, self.effective_role(), list(self.enemies)
        self.lbl_items.setText("Загрузка...")

        def job():
            return {
                "items": self.advisor.item_recommendations(god, role, enemies, limit=6),
                "variants": self.advisor.build_variants(god, role, enemies, limit=3),
                "loadout": self.advisor.loadout(god, role),
            }

        w = _Async("items", job); w.finished.connect(self._on_items); self._async_jobs.append(w); w.start()

    def _on_items(self, kind, res):
        if not res:
            return
        self._last_advice = res
        ir = res.get("items") or {}
        rows = ir.get("items") or []
        if rows:
            lines = []
            for r in rows:
                wr = r.get("win_rate")
                ws = f"{wr*100:.0f}%" if isinstance(wr, (int, float)) else "—"
                c = r.get("cost")
                cs = f" {c}g" if c else ""
                lines.append(f"• {r['name']}{cs} — {ws} ({r['games']}и)")
            self.lbl_items.setText("Против: " + (", ".join(self.enemies) if self.enemies else "всех") + "\n" + "\n".join(lines))
            src = ir.get("source")
            if src == "vs_enemies":
                note = f"по билдам против этих врагов (n={ir.get('sample')})"
            elif src == "builds":
                note = f"общие билды бога (n={ir.get('sample')})"
            else:
                note = "общая статистика бога"
            if ir.get("matched_note"):
                note += f" · против врагов мало данных ({ir.get('matched')})"
            self.lbl_items_src.setText(note + " · данные: SmiteBrain")
        else:
            self.lbl_items.setText("Нет данных по билдам.")
            self.lbl_items_src.setText("")

        lo = res.get("loadout") or {}
        parts = []
        if lo.get("starter"):
            st = lo["starter"][0]
            wr = st.get("win_rate")
            ws = f" {wr*100:.0f}%" if isinstance(wr, (int, float)) else ""
            parts.append(f"Стартер: {st['name']}{ws} ({st.get('games')}и)")
        if lo.get("relic"):
            parts.append("Реликвии: " + ", ".join(r["name"] for r in lo["relic"][:2]))
        if lo.get("curio"):
            parts.append("Курио: " + lo["curio"][0]["name"])
        self.lbl_loadout.setText(" · ".join(parts))

        bv = res.get("variants") or {}
        vs = bv.get("variants") or []
        blines = []
        for v in vs[:3]:
            wr = v.get("win_rate")
            ws = f"{wr*100:.0f}%" if isinstance(wr, (int, float)) else "—"
            fl = (" → " + ", ".join(x["name"] for x in (v.get("follow") or [])[:2])) if v.get("follow") else ""
            ve = v.get("vs_enemies")
            ex = f" · vs враги {ve['win_rate']*100:.0f}% ({ve['games']}и)" if (ve and isinstance(ve.get("win_rate"), (int, float))) else ""
            blines.append(f"• {v['lead_name']}{fl}: {ws} ({v['games']}и){ex}")
        self.lbl_builds.setText(("Билды (по 1-му предмету):\n" + "\n".join(blines)) if blines else "")
        if self._cards["items"].isVisible():
            self._cards["items"].adjustSize()

    # ---------------------------------------------------------------- timers

    def elapsed(self):
        if self._clock_t0 is None:
            return None
        return max(0.0, time.time() - self._clock_t0)

    def _tick(self):
        if getattr(self, "_camp_timers", None):
            _now = time.time()
            for _k in [k for k, at in self._camp_timers.items() if _now > at + 10]:
                self._camp_timers.pop(_k, None)
        t = self.elapsed()
        if t is None:
            self.lbl_wave.setText("Волна: — (ждём старт матча)")
            self.lbl_events.setText("—")
        else:
            ws = self.qol.wave_state(t)
            if ws:
                txt = (f"Волна #{ws['wave_no']} · след. через {fmt_countdown(ws['next_spawn_in'])} "
                       f"· mid {fmt_countdown(ws['next_mid_contact_in'])} / side {fmt_countdown(ws['next_side_contact_in'])}")
                if ws.get("next_brute_at") is not None:
                    txt += f" · брут через {fmt_countdown(ws['next_brute_at'] - t)}"
                self.lbl_wave.setText(txt)
            evs = self.qol.upcoming_clock_events(t, horizon=300, limit=3)
            self.lbl_events.setText(" | ".join(f"{fmt_countdown(e['in'])}: {e['label']}" for e in evs) or "—")
        self._refresh_route()
        if getattr(self, "minimap", None) is not None and self.minimap.isVisible():
            self.minimap.update()

    def _route_steps(self):
        return self.qol.route("jungle")

    def _step_route(self, delta):
        steps = self._route_steps()
        if not steps:
            return
        self._route_idx = max(0, min(len(steps) - 1, self._route_idx + delta))
        self._refresh_route()

    def _refresh_route(self):
        steps = self._route_steps()
        if not steps:
            self.lbl_route.setText("—")
            return
        i = min(self._route_idx, len(steps) - 1)
        st = steps[i]
        note = f" — {st.get('note')}" if st.get("note") else ""
        resp = self.qol.respawn_for(st.get("camp")) if st.get("camp") else None
        rs = f" · респ ~{fmt_clock(resp)}" if resp else ""
        self.lbl_route.setText(f"{i+1}/{len(steps)}: {st.get('name','')}{note}{rs}")

    # ------------------------------------------------------------ advice menu

    def show_advice_menu(self):
        """Alt+I popup: current items/loadout/build advice at the cursor."""
        if not self.my_god:
            return
        if self._last_advice is None:
            self.refresh_items()
            return
        res = self._last_advice
        ir = res.get("items") or {}
        menu = QMenu()
        menu.setStyleSheet("QMenu{background:#111827;color:#e5e7eb;border:1px solid #C5A059;} "
                           "QMenu::item:disabled{color:#94a3b8;} "
                           "QMenu::item:selected{background:#C5A059;color:#111827;} "
                           "QMenu::separator{background:#334155;height:1px;margin:4px 8px;}")

        def add(text):
            act = menu.addAction(text)
            act.setEnabled(False)
            return act

        rw = "все роли" if self.no_roles else self.role
        add(f"— {self.my_god} ({rw}) · {self.mode} · враги: {', '.join(self.enemies) if self.enemies else '—'} —")
        rows = ir.get("items") or []
        if rows:
            for r in rows:
                wr = r.get("win_rate")
                ws = f"{wr*100:.0f}%" if isinstance(wr, (int, float)) else "—"
                add(f"  • {r['name']} — {ws} ({r['games']}и)")
        else:
            add("  нет данных по предметам")
        lo = res.get("loadout") or {}
        if lo.get("starter") or lo.get("relic") or lo.get("curio"):
            menu.addSeparator()
            if lo.get("starter"):
                add("  Стартер: " + lo["starter"][0]["name"])
            if lo.get("relic"):
                add("  Реликвии: " + ", ".join(r["name"] for r in lo["relic"][:2]))
            if lo.get("curio"):
                add("  Курио: " + lo["curio"][0]["name"])
        bv = (res.get("variants") or {}).get("variants") or []
        if bv:
            menu.addSeparator()
            for v in bv[:3]:
                wr = v.get("win_rate")
                ws = f"{wr*100:.0f}%" if isinstance(wr, (int, float)) else "—"
                add(f"  Билд {v['lead_name']}: {ws} ({v['games']}и)")
        menu.addSeparator()
        menu.addAction("Обновить").triggered.connect(self.refresh_items)
        menu.addAction("Лагеря: отметить зачистку…").triggered.connect(self.show_camp_menu)
        menu.addAction("Менеджер оверлеев (Alt+G)").triggered.connect(self.toggle_manager)
        menu.addAction("Тир-лист…").triggered.connect(self.open_tier_dialog)
        menu.exec(QCursor.pos())
