# microcap-mcp

MCP-сервер для **Micro-Cap 12**: построение схем и SPICE-схем,
запуск анализов через batch-режим (`mc12 @batch.bat`), чтение
численных результатов.

## Что умеет

| Инструмент | Описание |
|---|---|
| `microcap_install_status` | Найти установку, проверить `mcap.dat` |
| `microcap_repair_paths` | Исправить устаревшие пути библиотек в `mcap.dat` (с бэкапом) |
| `microcap_create_spice` | Сгенерировать `.ckt` из списка компонентов |
| `microcap_create_schematic` | Сгенерировать `.cir` (цепочка R/L/C/источников + шунты) |
| `microcap_create_schematic_free` | Сгенерировать `.cir` из явных позиций (вертикальные детали, шина земли, многопинные детали, цифровые, диагональные провода, подписи `A/B/C/0`, зум при открытии) |
| `microcap_component_pins` | Абсолютные позиции пинов компонента (Px/Rot) для прокладки проводов |
| `microcap_run_analysis` | Batch-запуск: transient, AC, DC, HD, ID, stability, WC |
| `microcap_run_transient` / `_ac` / `_dc` | Анализ с настройкой пределов (.TRAN/.AC/.DC + .PRINT) |
| `microcap_run_operating_point` | Рабочая точка `.ckt` (DC LIST с текущим значением источника; batch `/OP` и `.OP` отклоняются) |
| `microcap_render_schematic` | PNG схемы из `.cir` (провода, `shapedef`, подписи; GUI-free, т.к. batch `/ic` зависает) |
| `microcap_render_waveform` | PNG окна Scope из `.TNO`/`.ANO`/`.DNO`: сетка, кривые по `[WaveForm]` из `.cir`, дорожки для `d(n)`, маркеры Peak/Valley/High/Low, курсоры Left/Right с футером Delta/Slope |
| `microcap_run_transient_plot` | Транзиент + картинка Scope одним вызовом (`.ckt` с `.PRINT`; для `.cir` — только batch-plot, таблицы нет) |
| `microcap_run_hd` / `_id` / `_stability` / `_worst_case` | Специализированные анализы |
| `microcap_read_circuit` | Разобрать существующий `.cir`/`.ckt` |
| `microcap_edit_component_value` | Изменить номинал компонента в `.cir` |
| `microcap_parse_numeric` | Разобрать `.TNO`/`.ANO`/`.DNO`/`.DDNO`/`.DANO` |
| `microcap_peak_valley` | Peak/Valley (High/Low) и локальные экстремумы по `.TNO`/`.ANO` — batch-эквивалент кнопок курсоров GUI |
| `microcap_go_to_x` / `microcap_go_to_y` | Курсор по координате: значение при заданном x / x при заданном y (лог-интерполяция для частот) |
| `microcap_cursor_delta` | Delta/Slope пары Left/Right курсоров |
| `microcap_ac_cutoffs` | kU max, fн, fв, f0, полоса и фаза на частоте из `.ANO` |
| `microcap_run_transient_peak_valley` / `microcap_run_ac_cutoffs` | Запуск анализа + Peak/Valley / АЧХ-границы одним вызовом |
| `microcap_list_examples`, `microcap_list_libraries`, `microcap_component_catalog`, `microcap_search_models` | Просмотр поставки |
| `microcap_primitive_groups`, `microcap_primitive_catalog`, `microcap_create_primitive_gallery` | Красные категории Analog/Digital Primitives из `Standard.cmp`/`standard.shp` (280 компонентов): каталог с пинами и галереи `.cir`+PNG по подменю для сверки с GUI |
| `microcap_open_in_gui` | Открыть схему в GUI Micro-Cap |

## Галерея

Рендеры ниже сделаны кодом сервера (`microcap_render_schematic` /
`microcap_render_waveform`), а не скриншотами GUI.

<table>
<tr>
<td width="50%">

**Схема с Dynamic DC** — потенциалы узлов `n:value` и боксы токов
(`dynamic`, `Show Voltages`/`Show Current`).

![Dynamic DC](docs/gallery/schematic_dynamic_dc.png)

</td>
<td width="50%">

**Animated Meter** — тело, семисегментный дисплей и показания
(`meter_values`).

![Animated Meter](docs/gallery/schematic_meter.png)

</td>
</tr>
<tr>
<td width="50%">

**Цифровой Scope** — дорожки `d(n)`, алмазная дорожка `dec(...)`
с значениями, Left/Right 0/1.

![Digital waveform](docs/gallery/waveform_digital_dec.png)

</td>
<td width="50%">

**Транзиент** — Peak/Valley-теги и футер Left/Right/Delta/Slope
(по умолчанию `markers="peak_valley"`).

![Transient](docs/gallery/waveform_transient.png)

</td>
</tr>
<tr>
<td width="50%">

**AC на лог-оси** — модуль и фаза отдельными панелями
(`log_x`, `separate_panes`).

![AC log-x](docs/gallery/waveform_ac_log.png)

</td>
<td width="50%">

**Раздельные панели** — кривые с амплитудами, отличающимися ≥4×,
получают собственную шкалу Y (общая пара курсоров).

![Split panes](docs/gallery/waveform_split_panes.png)

</td>
</tr>
</table>

## Установка

```powershell
pip install -e repos\microcap-mcp
```

Micro-Cap 12 должен быть установлен (по умолчанию ищется
`C:\MC12`, `MICROCAP_HOME` имеет приоритет). Если программа была
перемещена, `microcap_install_status` покажет `broken_paths` —
вызовите `microcap_repair_paths`.

## Подключение к OpenCode

```json
{
  "mcp": {
    "microcap": {
      "type": "local",
      "command": ["python", "-m", "microcap_mcp.server"],
      "enabled": true
    }
  }
}
```

## Свободная раскладка (`microcap_create_schematic_free`)

- Провода могут быть и диагональными (например, отводы звезды);
  пересечения проводов не соединяются — точку соединения делайте
  конечной точкой провода.
- `view`: `{"scale": 1.0}` — зум при открытии (больше значение —
  вид дальше); по умолчанию `{"fit": True}` — зум подбирается по
  габаритам схемы (учитывает разрешение экрана, по умолчанию
  определяется автоматически). Зум и панорама хранятся в
  `[Page] Scale 3` + `SB 3` (только значения лестницы
  0.25, 1/3, 0.5, 2/3, 1.0, 4/3, 2.0, 3.0 принимаются GUI;
  остальные округляются вниз).
- `annotations`: `[{"text": "A", "px": [x, y]}]` — свободные
  подписи `[Grid Text]` (буквы фаз, клемм, «0») для точного
  повторения схемы с картинки.
- `Ground` — `rot 7` (символ висит вниз от провода; `rot 0`
  автоматически исправляется). Подписи двухвыводных деталей
  отодвигаются от символа, чтобы не налезать на него и на номера
  узлов. `Or4` поддерживается (встроенный compdef — в `DATA` его
  нет).

## Как работает запуск анализов

Batch-строка Micro-Cap 12 должна заканчиваться image-командой
(`/IA ...`), иначе анализ отклоняется ("Did not specify what to
run"). Сервер это учитывает автоматически. Численные таблицы
получаются из `.PRINT` в `.ckt`; для `.cir` возвращаются
рабочая точка и график `.jpg`.

## Ограничения

- Dynamic AC/DC, Monte Carlo, Optimizer — только через GUI
  (batch-флагов для них нет); их `.DDNO`/`.DANO` разбираются
  (`microcap_parse_numeric`), а лимиты `DynamicAC`/`DynamicDC`
  в `.cir` можно задать через `analysis_limits`.
- Многоклеммные детали (BJT, MOSFET, операционники) в `.cir`
  размещаются без автопроводов: геометрия пинов хранится в
  shape-файлах. Для них надёжный путь — `.ckt`.
- Картинка схемы для протокола: `microcap_render_schematic`
  (рисует `.cir`, а не скриншот GUI; аннотации φ/I — через
  `labels`). `microcap_run_dc` на `.cir` без DC-лимитов (`I1`)
  отклоняется с подсказкой, а DC LIST на `.ckt` предупреждает,
  что заменяет значение источника.
- Числовых таблиц в `.cir`-запуске нет (только `.TNO` рабочей
  точки); данные берутся из эквивалентного `.ckt`.
- Курсорные измерения (Peak/Valley, High/Low, Go to X/Y, Delta)
  считаются по таблице `.PRINT` (`microcap_mcp.cursors`), а не
  кликами по GUI: Peak/Valley — следующие локальные экстремумы,
  High/Low — глобальные. Результаты `.MEASURE` в batch-режиме в
  `.TNO`/`.ANO` не попадают (проверено), поэтому
  `microcap_create_spice(measures=...)` — только для GUI.
