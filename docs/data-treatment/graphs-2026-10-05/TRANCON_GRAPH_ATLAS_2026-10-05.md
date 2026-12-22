# TRANCON Client · компактные графы · 2026-10-05

**Обн**овление 2026-10-09: [связанные циклы всего клиента](C:/dev/pyconlyse/docs/data-treatment/client-coverage-2026-10-09/README.md). **То**чные **ссы**лки **н**а VI, UID, **хе**ши **и** **нат**ивные **ка**дры **сох**ранены **в** **но**вом **ре**естре; **ис**торические **гра**фы **ни**же **н**е **по**лучают **об**щего **ста**туса **нат**ивной **про**верки.

Статический разбор lvkit. Native-проводка и аппаратное исполнение не подтверждены.

Обновление 2026-10-09: [baseline Aver / SG и Preview → Apply](../baseline-2026-10-09/TRANCON_BASELINE_GRAPHS_2026-10-09.md)
сверены с native-проводкой трёх VI. Численный native запуск не выполнен;
остальные цепочки ниже сохраняют квалификацию на 2026-10-05.

Сплошная стрелка: установленный статический путь, иногда свёрнутый из нескольких проводов/вызовов. Пунктир: указанная граница или проект Web. Тип пути, SHA256 и source-scoped UID сохранены в [graph-edges.csv](graph-edges.csv).

Следующая цепочка Average: [endpoint evidence](average-evidence.csv), [typed contract](average-contract.json). Проверка графов: [GRAPH_VALIDATION.json](GRAPH_VALIDATION.json).

## Потоки клиента

```mermaid
flowchart TD
    UI["UI + replies · loop 3783"]
    C["Control → outbound · 15008"]
    T["Аппаратный транспорт"]
    I["Inbound · 17959 → Data"]
    X["Execute received commands"]
    R["ReadDet_G"]
    M["Current group → measured index"]
    D["Experiment DVR<br/>OD: SGL[D,W] · RAW: I32[D,6,S,W]"]
    E["Extra: ADDROW / UPDATE"]
    V["Visualize_exp<br/>отдельный кэш"]
    G["Смена группы во время run?"]
    UI -->|"команды"| C
    C -->|"request"| T
    T -->|"reply"| I
    I -->|"входящая команда"| X
    X -->|"DET:CLIENT:Read"| R
    R -->|"получить владельца"| M
    M -->|"последовательные записи"| D
    R -->|"row + delays"| E
    UI -->|"полная карта + оси"| E
    E -->|"кэш / график"| V
    M -.->|"изоляция не доказана"| G
```

D=delay, W=wavelength, S=shot. ADDROW не содержит run/point/experiment ID. Направления ADDROW и UPDATE требуют native-сверки.

## Одна точка эксперимента

```mermaid
flowchart TD
    S["Start Meas=True<br/>selected → measured"]
    MV["Move Axis_G · 1969 / 2451"]
    RP["DL:CLIENT:MoveAxis"]
    ME["Measure_G · 3380<br/>scans на одну задержку"]
    DET["DET:CLIENT:Read"]
    OD["OD Insert(k) · 882"]
    RAW["RAW append · 1364"]
    WCM["WCM append · 1030"]
    Q["k+1 < N? · case 627"]
    NX["k ← k+1 · 323"]
    ST["Start Meas=False · 2313"]
    ERR["Moved / payload.error<br/>decode позднее · 10363 / 12154"]
    AV["Extra:ADDROW · 1162"]
    S -->|"первый target"| MV
    MV -->|"reply"| RP
    RP -->|"при Start Meas"| ME
    ME -->|"CLIENT:DET:Read → reply"| DET
    DET -->|"ReadDet_G · 455"| OD
    OD -->|"class + error wire"| RAW
    RAW -->|"class + error wire"| WCM
    WCM -->|"оси / индекс"| Q
    Q -->|"да"| NX
    NX -->|"следующий target"| MV
    Q -->|"нет"| ST
    Q -->|"после ветви"| AV
    RP -.->|"ранний read; поздний decode"| ERR
```

Успешное движение не установлено как gate перед read. OD/RAW/WCM не являются одной атомарной записью; duplicate reply может рассогласовать строки.

## Формирование задержек

```mermaid
flowchart TD
    P["N, start, Δt, z, g"]
    C["ps → mm<br/>p=−(t+z)·0.299792458/g"]
    F["Form time_delays · case 3700"]
    NEW["k=0 OR remake<br/>k ← 0; OD ← пусто"]
    LIN["tᵢ=start+i·Δt<br/>loop 4371"]
    LIMIT["p(tᵢ) < min?<br/>остановка без этой точки"]
    OLD["k>0 AND !remake<br/>prefix[0:k+1] + хвост / обрезка"]
    AX["Ordered delay axis"]
    TXT["Импорт таблицы<br/>первый столбец · 270"]
    MAX["max проверен только перед циклом"]
    P -->|"калибровка"| C
    P -->|"параметры"| F
    F -->|"true"| NEW
    NEW -->|"новая ось"| LIN
    LIN -->|"physical p"| LIMIT
    LIMIT -->|"принятые точки"| AX
    F -->|"false"| OLD
    OLD -->|"prefix сохранён"| AX
    TXT -->|"прямая запись; без sort / unique"| AX
    C -.->|"p(start)>max → сдвиг start"| MAX
```

Limits взяты из DL_param[2]. g — DL_n_passes; значение 2 не предполагалось. Δt=0 даёт повторы, Δt<0 — убывание. RAW/WCM reset в Form time_delays не найден.

## Start / Continue / Overwrite / Stop

```mermaid
flowchart TD
    B["Start Meas input<br/>No Error · case 139"]
    L["Запись latch · 238 / field 72"]
    T["True: selected → measured<br/>meas_start_stop(True) · 997"]
    K["k=0? · case 1295"]
    D["Dialog · case 1927"]
    FIRST["delays[0] → Move 1969"]
    CONT["Continue: target k+1<br/>при k < last; запись k не найдена"]
    OVER["Overwrite: k=0<br/>OD / RAW / WCM ← пусто"]
    CANCEL["Cancel: skip Move<br/>сброс latch не найден"]
    STOP["False: meas_start_stop(False) · 333"]
    B -->|"до диалога"| L
    L -->|"true"| T
    L -->|"false"| STOP
    T -->|"текущий point index"| K
    K -->|"да"| FIRST
    K -->|"нет"| D
    D -.->|"Default"| CONT
    D -->|"Center"| OVER
    OVER -->|"после очистки"| FIRST
    D -.->|"Right"| CANCEL
```

Latch и meas_start_stop(True) выполняются до диалога. Stop измерения не равен client SHUTDOWN; detector abort / axis stop / remote completion не установлены.

## Kinetic cleaning: preview → apply / cancel

```mermaid
flowchart TD
    OD["OD[D,W] + оси"]
    K["Calc_clean<br/>K[i]=mean выбранных λ"]
    P["P: delay-pixel range<br/>K вне [ODmin,ODmax]"]
    DEL["Delete: OD и delays<br/>index=P[j]−j"]
    APP["Approx: соседи<br/>последовательное обновление"]
    TR["Helper[W,D] → transpose 348"]
    PRE["Preview<br/>delay axis уже временно изменена"]
    OK["Apply · case 984<br/>OD 4539 · suffix −C · saved=False"]
    NO["Cancel<br/>old delays 5110 · selection 7610"]
    OD -->|"выбранный λ interval"| K
    K -->|"строгие OD bounds"| P
    P -->|"mode 0"| DEL
    P -->|"mode 1"| APP
    DEL -->|"новые OD + delays"| TR
    APP -->|"задержки сохранены"| TR
    TR -->|"кандидат"| PRE
    PRE -->|"принять"| OK
    PRE -->|"отменить"| NO
```

Approx не взвешивает расстояния ps. NaN не отмечается обычными < и >; ±Inf отмечаются при конечных bounds. Python candidate проверен отдельно, native ещё нет.

## Обработка: что записывается

```mermaid
flowchart TD
    RAW["Исходный RAW"]
    RB["RAW background / RAW → OD"]
    OD["OD выбранного эксперимента"]
    PS["BG / Scale<br/>preview → apply"]
    KC["Kinetic Delete / Approx<br/>preview → apply / cancel"]
    NF["NaNCorrect<br/>selected / current group"]
    DW["OD write<br/>saved=False; RAW сохранён"]
    DA["OD + delays write<br/>saved=False; RAW сохранён"]
    NW["Immediate OD write<br/>dirty write не найден"]
    DRV["Average / VD2 / Merge"]
    NEW["Новый Experiment<br/>source RAW не объединяется"]
    XY["Norm / Shift X"]
    VIEW["Только XY Graph"]
    RAW -->|"detector-layout"| RB
    RB -->|"apply"| DW
    OD -->|"карта"| PS
    PS -->|"apply"| DW
    OD -->|"карта + оси"| KC
    KC -->|"apply"| DA
    OD -->|"карта"| NF
    NF -->|"без отдельного preview"| NW
    OD -->|"несколько источников"| DRV
    DRV -->|"новый объект / DVR"| NEW
    OD -->|"кривая графика"| XY
    XY -->|"нет OD write в этих VI"| VIEW
```

V0 recipe: raw_od, raw_background, scale. Baseline / kinetic / nonfinite / legacy Average остаются кандидатами. Saved и layout требуют политики каждой операции.

## Частичный перенос в Web V0

```mermaid
flowchart TD
    L["TRANCON client contract"]
    A["V0: ordered delays<br/>явный массив сохранён · реализовано"]
    N["V0: RAW / background / scale<br/>numeric recipe · реализовано"]
    RUN["План: frozen ScanPlan<br/>run ID + immutable owner"]
    T["План: Tango adapter<br/>Move success → Read(point ID)"]
    PT["План: validated point<br/>OD + RAW + WCM commit"]
    PROC["План: ProcessingResult<br/>OD + новые оси + row mapping"]
    K["Kinetic / Average / baseline<br/>свои версии policy"]
    L -->|"delay contract"| A
    L -->|"numeric policy"| N
    A -.->|"следующий этап"| RUN
    RUN -.->|"план"| T
    T -.->|"correlated reply"| PT
    PT -.->|"dataset + source indices"| PROC
    N -.->|"расширение result API"| PROC
    PROC -.->|"после квалификации"| K
```

Пунктир: предложенный перенос; это не существующий runtime V0. Stop/error и axes policy не наследуются автоматически из legacy.

## Следующая цепочка: Average experiments

```mermaid
flowchart TD
    IN["Выбранные эксперименты<br/>main frame 28 · call 14842"]
    AX["Самая длинная delay axis<br/>равная длина → первая · 75 / 134"]
    D["Каждая delay · loop 193"]
    S["Каждый source · loop 1058<br/>Search1D exact · 1121"]
    F["Delay найден? · 1300 / 1148"]
    ROW["Первая совпавшая OD row<br/>Index 1571 → append 1873"]
    R["По каждому λ · 2099<br/>remove-dev-pointsSD · 256"]
    NEW["Новый Experiment / DVR<br/>OD · delays · name −AVERAGED"]
    W["λ первого selected source<br/>8196 → 462 → 463"]
    K["#point measuring ← N<br/>не N−1 · 3926"]
    IN -->|"Average call 123"| AX
    AX -->|"не union / interpolation"| D
    D -->|"точное значение ps"| S
    S -->|"Search index"| F
    F -->|"да; нет → source пропущен"| ROW
    ROW -->|"Transpose 2147"| R
    R -->|"result → set_data_exp 122"| NEW
    IN -.->|"физическое соответствие λ не проверено"| W
    W -->|"wavelength axis"| NEW
    NEW -->|"derived-result state"| K
```

Duplicate source delays → первая совпавшая строка; duplicate target delays → повтор этого редуцирования. Source RAW не объединяется. NI weighting / range и реальный OpenG Search не квалифицированы native.

## remove-dev-pointsSD: один проход

```mermaid
flowchart TD
    X["x:[DBL], sigma:DBL"]
    Q["n=1? · 283 / 304 / 211"]
    ONE["x[0] · 732<br/>NaN / ±Inf тоже passthrough"]
    C["Nan_Inf_replaced · 386<br/>Value=10; NaN Search unresolved"]
    SD["NI mean μ + std s · 285<br/>Weighting input unwired"]
    B["L=μ−sigma·s; U=μ+sigma·s<br/>L×0.9999 / U×1.0001<br/>zero → −0.0001 / +0.0001"]
    R["NI Remove Outliers Range · 362<br/>range_type=0: Y"]
    M["NI Mean · 478 → result"]
    NEG["x=[−1,−1], sigma=0<br/>L′=−0.9999 > U′=−1.0001"]
    ERR["Range / Mean errors<br/>outputs unwired"]
    X -->|"array size"| Q
    Q -->|"true"| ONE
    Q -->|"false, включая n=0"| C
    C -->|"cleaned vector"| SD
    SD -->|"μ, s, sigma"| B
    B -->|"Range + исходные index X"| R
    R -->|"Y Out → Mean input"| M
    B -.->|"границы могут инвертироваться"| NEG
    R -.->|"empty / NaN / inverted range?"| ERR
```

Singleton bypass происходит до cleanup. Для [0,0,3], sigma=1.3: обычная range-selection даёт mean=1 при Sample, mean=0 при Population. Это статические кандидаты; NI default и DLL boundary/error behavior требуют проверки.
