# Карта проекта

Короткий вход для следующих задач. Сначала читать эту карту, затем нужный модуль и его тесты.
Текущий персонаж в работе — **Лиза** (`liza`), самостоятельная модель.
Порядок сборки по спрайтам пользователя и границы профиля: [liza.md](liza.md).
Кадры ожидания Лизы, зеркальные направления, повороты и автономный предпросмотр:
[liza/idle/README.md](liza/idle/README.md); регистрация без изменения пикселей —
[`prepare_liza_fps.py`](../tools/prepare_liza_fps.py): измерения `fps-sources.json`,
728 регистраций / 149 клипов; ожидание — десять согласованных ключей и непрерывное смешивание
на таймере 16 мс, действия — собственные кадры с интервалами 40–55 мс.
[`liza_presentation.py`](../app/liza_presentation.py) очищает alpha-шум Лизы и
смешивает только близкие позы ожидания, сохраняя часы и другие профили.
Поворот к пользователю и два наклона головы: [liza/attention/README.md](liza/attention/README.md),
[`prepare_liza_attention.py`](../tools/prepare_liza_attention.py). Сначала собрать
слои головы/тела, затем `prepare_liza_fps.py`, затем `install_liza.py`.
Ходьба и бег по двум исходным листам пользователя:
[liza/locomotion/README.md](liza/locomotion/README.md),
[`prepare_liza_locomotion.py`](../tools/prepare_liza_locomotion.py).
Его расширение также собирается перед `prepare_liza_fps.py` и `install_liza.py`.
Действия, физические позы и 49 эмоций: [liza/events/README.md](liza/events/README.md),
[`prepare_liza_events.py`](../tools/prepare_liza_events.py). Собрать после attention/locomotion,
до общего fps/installer. Генератор выпускает собственные `screen_poses.json`, вход/выход
и контакт таза; installer размещает всё внутри `characters/liza/`.
Контакты кистей хранятся покадрово в `interaction_contacts`; `liza_runtime`
совмещает их с курсором/верхней границей и сохраняет положение при отпускании.
`liza_runtime` ограничивает события явным списком, `screen_runtime` передаёт выбранное
сидя действие после выхода и естественного спуска; другие профили сохраняют свои пути.
Собственная речь Лизы: `docs/liza/dialogue.json` → `characters/liza/dialogue.json`,
поле `dialogue` в её профиле; installer проверяет формат и переносимость.
`liza_runtime` подключает разговор/приветствие, заменяет реплики реакций и уступает
входящему Telegram, включая отложенную локальную речь после паузы. Общий
`SpeechPresenter` показывает текст/стикеры, `quick_reply` открывает окно ответа.
Контракты: `test_liza_dialogue.py`, `test_liza_messages.py`; детали — `liza.md`.
`prepare_liza_idle.py` и старые атласы сохранены как исходники предыдущей сборки.
Активный самостоятельный пакет: `characters/liza/`; регистрация PNG и манифеста —
[`install_liza.py`](../tools/install_liza.py). [`liza_runtime.py`](../app/liza_runtime.py)
подключается перед `animation_clock`: собственные жесты и повороты, ограничение
действий Лизы без изменения сценариев других профилей. Frozen-проверка:
`python -B tools/build_reactions.py --liza-check`, переменная `BABBY_LIZA_CHECK_REPORT`.
Настя (`version2`, изначально второй персонаж) сохраняет свои ресурсы и настройки.
Общие механики ядра — мониторы и мир экрана — по прямому запросу пользователя
поддерживают **все профили**. Технический ID `version2` сохранять для совместимости настроек.
Комплексный аудит спрайтов 15.10.2026 по отдельному запросу охватывает все модели,
костюмы и объекты: [результаты и ограничения](sprite-audit.md).
Правила профилей: [AGENTS.md](../AGENTS.md); формат отдельных моделей и поведение настроек:
[character-profiles.md](character-profiles.md).

Общая возможность для **всех профилей** — взаимодействие с окнами,
папками и элементами интерфейса: [screen-world-concept.md](screen-world-concept.md).
Первая версия реализована расширениями `screen_*`: геометрия HWND/DWM,
доступные UIA-элементы и собственные позы моделей. Выбор экранов и переходы
между ними: [monitors.md](monitors.md).

## Что здесь является исходником

- `BabbyPC.exe` — действующее приложение PyInstaller, Python 3.11; исходный движок хранится
  внутри `PYZ.pyz`. Полного исходного дерева движка в этом архиве нет.
- [`app/`](../app/) — читаемые расширения, устанавливающие обёртки поверх архивного движка.
  Не принимать эту папку за самостоятельное приложение: `app.config`, `app.characters`,
  `app.pet_controller`, `app.companion`, `app.simulation`, `app.settings_dialog`,
  `app.animation_manifest`, `app.speech`, `app.messages` предоставляются архивом.
- [`tools/build_reactions.py`](../tools/build_reactions.py) — единственный местный сборщик:
  читает `verification/BabbyPC.exe.before-reactions`, сохраняет оригинальные записи,
  `PYZ.pyz`, `main` и префикс PE побайтно, добавляет скрипты запуска **перед** `main`.
- Порядок установки: `reactions` → `animation_continuity` → `activities` → `wardrobe`
  → `quick_reply` → `character_profiles` → `model_access` → `monitor_topology` → `profiles`
  → `profile_settings` → `monitor_runtime` → `screen_world` → `screen_geometry`
  → `screen_poses` → `screen_attachment` → `screen_drop_hint` → `screen_runtime`
  → `liza_presentation` → `liza_runtime` → `animation_clock`.
  Ранний `babby_screen_helper` обрабатывает `--screen-uia-helper` до app hooks
  и `main`; дочерний UIA-процесс не создаёт персонажей.
  У `character_profiles` нет `install()`: он регистрируется как импортируемый модуль.
  `monitor_topology` также регистрируется без установки хуков.
  `animation_clock` использует загруженный реестр `profiles.active`: поиск и
  проверка файлов пакетов не выполняются при тике, отрисовке или переносе.
  `screen_poses` измеряет alpha >20 через операции с байтами и сохраняет
  геометрию кадров перехода для повторных частичных диапазонов.
  Перед сборкой `bundle_monitor_runtime.ensure_runtime` проверяет и дополняет
  стандартный `ctypes` и его бинарную среду в `_internal`.
  `bundle_screen_runtime.ensure_runtime` поставляет уже установленный comtypes,
  готовые UIA wrappers и лицензию с контролем хешей в `_internal/comtypes`.
- Обычный результат сборки: `BabbyPC.reactions.exe`; проверочный:
  `BabbyPC.reactions-check.exe`. Сборка сама не заменяет `BabbyPC.exe`.
- `verification/*.before-reactions` — исходная база и резервные манифесты; сохранить.
  Не перезаписывать базовый EXE новой сборкой: последующие сборки опираются на него.
- Не предполагать наличие Git: проверять состояние рабочего каталога непосредственно.

## Ресурсы и данные

| Путь | Назначение / вход |
| --- | --- |
| `_internal/data/animation_manifest.json` | Базовый набор анимаций classic; архивный `CharacterLoader` |
| `_internal/data/character_v2.json` | Анимации version2; дополнительные реакции и движения |
| `_internal/data/sweep_rig.json` | Тело, рука, якоря и параметры непрерывной уборки |
| `_internal/data/wardrobe_v2.json` | Установленные полные варианты одежды version2 |
| `_internal/data/wardrobe_reference.json` | Эталон регистрации вариантов одежды |
| `_internal/data/config.json` | Поставляемые значения; **не** пользовательские текущие настройки |
| `_internal/assets/` | PNG/атласы/нормализованные кадры и звук; пути задаются манифестами |
| `_internal/app/telegram_dom.js` | Ресурс интеграции Telegram архивного движка |
| `_internal/PySide6`, `shiboken6`, DLL | Среда поставки; не считать кэшем или заменой исходников |
| `characters/<id>/` | Внешний самостоятельный пакет, см. следующий раздел |

Генераторы: [`install_reaction_assets.py`](../tools/install_reaction_assets.py),
[`install_activities_assets.py`](../tools/install_activities_assets.py),
[`install_wardrobe_assets.py`](../tools/install_wardrobe_assets.py).
[`wardrobe_registration.py`](../tools/wardrobe_registration.py) находит реальные ячейки
и регистрирует рисунки относительно эталона; равномерное нарезание может обрезать волосы/ступни.
Не запускать установщики ресурсов для изменения только настроек или контроллера.

## Стиль Насти: «Чёрное кружево, банты и сумка» (`outfit_04`)

Стиль принадлежит только `version2`: 109 физических клипов + 32 алиаса = 141 имя,
350 позиций кадров. Эталон содержит 137 уникальных полных рисунков + 2 слоя метлы = 139 ячеек
на четырёх страницах 6×6 (36 / 36 / 36 / 31). Тайминги и якоря задаёт исходный манифест;
не заменять анимации одним idle. Черновые `_preview` используют idle нового стиля.

| Точка входа | Назначение |
| --- | --- |
| [`prepare_nastya_style.py`](../tools/prepare_nastya_style.py) | Точные native-эталоны, инвентарь и проверка упаковки; учитывает исправленные `hard_land` / `get_up` |
| [`pack_nastya_style.py`](../tools/pack_nastya_style.py) | Нарезка полных рисунков ImageGen по измеренным промежуткам; три адресные замены из `corrections_03.png` |
| [`install_nastya_style.py`](../tools/install_nastya_style.py) | Регистрация кадров, собственные body/arms/front, проверка пакета перед переключением `wardrobe_v2.json`; аудит через `--validate` |
| [`test_nastya_style.py`](../verification/test_nastya_style.py) | Проверки полноты стиля и установщика |
| [`native_nastya_style_check.py`](../verification/native_nastya_style_check.py) | Frozen-проверка всей библиотеки, таймингов, метлы и реальных сценариев; JSON и контактный лист рядом с `BABBY_STYLE_CHECK_REPORT` |

Ресурсы самостоятельного стиля: `_internal/assets/wardrobe_v2/outfit_04/`.
Здесь `reference.json` и `reference_atlas_00..03.png` — собственные эталоны;
`design_reference.png` — костюм; `authored/raw_00..03.png`, `authored/corrections_02..03.png`
и `authored/surprise.png` — рисунки ImageGen. Исправления выражений и метлы переносятся целыми ячейками.
Масштабирование равномерное, с сохранением пропорций и всей alpha-области; подробности и
запросы генерации: [nastya-style.md](nastya-style.md).
Установщик сохраняет исходные и зарегистрированные атласы (`authored_atlas_*`, `source_atlas_*`)
и собственные `sweep_body.png`, `sweep_arms.png`, `sweep_front.png` в `installed/<digest>/`.
Не перегенерировать глобальные эталоны или ресурсы другого наряда для изменения `outfit_04`.

## Профиль = персонаж; позиция = назначение

| Файл / символ | Ответственность |
| --- | --- |
| [`character_profiles.py`](../app/character_profiles.py): `ProfileConfig` | `character_profiles[id] = {enabled, settings}`, `positions = [id|null, id|null]` |
| Там же: `normalize`, `coerce_config` | Миграция старых плоских полей; сохранение неизвестных профилей; согласование старых обработчиков |
| Там же: `project`, `for_profile`, `for_slot` | Совместимая проекция для архивного движка, не отдельное хранилище настроек |
| Там же: `assign`, `set_profile`, `enabled` | Перестановка без копирования профиля; независимое включение, включая первый и оба сразу |
| Там же: `GLOBAL_FIELDS`, `PROFILE_FIELDS` | Граница общих настроек и настроек персонажа; Telegram, голос, масштаб и события принадлежат персонажу |
| Там же: `discover_characters`, `_validate_manifest` | Встроенные classic/version2 и внешние пакеты; проверка путей, ресурсов и алиасов |
| Там же: `_manifest_validation_cache`, `_validation_signature` | Успешная проверка манифеста повторно используется до изменения ресурсов/манифеста/родительских каталогов; дескрипторы и настройки не разделяют изменяемые объекты |
| [`profiles.py`](../app/profiles.py): `install`, `active`, `suspend` | Установка загрузчика/контроллера; скрытие, остановка анимации, физики, голоса, звука и эффектов |
| Там же: `clip_loader` | Для внешнего профиля отсутствующий необязательный `girl.*` использует его собственный idle; клипы, алиасы, геометрия и пресеты остаются его ресурсами |
| Там же: `update`, `set_enabled` внутри `install` | Сохранение перед применением; перенос живого Companion по ID между позициями |
| Там же: `receive_message`, `start_telegram`, `open_profile_telegram`, `preview_voice` | Маршрутизация сообщений и действий по персонажу |
| [`profile_settings.py`](../app/profile_settings.py): `ProfileSettingsDialog` | Вкладки «Позиции», «Профили», «Общие»; черновики для всех установленных персонажей |
| [`monitor_topology.py`](../app/monitor_topology.py): `MonitorTopology`, `read_monitors` | Общая топология экранов, native/Qt DPI, физические швы и рабочие области |
| [`monitor_runtime.py`](../app/monitor_runtime.py): `install` | Собственный экран каждого профиля, непрерывные переходы, hotplug и меню |
| Там же: `_assign`, `_set_position_enabled`, `current_config`, `set_config`, `accept` | Перестановка, переключатели у позиций, синхронизация включения, сбор/сохранение черновика |

Пользовательское хранилище определяет архивный `app.config.config_path()` (`BabbyPC/config.json`
в пользовательских данных). `profiles.install()` подменяет `load_config` на загрузку
`ProfileConfig`; исходный `save_config` сериализует и новые поля.
Отключение/снятие назначения/удаление пакета не удаляет сохранённые настройки.
При отключённых обоих профилях настройки доступны через трей.

Доступ к моделям: [`model_access.py`](../app/model_access.py) включается сборщиком
перед `profiles`. Стандартный `classic` открыт всегда; Настя (`version2`) и Лиза
(`liza`) требуют каждая свой ключ. Ключ вводится в настройках на вкладке
«Профили» после выбора закрытой модели. Активация сохраняется отдельно от
настроек в `model-access.json` рядом с пользовательским `config.json` и действует
при следующих запусках. В исходнике находятся только хеши ключей. Это локальная
проверка доступа без шифрования ресурсов. До активации запрещены загрузка,
назначение и включение закрытых моделей, в том числе из старых настроек;
сами настройки персонажей сохраняются. Новые ID закрыты до добавления своего
хеша ключа в `model_access`. Проверки: `test_model_access.py`,
`test_model_access_runtime.py`, frozen `tools/build_reactions.py --access-check`
с `BABBY_ACCESS_CHECK_REPORT` во временной папке и двумя ключами в переменных
`BABBY_ACCESS_TEST_NASTYA_KEY` / `BABBY_ACCESS_TEST_LIZA_KEY`.

Переходы между экранами — общее поведение всех моделей. Отсутствующий
`allow_monitor_crossing` означает `True`; явное `False` пользователя/пакета
сохраняется, некорректный тип означает запрет. Настройка следует за персонажем,
а не позицией. В UI: «Разрешить переходы между экранами».

Внешний пакет: `characters/<id>/profile.json` с `id`, `label`, `manifest`, необязательными
`defaults` и `presets`; ID совпадает с именем каталога. Манифесты и изображения задаются
относительно пакета через `/`. Пресет может иметь свой манифест. Обязателен `girl.idle_front`;
прочие состояния должны иметь собственные кадры/алиасы. Python из пакетов не исполняется.
Пакет не должен брать изображения других моделей; подробности в [формате пакетов](character-profiles.md).

## Анимации и взаимодействия

Мир экрана (общий для всех профилей):

| Модуль | Ответственность / проверка |
| --- | --- |
| [`screen_geometry.py`](../app/screen_geometry.py) | HWND/DWM + UIA helper, DPI, pinned owners, exact-ID tracking и ограниченное ожидание; `test_screen_geometry.py` |
| [`screen_world.py`](../app/screen_world.py) | Видимые опоры, маршруты, swept landing, контакты и резервации; `test_screen_world.py` |
| [`screen_poses.py`](../app/screen_poses.py) | Циклы ног, однократные enter/exit и контакты каждого кадра; `test_screen_poses.py` |
| [`screen_attachment.py`](../app/screen_attachment.py) | Привязка к той же опоре при переносе/resize/scroll, ожидание UIA ≤0,5 с; `test_screen_attachment.py` |
| [`screen_runtime.py`](../app/screen_runtime.py) | Фазы approach/enter/seated/exit, очередь команд, физика, автономность, захват и предпросмотр посадки; `test_screen_runtime.py`, `test_screen_stability.py`, `test_screen_transitions.py`, `test_screen_drop_preview.py` |
| [`screen_drop_hint.py`](../app/screen_drop_hint.py) | Пассивная подсказка «Курсор к краю объекта» / «Отпустите — сесть», маркер цели; `test_screen_drop_hint.py` |
| [`install_screen_poses.py`](../tools/install_screen_poses.py) | Воспроизводимая упаковка авторских кадров и семантических контактов; `_internal/data/screen_poses.json` |
| [`bundle_screen_runtime.py`](../tools/bundle_screen_runtime.py) | Поставка comtypes и статических UIA wrappers; лицензию и ownership manifest сохранять |

`screen_interaction` — вложенная настройка каждого профиля, входит в
`EXTRA_PROFILE_FIELDS`, переносится вместе с его идентичностью. Внешние модели
могут объявить собственный `screen_poses` в `profile.json`; формат приведён в
[документе мира экрана](screen-world-concept.md). Нельзя подставлять чужую позу.
Настя использует естественное расписание посещений и выбор удобных опор:
[`screen-behavior.md`](screen-behavior.md). Профильные `screen_activity`,
`screen_sit_min/max` редактируются в её настройках; первый профиль сохраняет
прежнее поведение, внешний пакет может подключить новые правила через defaults.
`ScreenWorld.seat_positions` генерирует свободные места с учётом всего тела,
резерваций и курсора; `screen_runtime` отвечает за маршрут, историю и таймеры.
Ручная посадка Насти после перетаскивания на объект —
[`manual-seating.md`](manual-seating.md): `ScreenWorld.owner_at/drop_target`,
приоритет обновления окна под указателем и отдельный визит на 10–15 секунд.
Для внутренних панелей без UIA `screen_geometry.horizontal_edges` анализирует
локальную область до 480×113 рядом с курсором при переносе и отпускании;
`GeometryProvider.visual_target(..., snap=48)`
публикует выбранную границу с привязкой к HWND и проверяет её до 4 Гц до схода.
Проверка прикреплённой границы сохраняет область до 480×65 и допуск 2 px.
Изображения не сохраняются; собственные окна чибиков исключаются из анализа.
`screen_runtime._drop_target` — общий выбор для предпросмотра и отпускания;
допуск Насти 48 логических пикселей, предпросмотр не чаще 8 Гц и без резерваций.
`DropHint` не принимает ввод/фокус, его полный frame находится вне целевой линии;
подсказка поиска — вне всей полосы захвата, чтобы не скрывать короткие границы.
Сидящая Настя остаётся доступна для обычного перетаскивания левой кнопкой;
курсор не заставляет её сойти до захвата. Маска спрайта сохраняет пропуск
нажатий вне силуэта. Правило Alt-захвата первого профиля сохранено.

Исходники генерации и запросы ImageGen: `_internal/assets/screen_poses/`.
24 исходных кадра ног сохранены; добавлены 32 кадра enter/exit для четырёх образов.
Измерения упаковки и промпты: `transition_provenance.json`; финальные PNG — в
`<profile>/<preset>/transitions/`. Резервации учитывают реальные размеры тела выше/ниже контакта.

| Модуль | Изменяемое поведение |
| --- | --- |
| [`reactions.py`](../app/reactions.py): `Reaction`, `install`, `_render_reaction` | Захват, бросок, падение, удар, протест, частицы; часы от времени симуляции |
| [`animation_continuity.py`](../app/animation_continuity.py): `SweepClock`, `SweepRenderer`, `install` | Непрерывная уборка, независимая рука, якоря и стабильная позиция тела |
| [`activities.py`](../app/activities.py): `_start_activity`, `install` | Последовательности действий и пункты меню |
| [`wardrobe.py`](../app/wardrobe.py): `_full_frame`, `_sweep_renderer`, `set_look`, `install` | Полные рисунки нарядов, пресеты, меню только установленных ресурсов |
| [`animation_clock.py`](../app/animation_clock.py): `install` | Бюджет принятого tick расходуется один раз; повторный render не ускоряет клипы/позы. Устанавливать последним |

Речь Насти при событиях и сидении: [`message-events.md`](message-events.md).
`reactions.tick` для `version2` не приостанавливает сообщения из-за
`physical_busy`: этот признак продолжает защищать физику и владение позой.
Собственная реплика `_reaction_voice` / `_reaction_bubble` уступает активному
входящему сообщению. Очередь, дедупликация и TTS-таймеры остаются у архивного
`SpeechPresenter`; пауза, скрытие и отключение профиля сохраняют ограничения.
`mute` — звуки действий; входящая речь регулируется `speech_enabled/volume`.

`CharacterLoader.presentation_geometry(name, index)` возвращает реальный native
canvas и контакт кадра. Необязательный `padding=[l,t,r,b]` расширяет canvas,
смещая прежний контакт на l/t; явный `contact` задаётся уже в расширенном canvas.
Позиция окна округляется после вычитания масштабированного контакта, через
отношение фактических размеров pixmap к native canvas. Для вращения используется
явный контакт конечного изображения. Логический Actor не изменяется отрисовкой.
Сидячие enter/seated/exit временно подавляют промежуточную обычную презентацию
только главного окна: один конечный move/resize вместо двух конфликтующих поз.

[`audit_sprites.py`](../tools/audit_sprites.py) — read-only пакетный анализ всех
изображений/манифестов, alpha-компонентов, границ и часов; ошибки отдельно от
эвристических предупреждений. [Итоговый отчёт](sprite-audit.md),
[перечень предупреждений](sprite-audit-findings.csv),
[полный сжатый инвентарь](sprite-audit-resources.json.gz).
`verification/sprite-audit-baseline.json` — сохранённые хеши исходных ресурсов,
старый wardrobe manifest и reference для воспроизводимого отката; не удалять.
| [`quick_reply.py`](../app/quick_reply.py): `QuickReply`, `install` | Быстрый ответ, жизненный цикл окна, обработка мыши |

## Проверки и команды (PowerShell, из корня)

Установленный `python` указывает на Python 3.11; явно использовать `py -3.11`.
Зависимости уже установлены: PySide6, PyInstaller, pytest, Pillow, ruff; не добавлять новые.
[`test_mouse_hold.py`](../verification/test_mouse_hold.py): `ShippedModules` импортирует
**оригинальные модули из PYZ действующего `BabbyPC.exe`**, устанавливает `_MEIPASS`
на `_internal` и Qt offscreen. Тесты расширений затем явно загружают местные исходники.

- Профили: `test_character_profiles.py` (миграция/пакеты), `test_profiles.py`
  (живой контроллер/отключение/Telegram), `test_profile_settings.py` (UI/черновики),
  `test_profile_packages.py` (собственные изображения/пресеты/отдельная поставка).
- Движение: `test_mouse_hold.py`, `test_movement.py`, `test_reactions.py`.
- Остальное: `test_animation_continuity.py`, `test_broom.py`, `test_activities.py`,
  `test_wardrobe.py`, `test_quick_reply.py`.
- Сообщения при событиях: `test_message_events.py` с беззвучным TTS и настоящей
  очередью; frozen `tools/build_reactions.py --messages-check`,
  `BABBY_MESSAGES_CHECK_REPORT` вне проекта. Проверяет маршрутизацию, сидение,
  события, порядок, голосовой приоритет и ограничения профиля без сети и звука.
- Аудит спрайтов: `test_sprite_audit.py`, `test_sprite_registration.py`,
  `test_sprite_rendering.py`, `test_animation_clock.py`; frozen `--sprites-check`,
  `BABBY_SPRITES_CHECK_REPORT` вне проекта. Проверяются реальные QWidget.grab,
  масштаб/отражение, логические координаты, clocks и все загружаемые кадры.
  `--screen-check` дополнительно считает все промежуточные native move/resize
  при сидении; конечной координаты недостаточно для проверки отсутствия рывков.
- Native: `native_profiles_check.py`, `native_character2_check.py`, `native_reaction_check.py`;
  выполняются в проверочной сборке перед архивным `main`, сохраняют отчёт/изображения.
- Стиль Насти: `test_nastya_style.py`; сборка `tools/build_reactions.py --style-check`
  запускает `native_nastya_style_check.py` вместо `main`. Перед запуском задать
  `BABBY_STYLE_CHECK_REPORT` на JSON во временной папке вне проекта; пользовательские настройки изолированы.
- Мониторы: `test_monitor_settings.py`, `test_monitor_topology.py`,
  `test_monitor_runtime.py`, `test_monitor_external.py`, `test_monitor_shared.py`.
  Последний проверяет общий default, auto/menu/drag для всех моделей и
  собственные кадры отдельно установленного idle-only пакета. Frozen-проверка:
  `tools/build_reactions.py --monitors-check`, `BABBY_MONITORS_CHECK_REPORT`
  во временной папке. Требует два реальных подключённых дисплея.
- Мир экрана: `test_screen_geometry.py`, `test_screen_world.py`,
  `test_screen_poses.py`, `test_screen_attachment.py`, `test_screen_runtime.py`,
  `test_screen_stability.py`, `test_screen_transitions.py`, `test_screen_pickup.py`,
  `test_screen_drop_preview.py`, `test_screen_drop_hint.py`, `test_screen_visual_snap.py`;
  `test_screen_pickup.py` проверяет захват сидящей Насти и повторную посадку во всех образах.
  Сборка `--screen-check`,
  `BABBY_SCREEN_CHECK_REPORT` вне проекта. Frozen UIA, 56 авторских кадров,
  128 проверок контактов при разных масштабах/направлениях, сцены двух профилей,
  события мыши при сидении и сохранение короткого клика для быстрого ответа.

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
py -3.11 -B -m pytest -p no:cacheprovider verification -q
py -3.11 -B -m ruff check --no-cache app tools verification
py -3.11 -B tools/build_reactions.py
# Проверка собранного EXE с отдельным временным отчётом:
py -3.11 -B tools/build_reactions.py --profiles-check
$qaDirectory = Join-Path ([IO.Path]::GetTempPath()) ('babby-profiles-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $qaDirectory | Out-Null
$env:BABBY_PROFILES_CHECK_REPORT = Join-Path $qaDirectory 'report.json'
Start-Process -FilePath '.\BabbyPC.reactions-check.exe' -WindowStyle Hidden -Wait
Get-Content -LiteralPath $env:BABBY_PROFILES_CHECK_REPORT
```

Изменение `app/*.py` требует пересборки и замены рабочего EXE после проверки;
ресурсы `_internal` и внешние пакеты требуют перезапуска приложения.
Проверять свежие результаты: тесты исходников сами по себе не доказывают обновление EXE.
Удалять только созданные одноразовые сборки/отчёты/PNG после проверки; не оставлять их
в корне. Не удалять базовые `.before-reactions` или неизвестные файлы по возрасту/имени.
Быстрый поиск: `rg --files app tools verification docs`; затем
`rg -n 'имя_символа' app tools verification`. Не перечислять целиком `_internal`.

