# TRANCON · baseline · 2026-10-09

Цепочка: `BG correction.vi → BG_corrSD.vi → Savitzky-Golay Filter (DBL).vi`.
Проводка сверена в исходном LabVIEW 2020. Численный native запуск не выполнен.

## Фон и вычитание

<!-- baseline.mmd is the canonical graph; inserted by build_validation.py -->
<!-- graph:BASELINE:begin -->
```mermaid
flowchart TD
    D["OD: D delays × W wavelengths"]
    I["Delay pixels l..u<br/>equal bounds → two pixels<br/>1579 / 1607 / 1778 / 990"]
    T["Transpose + 2-axis subset<br/>257 / 43"]
    B["Mean spectrum b[j]<br/>Σ over delays / requested n<br/>For 77"]
    M{"BG type · case 1444"}
    A["Aver · For 2207<br/>background indexing ON"]
    S["NI Savitzky–Golay<br/>side points / polynomial order"]
    F["SG · For 200<br/>background indexing OFF"]
    RA["R[i,j] = OD[i,j] − b[i]<br/>rows = min(D,W)"]
    RS["R[i,j] = OD[i,j] − SG(b)[j]<br/>D × W"]
    Q["Native wires confirmed<br/>numeric native equivalence pending"]
    D --> T
    I --> T
    T --> B
    B --> M
    M -->|"Aver = 0 / Default"| A
    M -->|"SG = 1"| S
    D --> A
    A --> RA
    S --> F
    D --> F
    F --> RS
    RA -.-> Q
    RS -.-> Q
```
<!-- graph:BASELINE:end -->

`D` — задержки, `W` — длины волн. Формулы относятся к прямоугольной карте
и целым границам внутри диапазона. При одинаковых границах на последней
точке запрошенная длина и доступный срез расходятся; этот край не квалифицирован.

| Native подтверждение | UID / наблюдение | Снимок |
| --- | --- | --- |
| Aver background | For 2207, tunnel 2380→2377; меню `Disable Indexing` | [Aver](native/BG_corrSD_Aver_background_indexing.jpg) |
| SG background | For 200, tunnel 1321→601; меню `Enable Indexing` | [SG](native/BG_corrSD_SG_background_passthrough.jpg) |
| Параметры SG | `side points BG` и `polynom order BG` подключены к фильтру | [Проводка SG](native/BG_corrSD_SG_visible.jpg) |
| NI dependency | `NI_AALBase.lvlib:Savitzky-Golay Filter (DBL).vi`, численный library call | [NI wiring](native/SG_DBL_dependency_wires.jpg) |

В Aver один элемент спектра фона вычитается из всей строки OD.
Auto-indexing ограничивает число строк длиной спектра. Это подтверждённая
особенность исходной схемы; замена на `OD[i,j]−b[j]` изменит алгоритм.

```text
OD = [[1,10], [3,30], [9,90]], delay pixels 0..1
b  = [2,20]
Aver formula → [[-1,8], [-17,10]]                 # 2 rows
Full-spectrum subtraction → [[-1,-10],[1,10],[7,70]] # 3 rows
```

Пример вычислен по формулам, не является результатом запуска native VI.
Второй результат не подменяет SG: сам фильтр, его края и ошибки ещё требуют
численного сопоставления с библиотекой NI.

NI dependency вызывает `SavitzkyGolayFiltH` из `lvanlys.dll`.
Raw XML задаёт `frameSize=2*side_points+1` через Add 296 и Increment 341.
`Weight` и выход `error` в caller не подключены; ошибка фильтра не образует
явного запрета на применение OD в этой цепочке.

## Preview → Apply

<!-- graph:PREVIEW:begin -->
```mermaid
flowchart TD
    E["Selected Experiment"]
    C["BG_corrSD · call 8374"]
    P["Redraw graphs · 1008<br/>preview corrected OD"]
    G{"Change? · case 2307"}
    N["False<br/>class / error passthrough"]
    O["True<br/>OD write · 2806"]
    L["Name + comments<br/>BG suffix · 815 / 8204 / 8304"]
    U["saved = False · 310<br/>selection / list / graphs refresh"]
    E --> C
    C --> P
    P --> G
    G --> N
    G --> O
    O --> L
    L --> U
```
<!-- graph:PREVIEW:end -->

[Change=True](native/BG_correction_Change_true.jpg) и
[Change=False](native/BG_correction_Change_false.jpg): preview расположен
до case 2307; OD setter присутствует только в True.

## LVKit → Python

Исходный snapshot: commit `46c492d1571d8d0581ca04435a9f74cdc8dd82ea`,
`pyproject.toml` version `0.8.7`. Изолированный каталог:
`C:\dev\TRANCON-analysis\converter\upstream-2026-10-09-46c492d`.

Узел `Array Subset uid=43` до исправления выдавал пять аргументов для
runtime-функции с тремя параметрами. Локальный патч сохраняет пары каждой оси:

```python
# Before: incompatible runtime call
subarray = _lv.array_subset(transposed_data, axis0_start, delay_min, None, requested_n)
# After: independent bounds for both axes
subarray = _lv.array_subset_nd(transposed_data, [(axis0_start, None), (delay_min, requested_n)])
```

Четыре теста codegen/runtime прошли: независимые оси, незаданные длины,
одномерный интервал, отказ для неизвестного pane. Полная генерация SG и
численная эквивалентность VI этим не проверены.

[Патч](static-subset-fix.patch) · [до](static-subset-emission.log) ·
[после](static-subset-emission-after.log) · [тесты](static-subset-tests.log).
Патч повторно применён к точному чистому commit; forward/reverse checks
пройдены. [Проверка воспроизведения](static-subset-patch-check.log).

## Граница переноса в Web V0

```mermaid
flowchart LR
    V["VI + lvkit + native screenshots"] --> C["Isolated Python candidate"]
    C -.-> N["Native numeric references<br/>Aver shape / SG edges / SGL write"]
    N -.-> W["Web V0 recipe<br/>preview → explicit apply"]
```

Следующий численный контроль: прямоугольная карта `D>W`, граничный интервал,
SG импульс/края и округление OD при записи в Experiment. Baseline требует
этой квалификации перед подключением к V0.

[Статический контракт](static-contract.json) · [UID evidence](static-evidence.csv) ·
[Исходники и снимки](native-manifest.csv) · [Валидация](validation.json).
Исторические отчёты от 2026-10-04/05 сохраняют статус на дату их создания.
