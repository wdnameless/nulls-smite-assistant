# Null's Smite Assistant

Лёгкий оверлей-ассистент для **SMITE 2** (бывший KuzenBot, полностью переименован и перенесён в новый проект).
Данные берутся из лога игры (`Hemingway.log`), официальной статистики SmiteBrain и локального расписания таймеров — без OCR, vision и чтения памяти игры.

## Что внутри
- `src/` — исходники (Python 3.12, PyQt6): `core/` (сканер лога, SmiteBrain-клиент, advisor, QoL-таймеры, фид обновлений), `ui/` (оверлеи, панель ассистента, настройки, трей).
- `assets/` — `gods_db.json`, `god_aliases.json`, `qol_timers.json`, иконки/логотип.
- `tests/` — pytest-набор (44 теста: qol, advisor, update_feed, scanner-хвост лога, оверлеи offscreen, настройки).
- `docs/blitz-like-roadmap.ru.md` — журнал итераций и фич «как Blitz».
- `app/` — собранное портативное приложение (`NullsSmiteAssistant.exe` + `_internal/`), в git не входит.
- `NullsSmiteAssistant.spec`, `version.txt`, `nulls_smite_assistant_installer.iss` — сборка PyInstaller / Inno Setup.
- `.github/workflows/build.yml` — ручная сборка в GitHub Actions.

## Запуск
```
app\NullsSmiteAssistant.exe
```
Данные/конфиг: `%LOCALAPPDATA%\NullsSmiteAssistant\` (`config.json`, `logs\NullsSmiteAssistant.log`).
После запуска ассистент сам синхронизирует фазу по логу игры (idle / draft / ingame), подхватывает драфт, составы команд и таймеры.

## Горячие клавиши (по умолчанию)
- `Alt+S` — показать/скрыть основное окно; `Alt+L` — закрепить/разблокировать
- `Alt+I` — попап-совет (контр-пики / предметы / тир-лист); `Alt+G` — менеджер оверлеев
- `Alt+N` — вкл/выкл оверлей таймеров на миникарте
- `Alt+J` — лагеря: отметить зачистку → респавн на миникарте
- `Alt+Right/Left` — следующий/предыдущий билд; `Alt+D` — поиск; `Alt+A` — авто-поиск; `Alt+Q` — источник

## Синхронизация с игрой
`GameScanner` читает хвост `%LOCALAPPDATA%\SMITE2Alpha\Saved\Logs\Hemingway.log`:
- `Match State Changed … to InProgress / LeavingMap` — старт/конец матча, часы матча;
- `TransitionToDraftState … [Setup] → [CharacterDraft]` — фаза драфта;
- `Ally N Skin <Бог>` — пики союзников / мой бог;
- `LogHWBanPickDraft: … <Бог> locked. Local Team: N, Task Team: M` — составы команд (Task Team == Local → свои, иначе враги): враги подставляются в контр-пики автоматически;
- `/Game/Maps/<Conquest|Joust|Arena|…>/`, `MatchLobby_Lights_<режим>` — режим;
- `Bringing World /Game/Maps/…` — загрузка карты (fallback синхронизации часов).

Чего в логе нет (поэтому вручную/эвристикой): зачистка лагерей (есть ручные таймеры `Alt+J`), роль (select в настройках; в Joust роли отключены), Joust-статистика (SmiteBrain — только ranked Conquest, цифры помечаются как Conquest-прокси).

Статистика: SmiteBrain API (`https://api.smitebrain.com/v1`, ETag-кэш в `%LOCALAPPDATA%\NullsSmiteAssistant\smitebrain`, TTL 6 ч).
Бэкенд билдов: внешний сервер `API_BASE_URL` в `src/main.py` (переопределяется env `NULLS_BUILDS_API_URL`). Это единственная оставшаяся внешняя ссылка со старым именем (домен апстрима).

## Тесты
```
D:\TMP\kbbuild\Scripts\python.exe -m pytest tests -q     # 44 passed
```
(нужен `QT_QPA_PLATFORM=offscreen` — conftest выставляет сам)

## Сборка
```
python -m PyInstaller --noconfirm --clean NullsSmiteAssistant.spec
```
Результат: `dist/NullsSmiteAssistant/NullsSmiteAssistant.exe` + `_internal/`; распаковать в `app/` и заархивировать как `NullsSmiteAssistant_vX_Y_Z_win64.zip` для GitHub Release. Фид обновлений (`src/core/update_feed.py`) читает `version.json` из `wdnameless/nulls-smite-assistant`.

## Обновления
Кнопка «Проверить обновления» в настройках: читает `version.json` (GitHub API → jsDelivr → raw), скачивает zip и заменяет `app/` через robocopy.

## Что осталось на будущее
См. `docs/blitz-like-roadmap.ru.md` (последние пункты): точные координаты миникарты калибруются мышкой; Joust-тайминги/статистика; иконки/тултипы предметов; loading screen scouting; skill order; CI-сборка релизов; ручное управление картой и пр.
