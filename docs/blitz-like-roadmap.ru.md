# Null's Smite Assistant → Blitz-подобный ассистент для SMITE 2 — план

## 1. Что уже умеет Null's Smite Assistant (по исходникам `D:\games\Null's Smite Assistant-src`)
- PyQt6 оверлей поверх игры (always-on-top, режимы Extended/Mini, Ghost Mode = click-through, горячие клавиши, темы).
- `src/core/scanner.py` — `GameScanner(QThread)` хвостом читает `%LOCALAPPDATA%\SMITE2Alpha\Saved\Logs\Hemingway.log`:
  - `TransitionToDraftState ... CharacterDraft` → `lobby_joined`;
  - `Bringing World /Game/Maps/...` (не `/Lobbies/`) → `match_started`;
  - `Ally N Skin <god>` → `god_detected` (N = слот союзника, 0..4).
- Данные билдов: свой бэкенд `https://nulls-smite-assistant.duckdns.org/api/v1` (`/builds/{god}`, `/stats/{god}`, `/details`) — скрейп smitesource; иконки с cdn.smitesource.com; `assets/gods_db.json`, `items.json`, `god_aliases.json`.
- `src/main.py`: `SmiteController` — связка scanner → worker'ы → overlay; авто-режим (debounce 1.5 с).

Чего НЕТ: данных о живом матче (голд, предметы, уровень, таймеры, вражеские пики), мета-статистики по богам/матчапам, рекомендаций пика.

## 2. Как это устроено в Blitz.gg / Porofessor (LoL)
- **LCU API** (локальный HTTPS-API клиента League, auth из lockfile) — champion select: свои/чужие пики и баны, роли, таймеры.
- **Live Client Data API** (`https://127.0.0.1:2999/liveclientdata/allgamedata`) — во время игры: чемпион, уровень, золото, предметы, gameTime, игроки, события (убийства, драконы, барон, турели), способности. Из этого: «следующий предмет», таймеры дракона/барона, winrate матчапа.
- **Riot Developer API / своя БД** — статистика для пиков/билдов; оверлей рисует рекомендации в champ select и in-game.
- Оверлей: прозрачное click-through окно Electron; данные — с localhost API.
- Ранняя версия Blitz (2018, open beta) делала champion select через **computer vision** (скриншот → распознавание чемпионов) — это ровно наш путь для SMITE 2.

## 3. Что есть в SMITE 2 вместо LCU / Live Client API
- Локального API игра не даёт; Hi-Rez API для SMITE 2 нет (есть `hirezstudios/s2rh_pythonsdk` — RallyHere SDK, нужен партнёрский доступ; для пост-матч статистики).
- **smitebrain API** (https://api.smitebrain.com) — бесплатный, без ключа, beta, CC BY 4.0 («Stats by smitebrain»):
  - `GET /v1/names` → `{"id":"god_1","slug":"ymir","name":"Ymir"}` (маппинг id↔имя);
  - `GET /v1/stats/gods?rank=master&role=jungle&sort=winRateLowerBound&minGames=50` → winRate, pickRate, roles[];
  - `GET /v1/stats/gods/{god}` → аспекты, item stats, matchup list;
  - `GET /v1/stats/gods/{god}/matchups?order=worst` → «против кого бог плох»;
  - `GET /v1/stats/matchups?role=jungle&opponent=Anubis,Thor&rank=master` → **picks_against**: `{god, games, winRate, against:{games,wins,winRate,delta}}` — готовые контр-пики под драфт;
  - `GET /v1/recent-builds/{god}?rank=master&role=mid&result=win&limit=2` → equipment: starter/relic/core/curio (item_id);
  - `GET /v1/items`, `/v1/gods` (способности, базовые статы, аспекты, скины), `/v1/stats/items`, `/v1/stats/aspects`, `/v1/stats/patches`, `/v1/patches`, `/v1/ranks`, `/v1/media/...`;
  - ETag + `If-None-Match`, 429 `Retry-After`; окно по умолчанию 30d, rank по умолчанию можно master.
  - Проверено 19.12.2026: `matchups?role=jungle&opponent=Anubis,Thor` → `god_29` 1628 игр winRate 0.5608, against 41 игр 0.6098 delta +0.0489.
- Лог игры (`Hemingway.log`): драфт-состояния, `Ally N Skin X`, загрузка карты, `Match State Changed ... InProgress`, PEX. Нет: голд, предметы, убийства, таймеры, вражеские пики.
- **Экран (CV)**: OCR + template matching — единственный безопасный канал живого состояния (без чтения памяти/инжектов).

## 4. Маппинг фич Blitz → SMITE 2
| Blitz (LoL) | Аналог в SMITE 2 | Источник данных |
|---|---|---|
| Champ select: контр-пики, winrate, синергия | Драфт-лобби: своя роль, пики союзников (лог), враги (CV/ручной ввод); топ-пики против врагов | smitebrain `/v1/stats/matchups` |
| Тир-лист меты | Тир-лист по роли/рангу + win/pick rate | `/v1/stats/gods?role=&rank=` |
| Авто-билд | Билды | уже есть (smitesource) + `/v1/recent-builds/{god}` |
| «Следующий предмет» в бою | Определить голд/купленное → подсветить следующий предмет + «ещё N голды» | OCR HUD (голд) + items.json (cost) |
| Порядок прокачки скиллов | `ability_priority` из билда — в mini-панели | assets/details билда |
| Таймеры дракона/барона | Таймеры баффов/эпиков (конфиг по карте) от событий | game clock OCR / статичный таймер от старта |
| Матчап-инфо в бою | Δ winrate моей команды vs врагов по матчапам | `/v1/stats/gods/{god}/matchups` |
| Post-game разбор | Ограниченно (smitebrain не даёт игроков; RallyHere SDK) | s2rh_pythonsdk |

## 5. Архитектура изменений в Null's Smite Assistant
1. `src/core/smitebrain.py` — клиент (requests, ETag-кэш в `%LOCALAPPDATA%\Null's Smite Assistant\smitebrain\`, TTL; names→ids; методы `god_stats`, `picks_against`, `god_matchups`, `recent_builds`, `items`).
2. `src/core/draft_state.py` — состояние драфта: allies[5], enemies[5], bans, my_role, стадия; Qt-сигналы.
3. `src/core/screen_vision.py` — `mss` захват + `opencv` (template match) + OCR (WinRT OCR `winrt-Windows.Media.Ocr` или rapidocr/tesseract):
   - `ocr_gold()`, `ocr_clock()`, `read_inventory()`, `recognize_draft_picks()` (портреты богов из assets/gods/*.png по слотам экрана драфта), `kill_feed()`.
   - Запуск только при `match_started` / в лобби; 1–4 Гц; кропы и координаты — в конфиг (калибровка под 1920×1080, масштаб по DPI).
4. `src/core/draft_advisor.py` — чистая логика: рекомендация пика (top-N picks_against c учётом minGames), тир-бейджи, «опасные враги», Δ матчапа команды.
5. UI: новая страница «Draft» в `src/ui/screens/` + виджеты mini-панели (next item, таймеры, тир). Точки в `main.py`: подписки на `scanner.draft_updated`/`vision.live_state`, старт/стоп по `match_started`/`LeavingMap`.
6. Упаковка: в `NullsSmiteAssistant.spec` добавить mss, cv2, winrt; тесты для advisor на фикстурах ответов API.

## 6. Фазы
- **Phase 1** (без CV): smitebrain-клиент + вкладка «Мета» (тир-лист по роли, win/pick rate; после `Ally 0 Skin` — карточка бога; ручной выбор врагов → контр-пики `picks_against`).
- **Phase 2**: драфт-ассистент — авто-свои пики из лога; враги CV (или быстрый ручной ввод); рекомендации «кого взять» по каждому ходу.
- **Phase 3**: live-панель — OCR голда/таймера → «следующий предмет», подсветка по накоплению, ability order.
- **Phase 4**: таймеры (конфиг карт), kill-feed OCR, пост-матч.
- **Phase 5**: UX/полировка под Blitz.

## 7. Риски/замечания
- Античит: только внешний оверлей + лог + скриншот (как сейчас); чтение памяти/инжект — нет.
- OCR зависит от HUD/разрешения — нужна калибровка под 1920×1080 (у пользователя он) + масштаб DPI.
- smitebrain — beta, без гарантий; кэшировать и деградировать мягко (офлайн-билды остаются).
- Таймеры SMITE 2 — статичные расписания (меняются с патчами) + события из kill-feed.


## 8. Реализовано (v0.1 помощника, 19.12.2026)
- `src/core/smitebrain.py` — клиент SmiteBrain API: `/v1/names`, `/v1/items`, `/v1/stats/gods`,
  `/v1/stats/gods/{god}`, `/v1/stats/gods/{god}/matchups`, `/v1/stats/matchups` (picks_against),
  `/v1/recent-builds/{god}`; ETag-кэш на диске (`%LOCALAPPDATA%\Null's Smite Assistant\smitebrain`), TTL 6ч, 429 Retry-After, офлайн-фолбэк на кэш.
- `src/core/advisor.py` — Advisor: `pick_recommendations(role, enemies)`, `team_winrates`, `matchups_vs`,
  `item_recommendations(god, role, enemies)` — по билдам против конкретных врагов (порог 15 билдов),
  иначе общие билды бога, иначе `god_detail.core`; рейтинг item по Wilson lower bound (z=1.96).
- `src/core/qol.py` + `assets/qol_timers.json` — wave timer (волны 30с, контакт mid 23с / side 28с, бруты 7/15/23),
  clock events (Gold Fury pots 0:15, Rotating Harpies 1:00/1:30, первый мид-бафф/Оракулы 1:35, Moonlight Phase 6:00 + каждые 6:00, бруты, FG/Pyromancer ориентиры),
  jungle route (15 шагов: Blue→Red→Cyclops→нейтрал→...→ганг), респавны из конфига.
- `src/core/scanner.py` — новые сигналы: `ally_picked(slot, god)`, `match_clock_started` (Match State → InProgress),
  `match_ended` (→ LeavingMap); разбор `Ally N Skin X` для всех слотов.
- `src/ui/assistant_panel.py` — плавающая панель Assistant (drag, topmost, frameless): блоки Драфт (роль, враги, мой бог, контр-пики, тим-винрейты), Предметы (с источником/выборкой), Таймеры (волна/события), Маршрут леса (◀▶ шаги), вызовы в фоне (_Async через QThread-сигнал).
- `src/ui/settings_dialog.py` — новая вкладка «Помощник»: 5 тумблеров (`assistant_enabled|draft|items|wave|jungle`).
- `src/main.py` — создание AssistantPanel (try/except — не ломает приложение), подключение сигналов сканера, показ при старте процесса игры / скрытие при выходе, применение конфига, `_show_assistant()` рядом с overlay.
- Конфиг: `assistant_enabled/draft/items/wave/jungle` (bool), `assistant_role`, `assistant_rank`, `assistant_enemies` (list до 5), `assistant_my_god`.
- Проверено: py_compile всех файлов; живой прогон Advisor/qol (Bastet 65.8% vs Thor+Zeus; предметы; волна #1 0:26 mid 0:19); offscreen-смоук AssistantPanel с QT_QPA_PLATFORM=offscreen — все секции заполнены, шаги маршрута листаются.
- TODO: Icons in panel; popup-menu by hotkey for items; daily-обновление qol_timers.json по патчам; роль по умолчанию из MAIN; OCR-опция для голда (не делаем сейчас).


## 9. План «как Blitz GG» (обновлено 19.12.2026, сборка 1.3.0)

### Сделано в этой итерации
- [x] **Портативная сборка 1.3.0** (PyInstaller one-dir, 124 МБ): пересобрана и выложена в `D:\games\Null's Smite Assistant`
      (бэкап старой 1.2.0 — `D:\games\Null's Smite Assistant_backup_1_2_0`). Запущена на проверку: окна overlay + панель видны, ошибок в логе нет.
- [x] **Фазовый UI панели**: фаза `lobby/draft` — блок Драфт (роль, враги, мой бог, контр-пики, тир-лист);
      фаза `ingame` (сигнал Match State→InProgress) — блоки Предметы, Таймеры, Маршрут леса; драфт-блок скрывается;
      заголовок меняется «Драфт» ↔ «В игре». `match_ended` → снова lobby.
- [x] **Тир-лист**: `Advisor.tier_list(role)` — S/A/B/C/D по `winRateLowerBound` (порог ≥30 игр, сортировка по API).
      В драфт-блоке: топ-4 роли + тир/винрейт моего бога.
- [x] Синхронизация пиков: `ally_picked(slot, god)` из лога `Ally N Skin`; `god_detected` → мой бог; авто-показ при старте процесса игры.

### Следующие шаги (в работе / план)
- [ ] **Билды-варианты (tier builds)**: группировать recent-builds по набору core-предметов → винрейт билда vs враги
      («этот билд против Thor — 62%, другой — 48%»); вывод в блок Предметы.
- [ ] **Starters / relics / curios** (сейчас только core): из recent-builds + god_detail.
- [ ] **Свой канал обновлений по кнопке**: приложение уже умеет проверять version.json и качать установщик.
      Нужен доступ к репозиторию-фиду (форк/репо `wdnameless/nulls-smite-assistant` в его gh); затем переключить URL на свой фид
      и научить updater принимать onedir-zip (сейчас ждёт installer .exe). Требует github-доступа/решения.
- [ ] **Тир-лист отдельным экраном** (не только строкой в драфт-блоке): таблица роль×ранг, фильтр пикрейта.
- [ ] **OCR-голод (опция)**: «следующий предмет» по текущему золоту; тумблер выключен по умолчанию.
- [ ] Хоткей-попап «Предметы» (сейчас блок в панели).

### Источники статистики (что используем)
- SmiteBrain API (api.smitebrain.com) — ranked Conquest, rank=master (obsidian/master/demigod), 30d окна:
  тир-листы (winRateLowerBound), пик/винрейт, матчапы (против конкретных), recent-builds (core items, opponents, result) — CC BY 4.0 «Stats by smitebrain».
- Локальные данные игры: gods_db.json/items.json/abilities, лог Hemingway.log (пики, Match State, тайминги).
- Официального открытого API статистики у Hi-Rez нет — SmiteBrain максимально близко к «официальной» выборке (реальные ranked-матчи).


## 10. Итерация 1.3.1 (19.12.2026) — закрытые пункты плана
- [x] **Билды-варианты (tier builds)**: `Advisor.build_variants(god, role, enemies)` — группировка recent-builds по ПЕРВОМУ core-предмету (порядок по position), плюс топ-3 следующих предметов, винрейт, Wilson, и vs-враги винрейт если выборка ≥2. Вывод в блоке Предметы и в попапе.
- [x] **Starters / relics / curios**: `Advisor.loadout(god, role)` из god_detail (`starters/relics/curios`, сортировка по useRate) с фолбэком из recent-builds. Вывод: «Стартер: … · Реликвии: … · Курио: …».
- [x] **Тир-лист отдельным экраном**: `TierListDialog` (кнопка «Тир-лист» в драфт-блоке) — таблица Тир/Бог/Винрейт/Пикрейт/Игры, выбор роль×ранг (master/obsidian/demigod), сортировка по winRate, ≥50 игр, tiers S..D по квантилям.
- [x] **Хоткей-попап «Предметы»**: `Alt+I` (action `assistant_advice` в hotkeys.py, main.py, вкладка «Клавиши» настроек) — QMenu у курсора: предметы, стартер/реликвии/курио, билды, «Обновить», «Тир-лист…».
- [x] **Свой канал обновлений по кнопке**: форк `wdnameless/nulls-smite-assistant`, `version.json` в main (1.3.1) + релиз `v1.3.1` с `Null's Smite Assistant_v1_3_1_win64.zip` (61 МБ). UpdateCheckerWorker смотрит в raw форка; UpdateDownloaderWorker умеет .zip; `_on_update_downloaded` → `_apply_zip_update`: распаковка в temp → detached cmd ждёт выхода процесса → robocopy /E /IS /IT → запуск нового exe.
- [ ] OCR-голод (опция) — остаётся.
- [ ] (идея) ручной «Проверить обновления» в настройках.


## 11. Итерация 1.3.2 (19.12.2026)
- [x] **Ручная «Проверить обновления»** в Настройках → вкладка «Помощник»: кнопка тянет version.json фида, показывает «У вас последняя версия (X)» или предлагает «Доступна Y — скачать и установить сейчас?» → `overlay.show_update_button` + `start_auto_update()` (zip-самообновление).
- [x] **Выбор ранга статистики** в настройках (master/obsidian/demigod) — `assistant_rank`, применяется к Advisor в `_apply_config`.
- [ ] **OCR-голод — сознательно НЕ делаем**: пользователь ранее прямо сказал «не хочу ОКР» (важен каждый кадр). Вместо OCR возможен ручной ввод голда/хоткей, если понадобится.


## 12. Итерация 1.3.3 (19.12.2026)
- [x] **Мульти-фид обновлений** `core/update_feed.py`: jsDelivr → raw.githubusercontent → GitHub contents API (Accept: raw); берётся максимальная версия. Причина: raw CDN отдавал старую version.json до ~5 минут после пуша; jsDelivr видит изменения сразу.
- [x] Апдейтер-чек и кнопка «Проверить обновления» используют общий `fetch_latest()`.


## 13. Итерация 1.3.4 (19.12.2026) — фидбек из игры (Joust 3v3)
- [x] **Читаемость панели**: фон теперь рисуется вручную в paintEvent (непрозрачная тёмная карточка #0a0e14 α250 + золотая рамка 1.4px) — раньше WA_TranslucentBackground без paintEvent давал прозрачный фон, текст сливался с игрой. Шрифты 12px (было 11), заголовок 15px, контрастнее dim-цвета, ширина панели 400, рамки секций.
- [x] **Определение режима игры** из лога: `/Game/Maps/<Mode>/` (SeamlessTravel/StartLoadingDestination) и `MatchLobby_Lights_<Mode>_` → сигнал `game_mode_changed`; на старте — по последним 2 МБ лога.
- [x] **Режимы без ролей (Joust 3v3 и др.)**: роль → «без ролей» (role=None во всех запросах статистики); кнопка роли показывает `РЕЖИМ: JOUST · БЕЗ РОЛЕЙ`; примечание «статистика: ranked Conquest (Joust-данных в API нет)».
- [x] **Совет по пику на драфте без врагов**: если вражеские пики неизвестны (Joust All Pick) — показывается топ-3 тир-листа: «Совет по пику: Khepri 60.6% (S) · Mercury 60.5% (S) · Amaterasu 59.8% (S)». Если враги выбраны (Conquest) — как раньше контр-пики.
- [x] resolve_id: нормализация имён без пробелов/знаков (AhPuch → Ah Puch).
- [ ] Ограничение: SmiteBrain — только ranked Conquest; для Joust цифры ориентировочные (Joust-данных в API нет).


## 14. Итерация 1.3.5 (19.12.2026)
- [x] **Панель помощника (таймеры/предметы) — независимый дефолтный оверлей, как в Blitz GG**:
  - показывается автоматически при старте процесса игры (assistant_enabled=true по умолчанию);
  - Alt+S (toggle главного оверлея) теперь скрывает/показывает ТОЛЬКО основной оверлей, панель таймеров остаётся;
  - отключается в Настройках → «Помощник» (мастер-тумблер) или в трее: чекбокс «Помощник: таймеры/предметы»;
  - кнопка «–» на панели = выключить (пишется в конфиг, синхронизирует трей); включить обратно — трей или настройки;
  - `_apply_config`: включение панели при запущенной игре показывает её даже если главный оверлей скрыт.


## 15. Итерация 1.3.6 (19.12.2026)
- Исправление: кнопка «–» на панели больше НЕ отключает её в конфиге (раньше клик «–» писал assistant_enabled=False — панель пропадала навсегда, пока не включишь вручную). Теперь «–» временно скрывает; вернуть — клик по иконке в трее или следующий запуск игры.
- Отключение панели = Настройки → Помощник (мастер-тумблер) или трей-чекбокс; по умолчанию включена (assistant_enabled=True).


## 16. Итерация 1.4.0 (19.12.2026) — Blitz GG-архитектура оверлеев
- Один большой «панель-помощник» заменён на **набор независимых автоматических оверлеев** (как в Blitz):
  * DRAFT — в драфте/лобби: роль, враги, мой бог, совет по пику/контр-пики, тир-лист, тир моего бога;
  * ITEMS — в игре: предметы vs враги, стартер/реликвии/курио, билды-варианты;
  * TIMERS — в игре: волна, события матч-клока (Мунлайт, харпии, бруты…);
  * JUNGLE — в игре (Conquest, роль лесника): шаги маршрута.
- Фазы: idle (меню — ничего) / draft (TransitionToDraftState → только DRAFT; сбрасывается при загрузке карты match_started) / ingame (Match State Changed → InProgress → ITEMS/TIMERS/(JUNGLE)); match_ended → idle. Авто-выкл при выходе из игры.
- **Синхронизация часов на старте приложения**: сканер читает последний «Match State Changed» из хвоста лога; если InProgress — берёт epoch из таймстампа строки, таймеры стартуют с правильным временем матча. `match_clock_started` теперь передаёт epoch.
- **Менеджер оверлеев Alt+Shift** (как в Blitz): плавающая карточка с чекбоксами Драфт/Предметы/Таймеры/Маршрут + кнопки «Тир-лист…», «Обновить»; переключатели пишутся в конфиг.
- Позиции карточек запоминаются (`assistant_pos_<key>`), по умолчанию — справа от основного оверлея, стопкой.
- Трей: «Оверлеи помощника (вкл/выкл)» (мастер), «Тир-лист (SmiteBrain)…».
- Убран костыль «–»/tray-скрытий отдельной панели (панели больше нет). Alt+S по-прежнему только основной оверлей.
- Хоткеи: + `overlay_manager` = Alt+Shift (вкладка «Клавиши»).


## 17. Итерация 1.4.1 (19.12.2026) — оверлей на миникарте (Blitz «Minimap Timers»)
- [x] **MinimapOverlay** — отдельное click-through окно поверх игровой миникарты (WA_TransparentForInput, клики по миникарте в игре работают):
  * маркеры спаунов с обратным отсчётом на позициях карты Conquest (нормализованные координаты в `qol_timers.json`: Харпии, мид-бафф/Оракулы, Луна, FG, Pyro) + вспышка «СЕЙЧАС» 6с после спауна;
  * внизу — пилюля «Волна #N · mm:ss» до следующей волны;
  * в Joust/не-Conquest маркеры карты скрыты (карта другая), остаётся волна.
- [x] **Калибровка** (Alt+Shift → менеджер → «Калибровать миникарту»): рамка перетаскивается/ресайзится (угол), Enter — сохранить `minimap_rect`, Esc — отмена. Никакого OCR/vision — координаты задаёт пользователь один раз.
- [x] **Хоткей Alt+N** (`minimap_toggle`) — включить/выключить оверлей миникарты (пишется в конфиг), настраивается во вкладке «Клавиши»; чекбокс в менеджере и в Настройках → Помощник (`assistant_minimap`, по умолчанию вкл).
- [x] Данные таймеров — из файлов игры (Hemingway.log: match clock, режим, пики) + расписание `assets/qol_timers.json`; без чтения экрана.
- [x] В менеджере появилась кнопка «Калибровать миникарту»; в трее/настройках всё как раньше.


## 18. Итерация 1.4.2 (19.12.2026) — P0 миникарты
- [x] **Редактируемые точки маркеров**: калибровка миникарты (Alt+G → «Калибровать миникарту») теперь показывает 14 перетаскиваемых точек (события: Харпии, Бафф, Луна, Квин, AF, FG+; лагеря: Blue/Red/Purple/Yellow/Neutral/Cyclops/Scorpion/Firebrand); drag → сохраняются в `minimap_points` (нормализованные 0..1 внутри рамки). Дефолты — приблизительные (Order base снизу, Chaos сверху, GF-яма левее центра, FG-яма правее).
- [x] **Ручные таймеры лагерей**: `Alt+J` (или Alt+G → «Лагеря: зачистка…», или Alt+I → «Лагеря…») — меню: выбрать лагерь → старт респавна (Blue/Red/Purple/Yellow 3:00, Cyclops/Scorpion 4:00, Firebrand 2:00, Neutral 3:00); на миникарте появляется пилюля «Blue 2:13» → «Blue · СЕЙЧАС». Сброс при старте матча; «Сбросить таймеры» в меню.
- [x] **Расписание событий обновлено под OB47** (senseos-гайд): Харпии 1:00/1:30, Бафф/Оракулы 1:35, Moonlight Phase 6:00+6:00, Квин 12:00, AF 18:00, Enhanced FG 24:00, бруты 7/15/23; убраны устаревшие Pyro/FG 10:00.
- [x] **Рамка миникарты привязана к разрешению**: сохраняются `minimap_screen [W,H]`; при другом разрешении `minimap_rect` масштабируется и клампится в экран.
- [x] **Конфликт Alt+Shift убран**: дефолт менеджера оверлеев → `Alt+G` (миграция старого значения в `_rebuild_shortcuts`), подписи в меню/настройках обновлены; новый хоткей `camp_menu` = `Alt+J`.
- [x] Спавн-маркеры в одной точке сворачиваются в один (ближайший/активный); в калибровке подписи чередуются вверх/вниз.


## 19. Итерация 1.4.3 (19.12.2026) — авто-пики врагов из лога + тесты
- [x] **`LogHWBanPickDraft ... <Бог> locked. Local Team: N, Task Team: M`** — живая находка: лог пишет составы обеих команд (Task Team == Local Team → союзники, иначе враги). `GameScanner.draft_roster` + `_parse_draft_lock` / `_apply_draft_lock`; при старте посреди драфта pre-scan берёт roster из лога; новый draft Setup сбрасывает roster.
- [x] `AssistantOverlays.set_draft_roster(allies, enemies)` → авто-заполнение `assistant_enemies` (конфиг), мгновенный refresh драфта (контр-пики против реальных врагов) и предметов.
- [x] **Тесты** `tests/` (pytest, 43 теста): qol, advisor, update_feed, scanner helpers, scanner tail (живой поток лога → сигналы и roster), overlays (фазы/миникарта/калибровка/лагери/менеджер/async), settings & tier dialog.
- [x] Живой прогон 1.4.2 в реальном драфте: синхронизация по логу сработала (draft → `assistant_my_god: Gilgamesh`, Alt+G миграция, Alt+N/Alt+J зарегистрированы).
- [x] `update_feed`: GitHub API (свежий) первым, CDN/raw — фолбэком (уже в 1.4.3 exe).


## 20. Итерация 1.4.4 (19.12.2026) — фикс pre-scan «draft после загрузки карты»
- [x] Живой тест 1.4.3 показал: если приложение стартует после драфта, когда карта уже загружена, но строки `Match State ... InProgress` ещё нет (Conquest F2P), pre-scan ошибочно считал фазу «draft» и показывал старый roster. Теперь draft-фаза из pre-scan только если после setup не было `Bringing World /Game/Maps/...` (не Lobbies); иначе fallback-синхронизация часов по timestamp строки загрузки карты.
- [x] Тест `test_scanner_mid_match_after_draft_pre_scan` (44 теста всего).
