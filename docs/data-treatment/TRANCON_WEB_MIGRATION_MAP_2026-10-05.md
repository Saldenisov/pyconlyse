# TRANCON Client → Pyconlyse Web V0: карта частичного переноса

Дата: 2026-10-05. Область: поведение клиента TRANCON, формирование задержек, жизненный цикл измерения и обработка данных; целевая реализация — существующая PumpProbe V0. Документ фиксирует контракты и последовательность следующих изменений. Текущий этап — анализ.

## 1. Источники и границы вывода

- Поведение VI: [сводный разбор](TRANCON_CLIENT_BEHAVIOR_2026-10-05.md), [потоки данных](TRANCON_CLIENT_DATAFLOW_2026-10-05.md), [эксперимент и задержки](TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.md), [обработка](TRANCON_PROCESSING_INVENTORY_2026-10-05.md). Эти документы отделяют связи терминалов и типы от предположений парсера.
- Текущий Web: Python и React прочитаны непосредственно 2026-10-05; SHA-256 и число строк фиксирует [снимок исходников](TRANCON_WEB_MIGRATION_SOURCES_2026-10-05.csv): 8 Web файлов и caller candidate очистки, всего 9 источников. Номера строк относятся к этому снимку; рабочая копия одновременно изменяется другими задачами.
- Численные кандидаты и ограничения: [очистка](TRANCON_CLEANING_ANALYSIS_2026-10-04.md), [baseline](TRANCON_BASELINE_ANALYSIS_2026-10-04.md), [основной журнал](TRANCON_CLIENT_ANALYSIS_2026-10-02.md).
- Native LabVIEW: чтение состояния окна `0_ACQ_ELYSE.vi Block Diagram *` 2026-10-05 вернуло `window (disabled)`. Предыдущая активация завершилась `failed to activate captured window`. Новые снимки нативных проводов не получены. SVG/PNG lvkit — реконструкции; их нельзя выдавать за нативную сверку. Статические выводы ниже имеют эту границу.

## 2. Что уже реализовано в Web V0

| Контракт | Текущая реализация | Значение для переноса |
|---|---|---|
| OD в памяти приложения | `V0Dataset.od`, heatmap: `[delay, wavelength]`; DAT и H5 OD на диске разворачиваются при чтении | Совпадает с установленной ориентацией карты клиента; файловые границы требуют отдельного transpose |
| Неизменяемый источник обработки | `treat_dataset` проверяет SHA-256, заново читает файл, затем воспроизводит recipe | Основа воспроизводимого preview и экспорта |
| Численные операции | `raw_od`, `raw_background`, `scale`; максимум 32 операции | Подключённая часть обработки ограничена этими тремя видами |
| Порядок нелинейного расчёта | Логарифм отношения каждого shot, затем обычное среднее | Сохраняет signed OD и распространение NaN/Inf; среднее спектров до log изменило бы результат |
| Семантика каналов | `trancon-detectors-v1`: `BGI,BGII,IeI,IeII,I0I,I0II`; `v0-pulse-states-v1`: `BG1,Ir1,Is1,BG2,Ir2,Is2` | Два layout имеют разные физические значения; перестановка имён не создаёт эквивалентность |
| Выбор shots | `retain` по умолчанию; `drop_whole_zero` исключает только shot, у которого все шесть групп полностью нулевые | Политика хранится в recipe, не действует скрыто |
| Preview/Apply/Cancel/Reset | TreatmentPanel показывает отдельный preview, Apply меняет применённый набор в памяти, Reset возвращает source | Целевой транзакционный интерфейс уже существует для поддержанных операций |
| Сохранение результата обработки | Recipe + DAT с `%.17g`; исходный файл не перезаписывается обработчиком | Можно добавить новые операции после установления полного контракта |
| Эмулятор эксперимента | Отдельный daemon thread, writer, `run_id`, H5/DAT/JSONL, счётчик shots каждой задержки | Основа жизненного цикла эксперимента, независимого от наличия открытого браузера |

Ключевые исходники: [processing](C:/dev/pyconlyse/web/backend/pump_probe_v0_processing.py:24), [dataset](C:/dev/pyconlyse/web/backend/pump_probe_v0_dataset.py:203), [TreatmentPanel](C:/dev/pyconlyse/web/frontend/src/pump-probe-v0/TreatmentPanel.js:41), [writer](C:/dev/pyconlyse/web/backend/pump_probe_v0_storage.py:21).

## 3. Задержки: установленный разрыв API

`_make_delays_locked` сохраняет порядок явно переданного `delay_points_ps`. Однако `configure` сначала принимает этот список, затем при наличии любого из `point_count`, `scan_start_ps`, `delay_step_ps` сбрасывает его в `None`. React `settingsToApi` отправляет список вместе со всеми тремя полями; общий effect `/config` использует именно этот payload.

Статический пример: импорт `[0, 2, 9]` задаёт `point_count=3`, `scan_start_ps=0`, `delay_step_ps=2`. При текущем порядке присваиваний backend строит `[0, 2, 4]`. Это следствие прочитанного кода; пример не запускался на действующем контроллере. Отдельная отправка только `delay_points_ps` проходит по другой ветке и сохраняет список.

Исходники: [React payload](C:/dev/pyconlyse/web/frontend/src/pump-probe-v0/shared.js:434), [отправка config](C:/dev/pyconlyse/web/frontend/src/PumpProbeV0.js:594), [backend configure](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:744), [построение оси](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:412).

Дополнительные текущие ограничения:

- Frontend извлекает первое число из каждой строки TXT; нечисловые строки отбрасываются. Regex не разбирает экспоненциальную запись как полное число: `1e3` станет `1`. Это свойство текущего Web parser, не установленный контракт TRANCON.
- Frontend и backend обрезают списки до 400 точек. UI требует хотя бы две точки; backend ограничивает scalar point count диапазоном 2–400. Избыточный список не получает отдельную ошибку.
- Backend преобразует значения через `float`; в `configure` явная проверка конечности всей пользовательской оси не обнаружена.
- Текущий Web переводит задержку в позицию как `clamp(-(delay_ps + real_zero_ps) * 0.0749481145, -900, 100)` мм. Это конкретная реализация V0, не доказательство оптической калибровки TRANCON. При выходе за границы clamp может сопоставить разным задержкам одну позицию.
- Запрет изменения настроек в `configure` проверяет `_running and _run_writer is not None`. Это защищает активный emulator writer; такая проверка сама по себе не закрепляет параметры активного Tango run без writer.

### Предлагаемый контракт ScanPlan

```text
ScanPlan = {
  plan_id, schema_version,
  ordered_delay_ps[], ordered_position_mm[],
  calibration_id, real_zero_ps, axis_identity,
  acquisition_parameters, raw_layout, output_target
}
```

До запуска формируется один проверенный план. Explicit delays имеют однозначный приоритет над вспомогательными scalar-полями; исходный порядок и дубликаты сохраняются, пока отдельное правило эксперимента не требует другого. Нефинитные значения и превышение лимита отвергаются с причиной. Преобразование в мм включает явную калибровку и проверку физического диапазона; выбранный способ обработки выхода за диапазон записывается в план.

План запуска фиксируется backend. Редактирование формы и просмотр другого набора не меняют активный план. Это целевое решение; текущая авторизация Tango дополнительно требует связывания полного плана с разрешёнными аппаратными действиями.

## 4. Запуск и потоки данных

### Текущий эмулятор

`handleRun` создаёт папку, затем вызывает `/run`. `_start_emulator_run_locked` проверяет путь в data root, сбрасывает состояние, создаёт writer с осями и числом shots и запускает thread. `_apply_pulse_locked` ждёт совпадения target/readback с точностью 0.0005 мм, записывает RAW-cycle, обновляет OD и счётчики; после `pulses_per_point` переходит к следующей задержке. Последняя точка завершает run и публикует H5/DAT/manifest. Stop сохраняет частичный run со статусом `stopped`; Reset активного writer завершает его как `aborted`.

В UI `/config` отправляется отдельным effect, а start payload содержит `running`, `save_path`, `sample_name`. `handleRun` не ожидает явного подтверждения конкретной версии ScanPlan. Будущий запуск должен ссылаться на подтверждённый `plan_id`, чтобы текущая форма и параметры backend не оставались двумя независимо обновляемыми состояниями.

Исходники: [UI start](C:/dev/pyconlyse/web/frontend/src/PumpProbeV0.js:623), [backend start](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:601), [shot и переход точки](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:676), [finalize](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:652).

Writer сохраняет RAW `[delay, 6, shot, wavelength]` как float32, отдельные `frame_counts`, OD на диске `[wavelength, delay]` как float64 и события каждого frame. Неиспользованные RAW slots заполнены NaN и исключаются loader через фактические frame counts. Run DAT использует `%.8g`, а экспорт обработанного DAT — `%.17g`; эти два пути имеют разную точность.

### Текущий Tango

В режиме `authorization_required()` `/run` и `/realtime` отклоняют запуск последовательности с HTTP 403 и `A precomputed exact hardware plan is required`. Полный порядок задержек, позиций и динамически создаваемых camera order IDs ещё не связан с разрешением. В режиме без обязательной авторизации существует иной путь через hardware guard; утверждение, что любой Tango-запуск всегда заблокирован, было бы неверным.

`_sync_andor_spectra_locked` получает two-track orders, усредняет frames для отображения signal/reference и указывает `background_available=False`. В просмотренном пути Tango нет эквивалента полного шестиканального point-record, OD и writer эмулятора. Это ограниченная реализация чтения спектров; её нельзя считать переносом цикла измерения TRANCON.

`GET /state` передаёт `advance_active=True`: при активном Tango run/realtime вызывает sync acquisition. Возвращаемое состояние также проходит `_read_tango_motion_state_locked`, который получает proxy и читает `positions`/`states`. Комментарий внутри `state` о полностью cached/no-probe dashboard не описывает этот фактический вызов. В целевом дизайне владение последовательностью следует закрепить за backend worker, а чтение UI — за snapshot/event stream.

Исходники: [Tango acquisition](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:535), [state](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:1348), [motion read](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:1302), [plan rejection](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:1442), [sequence args](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py:1536).

### Целевой run contract

```mermaid
flowchart LR
    P[Validated ScanPlan] --> R[Run worker: run_id]
    R --> M[Move and confirm position]
    M --> A[Acquire correlated frames]
    A --> V[Validate layout, axes, count, producer status]
    V --> C[Commit point record]
    C --> N{More points?}
    N -->|yes| M
    N -->|no| F[Finalize artifacts]
    C --> E[Versioned snapshot/event]
    E --> U[Web display]
```

Point-record содержит `run_id`, `plan_id`, `delay_index`, целевую и фактическую задержку/позицию, axis version, RAW layout, shot counts, producer status, RAW и provenance OD. Ошибка producer проверяется до commit. Повторный или запоздалый ответ связывается с запросом и не создаёт вторую строку. Legacy `ADDROW={row,timedelays}` недостаточен для такого связывания.

Контекст просмотра имеет отдельный `view_dataset_id`. У TRANCON выбор и измерение представлены отдельными индексами внутри группы; закрепление группы при переключении не доказано. В целевом Web связывание active run с dataset должно оставаться устойчивым при смене просмотра.

## 5. Очистка и изменение осей

Текущий `apply_recipe` возвращает только `(OD, canonical_recipe, shot_info)`. `treat_dataset` обновляет `dataset.od`, сохраняя исходные delays, wavelengths и RAW blocks. Поэтому операция удаления delay rows требует расширения результата и всего payload: одной новой ветки обработки OD недостаточно.

### Целевой ProcessingResult

```text
ProcessingResult = {
  od[delay,wavelength], delay_ps[], wavelength_nm[],
  source_delay_indices[], source_wavelength_indices[],
  recipe, raw_layout, od_provenance, numeric_policy,
  nonfinite_counts, shot_selection
}
```

Индексы источника позволяют связать обработанные строки с исходными RAW, frame counts и channels. Для Delete preview, Apply и экспорт должны получать одинаковые изменённые оси. Cancel сохраняет applied dataset без частичного изменения оси. RAW restart воспроизводится из исходных counts; существующий UI начинает новую recipe, что следует сохранить или заменить отдельной явно определённой политикой replay.

Уже разобранный кандидат очистки:

- Среднее выбранного включительного интервала wavelength pixels формирует kinetics.
- Строгие границы OD определяют flagged delay indices в выбранном диапазоне.
- Delete удаляет строки и соответствующие delays.
- Approx заменяет строки последовательно ближайшими соседями; следующая замена использует уже изменённую предыдущую строку. Физическое расстояние между задержками не входит в вес.
- Helper возвращает `[wavelength, delay]`; caller выполняет transpose обратно. V0 boundary должен сохранить `[delay, wavelength]`.
- Legacy stored OD имеет SGL precision; Web processing использует float64. Caller candidate требует уже представленные SGL значения и не выполняет скрытого округления. До интеграции нужен выбранный numeric policy: совместимость с SGL либо явно отличающееся вычисление float64, с отдельной квалификацией.

Legacy preview может временно менять delay axis объекта класса; NaNCorrect и некоторые merged-операции имеют немедленную запись либо изменяют только graph до Fix. Единый транзакционный интерфейс Web — проектное решение. Он не означает, что все VI используют одинаковый legacy Apply/Cancel.

Baseline, NaN/Inf, smoothing, merge и kinetic cleaning остаются вне трёх разрешённых видов recipe. Для baseline сохраняется обнаруженное scalar indexing/truncation; установленные OpenG NaN helper и Savitzky–Golay helper требуют отдельного разрешения источника. Список функций и разных способов commit приведён в processing inventory.

## 6. Последовательность частичного переноса

| Приоритет | Изменение | Условие завершения |
|---|---|---|
| 1 | Однозначный config contract и формирование ScanPlan | `[0,2,9]` остаётся `[0,2,9]` через реальный React→API payload; valid explicit order, duplicates, limits и finite checks зафиксированы |
| 2 | Run ownership, correlation и motion gate | Запоздалый ответ, ошибка move, stop во время acquisition и переключение просмотра не записывают данные в другой run или другую точку |
| 3 | Полный record adapter Tango | Подтверждены значение каждого канала, связь shots с задержкой, wavelengths, producer status; имеются RAW и frame counts для воспроизведения OD |
| 4 | ProcessingResult с изменяемыми осями | Delete меняет OD, delays, source-index mapping, channels и export согласованно; preview/cancel не меняют applied dataset |
| 5 | Очистка после native wire qualification | Скриншоты Calc_clean, Clean kinetics S&D, CursorKinGraphMove и Apply подтверждают проводку; numeric policy выбран явно |
| 6 | Остальные обработки по отдельности | Native baseline и реальные внешние helper разрешены; каждая операция имеет самостоятельный контракт, qualification и recipe provenance |

## 7. Проверки следующей реализации

Ниже перечислены будущие acceptance checks; они не выполнялись в этом этапе анализа.

1. React payload с imported nonuniform delays; сохранение порядка, повторов и отрицательных значений; finite/limit errors вместо тихого изменения плана; полный разбор TXT чисел.
2. Проверка ps→mm на явно заданной calibration, включая обе границы и выход за диапазон; неизменность запущенного плана.
3. Остановка между move/read/commit; late reply и duplicate reply; producer error до записи; неизменность run binding при загрузке offline файла.
4. Сопоставление live OD и RAW-recalculation только при одинаковых layout, shot policy и provenance; раздельные nonfinite masks и численное отклонение.
5. Delete и последовательный Approx на соседних flagged rows; обе границы; все строки удалены; singleton; SGL policy; helper/caller transpose.
6. Preview→Cancel и Preview→Apply→DAT→Reload: оси, source-row mapping, OD и recipe согласованы; исходный SHA не изменён.

Итог: обработка RAW/OD/scale и эмулятор run уже дают часть целевого основания. Следующий конкретный шаг — контракт списка задержек и зафиксированного ScanPlan; затем владение run и record adapter, затем обработка с изменением осей. Нативная сверка ограничивает квалификацию VI, а аппаратный запуск требует полного разрешённого плана.

## 8. Продолжение после аналитического снимка

2026-10-05 реализована первая часть приоритета 1: explicit-axis priority, полная проверка TXT/custom axis и отказ до изменения конфигурации. `[0,2,9]` теперь сохраняется через Flask API. [Реализация и проверки](C:/dev/pyconlyse/docs/data-treatment/TRANCON_DELAY_CONTRACT_IMPLEMENTATION_2026-10-05.md): 58 Python и 56 frontend tests, production build завершён. Полный frozen ScanPlan остаётся следующим контрактом. Аналитические выводы и source snapshot выше описывают состояние до этой реализации.
