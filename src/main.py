import sys
import os
import re
import requests
import dataclasses
import json
import psutil
import time
import urllib.request
import tempfile
import subprocess
import certifi

os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()
os.environ["SSL_CERT_FILE"] = certifi.where()

from core.resources import resource_path

from core.translations import Translator, _t
from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

CURRENT_VERSION = "1.5.0"
# External builds/stats backend (legacy upstream KuzenBot server; override with env).
API_BASE_URL = os.getenv("NULLS_BUILDS_API_URL", "https://kuzenbot.duckdns.org/api/v1")

STATE_LOADING = "loading"
STATE_DATA = "data"
STATE_ERROR = "error"
STATE_EMPTY = "empty"

if "SSLKEYLOGFILE" in os.environ:
    del os.environ["SSLKEYLOGFILE"]

from PyQt6.QtWidgets import (QApplication, QSystemTrayIcon, QMenu, QDialog)
from PyQt6.QtCore import QThread, pyqtSignal, Qt, QObject, QTimer, QPoint
from PyQt6.QtGui import QGuiApplication, QIcon, QPixmapCache

def get_appdata_dir():
    """Zwraca i ewentualnie tworzy folder Null's Smite Assistant w AppData/Local użytkownika."""
    appdata = os.environ.get('LOCALAPPDATA', os.path.expanduser('~'))
    data_dir = os.path.join(appdata, "NullsSmiteAssistant")
    os.makedirs(data_dir, exist_ok=True)
    return data_dir

def clean_old_cache(days_old=7):
    """Usuwa pliki cache grafik starsze niż podana liczba dni."""
    import time, os
    
    appdata = os.environ.get('LOCALAPPDATA', os.path.expanduser('~'))
    
    # Lista folderów, w których przetrzymujemy pobrane w locie grafiki
    dirs_to_clean = [
        os.path.join(appdata, "NullsSmiteAssistant", "cache", "items"),
        os.path.join(appdata, "NullsSmiteAssistant", "gods")           
    ]
    
    now = time.time()
    max_age_seconds = days_old * 24 * 3600
    
    for directory in dirs_to_clean:
        if os.path.exists(directory):
            for filename in os.listdir(directory):
                filepath = os.path.join(directory, filename)
                if os.path.isfile(filepath):
                    file_age = now - os.path.getmtime(filepath)
                    if file_age > max_age_seconds:
                        try:
                            os.remove(filepath)
                        except Exception:
                            pass

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from core.logger import setup_logging, logger
setup_logging()

from core.hotkeys import HotkeyListener
from ui.overlay import SmiteOverlay
from ui.settings_dialog import SettingsDialog
from core.scanner import GameScanner
from data.models import GodData, SmiteBuild
from core.image_manager import ImageManager

def parse_god_data(json_data: dict) -> GodData:
    builds = []
    seen_stats_roles = {}

    current_patch_str = json_data.get('current_patch', '')
    def _extract_patch_num(v):
        if not v: return 0.0
        m = re.search(r'(\d+(?:\.\d+)?)', str(v).upper().replace('OB', ''))
        try: return float(m.group(1)) if m else 0.0
        except (ValueError, TypeError): return 0.0

    current_patch_num = _extract_patch_num(current_patch_str)

    for b in json_data.get('builds', []):
        build = SmiteBuild(**b)
        
        if build.is_valid():
            if getattr(build, 'is_stats', False):
                role = build.roles[0] if build.roles else "Unknown"
                aspect = getattr(build, 'is_aspect', False)
                key = f"{role}_{aspect}"

                b_patch_num = _extract_patch_num(build.patch)
                # Odrzucamy relikty z bardzo starych patchy (starszych niz poprzedni patch fallbackowy)
                if current_patch_num > 0 and b_patch_num < current_patch_num - 1:
                    continue
                
                if key not in seen_stats_roles:
                    seen_stats_roles[key] = build
                else:
                    existing = seen_stats_roles[key]
                    e_patch_num = _extract_patch_num(existing.patch)
                    new_insufficient = getattr(build, 'insufficient_data', False)
                    old_insufficient = getattr(existing, 'insufficient_data', False)
                    
                    if b_patch_num > e_patch_num:
                        if not new_insufficient or old_insufficient:
                            seen_stats_roles[key] = build
                    elif b_patch_num == e_patch_num:
                        if not new_insufficient and old_insufficient:
                            seen_stats_roles[key] = build
                        elif not new_insufficient and not old_insufficient:
                            if getattr(build, 'upvotes', 0) > getattr(existing, 'upvotes', 0):
                                seen_stats_roles[key] = build
            else:
                builds.append(build)
        else:
            print(f"[Data] Skipped incomplete build: {b.get('title', 'Untitled')}")
    
    builds.extend(seen_stats_roles.values())
    
    # Sortujemy po upvotes (liczbie gier) wyłącznie buildy statystyczne;
    # dla buildów ze SmiteSource zachowujemy chronologiczną kolejność sort=recent!
    if seen_stats_roles:
        builds.sort(key=lambda x: (1 if getattr(x, 'insufficient_data', False) else 0, -getattr(x, 'upvotes', 0)))

    return GodData(
        god_name=json_data.get('god_name', 'Unknown'),
        current_patch=json_data.get('current_patch', 'Unknown'),
        builds=builds,
        error=json_data.get('error')
    )

class BuildFetchWorker(QThread):
    """Fetches build data from the remote API in a background thread."""
    list_ready = pyqtSignal(object)
    details_ready = pyqtSignal(object)

    def __init__(self, god_name, source="builds"):
        super().__init__()
        self.god_name = god_name
        self.source = source

    def run(self):
        try:
            if getattr(self, 'is_obsolete', False): return
        
            endpoint = f"{API_BASE_URL}/stats/{self.god_name}" if self.source == "stats" else f"{API_BASE_URL}/builds/{self.god_name}"

            print(f"[API] Fetching from: {endpoint}")
            response = requests.get(endpoint, timeout=15)

            if response.status_code == 404:
                alias_map = {"princess bari": "Bari", "hua mulan": "Mulan"}
                alt_name = alias_map.get(self.god_name.lower().strip())
                if alt_name:
                    alt_endpoint = f"{API_BASE_URL}/stats/{alt_name}" if self.source == "stats" else f"{API_BASE_URL}/builds/{alt_name}"
                    print(f"[API] Retrying with alias: {alt_endpoint}")
                    response = requests.get(alt_endpoint, timeout=15)
            
            if getattr(self, 'is_obsolete', False): return
            
            if response.status_code == 200:
                json_data = response.json()
                god_data = parse_god_data(json_data)
                
                if not god_data.builds:
                    self.list_ready.emit(STATE_EMPTY)
                else:
                    self.list_ready.emit(god_data)
            elif response.status_code == 404:
                print(f"[API] No data available for: {self.god_name}")
                self.list_ready.emit(STATE_EMPTY)
            else:
                print(f"[API] Server error: {response.status_code}")
                self.list_ready.emit(STATE_ERROR)
                
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            print(f"[API] Connection error: {e}")
            self.list_ready.emit(STATE_ERROR)
        except Exception as e:
            print(f"[API] Unexpected error: {e}")
            self.list_ready.emit(STATE_ERROR)


class DetailsFetchWorker(QThread):
    """Fetches build details (abilities, swaps) from the remote API."""
    details_ready = pyqtSignal(object)
    
    def __init__(self, build_obj):
        super().__init__()
        self.build_obj = build_obj
        
    def run(self):
        if getattr(self.build_obj, 'is_stats', False):
            self.details_ready.emit(self.build_obj)
        else:
            try:
                payload = dataclasses.asdict(self.build_obj)
                response = requests.post(f"{API_BASE_URL}/details", json=payload, timeout=10)
                
                if response.status_code == 200:
                    updated_build = SmiteBuild(**response.json())
                    self.details_ready.emit(updated_build)
                else:
                    print(f"⚠️ [API Details] Server rejected request! HTTP: {response.status_code}")
                    print(f"Response body: {response.text}")
                    self.details_ready.emit(self.build_obj)
            except Exception as e:
                print(f"❌ [API Error] Failed to fetch details: {e}")
                self.details_ready.emit(self.build_obj)

class PortraitFetchWorker(QThread):
    """Fetches missing god portraits in the background using ImageManager."""
    finished = pyqtSignal()

    def __init__(self, god_names):
        super().__init__()
        self.god_names = god_names

    def run(self):
        image_manager = ImageManager()
        for god in self.god_names:
            # Wątek w tle MOŻE używać pobierania
            image_manager.get_god_portrait_path(god, download_if_missing=True)
        self.finished.emit()

class ProcessMonitorWorker(QThread):
    """Background thread monitoring game process start/stop."""
    game_started = pyqtSignal()
    game_stopped = pyqtSignal()
    
    def __init__(self, target_process="hemingway"):
        super().__init__()
        self.target_process = target_process.lower()
        self._is_running = None
        self.running = True

    def run(self):
        time.sleep(1.5)
        
        while self.running:
            found = False
            for p in psutil.process_iter():
                try:
                    if self.target_process in p.name().lower():
                        found = True
                        break
                except Exception:
                    pass

            if found and self._is_running is not True:
                self._is_running = True
                self.game_started.emit()
            elif not found and self._is_running is not False:
                self._is_running = False
                self.game_stopped.emit()

            for _ in range(30):
                if not self.running:
                    break
                time.sleep(0.1)

    def stop(self):
        self.running = False

class UpdateCheckerWorker(QThread):
    """Asynchronously checks the update feed (fork wdnameless/nulls-smite-assistant)."""
    update_available = pyqtSignal(str, str)

    def run(self):
        try:
            from core.update_feed import fetch_latest
            latest_version, download_url = fetch_latest(timeout=6.0)
            if not download_url:
                download_url = "https://github.com/wdnameless/nulls-smite-assistant/releases"
            curr_parts = [int(x) for x in CURRENT_VERSION.split(".")]
            latest_parts = [int(x) for x in latest_version.split(".")]
            if latest_parts > curr_parts:
                self.update_available.emit(latest_version, download_url)
        except Exception as e:
            print(f"⚠️ [Updater] Failed to check for updates: {e}")

class UpdateDownloaderWorker(QThread):
    """Downloads the installer in the background and runs it silently."""
    progress = pyqtSignal(int)
    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, download_url):
        super().__init__()
        self.download_url = download_url

    def run(self):
        try:
            temp_dir = tempfile.gettempdir()
            import time
            from urllib.parse import urlparse
            _ext = os.path.splitext(urlparse(self.download_url).path)[1] or ".exe"
            installer_name = f"NullsSmiteAssistant_Update_{int(time.time())}{_ext}"
            installer_path = os.path.join(temp_dir, installer_name)
            
            def report_hook(block_num, block_size, total_size):
                if total_size > 0:
                    percent = int(block_num * block_size * 100 / total_size)
                    self.progress.emit(min(percent, 100))

            print(f"📥 [Updater] Downloading update from: {self.download_url}")
            urllib.request.urlretrieve(self.download_url, installer_path, reporthook=report_hook)
            self.finished.emit(installer_path)
        except Exception as e:
            self.error.emit(str(e))

class SmiteController(QObject):
    def __init__(self):
        super().__init__()
        self.app = QApplication(sys.argv)
        QPixmapCache.setCacheLimit(32768)  # 32 MB cache limit
        self.app.setApplicationName("NullsSmiteAssistant")
        self.app.setQuitOnLastWindowClosed(False)
        self.server_name = "NullsSmiteAssistant_SingleInstanceServer"
        self.socket = QLocalSocket()
        self.socket.connectToServer(self.server_name)
        
        if self.socket.waitForConnected(500):
            print("⚠️ Application already running. Sending wake signal and exiting.")
            self.socket.write(b"WAKEUP")
            self.socket.flush()
            self.socket.waitForBytesWritten(500)
            sys.exit(0)
            
        self.server = QLocalServer()
        self.server.removeServer(self.server_name)
        self.server.listen(self.server_name)
        self.server.newConnection.connect(self._handle_new_connection)
        
        icon_path = resource_path("assets", "logo.ico")
        if os.path.exists(icon_path):
            self.app.setWindowIcon(QIcon(icon_path))
        self._config = self._load_config()
        Translator.set_language(self._config.get("language", "en"))
        self.overlay = SmiteOverlay()
        self.overlay.current_version = CURRENT_VERSION
        self.image_manager = ImageManager()
        
        self.current_god_data = None
        self.all_builds = []
        self.current_index = 0
        self.data_cache = {"builds": None, "stats": None}
        self.last_fetched_source = "builds"
        self.mode = "MANUAL"
        self._config = self._load_config()
        self.build_source = self._resolve_build_source()
        self.hotkey_listener = HotkeyListener()
        self._current_monitor_id = self._config.get("monitor_id", 0)

        self.overlay._config = self._config

        self.scanner = GameScanner()
        self._active_threads = set()
        self.process_monitor = ProcessMonitorWorker("hemingway")

        # --- SmiteBrain assistant panel (optional; never breaks the main overlay) ---
        self.advisor = None
        self.assistant = None
        try:
            from core.advisor import Advisor
            from core.qol import QoL
            from ui.assistant_panel import AssistantOverlays
            self.advisor = Advisor(rank=self._config.get("assistant_rank", "master"))
            self.assistant = AssistantOverlays(
                self._config, self.advisor,
                QoL(resource_path("assets", "qol_timers.json")),
                on_change=self._save_config,
                anchor_provider=lambda: self.overlay.geometry(),
            )
        except Exception as _e:
            logger.warning(f"[Assistant] init failed: {_e}")
            self.assistant = None

        self.debounce_timer = QTimer()
        self.debounce_timer.setSingleShot(True)
        self.debounce_timer.timeout.connect(self._on_debounce_timeout)
        self.pending_god = None

        self._setup_tray_icon()
        self._setup_connections()
        self._apply_config(self._config)
        self.updater = UpdateCheckerWorker()
        self.updater.update_available.connect(self.on_update_available)
        self._start_services()
        
        self.overlay.navigate_to("home")
        try:
            import pyi_splash
            pyi_splash.close()
        except ImportError:
            pass

    def _handle_new_connection(self):
        """Handles a second instance trying to start — brings this window to front."""
        socket = self.server.nextPendingConnection()
        if socket.waitForReadyRead(500):
            msg = socket.readAll().data()
            if msg == b"WAKEUP":
                print("🔔 Received wake signal from second instance. Bringing window to front.")
                self._show_from_tray()
        socket.disconnectFromServer()

    def _setup_connections(self):
        # Scanner logów (Hemingway.log)
        self.scanner.god_detected.connect(self.on_god_detected)
        self.scanner.lobby_joined.connect(self.on_lobby_joined)
        self.scanner.match_started.connect(self.on_match_started)
        if self.assistant is not None:
            self.scanner.ally_picked.connect(self.assistant.on_ally_picked)
            self.scanner.god_detected.connect(self.assistant.set_my_god)
            self.scanner.match_clock_started.connect(self.assistant.on_clock_start)
            self.scanner.match_ended.connect(self.assistant.on_clock_stop)
            self.scanner.game_mode_changed.connect(self.assistant.set_mode)
            self.scanner.draft_roster.connect(self.assistant.set_draft_roster)
        self.process_monitor.game_started.connect(self.on_game_started)
        self.process_monitor.game_stopped.connect(self.on_game_stopped)
        self.overlay.position_changed.connect(self._on_overlay_position_changed)
        
        # Nawigacja w overlay
        self.overlay.next_build_requested.connect(self.next_build)
        self.overlay.prev_build_requested.connect(self.prev_build)
        self.overlay.build_selected.connect(self.on_build_card_clicked)
        self.overlay.filter_changed.connect(self.apply_filter)
        
        # Home / Mode / Search signals
        self.overlay.auto_mode_selected.connect(self.on_auto_mode_selected)
        self.overlay.manual_mode_selected.connect(self.on_manual_mode_selected)
        self.overlay.search_requested.connect(self.on_search_requested)

        # Settings from header gear icon
        self.overlay.settings_requested.connect(self._open_settings)
        self.overlay.returned_to_auto_wait.connect(self._on_returned_to_auto_wait)
        
        # Engine source segmented toggles connections
        self.overlay.home_screen.toggle.valueChanged.connect(self.set_build_source)
        self.overlay.list_screen.toggle.valueChanged.connect(self.set_build_source)
        
        # Retry button on error screen
        self.overlay.list_screen.retry_requested.connect(
            lambda: self.start_build_fetch(self._current_god_being_fetched) if hasattr(self, '_current_god_being_fetched') and self._current_god_being_fetched else None
        )
        
        # Synchronize initial values to UI
        self.overlay.home_screen.toggle.set_value(self.build_source, animate=False)
        self.overlay.list_screen.toggle.set_value(self.build_source, animate=False)
        self.overlay.set_source_button(self.build_source)

        # Globalne skróty klawiszowe
        self.hotkey_listener.toggle_overlay.connect(self.toggle_visibility)
        self.hotkey_listener.toggle_click_through.connect(self.overlay.toggle_click_through)
        self.hotkey_listener.next_build_requested.connect(self.next_build)
        self.hotkey_listener.prev_build_requested.connect(self.prev_build)
        self.hotkey_listener.request_god_change.connect(lambda: self.overlay.navigate_to("search"))
        self.hotkey_listener.toggle_source.connect(self.overlay._toggle_build_source)
        self.hotkey_listener.trigger_auto_search.connect(self.on_auto_mode_selected)
        self.hotkey_listener.toggle_size_mode.connect(self.overlay.toggle_mode)
        self.hotkey_listener.assistant_advice.connect(self._show_items_advice)
        self.hotkey_listener.overlay_manager.connect(self._toggle_overlay_manager)
        self.hotkey_listener.minimap_toggle.connect(self._toggle_minimap_hotkey)
        self.hotkey_listener.camp_menu.connect(self._show_camp_menu_hotkey)
        self._rebuild_shortcuts(self._config)
        self.app.aboutToQuit.connect(self._on_app_quit)

        self.overlay.update_accepted.connect(self.start_auto_update)
        
    def _on_thread_finished(self):
        thread = self.sender()
        if thread in self._active_threads:
            self._active_threads.discard(thread)
            print(f"[Controller] Thread {thread.__class__.__name__} finished. Active threads: {len(self._active_threads)}")
        thread.deleteLater()

    def _start_services(self):
        self.scanner.start()
        self.hotkey_listener.start()
        self.process_monitor.start()
        self.updater.start()
        
        from PyQt6.QtCore import QTimer
        self.sig_timer = QTimer()
        self.sig_timer.setInterval(200)
        self.sig_timer.timeout.connect(lambda: None)
        self.sig_timer.start()

        self._restore_window_position()
        
        if self.scanner.english_gods:
            # --- ZMIANA: Przepuszczamy nowe postacie przez nasz Tracker ---
            from core.god_tracker import GodTracker
            final_new_gods = GodTracker.get_active_new_gods(self.scanner.new_gods)
            
            # Przekazujemy przefiltrowaną listę (final_new_gods) do interfejsu
            self.overlay.set_god_list(self.scanner.english_gods, final_new_gods)
            # -------------------------------------------------------------
            
            self.portrait_worker = PortraitFetchWorker(self.scanner.english_gods)
            self._active_threads.add(self.portrait_worker)
            self.portrait_worker.finished.connect(self._on_thread_finished)
            self.portrait_worker.finished.connect(self.on_portraits_fetched)
            self.portrait_worker.start()

    def on_update_available(self, version, url):
        """Called when a new version is detected by the update checker."""
        print(f"🌟 [Updater] New version found: {version}")
        self.overlay.show_update_button(version, url)

    # ============================================================ SETTINGS
    def _open_settings(self):
        """Open the SettingsDialog."""
        dialog = SettingsDialog(self._config, self.overlay, app_version=CURRENT_VERSION)
        dialog.on_install_update = self._install_update_from_settings
        overlay_geo = self.overlay.geometry()
        dx = (overlay_geo.width() - 480) // 2
        dy = (overlay_geo.height() - 400) // 2
        dialog.move(overlay_geo.topLeft() + QPoint(dx, dy))
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_config = dialog.get_config()
            self._config = new_config
            self.overlay._config = new_config
            self._apply_config(new_config)
            self._save_config()
            if not self.overlay.isVisible():
                self.overlay.show()

    def _apply_config(self, config):
        """Apply config settings to overlay and shortcuts."""
        lang = config.get("language", "en")
        Translator.set_language(lang)
        if hasattr(self.overlay, "retranslate_ui"):
            self.overlay.retranslate_ui()
        theme = config.get("theme", "gold")
        font_style = config.get("font_style", "standard")
        from ui.styles import get_stylesheet
        stylesheet = get_stylesheet(theme, font_style)
        self.overlay.setStyleSheet(stylesheet)
        self.app.setStyleSheet(stylesheet)
        
        always_top = config.get("always_on_top", True)
        self.overlay.set_always_on_top(always_top)
        if getattr(self, "advisor", None) is not None:
            self.advisor.rank = config.get("assistant_rank", "master") or "master"
        if getattr(self, "assistant", None) is not None:
            self.assistant.apply_config(config)
        if getattr(self, "_assistant_action", None) is not None:
            try:
                self._assistant_action.blockSignals(True)
                self._assistant_action.setChecked(bool(config.get("assistant_enabled", True)))
                self._assistant_action.blockSignals(False)
            except Exception:
                pass

        monitor_id = config.get("monitor_id", 0)
        if monitor_id != self._current_monitor_id:
            self._current_monitor_id = monitor_id
            self._move_to_monitor(monitor_id)

        if config.get("minimize_to_tray", False) or config.get("close_to_tray", False):
            self.tray_icon.show()
        else:
            self.tray_icon.hide()

        autostart_enabled = config.get("auto_start", False)
        self._set_autostart(autostart_enabled)

        source = self._resolve_build_source()
        if source != self.build_source:
            self.set_build_source(source)

        self._rebuild_shortcuts(config)

        if hasattr(self.overlay, "update_mini_buttons_visibility"):
            self.overlay.update_mini_buttons_visibility()

        if hasattr(self.overlay, "apply_opacities"):
            self.overlay.apply_opacities()

        if hasattr(self.overlay, "home_screen") and hasattr(self.overlay.home_screen, "toggle"):
            self.overlay.home_screen.toggle.set_theme(theme)
        if hasattr(self.overlay, "list_screen") and hasattr(self.overlay.list_screen, "toggle"):
            self.overlay.list_screen.toggle.set_theme(theme)

    def _rebuild_shortcuts(self, config):
        """Passes new keyboard shortcuts to the global hotkey listener."""
        keybinds = config.get("keybinds", {})

        # Lista wszystkich akcji, które obsługuje nasza aplikacja
        expected_actions = [
            "show_hide", "lock_unlock", "next_build", 
            "prev_build", "quick_search", "toggle_source",
            "quick_auto_search", "toggle_size", "assistant_advice", "overlay_manager",
            "minimap_toggle", "camp_menu"
        ]
        
        # Migracja: старый дефолт Alt+Shift конфликтовал с переключением раскладки Windows
        if keybinds.get("overlay_manager") == "Alt+Shift":
            keybinds["overlay_manager"] = "Alt+G"
            try:
                self._save_config()
            except Exception:
                pass

        # Sprawdzamy czy w configu brakuje jakichś wartości i dodajemy domyślne
        for action in expected_actions:
            if action not in keybinds:
                keybinds[action] = self._default_keybind(action)
                
        self.hotkey_listener.update_hotkeys(keybinds)

    def _resolve_build_source(self):
        """Resolve the build_source value, handling 'last_used'."""
        raw = self._config.get("build_source", "builds")
        if raw == "last_used":
            return self._config.get("last_used_source", "builds")
        return raw

    def _default_keybind(self, action):
        defaults = {
            "show_hide": "Alt+S",
            "lock_unlock": "Alt+L",
            "next_build": "Alt+Right",
            "prev_build": "Alt+Left",
            "quick_search": "Alt+D",
            "quick_auto_search": "Alt+A",
            "toggle_size": "Alt+M",
            "toggle_source": "Alt+Q",
            "assistant_advice": "Alt+I",
            "overlay_manager": "Alt+G",
            "minimap_toggle": "Alt+N",
            "camp_menu": "Alt+J",
        }
        return defaults.get(action, "")

    def _setup_tray_icon(self):
        """Create system tray icon with context menu."""
        self.tray_icon = QSystemTrayIcon(self.overlay)
        
        # PODMIANA: Używamy naszego logo zamiast SP_ComputerIcon
        icon_path = resource_path("assets", "logo.ico")
        if os.path.exists(icon_path):
            self.tray_icon.setIcon(QIcon(icon_path))
        else:
            self.tray_icon.setIcon(self.overlay.style().standardIcon(
                self.overlay.style().StandardPixmap.SP_ComputerIcon
            ))
            
        self.tray_icon.setToolTip("Null's Smite Assistant")

        tray_menu = QMenu()
        self._tray_menu = tray_menu
        show_action = tray_menu.addAction(_t("show_overlay") if _t("show_overlay") else "Show Overlay")
        show_action.triggered.connect(self._show_from_tray)
        self._assistant_action = tray_menu.addAction("Оверлеи помощника (вкл/выкл)")
        self._assistant_action.setCheckable(True)
        self._assistant_action.setChecked(bool(self._config.get("assistant_enabled", True)))
        self._assistant_action.toggled.connect(self._on_tray_assistant_toggled)
        tier_action = tray_menu.addAction("Тир-лист (SmiteBrain)…")
        tier_action.triggered.connect(self._open_tier_dialog_tray)
        exit_action = tray_menu.addAction(_t("tray_exit") if _t("tray_exit") else "Exit")
        exit_action.triggered.connect(self._exit_app)

        self.tray_icon.setContextMenu(tray_menu)
        self.tray_icon.activated.connect(self._on_tray_activated)
        self.tray_icon.messageClicked.connect(self._show_from_tray)

    def _show_from_tray(self):
        # Zerujemy przezroczystość ZANIM okno się pojawi (zapobiega mruganiu)
        self.overlay.setWindowOpacity(0.0) 
        self.overlay.show()
        self.overlay.raise_()
        self.overlay.activateWindow()
        self._show_assistant()

    def _on_tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self._show_from_tray()

    def _on_tray_assistant_toggled(self, checked):
        """Tray switch: master on/off for the assistant overlays (persisted in config)."""
        self._config["assistant_enabled"] = bool(checked)
        self._save_config()
        if self.assistant is None:
            return
        self.assistant.apply_config(self._config)
        if checked and getattr(self.process_monitor, "_is_running", False):
            self.assistant.set_game_active(True)

    def _exit_app(self):
        self._on_app_quit()
        QApplication.instance().quit()

    def _on_overlay_position_changed(self, x, y):
        """Immediately saves new window coordinates after dragging."""
        self._config["window_x"] = x
        self._config["window_y"] = y
        self._save_config()

    def _on_app_quit(self):
        """Saves window position to config before quitting the application."""
        try:
            pos = self.overlay.pos()
            self._config["window_x"] = pos.x()
            self._config["window_y"] = pos.y()
            self._save_config()
        except Exception:
            pass

        if hasattr(self, 'process_monitor'):
            self.process_monitor.stop()
            self.process_monitor.wait(300)

        if hasattr(self, 'scanner'):
            self.scanner.stop()
            self.scanner.wait(300)

        if hasattr(self, 'hotkey_listener'):
            self.hotkey_listener.stop()
            self.hotkey_listener.wait(300)

        if hasattr(self, 'server'):
            self.server.close()

        print("💾 [Controller] Zapisano pozycję okna, bezpiecznie zatrzymano wątki i odpięto skróty.")

    def _restore_window_position(self):
        """Restores window position with clamp so the window is never cut off offscreen."""
        x = self._config.get("window_x")
        y = self._config.get("window_y")
        
        if x is not None and y is not None:
            w = self.overlay.width()
            h = self.overlay.height()
            
            from PyQt6.QtCore import QPoint, QRect
            from PyQt6.QtGui import QGuiApplication
            
            screen = QGuiApplication.screenAt(QPoint(x, y))
            if not screen:
                screen = QGuiApplication.screenAt(QPoint(x + w // 2, y + h // 2))
            if not screen:
                target_rect = QRect(x, y, w, h)
                for s in QGuiApplication.screens():
                    if s.availableGeometry().intersects(target_rect):
                        screen = s
                        break
            if not screen:
                screen = QGuiApplication.primaryScreen()
                
            if screen:
                avail = screen.availableGeometry()
                # KULOODPORNY CLAMP: Okno ZAWSZE w 100% mieści się w obszarze roboczym ekranu
                if x + w > avail.right():
                    x = avail.right() - w
                if x < avail.left():
                    x = avail.left()
                    
                if y + h > avail.bottom():
                    y = avail.bottom() - h
                if y < avail.top():
                    y = avail.top()
                    
                self.overlay.move(x, y)
            else:
                self._move_to_monitor(self._config.get("monitor_id", 0))
        else:
            # Pierwsze uruchomienie (brak configu)
            self._move_to_monitor(self._config.get("monitor_id", 0))

    def _move_to_monitor(self, monitor_id):
        """Move overlay to the specified monitor on startup."""
        screens = QGuiApplication.screens()
        if 0 <= monitor_id < len(screens):
            target = screens[monitor_id].availableGeometry()
            self.overlay.move(target.topLeft())

    def on_portraits_fetched(self):
        """Called on the main thread after god portraits have been downloaded."""
        from PyQt6.QtCore import QTimer
        if self.scanner.english_gods:
            QTimer.singleShot(0, lambda: self.overlay.set_god_list(self.scanner.english_gods, self.scanner.new_gods))

    def on_god_detected(self, god_name):
        """Handles god detection from Hemingway.log with debouncing."""
        if self.mode == "AUTO":
            print(f"🤖 Automat: Zauważyłem kliknięcie -> {god_name}. Ustawiam stoper...")
            self.pending_god = god_name
            self.debounce_timer.start(1500) # Czas w milisekundach (1.5 sekundy)
            
            # Odświeżenie UI "na żywo", aby gracz wiedział, że bot nie "zaciął się", tylko czeka
            if self.overlay._current_page == "auto_wait":
                # Używamy systemu tłumaczeń i podmieniamy zmienną {god}
                status_text = _t("status_detected").format(god=god_name.upper())
                self.overlay.auto_wait_screen.status_lbl.setText(status_text)

    def _on_debounce_timeout(self):
        """Called when the debounce timer expires — final god selection confirmed."""
        if self.pending_god and self.mode == "AUTO":
            print(f"🚀 Automat: Ostateczny pick to -> {self.pending_god}. Pobieram dane!")
            self.start_build_fetch(self.pending_god)
            self.pending_god = None

    def on_lobby_joined(self):
        """Handles lobby entry event."""
        if self.assistant is not None:
            self.assistant.clear_draft()
            self.assistant.set_phase("draft")
        if self._config.get("auto_mini_on_match", False):
            if getattr(self.overlay, '_is_locked', False):
                self.overlay.toggle_click_through()
            if not self.overlay.is_expanded:
                self.overlay.toggle_mode()

        if self.mode == "AUTO":
            print("🤖 Automat: Wykryto wejście do lobby.")
            
            # Zatrzymujemy ewentualne odliczanie
            self.debounce_timer.stop() 
            self.pending_god = None
            
            self.overlay.auto_wait_screen.show_lobby_waiting()
            self.overlay.navigate_to("auto_wait")

    def _toggle_overlay_manager(self):
        if self.assistant is not None and self._config.get("assistant_enabled", True):
            try:
                self.assistant.toggle_manager()
            except Exception as e:
                logger.warning(f"[Assistant] overlay manager error: {e}")

    def _show_camp_menu_hotkey(self):
        if self.assistant is not None:
            try:
                self.assistant.show_camp_menu()
            except Exception as e:
                logger.warning(f"[Assistant] camp menu error: {e}")

    def _toggle_minimap_hotkey(self):
        if self.assistant is not None:
            try:
                self.assistant.toggle_minimap()
            except Exception as e:
                logger.warning(f"[Assistant] minimap toggle error: {e}")

    def _open_tier_dialog_tray(self):
        if self.assistant is not None:
            try:
                self.assistant.open_tier_dialog()
            except Exception as e:
                logger.warning(f"[Assistant] tier dialog error: {e}")

    def _show_items_advice(self):
        """Hotkey: popup menu with item advice for the current god (SmiteBrain)."""
        if self.assistant is None:
            return
        if not self._config.get("assistant_enabled", True):
            return
        try:
            self.assistant.show_advice_menu()
        except Exception as e:
            logger.warning(f"[Assistant] advice popup error: {e}")

    def on_match_started(self):
        """Handles match map loaded event."""
        if self.assistant is not None:
            self.assistant.set_phase("idle")   # loading screen; InProgress will switch to ingame
        if self._config.get("auto_mini_on_match", False):
            print("🎮 Automat: Wykryto start meczu -> Przełączam w tryb Mini + Lock!")
            if self.overlay.is_expanded:
                self.overlay.toggle_mode()
            if not getattr(self.overlay, '_is_locked', False):
                self.overlay.toggle_click_through()

    def on_auto_mode_selected(self):
        print("🤖 Tryb AUTO aktywowany.")
        self.mode = "AUTO"
        
        # ZMIANA: Pobieramy ostatnią postać używając nowej, dokładnej zmiennej ze skanera
        last_god = getattr(self.scanner, 'last_emitted_god', None)
        
        # Jeśli mamy zapamiętaną postać, pytamy użytkownika co zrobić
        if last_god:
            self.overlay.auto_wait_screen.show_choice(
                last_god,
                yes_cb=self.continue_active_session,
                no_cb=self.reset_active_session
            )
            self.overlay.navigate_to("auto_wait")
        else:
            # Pokaż stan oczekiwania (nowy ekran z animacją)
            self.overlay.auto_wait_screen.show_waiting()
            self.overlay.navigate_to("auto_wait")

    def continue_active_session(self):
        # ZMIANA: Kontynuujemy w oparciu o nową zmienną
        last_god = getattr(self.scanner, 'last_emitted_god', None)
        if last_god:
            print(f"🤖 Kontynuacja sesji dla: {last_god}")
            self.start_build_fetch(last_god)
            
    def reset_active_session(self):
        print("🤖 Resetowanie sesji trybu Auto.")
        # ZMIANA: Resetujemy nową zmienną
        if hasattr(self.scanner, 'last_emitted_god'):
            self.scanner.last_emitted_god = None
        self.overlay.auto_wait_screen.show_waiting()

    def on_manual_mode_selected(self):
        print("🔍 Tryb MANUAL aktywowany.")
        self.mode = "MANUAL"

    def on_search_requested(self, god_name):
        print(f"🔍 Ręczne wyszukiwanie: {god_name}")
        self.start_build_fetch(god_name)

    def start_build_fetch(self, god_name):
        print(f"🚀 [Controller] Rozpoczynam pobieranie dla: {god_name} (Źródło: {self.build_source})")
        if not hasattr(self, '_last_fetched_god') or self._last_fetched_god != god_name.upper():
            self.data_cache = {"builds": None, "stats": None}
            self.current_god_data = None
            self.all_builds = []
            self._last_fetched_god = god_name.upper()
        self._current_god_being_fetched = god_name
        self.last_fetched_source = self.build_source
        self.overlay.set_status_indicator("fetching")
        
        # 1. PRÓBA ŁADOWANIA Z CACHE (Offline-first)
        cached_data = self._load_from_cache(god_name)
        if cached_data:
            print(f"⚡ [Cache] Znaleziono lokalne dane dla: {god_name}")
            data = parse_god_data(cached_data)
            
            
            self.overlay.navigate_to("list")
            self.on_list_ready(data) 
        else:
            # Jeśli brak cache - pokazujemy szkielet (wewnątrz jest już wbudowane przejście do "list")
            self.overlay.show_list_skeleton(god_name)
        
        # 2. CZYSZCZENIE STARYCH WĄTKÓW (bez zmian)
        for thread in list(self._active_threads):
            if isinstance(thread, BuildFetchWorker):
                thread.is_obsolete = True
                thread.quit()
        
        # 3. POBIERANIE Z SERWERA (w tle dla aktualizacji cache)
        worker = BuildFetchWorker(god_name, self.build_source)
        worker.is_obsolete = False
        worker.list_ready.connect(self.on_list_ready)
        worker.details_ready.connect(self.on_details_ready)
        worker.finished.connect(self._on_thread_finished)
        self._active_threads.add(worker)
        worker.start()

    def on_list_ready(self, data):
        sender_worker = self.sender()
        if isinstance(sender_worker, BuildFetchWorker):
            if hasattr(self, '_current_god_being_fetched') and sender_worker.god_name.upper() != self._current_god_being_fetched.upper():
                print(f"⚠️ [Controller] Zignorowano stare dane dla: {sender_worker.god_name}")
                return

        # 1. OBSŁUGA BŁĘDÓW / STANÓW PUSTYCH
        if isinstance(data, str):
            if data == STATE_ERROR:
                self.overlay.list_screen.show_error_screen(_t("err_conn_title"), _t("err_conn_sub"))
                
                self.overlay.set_status_indicator("error")
            elif data == STATE_EMPTY:
                # --- INTELIGENTNY PUSTY STAN (New God Check) ---
                is_new = False
                if hasattr(self, '_current_god_being_fetched') and self._current_god_being_fetched:
                    god_lower = self._current_god_being_fetched.lower()
                    new_gods_lower = [g.lower() for g in self.scanner.new_gods] if hasattr(self.scanner, 'new_gods') else []
                    is_new = god_lower in new_gods_lower

                try:
                    # Przekazujemy informację do widoku listy
                    self.overlay.list_screen.show_empty_state(is_new_god=is_new)
                except TypeError:
                    # Fallback, na wypadek gdybyś jeszcze nie zapisał list_screen.py
                    self.overlay.list_screen.show_empty_state()
                    
                # Przy pustym stanie bot nadal działa, więc dajemy zieloną
                self.overlay.set_status_indicator("idle")
            
            self.overlay.navigate_to("list")
            return

        # 2. SUKCES: DANE SĄ OBIEKTEM GODDATA
        print(f"✅ [Controller] Dane odebrane! Liczba buildów: {len(data.builds)}")
        
        
        self.overlay.set_status_indicator("idle")
        
        # Zapis do cache
        self._save_to_cache(data.god_name, dataclasses.asdict(data))
        
        self.current_god_data = data
        self.all_builds = data.builds.copy()
        self.data_cache[self.last_fetched_source] = data
        
        self.overlay.reset_filters()

        # 3. AKTUALIZACJA UI
        if self.overlay._current_page != "list" and self.overlay._current_page != "detail":
            print("⚠️ [Controller] Użytkownik zmienił stronę, nie przełączam widoku na siłę.")
            self.overlay.list_screen.populate(data.builds, data.god_name, data.current_patch)
            return

        self.apply_filter()

        if not self.overlay.isVisible():
            self.overlay.show()


    def on_build_card_clicked(self, index):
        """Handles user clicking a build card in the list."""
        if self.current_god_data and 0 <= index < len(self.current_god_data.builds):
            self.current_index = index
            build = self.current_god_data.builds[index]
            
            # Sprawdź czy mamy już pobrane detale (swapy lub priorytet skilli)
            if build.swap_items or (hasattr(build, 'ability_priority') and build.ability_priority):
                self.update_ui()
            else:
                self.overlay.show_details_skeleton()
                self._fetch_current_details()

    def apply_filter(self):
        if not self.current_god_data or not self.all_builds: return
        
        filtered = self.all_builds
        
        # Filtr aspektu
        aspect = getattr(self.overlay, '_aspect_filter', 0)
        if aspect == 1:  # Normal
            # Używamy bezpiecznego getattr, by zapobiec błędom AttributeError
            filtered = [b for b in filtered if not getattr(b, 'is_aspect', False)]
        elif aspect == 2:  # Aspect
            filtered = [b for b in filtered if getattr(b, 'is_aspect', False)]
        
        # Filtr roli
        role = getattr(self.overlay, '_role_filter', "Any")
        if role != "Any":
            filtered = [
                b for b in filtered 
                if any(role.lower() == r.lower() for r in (getattr(b, 'roles', []) or []))
            ]
            
        # Sortowanie: dla stats → green (current) → yellow (older) → red (insufficient),
        # w każdej grupie po games malejąco. Dla community → zachowujemy oryginalną kolejność (sort=recent ze SmiteSource).
        import re
        current_patch_num = 0
        if self.current_god_data and self.current_god_data.current_patch:
            m = re.search(r'OB(\d+)', self.current_god_data.current_patch.upper())
            if m:
                current_patch_num = int(m.group(1))
        if any(getattr(b, 'is_stats', False) for b in filtered):
            def sort_key(b):
                patch_m = re.search(r'OB(\d+)', b.patch.upper()) if b.patch else None
                bpn = int(patch_m.group(1)) if patch_m else 0
                insufficient = getattr(b, 'insufficient_data', False)
                tier = 2 if insufficient else (1 if bpn < current_patch_num else 0)
                return (0, tier, -getattr(b, 'upvotes', 0))
            filtered.sort(key=sort_key)
        
        self.current_god_data.builds = filtered
        self.current_index = 0
        
        god_name = self.current_god_data.god_name if self.current_god_data else ""
        patch = self.current_god_data.current_patch if self.current_god_data else None
        self.overlay.show_builds_list(self.current_god_data.builds, god_name, patch)
        
        # USUNIĘTO AUTOMATYCZNE PRZESKAKIWANIE DO DETALI W TRYBIE MINI
        # Chcemy pokazać Mini Listę!

    def on_details_ready(self, updated_build):
        sender_worker = self.sender()
        if isinstance(sender_worker, BuildFetchWorker):
            if hasattr(self, '_current_god_being_fetched') and sender_worker.god_name.upper() != self._current_god_being_fetched.upper():
                print(f"⚠️ [Controller] Zignorowano stary build details w tle dla: {sender_worker.god_name}")
                return
        elif isinstance(sender_worker, DetailsFetchWorker):
            if self.current_god_data and 0 <= self.current_index < len(self.current_god_data.builds):
                current_build = self.current_god_data.builds[self.current_index]
                if sender_worker.build_obj.build_url != current_build.build_url:
                    print(f"⚠️ [Controller] Zignorowano stary build details dla: {sender_worker.build_obj.title}")
                    return

        if not updated_build:
            return

        # Aktualizujemy dane w tle (swapy itp.)
        if self.current_god_data and 0 <= self.current_index < len(self.current_god_data.builds):
            if self.current_god_data.builds[self.current_index].build_url == updated_build.build_url:
                existing_build = self.current_god_data.builds[self.current_index]
                # Jeśli serwer zwrócił puste statystyki (starsza wersja API), zachowaj aktualne statystyki
                for field in ('tier', 'win_rate', 'wins', 'losses', 'total_matches', 'cost'):
                    val = getattr(updated_build, field, None)
                    exist_val = getattr(existing_build, field, None)
                    if (val is None or val == "" or val == 0) and exist_val:
                        setattr(updated_build, field, exist_val)
                    elif val is None and exist_val is not None:
                        setattr(updated_build, field, exist_val)
                if not getattr(updated_build, 'special_equipment', None) and getattr(existing_build, 'special_equipment', None):
                    updated_build.special_equipment = existing_build.special_equipment
                self.current_god_data.builds[self.current_index] = updated_build
                
                # Zapisujemy świeżo pobrane detale do cache'u
                self._save_to_cache(self.current_god_data.god_name, dataclasses.asdict(self.current_god_data))
                # -----------------------------------------------------------------------
                
                # Aktualizuj UI TYLKO wtedy, gdy użytkownik faktycznie ogląda detale tego buildu
                if self.overlay._current_page == "detail":
                    self.update_ui()


    def _fetch_current_details(self):
        if not self.current_god_data or not self.current_god_data.builds:
            return
        build = self.current_god_data.builds[self.current_index]
        # Pobierz detale jeśli jeszcze nie mamy swapów ani priorytetu umiejętności
        if not build.swap_items and not build.ability_priority:
            worker = DetailsFetchWorker(build)
            worker.details_ready.connect(self.on_details_ready)
            worker.finished.connect(self._on_thread_finished)
            self._active_threads.add(worker)
            worker.start()

    def next_build(self):
        # 1. Skrót działa TYLKO jeśli jesteśmy na ekranie "detail" (w trybie Mini lub Extended)
        if self.overlay._current_page != "detail":
            return

        if self.current_god_data and self.current_god_data.builds:
            # 2. Blokada dla Stats: Szukamy kolejnego "ważnego" buildu
            if self.build_source == "stats":
                next_idx = self.current_index + 1
                while next_idx < len(self.current_god_data.builds):
                    # Sprawdzamy czy build nie jest "pusty" (insufficient_data)
                    if not getattr(self.current_god_data.builds[next_idx], 'insufficient_data', False):
                        self.current_index = next_idx
                        self.update_ui()
                        self._fetch_current_details()
                        return
                    next_idx += 1
                # Jeśli doszliśmy do końca i nie znaleźliśmy, nic nie robimy (blokada na końcu)
                return

            # 3. Blokada dla Community: Zatrzymujemy się na ostatnim buildzie
            if self.current_index < len(self.current_god_data.builds) - 1:
                self.current_index += 1
                self.update_ui()
                self._fetch_current_details()

    def prev_build(self):
        # 1. Skrót działa TYLKO jeśli jesteśmy na ekranie "detail" (w trybie Mini lub Extended)
        if self.overlay._current_page != "detail":
            return

        if self.current_god_data and self.current_god_data.builds:
            # 2. Blokada dla Stats: Szukamy poprzedniego "ważnego" buildu
            if self.build_source == "stats":
                prev_idx = self.current_index - 1
                while prev_idx >= 0:
                    if not getattr(self.current_god_data.builds[prev_idx], 'insufficient_data', False):
                        self.current_index = prev_idx
                        self.update_ui()
                        self._fetch_current_details()
                        return
                    prev_idx -= 1
                # Jeśli doszliśmy do początku, nic nie robimy
                return

            # 3. Blokada dla Community: Zatrzymujemy się na pierwszym buildzie (index 0)
            if self.current_index > 0:
                self.current_index -= 1
                self.update_ui()
                self._fetch_current_details()

    def update_ui(self):
        if self.current_god_data and self.current_god_data.builds:
            if 0 <= self.current_index < len(self.current_god_data.builds):
                build = self.current_god_data.builds[self.current_index]
                self.overlay.update_build(build, self.current_index, len(self.current_god_data.builds))

    def toggle_visibility(self):
        if self.overlay.isVisible():
            # Tylko główny overlay — panel Pomocnika (timery) zostaje widoczny
            self.overlay.hide()
            if not self.tray_icon.isVisible():
                self.tray_icon.show()
        else:
            # Pre-hide trick przed pokazaniem
            self.overlay.setWindowOpacity(0.0)
            self.overlay.show()
            self.overlay.raise_()
            self.overlay.activateWindow()

    def _load_config(self) -> dict:
        import json
        config_path = os.path.join(get_appdata_dir(), "config.json")
        defaults = {
            "language": "en",
            "build_source": "builds",
            "last_used_source": "builds",
            "opacity_app": 1.0,        # Cała aplikacja globalnie
            "opacity_bg_text": 1.0,    # Tylko czarne tło kontenera
            "opacity_items": 1.0,
            "always_on_top": True,
            "monitor_id": 0,
            "minimize_to_tray": False,
            "close_to_tray": False,
            "auto_start": False,
            # --- NOWE OPCJE CUSTOMIZACJI MINI ---
            "hide_mini_source": False,
            "hide_mini_role": False,
            "hide_mini_aspect": False,
            "hide_mini_toggle": False,
            "hide_mini_lock": False,
            "keybinds": {
                "show_hide": "Alt+S",
                "lock_unlock": "Alt+L",
                "next_build": "Alt+Right",
                "prev_build": "Alt+Left",
                "quick_search": "Alt+D",
                "quick_auto_search": "Alt+A",
                "toggle_source": "Alt+Q",
            },
            "theme": "gold",
            "opacity_app": 1.0,
            # --- SmiteBrain Assistant (Панель помощника) ---
            "assistant_enabled": True,
            "assistant_minimap": True,
            "assistant_draft": True,
            "assistant_items": True,
            "assistant_wave": True,
            "assistant_jungle": True,
            "assistant_role": "jungle",
            "assistant_rank": "master",
            "assistant_enemies": [],
            "assistant_my_god": "",
        }
        if os.path.exists(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                # Merge with defaults (saved values take precedence)
                result = dict(defaults)
                result.update(saved)
                # Ensure keybinds sub-dict is merged
                if "keybinds" in saved:
                    result["keybinds"] = dict(defaults["keybinds"])
                    result["keybinds"].update(saved["keybinds"])
                return result
            except:
                pass
        return defaults

    def _save_config(self):
        import json
        config_path = os.path.join(get_appdata_dir(), "config.json") # ZMIANA TUTAJ
        try:
            self._config["last_used_source"] = self.build_source
            with open(config_path, "w", encoding="utf-8") as f:
                json.dump(self._config, f, indent=4)
        except Exception as e:
            print(f"DEBUG: Error saving config: {e}")

    def set_build_source(self, source):
        if self.build_source == source:
            return

        # Cache current before switching
        if self.current_god_data:
            # --- NAPRAWA 1: Zabezpieczenie przed "zatruciem" RAM-u ---
            # Przywracamy czystą, nieprzefiltrowaną listę buildów zanim schowamy ją do pamięci.
            if hasattr(self, 'all_builds') and self.all_builds:
                self.current_god_data.builds = self.all_builds.copy()
            self.data_cache[self.build_source] = self.current_god_data
            
        self.build_source = source
        print(f"🔄 [Controller] Silnik buildów zmieniony na: {source}")
        
        # Save config persistently
        self._save_config()

        # --- Bezpieczne odłączanie sygnałów ---
        try:
            self.overlay.home_screen.toggle.valueChanged.disconnect(self.set_build_source)
        except TypeError:
            pass
            
        try:
            self.overlay.list_screen.toggle.valueChanged.disconnect(self.set_build_source)
        except TypeError:
            pass
            
        # Aktualizacja wizualna przełączników
        self.overlay.home_screen.toggle.set_value(source, animate=False)
        self.overlay.list_screen.toggle.set_value(source, animate=False)
        self.overlay.set_source_button(source)
        
        # Ponowne podłączenie sygnałów
        self.overlay.home_screen.toggle.valueChanged.connect(self.set_build_source)
        self.overlay.list_screen.toggle.valueChanged.connect(self.set_build_source)

        # Re-fetch or use cache
        if self.data_cache.get(source):
            print(f"⚡ [Controller] Używam danych z pamięci podręcznej dla: {source}")
            self.current_god_data = self.data_cache[source]
            self.all_builds = self.current_god_data.builds.copy()
            
            self.overlay.set_status_indicator("idle")
            
            # --- NAPRAWA 2: Pełny, natywny reset z Overlayu! ---
            # Zamiast hakować wygląd ręcznie, ta metoda zresetuje 
            # zarówno grafiki, teksty, jak i same "liczniki" kliknięć wewnątrz overlayu.
            if hasattr(self.overlay, 'reset_filters'):
                self.overlay.reset_filters()
            
            if self.overlay._current_page in ["list", "detail"]:
                self.apply_filter()
        else:
            self.current_god_data = None
            self.all_builds = []

            if self.overlay._current_page in ["list", "detail"] and hasattr(self.overlay, '_current_god_name') and self.overlay._current_god_name:
                self.overlay.show_list_skeleton(self.overlay._current_god_name)
                self.start_build_fetch(self.overlay._current_god_name)

    def _save_to_cache(self, god_name, json_data):
        """Saves build data to a local JSON file, scoped by source type."""
        cache_dir = os.path.join(get_appdata_dir(), "cache") # ZMIANA TUTAJ
        os.makedirs(cache_dir, exist_ok=True)
            
        slug = god_name.lower().strip().replace(" ", "_").replace("'", "")
        
        
        filepath = os.path.join(cache_dir, f"{slug}_{self.build_source}.json")
            
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(json_data, f, ensure_ascii=False, indent=4)
        print(f"[Cache] Zapisano dane dla: {god_name} ({self.build_source})")

    def _load_from_cache(self, god_name):
        """Loads build data from local JSON cache if available and not expired."""
        import time, os, json
        slug = god_name.lower().strip().replace(" ", "_").replace("'", "")
        filepath = os.path.join(get_appdata_dir(), "cache", f"{slug}_{self.build_source}.json")
            
        if os.path.exists(filepath):
            # --- NOWOŚĆ: Sprawdzamy wiek pliku (TTL) ---
            file_age_seconds = time.time() - os.path.getmtime(filepath)
            max_age_seconds = 4 * 3600  # 4 godziny (możesz dowolnie zmienić)
            
            if file_age_seconds > max_age_seconds:
                print(f"[Cache] Dane dla {god_name} ({self.build_source}) wygasły (mają ponad 4h). Pobieram świeże z sieci.")
                return None  # Zwracamy None, wymuszając na bocie pobranie nowych danych
            
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception as e:
                print(f"[Cache] Błąd odczytu cache dla {god_name}: {e}")
                
        return None
    
    def _set_autostart(self, enable: bool):
        """Adds or removes the application from Windows startup."""
        if os.name != 'nt':
            return  # Zabezpieczenie: funkcja działa tylko na Windowsie
        
        import winreg
        
        # Sprawdzamy, czy aplikacja jest skompilowana do .exe, czy uruchamiana ze skryptu .py
        if getattr(sys, 'frozen', False):
            app_path = f'"{sys.executable}"'
        else:
            app_path = f'"{sys.executable}" "{os.path.abspath(sys.argv[0])}"'
            
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        app_name = "Smite2Null's Smite Assistant" # Unikalna nazwa w rejestrze
        
        try:
            # Otwieramy klucz rejestru z prawami do zapisu
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_ALL_ACCESS)
            
            if enable:
                winreg.SetValueEx(key, app_name, 0, winreg.REG_SZ, app_path)
                print("🚀 [System] Włączono uruchamianie aplikacji z systemem Windows.")
            else:
                try:
                    winreg.DeleteValue(key, app_name)
                    print("🛑 [System] Wyłączono uruchamianie aplikacji z systemem Windows.")
                except FileNotFoundError:
                    pass # Jeśli klucza nie było, to znaczy, że już jest usunięty
                    
            winreg.CloseKey(key)
        except Exception as e:
            print(f"⚠️ [System] Błąd podczas modyfikacji autostartu: {e}")

    def on_game_started(self):
        """Called when the game process is detected."""
        print("🎮 [ProcessMonitor] Wykryto proces gry! Pokazuję nakładkę.")
        if not self.overlay.isVisible():
            # ZMIANA: Twarde 0.0! Animacja w overlay_5.py sama pobierze target_opacity i płynnie się wyłoni
            self.overlay.setWindowOpacity(0.0)
            
            self.overlay.show()
            self.overlay.raise_()
            self.overlay.activateWindow()
        self._show_assistant()

    def _show_assistant(self):
        """Tell the overlays controller the game is active (it shows per-phase overlays)."""
        if self.assistant is None:
            return
        if getattr(self.process_monitor, "_is_running", False):
            self.assistant.set_game_active(True)

    def on_game_stopped(self):
        """Called when the Smite 2 process has exited."""
        print("🛑 [ProcessMonitor] Brak procesu gry. Ukrywam aplikację do zasobnika.")
        if self.overlay.isVisible():
            self.overlay.hide()
        if self.assistant is not None:
            self.assistant.set_game_active(False)
            
        # Niezależnie od tego czy overlay był widoczny, wymuszamy pokazanie ikony w trayu
        if not self.tray_icon.isVisible():
            self.tray_icon.show()

        if not getattr(self, '_has_notified_tray', False):
            self._has_notified_tray = True
            self.tray_icon.showMessage(
                _t("tray_running_title"),
                _t("tray_running_msg"),
                QSystemTrayIcon.MessageIcon.Information,
                4500
            )

    def _on_returned_to_auto_wait(self):
        """Called when the user navigates back to Auto mode."""
        last_god = getattr(self.scanner, 'last_emitted_god', None)
        if last_god:
            self.overlay.auto_wait_screen.show_choice(
                last_god,
                yes_cb=self.continue_active_session,
                no_cb=self.reset_active_session
            )
        else:
            self.overlay.auto_wait_screen.show_waiting()

    def _install_update_from_settings(self, version, url):
        """Called by the settings dialog 'Check for updates' button."""
        try:
            self.overlay.show_update_button(version, url)
            self.start_auto_update()
        except Exception as e:
            logger.warning(f"[Updater] manual update start failed: {e}")


    def start_auto_update(self):
        """Triggered by the UI update button. Starts downloading the new version."""
        print("🚀 Rozpoczynam pobieranie nowej wersji...")
        
        # Zapobiegamy wielokrotnemu kliknięciu
        if hasattr(self, 'update_downloader') and self.update_downloader.isRunning():
            return
            
        url = getattr(self.overlay, '_update_url', None)
        if not url: 
            print("⚠️ [Updater] Brak linku do aktualizacji!")
            return

        # --- ZMIANA: Wizualna reakcja na kliknięcie ---
        if hasattr(self.overlay, 'btn_update'):
            self.overlay.btn_update.setText(_t("update_connecting"))

        self.update_downloader = UpdateDownloaderWorker(url)
        self.update_downloader.progress.connect(self._on_update_progress)
        self.update_downloader.finished.connect(self._on_update_downloaded)
        
        # --- ZMIANA: Podpinamy błąd pod nową metodę zamiast samej lambdy ---
        self.update_downloader.error.connect(self._on_update_error)
        self.update_downloader.start()

    def _on_update_error(self, error_msg):
        """Called when download fails (e.g. 404 Not Found)."""
        print(f"⚠️ [Updater] Błąd pobierania: {error_msg}")
        if hasattr(self.overlay, 'btn_update'):
            self.overlay.btn_update.setText(_t("update_error"))

    def _on_update_progress(self, percent):
        """Updates the button text with download progress."""
        if self.overlay.is_expanded:
            self.overlay.btn_update.setText(f"🚀 {_t('update_downloading').format(percent=percent)}")
        else:
            self.overlay.btn_update.setText(f"{percent}%")

    def _on_update_downloaded(self, installer_path):
        """Launches the silent installer and shuts down the current app."""
        print(f"✅ [Updater] Pobrane! Uruchamiam instalator z: {installer_path}")
        self.overlay.btn_update.setText(_t("update_installing"))

        if installer_path.lower().endswith(".zip"):
            self._apply_zip_update(installer_path)
            return

        # Otwiera instalator z wbudowaną dla Inno Setup flagą /SILENT
        subprocess.Popen([installer_path, '/SILENT', '/SP-'])

        # Zamykamy aplikację, aby instalator mógł nadpisać pliki!
        self._exit_app()

    def _apply_zip_update(self, zip_path):
        """Portable (one-dir) self-update: extract zip to temp, then a detached cmd
        waits for this process to exit, robocopies files over the app folder and relaunches."""
        import zipfile, tempfile, time as _time
        try:
            staging = os.path.join(tempfile.gettempdir(), f"Null's Smite Assistant_update_{int(_time.time())}")
            os.makedirs(staging, exist_ok=True)
            with zipfile.ZipFile(zip_path) as z:
                z.extractall(staging)
            root = staging
            for r, _dirs, files in os.walk(staging):
                if "NullsSmiteAssistant.exe" in files:
                    root = r
                    break
            else:
                raise RuntimeError("NullsSmiteAssistant.exe not found in update zip")
            if not getattr(sys, "frozen", False):
                raise RuntimeError("zip update is only for the frozen build")
            app_dir = os.path.dirname(os.path.abspath(sys.executable))
        except Exception as e:
            print(f"⚠️ [Updater] zip update failed: {e}")
            if hasattr(self.overlay, 'btn_update'):
                self.overlay.btn_update.setText(_t("update_error"))
            return

        script = os.path.join(staging, "apply_update.cmd")
        log = os.path.join(tempfile.gettempdir(), "nulls-smite-assistant_update.log")
        exe_path = os.path.join(app_dir, "NullsSmiteAssistant.exe")
        lines = [
            "@echo off",
            f'echo [%date% %time%] update "{root}" -^> "{app_dir}" >> "{log}"',
            ":wait",
            "ping -n 2 127.0.0.1 >nul",
            'tasklist /FI "IMAGENAME eq NullsSmiteAssistant.exe" | find /I "NullsSmiteAssistant.exe" >nul',
            "if not errorlevel 1 goto wait",
            f'robocopy "{root}" "{app_dir}" /E /IS /IT /R:3 /W:2 /NFL /NDL /NJH /NJS /NP >> "{log}" 2>&1',
            f'start "" "{exe_path}"',
            "exit /b 0",
        ]
        try:
            with open(script, "w", encoding="ascii", errors="replace", newline="\r\n") as f:
                f.write("\r\n".join(lines) + "\r\n")
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(["cmd.exe", "/c", script], creationflags=flags, close_fds=True)
        except Exception as e:
            print(f"⚠️ [Updater] failed to launch update script: {e}")
            if hasattr(self.overlay, 'btn_update'):
                self.overlay.btn_update.setText(_t("update_error"))
            return
        self._exit_app()

    def run(self):
        sys.exit(self.app.exec())

if __name__ == "__main__":
    import signal
    import traceback 
    
    clean_old_cache(days_old=7)

    # 1. Definiujemy безопасный sys.excepthook
    def safe_excepthook(exctype, value, traceback_obj):
        err_msg = "".join(traceback.format_exception(exctype, value, traceback_obj))
        
        if issubclass(exctype, KeyboardInterrupt):
            logger.warning(f"[!] Przechwycono KeyboardInterrupt в pętli Qt. Ignorowanie и kontynuacja.")
            return
            
        # ZAPIS CRASHA DO LOGÓW Z POZIOMEM CRITICAL
        logger.critical(f"FATAL UNHANDLED EXCEPTION:\n{err_msg}")
        
        try:
            # Twój oryginalny zapis na wypadek gdyby logger zawiódł
            sys.stderr.write(f"[SafeExcepthook] Необработанное исключение:\n{err_msg}\n")
        except:
            pass

    sys.excepthook = safe_excepthook

    # 2. Ignorujemy sygnał Ctrl+C, aby zapobiec zamykaniu aplikacji (np. przy kopiowaniu tekstu)
    def sigint_handler(signum, frame):
        try:
            logger.info("[!] Przechwycono sygnał zamknięcia (Ctrl+C). Ignorowanie sygnału, aby zapobiec przypadkowemu zamknięciu aplikacji.")
            print("\n[!] Zignorowano Ctrl+C. Użyj 'X' w oknie lub zamknij proces w menedżerze zadań, aby wyłączyć aplikację.")
        except:
            pass

    signal.signal(signal.SIGINT, sigint_handler)

    controller = SmiteController()
    controller.run()