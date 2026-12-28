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
| `microcap_create_schematic_free` | Сгенерировать `.cir` из явных позиций (вертикальные детали, шина земли, многопинные детали, цифровые) |
| `microcap_component_pins` | Абсолютные позиции пинов компонента (Px/Rot) для прокладки проводов |
| `microcap_run_analysis` | Batch-запуск: transient, AC, DC, HD, ID, stability, WC |
| `microcap_run_transient` / `_ac` / `_dc` | Анализ с настройкой пределов (.TRAN/.AC/.DC + .PRINT) |
| `microcap_run_hd` / `_id` / `_stability` / `_worst_case` | Специализированные анализы |
| `microcap_read_circuit` | Разобрать существующий `.cir`/`.ckt` |
| `microcap_edit_component_value` | Изменить номинал компонента в `.cir` |
| `microcap_parse_numeric` | Разобрать `.TNO`/`.ANO`/`.DNO`/`.DDNO`/`.DANO` |
| `microcap_list_examples`, `microcap_list_libraries`, `microcap_component_catalog`, `microcap_search_models` | Просмотр поставки |
| `microcap_open_in_gui` | Открыть схему в GUI Micro-Cap |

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
- Числовых таблиц в `.cir`-запуске нет (только `.TNO` рабочей
  точки); данные берутся из эквивалентного `.ckt`.
