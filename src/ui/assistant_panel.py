"""KuzenBot Assistant panel — SmiteBrain draft/items advice + match clock QoL.

Small always-on-top frameless window, independent from the main build overlay:
  * DRFT  — counter-pick recommendations against the enemy gods you pick,
  * ITEMS — recommended core items for your god vs the enemy team (SmiteBrain),
  * QoL   — wave timer, match-clock events, jungle route.

All network calls happen in a background thread; results are delivered via Qt signals.
"""
from __future__ import annotations

import threading

from PyQt6.QtCore import Qt, QTimer, pyqtSignal, QObject, QPoint
from PyQt6.QtGui import QCursor, QPainter, QColor, QPen, QPainterPath
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
                             QFrame, QListWidget, QListWidgetItem, QLineEdit,
                             QDialog, QDialogButtonBox, QAbstractItemView, QSizePolicy,
                             QComboBox, QTableWidget, QTableWidgetItem, QHeaderView,
                             QMenu, QApplication)

from core.qol import QoL, fmt_countdown, fmt_clock

ROLES = ["jungle", "solo", "mid", "carry", "support"]

PANEL_QSS = """
QWidget#assistantRoot { background: transparent; }
QLabel { color: #f1f5f9; font-size: 12px; }
QLabel#title { color: #E3B96A; font-size: 15px; font-weight: 800; }
QLabel#section { color: #E3B96A; font-size: 10px; font-weight: 800; letter-spacing: 1px; }
QLabel#dim { color: #a9b6cc; }
QPushButton { background: rgba(197,160,89,0.20); color: #ffffff; border: 1px solid rgba(197,160,89,0.55);
              border-radius: 6px; padding: 3px 9px; font-size: 12px; }
QPushButton:hover { background: rgba(197,160,89,0.38); }
QPushButton#mini { padding: 1px 6px; font-family: Consolas; }
QFrame#sec { background: rgba(255,255,255,0.06); border: 1px solid rgba(255,255,255,0.10); border-radius: 6px; }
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
        self.search = QLineEdit()
        self.search.setPlaceholderText("Поиск...")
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

    def __init__(self, advisor, role="jungle", parent=None):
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
        self.cmb_role = QComboBox(); self.cmb_role.addItems(ROLES)
        if role in ROLES: self.cmb_role.setCurrentText(role)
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
        self.table.setColumnWidth(0, 44); self.table.setColumnWidth(2, 70); self.table.setColumnWidth(3, 70); self.table.setColumnWidth(4, 55)
        lay.addWidget(self.table)
        self.lbl_note = QLabel("ranked Conquest · окно 30д · ≥50 игр · данные SmiteBrain")
        self.lbl_note.setStyleSheet("color:#94a3b8; font-size:10px;")
        lay.addWidget(self.lbl_note)
        self.cmb_role.currentIndexChanged.connect(self.refresh)
        self.cmb_rank.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        role = self.cmb_role.currentText(); rank = self.cmb_rank.currentText()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            rows = self.advisor.tier_list(role=role, rank=rank, limit=40, min_games=50, pool=80)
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
                if j != 1: it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(i, j, it)
        if not rows:
            self.lbl_note.setText("Нет данных (мало игр) — данные SmiteBrain")


class AssistantPanel(QWidget):
    def __init__(self, config, advisor, qol=None, on_change=None, parent=None, on_hide=None):
        super().__init__(parent)
        self._config = config
        self.advisor = advisor
        self.qol = qol or QoL()
        self._on_change = on_change
        self._on_hide = on_hide
        self._drag_pos = None
        self._clock_t0 = None
        self._allies = {}         # slot -> god name
        self._route_idx = 0
        self._items_cache = None
        self._draft_cache = None
        self._last_advice = None
        self.phase = "lobby"
        self._async_jobs = []

        self.setObjectName("assistantRoot")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(PANEL_QSS)
        self.setFixedWidth(400)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.mode = "Conquest"
        self.no_roles = False

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        # --- header (draggable)
        head = QHBoxLayout()
        title = QLabel("SmiteBrain · Драфт"); title.setObjectName("title")
        self._title = title
        head.addWidget(title)
        head.addStretch(1)
        self.btn_hide = QPushButton("–"); self.btn_hide.setObjectName("mini"); self.btn_hide.setFixedWidth(24)
        self.btn_hide.clicked.connect(self._hide_clicked)
        head.addWidget(self.btn_hide)
        root.addLayout(head)

        # --- draft section
        self.draft_box = QFrame(); self.draft_box.setObjectName("sec")
        db = QVBoxLayout(self.draft_box); db.setContentsMargins(8, 6, 8, 6); db.setSpacing(3)
        r1 = QHBoxLayout()
        self.lbl_role = QPushButton("РОЛЬ: JUNGLE")
        self.lbl_role.setToolTip("Клик — сменить роль")
        self.lbl_role.clicked.connect(self._cycle_role)
        r1.addWidget(self.lbl_role)
        self.btn_enemies = QPushButton("Враги: —")
        self.btn_enemies.clicked.connect(self._pick_enemies)
        r1.addWidget(self.btn_enemies, 1)
        self.btn_tier = QPushButton("Тир-лист")
        self.btn_tier.clicked.connect(self._open_tiers)
        r1.addWidget(self.btn_tier)
        db.addLayout(r1)
        self.lbl_mygod = QLabel("Мой бог: —")
        db.addWidget(self.lbl_mygod)
        self.lbl_mode_note = QLabel(""); self.lbl_mode_note.setObjectName("dim")
        self.lbl_mode_note.setWordWrap(True)
        db.addWidget(self.lbl_mode_note)
        self.lbl_allies = QLabel("Союзники: —"); self.lbl_allies.setObjectName("dim")
        db.addWidget(self.lbl_allies)
        self.lbl_picks = QLabel("Против врагов брать: —"); self.lbl_picks.setWordWrap(True)
        db.addWidget(self.lbl_picks)
        self.lbl_tier = QLabel("Тир-лист: —"); self.lbl_tier.setObjectName("dim"); self.lbl_tier.setWordWrap(True)
        db.addWidget(self.lbl_tier)
        self.lbl_mymatch = QLabel(""); self.lbl_mymatch.setObjectName("dim"); self.lbl_mymatch.setWordWrap(True)
        db.addWidget(self.lbl_mymatch)
        root.addWidget(self.draft_box)

        # --- items section
        self.items_box = QFrame(); self.items_box.setObjectName("sec")
        ib = QVBoxLayout(self.items_box); ib.setContentsMargins(8, 6, 8, 6); ib.setSpacing(3)
        h2 = QHBoxLayout()
        lt = QLabel("ПРЕДМЕТЫ"); lt.setObjectName("section"); h2.addWidget(lt); h2.addStretch(1)
        self.btn_items = QPushButton("Обновить"); self.btn_items.clicked.connect(self.refresh_items)
        h2.addWidget(self.btn_items)
        ib.addLayout(h2)
        self.lbl_items = QLabel("—"); self.lbl_items.setWordWrap(True)
        ib.addWidget(self.lbl_items)
        self.lbl_items_src = QLabel(""); self.lbl_items_src.setObjectName("dim")
        ib.addWidget(self.lbl_items_src)
        self.lbl_loadout = QLabel(""); self.lbl_loadout.setWordWrap(True)
        ib.addWidget(self.lbl_loadout)
        self.lbl_builds = QLabel(""); self.lbl_builds.setObjectName("dim"); self.lbl_builds.setWordWrap(True)
        ib.addWidget(self.lbl_builds)
        root.addWidget(self.items_box)

        # --- wave timer + clock events
        self.timers_box = QFrame(); self.timers_box.setObjectName("sec")
        tb = QVBoxLayout(self.timers_box); tb.setContentsMargins(8, 6, 8, 6); tb.setSpacing(3)
        lt2 = QLabel("ТАЙМЕРЫ"); lt2.setObjectName("section"); tb.addWidget(lt2)
        self.lbl_wave = QLabel("Волна: —"); self.lbl_wave.setWordWrap(True)
        tb.addWidget(self.lbl_wave)
        self.lbl_events = QLabel("—"); self.lbl_events.setObjectName("dim"); self.lbl_events.setWordWrap(True)
        tb.addWidget(self.lbl_events)
        root.addWidget(self.timers_box)

        # --- jungle route
        self.jungle_box = QFrame(); self.jungle_box.setObjectName("sec")
        jb = QVBoxLayout(self.jungle_box); jb.setContentsMargins(8, 6, 8, 6); jb.setSpacing(3)
        lt3 = QLabel("МАРШРУТ ЛЕСА"); lt3.setObjectName("section"); jb.addWidget(lt3)
        nav = QHBoxLayout()
        self.btn_prev = QPushButton("◀"); self.btn_prev.setFixedWidth(26); self.btn_prev.clicked.connect(lambda: self._step_route(-1))
        nav.addWidget(self.btn_prev)
        self.lbl_route = QLabel("—"); self.lbl_route.setWordWrap(True); self.lbl_route.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        nav.addWidget(self.lbl_route, 1)
        self.btn_next = QPushButton("▶"); self.btn_next.setFixedWidth(26); self.btn_next.clicked.connect(lambda: self._step_route(1))
        nav.addWidget(self.btn_next)
        jb.addLayout(nav)
        root.addWidget(self.jungle_box)

        self._timer = QTimer(self); self._timer.setInterval(1000); self._timer.timeout.connect(self._tick_timers)
        self._timer.start()

        self.apply_config(config)
        self.load_state_from_config()
        self._refresh_static_texts()

    def _hide_clicked(self):
        """'–' button: disable the panel (persisted) and tell the controller."""
        self.hide()
        if self._on_hide:
            try:
                self._on_hide()
            except Exception:
                pass

    # ------------------------------------------------------------- config

    def apply_config(self, config):
        self._config = config
        self._apply_visibility()
        self.setWindowOpacity(0.97)

    def _apply_visibility(self):
        cfg = self._config
        in_game = (getattr(self, "phase", "lobby") == "ingame")
        self.draft_box.setVisible(bool(cfg.get("assistant_draft", True)) and not in_game)
        self.items_box.setVisible(bool(cfg.get("assistant_items", True)))
        self.timers_box.setVisible(bool(cfg.get("assistant_wave", True)) and in_game)
        self.jungle_box.setVisible(bool(cfg.get("assistant_jungle", True)) and in_game)
        if hasattr(self, "_title"):
            _mode = getattr(self, "mode", "Conquest")
            self._title.setText(f"SmiteBrain · {_mode} · " + ("В игре" if in_game else "Драфт"))

    def set_phase(self, phase):
        """'lobby' (draft/menus) → драфт-интерфейс; 'ingame' → предметы/таймеры/маршрут."""
        phase = "ingame" if phase == "ingame" else "lobby"
        if phase == getattr(self, "phase", None):
            return
        self.phase = phase
        self._apply_visibility()
        if phase == "lobby":
            self.refresh_draft()
        else:
            self._tick_timers()

    def set_mode(self, mode):
        """Game mode from the log (Conquest / Joust / Arena / ...)."""
        mode = str(mode or "Conquest")
        if mode == getattr(self, "mode", None):
            return
        self.mode = mode
        self.no_roles = mode not in ("Conquest", "")
        self._apply_visibility()
        self._refresh_static_texts()
        self.refresh_draft()
        self.refresh_items()

    def effective_role(self):
        """Role used for stats; None (all roles) in modes without roles (Joust etc.)."""
        return None if getattr(self, "no_roles", False) else self.role

    def _save(self):
        if self._on_change:
            try: self._on_change()
            except Exception: pass

    def load_state_from_config(self):
        self.role = self._config.get("assistant_role") or "jungle"
        if self.role not in ROLES: self.role = "jungle"
        self.enemies = list(self._config.get("assistant_enemies") or [])
        self.my_god = self._config.get("assistant_my_god") or ""

    # ----------------------------------------------------------- set state

    def set_my_god(self, god_name):
        if not god_name: return
        self.my_god = str(god_name)
        self._config["assistant_my_god"] = self.my_god
        self._save()
        self._refresh_static_texts()
        self.refresh_items()

    def on_ally_picked(self, slot, god_name):
        try: slot = int(slot)
        except Exception: return
        self._allies[slot] = str(god_name)
        if slot == 0 and not self.my_god:
            self.set_my_god(god_name)
        self._refresh_allies()

    def clear_draft(self):
        self._allies.clear(); self._refresh_allies()

    def on_clock_start(self):
        self._clock_t0 = __import__("time").time()
        self._route_idx = 0
        self.set_phase("ingame")
        self._tick_timers(); self._refresh_route()
        self.refresh_items()

    def on_clock_stop(self):
        self._clock_t0 = None
        self.set_phase("lobby")

    def elapsed(self):
        if self._clock_t0 is None: return None
        return max(0.0, __import__("time").time() - self._clock_t0)

    # ------------------------------------------------------------- refresh

    def _refresh_static_texts(self):
        if getattr(self, "no_roles", False):
            self.lbl_role.setText(f"РЕЖИМ: {self.mode.upper()} · БЕЗ РОЛЕЙ")
            self.lbl_role.setToolTip("В этом режиме нет ролей — статистика без фильтра роли")
        else:
            self.lbl_role.setText(f"РОЛЬ: {self.role.upper()}")
            self.lbl_role.setToolTip("Клик — сменить роль")
        self.lbl_mygod.setText(f"Мой бог: {self.my_god or '—'}")
        en = ", ".join(self.enemies) if self.enemies else "—"
        self.btn_enemies.setText(f"Враги: {en}")
        if hasattr(self, "lbl_mode_note"):
            note = f"Режим: {self.mode}"
            if getattr(self, "no_roles", False):
                note += " · статистика: ranked Conquest (Joust-данных в API нет)"
            self.lbl_mode_note.setText(note)
        self._refresh_allies()

    def _refresh_allies(self):
        if not self._allies:
            self.lbl_allies.setText("Союзники: —"); return
        names = [self._allies[k] for k in sorted(self._allies)]
        self.lbl_allies.setText("Союзники: " + ", ".join(f"{self._allies[k]} ({k})" for k in sorted(self._allies)) if names else "Союзники: —")

    def _cycle_role(self):
        if getattr(self, "no_roles", False):
            return
        i = (ROLES.index(self.role) + 1) % len(ROLES) if self.role in ROLES else 0
        self.role = ROLES[i]
        self._config["assistant_role"] = self.role
        self._save(); self._refresh_static_texts(); self.refresh_draft(); self.refresh_items()

    def _pick_enemies(self):
        names = self._god_names()
        if not names: return
        dlg = _GodSelectDialog(names, self.enemies, True, "Вражеские боги (до 5)", self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.enemies = [n for n in dlg.selected_names()][:5]
            self._config["assistant_enemies"] = self.enemies
            self._save(); self._refresh_static_texts()
            self.refresh_draft(); self.refresh_items()

    def _god_names(self):
        try:
            rows = self.advisor.client.names().get("rows") or []
            return sorted({r.get("name") for r in rows if r.get("type") == "god" and r.get("name")})
        except Exception:
            return []

    # ---- draft (async)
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
        role_word = "все роли" if getattr(self, "no_roles", False) else self.role.upper()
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

    # ---- items (async)
    def refresh_items(self):
        if not self.my_god:
            self.lbl_items.setText("— (выбери своего бога или дождись пика в драфте)"); return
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
            if src == "vs_enemies": note = f"по билдам против этих врагов (n={ir.get('sample')})"
            elif src == "builds": note = f"общие билды бога (n={ir.get('sample')})"
            else: note = "общая статистика бога"
            if ir.get("matched_note"): note += f" · против врагов мало данных ({ir.get('matched')})"
            self.lbl_items_src.setText(note + " · данные: SmiteBrain")
        else:
            self.lbl_items.setText("Нет данных по билдам."); self.lbl_items_src.setText("")

        # starter / relics / curio
        lo = res.get("loadout") or {}
        parts = []
        if lo.get("starter"):
            st = lo["starter"][0]
            wr = st.get("win_rate"); ws = f" {wr*100:.0f}%" if isinstance(wr, (int, float)) else ""
            parts.append(f"Стартер: {st['name']}{ws} ({st.get('games')}и)")
        if lo.get("relic"):
            parts.append("Реликвии: " + ", ".join(r["name"] for r in lo["relic"][:2]))
        if lo.get("curio"):
            parts.append("Курио: " + lo["curio"][0]["name"])
        self.lbl_loadout.setText(" · ".join(parts))

        # build variants
        bv = res.get("variants") or {}
        vs = bv.get("variants") or []
        blines = []
        for v in vs[:3]:
            wr = v.get("win_rate"); ws = f"{wr*100:.0f}%" if isinstance(wr, (int, float)) else "—"
            fl = (" → " + ", ".join(x["name"] for x in (v.get("follow") or [])[:2])) if v.get("follow") else ""
            ve = v.get("vs_enemies")
            ex = f" · vs враги {ve['win_rate']*100:.0f}% ({ve['games']}и)" if (ve and isinstance(ve.get("win_rate"), (int, float))) else ""
            blines.append(f"• {v['lead_name']}{fl}: {ws} ({v['games']}и){ex}")
        self.lbl_builds.setText(("Билды (по 1-му предмету):\n" + "\n".join(blines)) if blines else "")

    # ---- timers
    def _tick_timers(self):
        t = self.elapsed()
        if t is None:
            self.lbl_wave.setText("Волна: — (ждём старт матча)")
            self.lbl_events.setText("—")
            return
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

    # ---- route
    def _route_steps(self):
        return self.qol.route(self.role if self.role == "jungle" else "jungle")

    def _step_route(self, delta):
        steps = self._route_steps()
        if not steps: return
        self._route_idx = max(0, min(len(steps) - 1, self._route_idx + delta))
        self._refresh_route()

    def _refresh_route(self):
        steps = self._route_steps()
        if not steps:
            self.lbl_route.setText("—"); return
        i = min(self._route_idx, len(steps) - 1)
        st = steps[i]
        note = f" — {st.get('note')}" if st.get("note") else ""
        resp = self.qol.respawn_for(st.get("camp")) if st.get("camp") else None
        rs = f" · респ ~{fmt_clock(resp)}" if resp else ""
        self.lbl_route.setText(f"{i+1}/{len(steps)}: {st.get('name','')}{note}{rs}")

    # ------------------------------------------------------- tiers & popup

    def _open_tiers(self):
        if not self.advisor:
            return
        dlg = TierListDialog(self.advisor, self.role, parent=self)
        dlg.exec()

    def show_advice_menu(self):
        """Popup menu (hotkey) with the current item/loadout/build advice."""
        if not self.my_god:
            return
        if self._last_advice is None:
            self.refresh_items()
            return
        res = self._last_advice
        ir = res.get("items") or {}
        menu = QMenu(self)
        menu.setStyleSheet("QMenu{background:#111827;color:#e5e7eb;border:1px solid #C5A059;} "
                           "QMenu::item:disabled{color:#94a3b8;} "
                           "QMenu::item:selected{background:#C5A059;color:#111827;} "
                           "QMenu::separator{background:#334155;height:1px;margin:4px 8px;}")

        def add(head, text):
            act = menu.addAction(text)
            act.setEnabled(False)
            return act

        _rw = "все роли" if getattr(self, "no_roles", False) else self.role
        add("h", f"— {self.my_god} ({_rw}) · {self.mode} · враги: {', '.join(self.enemies) if self.enemies else '—'} —")
        rows = ir.get("items") or []
        if rows:
            for r in rows:
                wr = r.get("win_rate")
                ws = f"{wr*100:.0f}%" if isinstance(wr, (int, float)) else "—"
                add("i", f"  • {r['name']} — {ws} ({r['games']}и)")
        else:
            add("i", "  нет данных по предметам")
        lo = res.get("loadout") or {}
        if lo.get("starter") or lo.get("relic") or lo.get("curio"):
            menu.addSeparator()
            if lo.get("starter"): add("l", "  Стартер: " + lo["starter"][0]["name"])
            if lo.get("relic"): add("l", "  Реликвии: " + ", ".join(r["name"] for r in lo["relic"][:2]))
            if lo.get("curio"): add("l", "  Курио: " + lo["curio"][0]["name"])
        bv = (res.get("variants") or {}).get("variants") or []
        if bv:
            menu.addSeparator()
            for v in bv[:3]:
                wr = v.get("win_rate"); ws = f"{wr*100:.0f}%" if isinstance(wr, (int, float)) else "—"
                add("b", f"  Билд {v['lead_name']}: {ws} ({v['games']}и)")
        menu.addSeparator()
        menu.addAction("Обновить").triggered.connect(self.refresh_items)
        menu.addAction("Тир-лист…").triggered.connect(self._open_tiers)
        menu.exec(QCursor.pos())

    def paintEvent(self, event):
        """Opaque rounded dark card painted by hand (WA_TranslucentBackground needs it)."""
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        r = self.rect()
        path.addRoundedRect(r.x() + 0.5, r.y() + 0.5, r.width() - 1.0, r.height() - 1.0, 10.0, 10.0)
        p.fillPath(path, QColor(10, 14, 20, 250))
        p.setPen(QPen(QColor(197, 160, 89, 220), 1.4))
        p.drawPath(path)
        p.end()

    # ------------------------------------------------------------- window

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.MouseButton.LeftButton and self._drag_pos is not None:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        self._drag_pos = None

    def showEvent(self, event):
        super().showEvent(event)
        self._tick_timers()
