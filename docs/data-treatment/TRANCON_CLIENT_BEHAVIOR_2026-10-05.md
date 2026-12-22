# TRANCON Client: поведение и граница переноса в Web V0

Дата: 2026-10-05. Исходный проект: `C:\dev\TRANCON`.

## 1. Вопрос и границы

Для переноса экспериментальной части требуется определить, кто создаёт ось задержек, инициирует acquisition, принимает очередной результат и меняет OD/RAW, а также где предварительный расчёт превращается в изменение эксперимента. Анализ относится к TRANCON Client и численным зависимостям. Аппаратное исполнение предполагается через Tango device servers; старый строковый транспорт не является контрактом новой вебки.

Разбор распределён между тремя аналитическими ветками: dataflow, lifecycle/delays и processing. Согласованный итог связывает исходный VI, восстановленное поведение и условие переноса. Новые runtime/frontend изменения в рамках этого разбора не выполняются.

## 2. Что считается доказательством

| Уровень | Что установлено | Что этим не установлено |
| --- | --- | --- |
| Wire/type/XML | Endpoint-связи, frame/case, pane index, тип и разрешённое raw XML поле при зафиксированном SHA256 | Результат выполнения LabVIEW и аппаратный ответ |
| Статический вывод | Порядок из dataflow/sequence, структура payload, возможный маршрут/рассогласование | Достижимость каждого UI сценария и поведение отсутствующей зависимости |
| Python candidate / oracle | Численный результат конкретной квалифицированной генерации на указанной области входов | Полная эквивалентность класса, UI, ошибок и нативного VI |
| Native | Снимок родной проводки и отдельный контрольный запуск | На 2026-10-05 не получены |

Проверка доступности 2026-10-05 снова вернула `window (disabled)` для `0_ACQ_ELYSE.vi Block Diagram *`. Предыдущее восстановление завершилось `failed to activate captured window`; согласно Recovery навыка Computer Use ввод в LabVIEW не выполнялся. Реконструкции lvkit остаются статическими иллюстрациями.

Завершены все три аналитические ветки. Dataflow содержит 2883 evidence records по 34 источникам, lifecycle — журнал 24 источников, processing — 36 operation/evidence rows по 33 VI. Объединение source paths даёт 80 источников; hashes общих источников между ветками не расходятся. Эти числа характеризуют выбранное доказательное покрытие и не заменяют native execution.

### Ошибки подписей, которые меняют интерпретацию

- У `Write Start Meas.vi` inline private-data index 72 соответствует `Booleans.Start Meas` типа BOOL. Раскрытие только leaf fields ошибочно подписывало это поле `Parameters of measurement.Aq contol`; истинный Aq control имеет другой тип. Raw XML требуется для чтения и записи latch.
- У `Form time_delays.vi` local reference `paramIdx=5` ссылается на raw FP `ddoList[5]=5351`, DBL `minI`; подписанный парсером class `Experiment out` не соответствует типу провода.
- У рассматриваемого `Insert Into Array` pane index 2 задаёт позицию вставки, pane index 3 — вставляемый element/subarray. Старые текстовые подписи JSON могли переставить эти роли.

Следовательно, список функций и подписи портов недостаточны для восстановления поведения. Основанием служат UID, pane index, тип и фактическое направление провода.

### Ключевые исходники и свежие hashes

Пути в таблице относительны `C:\dev\TRANCON`, если не указано иное. Hashes повторно проверены аналитическими ветками 2026-10-05 и совпали с историческим ledger. Полные абсолютные пути, отдельные hashes JSON и evidence уровня каждого утверждения доступны в branch CSV.

| VI | SHA256 | Проверяемый участок |
| --- | --- | --- |
| `TRANCON-Client.vi` | `376b00dc4696863a8ee932fe1392ef22e0a327ec97ac764fc31d9eeb2c28bc66` | Loops `3783/15008/17959`, event `2711` |
| `Classes\Control\Control-Client\methods\Write Start Meas.vi` | `d703678550ddbe88ff2a27040f2985a647453d502b9513d6c387c791587c0de3` | Field `72`, case `194`, dialog `1927` |
| `Classes\Experiments\Experiment\Form time_delays.vi` | `1115877c015770e82a3f3f8a3b8237ffff004282a30c6ab2ef19dcbd77a98ac5` | Local `5384`, cases `334/3700`, loops `4371/1163` |
| `Classes\Control\Control-Client\ReadDet_G.vi` | `171c0e8a35b76d0a362ff960d679766670f31ed9cf2a00efaed509354c031099` | OD `882`, RAW `1364`, final/next case `627`, ADDROW `1107` |
| `Classes\Control\Control-Client\Execute received commands.vi` | `63c3c8d535bbec200ccee2ccb7b21d431279a596ebfb4bf2aa7e70a36a071f5f` | Early sequence `10707`, later payload decode `510/10363` |

## 3. Каркас потоков данных

```mermaid
flowchart TD
    UI[UI и local Start Meas] --> C[Control: исходящие команды]
    C --> OUT[Outbound loop 15008]
    OUT --> B[Граница аппаратного транспорта]
    B --> IN[Inbound loop 17959]
    IN --> D[Data: входящие команды]
    D --> EXEC[UI/reply loop 3783: Execute received commands]
    EXEC --> R[ReadDet_G: запись следующего результата]
    R --> G[Current group: measuring experiment index]
    G --> OD[OD DVR: SGL delay × wavelength]
    G --> RAW[RAW DVR: I32 delay × channel × shot × wavelength]
    R --> E[Extra: ADDROW]
    E --> V[Visualize_exp: отдельный кэш и график]
    UI --> S[Current group: selected experiment index]
    S --> P[Обработка и UPDATE полного представления]
    P --> V
```

Основные loops клиента: UI/replies `3783`, outbound `15008`, inbound `17959`. Отдельный image loop `16404` относится к optional ZeroMQ пути. `Start.vi` запускает `Visualize_exp.vi` асинхронно. INIT создаёт Message records `Control`, `Data`, `Extra`; наличие queue, event и notifier в записи не означает, что каждый из трёх механизмов используется одинаково во всех ветках.

Измеряемый и выбранный эксперименты — разные индексы внутри `Experiments_group`. Чтение через helper с unwired Group# использует default `-1`, затем текущий `Group#`. При старте selected index копируется в measuring index. Закрепление за неизменяемым group/run object и запрет смены группы во время acquisition статически не установлены. Нельзя считать произвольное переключение групп безопасным на основании одних разных индексов.

Live OD имеет SGL storage. `set_data_exp.vi` преобразует DBL→SGL узлом `230` перед DVR Write `445`. Live RAW имеет I32; uint16 disk archive относится к другому представлению. Эти типы и origin необходимо хранить отдельно от DBL карты V0.

### Результат детектора и обновление экрана

`ReadDet_G.vi` последовательно обновляет OD, RAW, WCM/repump metadata, оси и point index; далее отправляет следующую motion-команду либо снимает Start Meas и публикует `ADDROW`. OD вставляется через `Insert Into Array`, RAW дописывается без явно поданного delay index. Это последовательность записей, а не доказанная атомарная транзакция всей строки.

| Сообщение | Содержимое | Поведение представления |
| --- | --- | --- |
| `ADDROW` | `{row, timedelays}`; `ReadDet_G uid=1107` | Visualize `359` дописывает cached row, `842` транспонирует карту к графику |
| `UPDATE` | `{Data, timedelays, wavelength}` | Полная замена кэша; graph `672` получает Data без видимого transpose в этой ветке |
| `SHUTDOWN` | Команда завершения | Case `1490.out1=True` завершает event loop |

В `ADDROW` отсутствуют experiment ID, run ID, row index и wavelength. При смене объекта/позднем ответе одного payload недостаточно, чтобы независимо проверить принадлежность строки. Различие ориентации UPDATE/ADDROW требует нативной проверки визуального пути; единая ориентация всего клиента из этих сообщений не следует.

В receiver-path sequence `10707` ingestion результата детектора предшествует декодированию `payload.error` в более поздней ветке `510`. В motion reply тот же ранний участок вызывает `Measure_G` при активном Start Meas до status decode в sequence `10363`. Успешность движения и отсутствие producer error до изменения карты не установлены.

Прямые источники, свежие hashes и endpoint evidence:
[Dataflow report](TRANCON_CLIENT_DATAFLOW_2026-10-05.md).

## 4. Эксперимент: запуск, задержки, продолжение и остановка

Главный frame `[44]` сначала меняет repump state, отключает RT и вызывает `Write Start Meas`. В No Error helper записывает локальный Boolean, копирует selected→measured index и вызывает `meas_start_stop(True)` до выбора первой/следующей точки. Это локальное состояние и отправка shutter-команды; remote ready/open этим не подтверждены.

```mermaid
flowchart LR
    A[UI start] --> L[Local Start Meas=True и shutter command]
    L --> S{Первый point / resume dialog}
    S -->|start / overwrite| M[Move command]
    S -->|continue| M
    S -->|Right Button| X[Без move; latch reset не найден]
    M --> R[Move reply при active latch]
    R --> Q[Measure_G: detector read]
    Q --> D[DET reply: OD Insert k и RAW append]
    D --> N{Есть следующая точка?}
    N -->|да: k←k+1| M
    N -->|нет| F[Local Start Meas=False и shutter-close command]
```

Эта диаграмма описывает client message dependency. Move success/error и producer error декодируются позже указанного early action; схема не означает безопасную аппаратную последовательность.

| Переход | Прямой участок | Что остаётся открытым |
| --- | --- | --- |
| Первый старт, `k=0` | `Write Start Meas case=1295`: delay[0], затем Move | Проверка непустой оси и согласования OD/RAW до запуска не найдена |
| Overwrite | Dialog `1927`, Center: k=0, OD/RAW/WCM=[] | Команда и data reset не доказывают remote abort предыдущего запроса |
| Continue | Default выбирает k+1 при k<last; target/UI обновляются | Явная запись этого k+1 в storage index данной ветки не найдена; resume alignment требует проверки |
| Cancel диалога | Right Button пропускает Move | Latch/shutter actions уже были; явное восстановление Start Meas не найдено |
| Последняя точка | ReadDet `627=True` пишет Experiment и Start Meas=False | k остаётся индексом последней точки, не числом acquired points |
| Stop измерения | Write Start Meas(False), shutter-close command | Отдельный detector abort / delay-line stop в этой цепочке не найден; remote completion не доказано |
| Error | Общий receiver error frame вызывает Set error | Автоматическое снятие latch в этом frame не найдено |
| Shutdown клиента | StartButton=False, Stop passthrough, Extra SHUTDOWN, Wait50ms | Join/drain и единое завершение pending hardware operation не установлены |

### Как строятся delay points

Параметры count, `Pos0`, `deltaT` и `#pp` записываются отдельно. `#pp` передаётся в запрос как scans **на одну точку**, а не число повторов всей оси. Главная линейная генерация использует физические limits `DL_param[2]` и variable `DL_n_passes`:

```text
c = 0.299792458 mm/ps
g = DL_n_passes
p(t) = −(t+z)*c/g
t_i = start + i*deltaT, i=0..N−1
```

Если начальная position превышает max, start корректируется через `convertmm-to-ps(-max)`. В цикле точка с p<min исключается и завершает генерацию; p=min принимается. Внутренней проверки max для всех будущих точек не найдено. Формула обратной VI имеет вид `q*g/c−z` без собственного минуса, поэтому round trip требует `q=−p`. Значение g нельзя предполагать равным 2 или переносить Web calibration как доказанное совпадение.

Для N>0, g>0, deltaT>0 и без погрешности на границе count равен `min(N,max(0,floor((−min*g/c−z−start)/deltaT)+1))`. Это вывод из stopping loop, а не выражение, исполненное в VI.

| Режим/редактирование | Установленное поведение |
| --- | --- |
| `k=0 OR remake=True` | Сбрасывает k и OD, строит новую linear axis; отдельный сброс RAW/WCM в этой ветке не найден |
| `k>0 AND remake=False` | Сохраняет prefix длины k+1; расширяет от old_delays[k] либо обрезает; при уменьшении оси корректирует k |
| `deltaT=0` | Допустимая позиция повторяется N раз; unique не найден |
| `deltaT<0` | Убывающий delay order; верхние future position limits требуют отдельной проверки |
| Import main frame `[36]` | Читает первый столбец таблицы, прямо пишет delay array; sort/dedup/log transform отсутствуют |
| Import metadata | UI count/start обновляются; согласование Experiment.numberpoints/Pos0/k отдельно не установлено |
| Log schedule / full-scan repeats | В этой цепочке не найдены; LogY относится к представлению |

Таким образом, axis generation может менять уже существующий Experiment и его OD; это отличается от неизменяемого планирования запуска. Формирование полного ScanPlan до acquisition должно определить связь delay array, parameters, RAW/WCM и правила сброса.

Wire/type/XML квалификация и конкретные endpoint records:
[Lifecycle report](TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.md).

## 5. Обработка: алгоритм и момент записи

Готовая OD, исходный RAW, оси и график являются разными состояниями. Следующая таблица описывает активные ветки главного client event `2711`; полный inventory различает их и helpers без установленного direct caller.

| Функция | Исходный путь / ключевая связь | Поведение и граница записи |
| --- | --- | --- |
| RAW recalculation | `Raw_data_to_data.vi`, log `43`, mean helper `589` | Непустая precalc возвращается без пересчёта; иначе shot-level signed log → обычное mean |
| Detector RAW background | `Raw_BG_correction.vi → Raw_BG_correction_.vi`; RAW read `2248`, log/mean `747/906` | Два offsets меняют числитель и знаменатель до log; RAW остаётся исходным; accepted OD помечается `-BG` и saved=False |
| Baseline Aver / SG | `BG correction.vi → BG_corrSD.vi`, subtraction loop `2207` | Preview/Apply; средний spectrum подтверждён, scalar indexing/truncation при вычитании требует native проверки; SG фильтрует фон по wavelength |
| Scale OD | `ScaleUp correction.vi → ScaleUp_corrSD.vi`, accepted write `131` | Preview/Apply; OD×factor, `-scaleUp`, saved=False; оси/RAW не меняются |
| Kinetic delete / approx | `CursorKinGraphMove → Calc_clean → clean-kinetics-SD`, transpose `348` | Один список плохих задержек; helper transpose возвращается caller. Calc_clean временно меняет delay axis; Cancel восстанавливает её, Apply пишет OD, `-C`, saved=False |
| NaN/Inf | `NaNCorrect.vi → Nan_Inf_replaced.vi`, OD writes `348/1111` | Непосредственная запись одной карты либо experiments текущей группы; отдельные preview/apply, suffix и dirty write в этом пути не найдены |
| Average / VD2 / Merge | `Average experiments`, `VD2_TRABS_Calc`, `Merge experiments` | Создают derived Experiment; исходные RAW не объединяются автоматически |
| Edit merged | `ScaleUp/Move/Aver/Cut/Fix merged` | Scale — только graph; Move/Aver — graph и temp state; Cut непосредственно меняет OD/λ/sizes; Fix принимает graph→OD и временные λ/sizes |
| Normalize / shift plot | `Norm graph`, `Shift X kinetics` | Меняют XY graph, без установленной записи scientific OD/axes |

Class wrapper RAW BG содержит собственную log/mean цепочку. Отдельный `Raw_BG_corrSD.vi`, преобразованный для V0, является численным helper с восстановленной той же формулой, а не следующим прямым вызовом этого class path.

### Численные правила, которые необходимо сохранить явно

```text
TRANCON RAW order = BGI, BGII, IeI, IeII, I0I, I0II
QI  = (I0I − BGI) / (IeI − BGI)
QII = (I0II − BGII) / (IeII − BGII)
OD[i,j] = mean_shots(log10(QI / QII))

K[i] = sum(D[i,j], j=a..b) / (b−a+1)
P = {i: p_min ≤ i ≤ p_max AND (K[i] < OD_min OR K[i] > OD_max)}
delete step k: remove row and delay P[k]−k
approx: first←next; last←previous; interior←(previous+next)/2
```

OD — среднее логарифмов, а не log среднего отношения. `abs`, `nanmean` и скрытая фильтрация shot отсутствуют в восстановленном RAW helper. Отдельная схема нового emulator (`BG1,Ir1,Is1,BG2,Ir2,Is2`) использует фон OFF/ON, поэтому одинаковое число каналов не означает одинаковую физическую интерпретацию.

Approx идёт по возрастающему списку `P` через изменяемый shift register. Для `[0,100,300,8]`, `P=[1,2]` результат `[0,150,79,8]`; одновременная замена по исходным соседям дала бы другую вторую точку. Физические расстояния задержек не входят в вес. Равенство OD bounds не помечает точку; NaN не проходит `<`/`>`.

Average выбирает самую длинную delay axis, при равенстве первую, ищет точное совпадение delay и затем делает один проход sigma/range filtering; union/interpolation не установлены. VD2 использует `log10((BASE−BRUIT)/(ABS−BRUIT−CEREN))`; назначение ролей по имени и missing-role zero map нельзя заменять необозначенной эвристикой. Merge начинается с конкатенации wavelength segments; нынешний Web stitch имеет другой контракт.

### Кандидаты и пределы квалификации

| Операция | Существующее свидетельство | Открытая граница |
| --- | --- | --- |
| RAW OD / RAW BG / scale | Web qualification 2026-10-04: три архива; independent oracle error ≤`1.1102230246251565e-16 OD` | Native UI/class и producer accepted-shot/sign provenance отдельно |
| Kinetic cleaning | Qualification 2026-10-04: 6 сравнений на 3 картах `101×1024`; finite error `0.0 OD`, masks/axes совпали | Native wires, SGL policy, пустая карта/краевые условия и Web result с изменяемой осью |
| Baseline Aver | Candidate соответствует exported scalar tunnel `[DBL]→DBL` | Возможная ошибка исходного VI либо интерпретации; нельзя автоматически считать spectrum subtraction готовым |
| NaN/Inf | Исторический подставленный OpenG search сохраняет NaN, заменяет ±Inf | Реальный установленный Search helper отсутствует; исходная NaN correction не установлена |

Это ссылки на выполненные ранее проверки. Новые численные tests в этом этапе анализа не запускались.

Подробности, active event frames и source hashes:
[Processing inventory](TRANCON_PROCESSING_INVENTORY_2026-10-05.md).

## 6. Источник → поведение → Web V0

Текущий Web прочитан основной задачей 2026-10-05, отдельно от VI. Следующие различия основаны на [карте переноса](TRANCON_WEB_MIGRATION_MAP_2026-10-05.md) и [снимке 9 исходников: 8 Web файлов и cleaning caller candidate](TRANCON_WEB_MIGRATION_SOURCES_2026-10-05.csv). Требования последней колонки — целевой контракт, а не уже выполненные исправления.

| Источник / поведение TRANCON | Нынешняя Web V0 | Решение для частичного переноса |
| --- | --- | --- |
| Import event `[36]`: прямое сохранение ordered delay axis | Backend сохраняет custom order, но config с scalar fields очищает custom axis; React отправляет оба вида | Установить explicit-axis priority и зафиксировать ScanPlan до запуска |
| Локальный Start Meas и очередной motion/read reply | Эмулятор имеет worker/run_id/writer; Tango authorization-required run требует exact hardware plan | Один backend владеет run и полным неизменяемым plan; авторизация связывается с этим plan |
| Measured index разрешается через current Group | Контекст просмотра и active run имеют разные нужды | Run→dataset binding не зависит от открытой страницы/группы |
| Move reply запускает read до status decode | Эмулятор имеет target/readback gate; Tango path ограничен two-track spectra | Read после подтверждённого успешного движения; record adapter с корреляцией и producer validation |
| OD Insert и RAW append, ADDROW без ID | Эмулятор хранит frame_counts; Tango path ещё не даёт полный raw6 point-record/OD/writer | Один point commit с run_id, plan_id, point index, counts, layout, axes version и producer status |
| SGL OD/I32 RAW, signed per-shot log | Web OD float64; emulator RAW float32, две схемы каналов | Явные dtype/layout/numeric policy и отдельное происхождение live/recalculated OD |
| Kinetic Delete меняет OD и delays | `apply_recipe` возвращает только OD/recipe/shot_info; исходные axes остаются | ProcessingResult возвращает OD, delays, wavelengths и source-index mapping совместно |
| Legacy коррекции имеют разные моменты commit | TreatmentPanel уже даёт preview/apply/cancel для трёх recipe операций | Унифицированная транзакция Web задаётся как новое правило с отдельными operation versions |
| UPDATE/ADDROW имеют разные visual paths | State endpoint при active Tango может продвигать acquisition и читать proxy attributes | Worker выполняет acquisition; UI читает versioned snapshot/event stream |

### Два конкретных расхождения текущего Web

1. React config для imported `[0,2,9]` содержит `point_count=3`, `scan_start_ps=0`, `delay_step_ps=2` вместе с explicit delays. Backend очищает список и строит `[0,2,4]`. Это статический вывод по коду; на действующем hardware controller пример не запускался.
2. TXT regex в Web извлекает `1` из `1e3`. Источник TRANCON import не устанавливает такой формат как допустимую совместимость. Экспоненциальные числа должны разбираться целиком или отвергаться явно.

В Web API также нет выявленной явной finite-проверки всего списка, списки обрезаются до 400, а ps→mm использует clamp. Эти свойства следует превратить в определённые ошибки/плановые политики, прежде чем считать imported plan сохранённым.

## 7. Последовательность следующей реализации

```mermaid
flowchart LR
    A[Ordered delays и calibration] --> B[Validated frozen ScanPlan]
    B --> C[Backend run owner]
    C --> D[Move success и correlated acquisition]
    D --> E[Validated point record и atomic commit]
    E --> F[Source dataset и versioned snapshot]
    F --> G[ProcessingResult: OD и новые оси]
    G --> H[Qualified cleaning и reproducible export]
```

1. Исправить однозначность explicit delay axis и создать ScanPlan с проверенными порядком, конечностью, calibration и физическими bounds. Различающий пример — сохранение `[0,2,9]` через настоящий React→API payload.
2. Закрепить backend run, корреляцию point/reply, motion gate и stop/error transitions. Проверки — duplicate/late reply, producer error, переключение dataset и остановка между move/read/commit.
3. Определить Tango record adapter: физический смысл каналов, frames по точкам, фактические counts, axes и provenance live OD. Два отображаемых спектра не заменяют raw6.
4. Расширить processing result осью задержек и source-index mapping; проверить preview/cancel/apply/export без частичного изменения оси.
5. Подключать legacy kinetic cleaning после native wire qualification и выбора SGL/DBL policy. Baseline, nonfinite, Average/VD2/Merge квалифицировать по отдельным контрактам.

Эта последовательность следует из выявленных зависимостей: удаления строк недостаточно без согласованных осей; полного экспериментального цикла недостаточно без привязки ответов; правильного логарифма недостаточно без смысла каналов и actual shot counts. Статический разбор завершает модель поведения в указанных границах; нативная эквивалентность и аппаратное исполнение остаются отдельными проверками.

## 8. Артефакты и нативная сверка

- [Dataflow source/endpoint evidence](TRANCON_CLIENT_DATAFLOW_EVIDENCE_2026-10-05.csv)
- [Lifecycle source/export ledger](TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.csv)
- [Processing operation/mutation evidence](TRANCON_PROCESSING_INVENTORY_2026-10-05.csv)
- [Статус оркестрации](TRANCON_ORCHESTRATION_STATUS_2026-10-05.md)

Для нативного подтверждения поведения существенны `Write Start Meas`, оба режима `Form time_delays`, DL/DET branches `Execute received commands`, `ReadDet_G`, OD/RAW accumulators, current-group resolution и UPDATE/ADDROW `Visualize_exp`. Для подключения cleaning дополнительно нужны `Calc_clean`, `clean-kinetics-SD` и `CursorKinGraphMove`. Проверка должна разрешить field/tunnel labels, resume/cancel latch, move/error ordering и ориентацию карты, а не только подтвердить наличие значков на схеме.
