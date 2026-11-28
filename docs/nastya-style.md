# Стиль Насти «Чёрное кружево, банты и сумка»

Стиль `outfit_04` принадлежит только профилю `version2` («Настя»).
Первый персонаж, его настройки и ресурсы не изменяются.

Костюм: чёрный кружевной корсет и многослойная юбка, отдельные кремовые
рукава, кремовые гетры с чёрными бантами, туфли на платформе, чокер и сердечко,
сумка с серебристыми цепочками и сердечками. Причёска с пучком, большой бант
с лентами, заколки в виде косточки и клевера, круглые очки.
Стакан с напитком используется в анимации питья.

## Ресурсы и воспроизведение

Каталог: `_internal/assets/wardrobe_v2/outfit_04/`.

- `design_reference.png` — дизайн по изображению пользователя.
- `reference.json`, `reference_atlas_00..03.png` — актуальные позы движка,
  включая исправленное приземление и подъём без постороннего квадрата.
- `authored/raw_00..03.png` — исходные результаты ImageGen.
- `authored/corrections_03.png` — исправления снега и тела без рук для метлы.
- `authored/corrections_02.png`, `authored/surprise.png` — зевок, речь и удивление.
- `installed/<digest>/` — установленное поколение: упакованные исходники,
  атласы движка и собственные слои тела, рук с метлой и переднего плана.
  Активное поколение указано в `_internal/data/wardrobe_v2.json`.

Упаковщик переносит целые нарисованные ячейки; он не рисует и не меняет alpha.
Из исправления листа 3 берутся только ячейки 3, 8, 29: случайное изменение
первого кадра лазания из этого результата намеренно не используется.
Из исправления листа 2 берутся ячейка 3 и 11–20; удивление — отдельный рисунок.
Масштабирование равномерное, с сохранением пропорций и полной alpha-области
в пределах родного canvas. Аудит 15.10.2026 добавил явный прозрачный padding
для сохранения полной alpha и семантическую регистрацию шести Idle/Blink кадров
по опоре ботинок с единым масштабом. Исходные рисунки не перерисованы;
остальные 133 ячейки этого образа сохранены побайтно.
В рамках общего аудита `outfit_03` отдельно пересобран с равномерным масштабом:
[отчёт и воспроизведение](sprite-audit.md).

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$packed = Join-Path $env:TEMP 'babby-nastya-packed'
python -B tools/pack_nastya_style.py _internal/assets/wardrobe_v2/outfit_04/authored $packed
python -B tools/install_nastya_style.py --sources "$packed/source_00.png" "$packed/source_01.png" "$packed/source_02.png" "$packed/source_03.png"
python -B tools/install_nastya_style.py --validate
```

## Контракт анимаций и проверка

109 физических клипов и 32 алиаса, 141 разрешаемое имя, 350 кадровых позиций:
318 обычных, 12 предварительных просмотров и 20 позиций непрерывной метлы.
137 уникальных рисунков поз и 2 отдельных слоя метлы. Canvas, anchor, fps,
loop, события и физика исходной модели сохранены. Алиасы используют те же
последовательности; метла использует прежний непрерывный clock и свои слои.

`verification/test_nastya_style.py` проверяет полноту, границы, отсутствие
fallback, атомарную установку и сохранение другого стиля. Проверка
`tools/build_reactions.py --style-check` запускает собранный EXE с
`BABBY_STYLE_CHECK_REPORT` во временной папке: все имена/кадры, телефон,
ходьба, перетаскивание и падение, протест, голубь, метла и стабильность clock.
Пользовательские настройки этой проверкой не записываются.

Проверено 14.10.2026: 487 тестов прошли, 48 пропущены. Ruff для расширений,
инструментов и изменённых проверок прошёл. Общий Ruff также сообщает 21 ранее
существовавшее замечание в `render_reactions.py` и `test_mouse_hold.py`.
Frozen-проверка: 141/141 имён, 350/350 кадровых позиций, 0 fallback-предупреждений,
18 различных состояний метлы; все шесть сценариев прошли. После независимых
кодового и визуального ревью стиль активирован для Насти; настройки classic
и остальные настройки Насти сохранены.

## Генерация

Использован встроенный ImageGen с прозрачным фоном. Для первых четырёх
листов вход 1 — соответствующий native atlas, вход 2 — design_reference;
задание: перенести полный костюм и аксессуары на каждую исходную позу,
сохранить порядок 6×6, эмоции, предметы и портретное кадрирование. На последнем
листе занята 31 ячейка; последние пять пусты. Техническое тело без рук и
отдельные рукава/кисти/метла генерируются независимо.

Точный запрос исправления выражений:

Production sprite correction. EDIT IMAGE1 (costume atlas) only, IMAGE2 is the old native POSE reference only. Keep same brown-curly bun girl with black bow long ribbon tails, bone and clover pins, glasses, black lace corset layered skirt, cream lace puff detached sleeves, cream bow legwarmers, black platform shoes, necklace and handbag. EXACT 6 columns and 6 rows, 36 isolated sprites on true transparent alpha. Preserve costume and art quality. Fix these specific expressions: ROW1 COLUMN4 is YAWN START: droopy sleepy half-lidded eyes, one cream sleeve hand covering slightly open yawning mouth. ROW5 COLUMN4 is SURPRISE: wide shocked eyes, open O mouth, one finger/hand at lips, yellow surprise rays; NO CUP NO STRAW NO DRINK. The TEN talking portrait cells (ROW2 COLUMN6; ALL SIX cells of ROW3; ROW4 COLUMNS1,2,3) MUST have distinct obvious mouth articulation: in sequence 0 closed soft smile,1 small open oval,2 clearly open wide smiling mouth,3 rounded O mouth,4 closed lips,5 open vertical mouth,6 open smiling mouth with visible pink tongue,7 rounded small O,8 wide open cheerful speaking mouth,9 closed resting smile. Retain identical head/hair/glasses/shoulders registration between these ten portraits; only lips/jaw/blink subtly change; mouths must remain clearly distinguishable when shrunk to100px portrait. Do not neutralize open mouths to tiny dots. All other cells unchanged. Bubbletea ONLY ROW6COLUMN4 drinking portrait; no new cups elsewhere. Exact transparent gutters between all rows and columns; no text, labels, checkerboard, halos, extra symbols except action symbols already in corresponding cells. Square atlas transparent background.

Точный запрос отдельного портрета удивления:

Edit this SINGLE chibi portrait sprite. Remove the entire bubble-tea cup, all liquid, lid and straw. Both cream sleeve hands must be visible EMPTY. Make a surprised expression, wide eyes and a round open O mouth, with one empty index finger beside her lips and the other cream sleeve hand near her chest, yellow surprise rays by the hair. Keep this exact character's curly brown hair and bun, black long ribbon bow, bone and clover hair clips, round glasses, black lace corset, cream detached lace sleeves and choker heart necklace. Head and shoulders bust only. Exact transparent background, isolated sprite, clean alpha edges with no stray halo. No cup no glass no straw no bottle no drink no food, no symbols in the hands. The surprise rays should stay beside the hair.
