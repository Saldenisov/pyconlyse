# TRANCON Client: запуск, остановка и ось задержек

Дата проверки: 2026-10-05. Цель — выделить поведение клиента для частичного переноса в Pyconlyse Web V0: состояние эксперимента, последовательность move/read, изменение оси и правила продолжения. Исходники VI не выполнялись; оборудование и транспорт не запускались.

## 1. Основание и границы

- Проверены 24 исходных VI. Для 22 VI свежие SHA-256 исходников и существующих JSON совпали с `TRANCON_CLIENT_SOURCE_LEDGER_2026-10-02.csv`; расхождений нет. `globalVarII.vi` и `Open_abscisseSD.vi` отсутствуют в старом ledger: их свежие хеши записаны отдельно.
- Использованы существующие lvkit JSON, свежие графы выбранных VI и raw BD/FP XML. Конвертер: `C:\dev\TRANCON-analysis\converter\replay-cleaning-2026-10-04\src`. Конвертер и прежние отчёты не изменялись.
- Уровень **wire/type** означает связь терминалов, case/sequence и типы в сохранённом VI. **Вывод** означает интерпретацию этой связи. **Native pending** означает отсутствие сверки с Block Diagram в работающем LabVIEW; исходный VI не исполнялся.
- Полный серверный цикл, фактическое завершение движения, состояние аппаратных shutter и связь `# scans` с принятыми/отброшенными кадрами здесь не доказаны.

Полный журнал: [TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.csv](C:/dev/pyconlyse/docs/data-treatment/TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.csv). Основные исходники:

| Исходник | Свежий SHA-256 |
| --- | --- |
| `C:\dev\TRANCON\TRANCON-Client.vi` | `376b00dc4696863a8ee932fe1392ef22e0a327ec97ac764fc31d9eeb2c28bc66` |
| `Classes\Control\Control-Client\methods\Write Start Meas.vi` | `d703678550ddbe88ff2a27040f2985a647453d502b9513d6c387c791587c0de3` |
| `Classes\Experiments\Experiment\Form time_delays.vi` | `1115877c015770e82a3f3f8a3b8237ffff004282a30c6ab2ef19dcbd77a98ac5` |
| `Classes\Control\Control-Client\ReadDet_G.vi` | `171c0e8a35b76d0a362ff960d679766670f31ed9cf2a00efaed509354c031099` |
| `Classes\Control\Control-Client\Execute received commands.vi` | `63c3c8d535bbec200ccee2ccb7b21d431279a596ebfb4bf2aa7e70a36a071f5f` |

## 2. Состояние клиента и ошибки имён в экспорте

`Start.vi → INIT.vi` создаёт инфраструктуру клиента. Запуск измерения находится в другой цепочке: главный event `2711`, frame `[44] "Start measurement": Value Change`, sequence `19271`. Она вызывает `repump_state_change.vi uid=14277`, отключает `RT` через `Write RT.vi uid=13177`, затем вызывает `Write Start Meas.vi uid=222`, вход `10` — новое Boolean кнопки.

`Write Start Meas.vi` записывает локальный Boolean до постановки первого движения. Это программный запрос на измерение; подтверждение удалённого сервера этим Boolean не является.

Выбранный и измеряемый эксперименты имеют отдельные индексы внутри `Experiments_group`. `Set_measuring_exp#.vi uid=1502` копирует выбранный индекс в measured индекс: внутренние `Get sel exp #.vi uid=325 → Set measured exp #.vi uid=6 → Write Element of Exp Groups.vi uid=529`. Доступ к группе идёт через клиентское состояние. Не доказано, что переключение группы во время измерения заблокировано или что измеряемая группа зафиксирована глобально.

`Get_right_exp.vi case=82` и `Set_right_exp.vi case=43` выбирают измеряемый объект при `Start Meas=True`, выбранный объект при False. Поэтому редактирование параметров оси может затронуть текущий измеряемый объект.

В текущем lvkit есть два существенных ограничения; имена JSON нельзя читать буквально:

| Место | Raw/type и проверенная интерпретация | Ошибочная подпись JSON/графа |
| --- | --- | --- |
| `Write Start Meas.vi nMux=238, term=274, dco=276` | `<i>72</i>`, Boolean. Собственная inline private-data структура VI, обход с включением вложенных cluster: индекс 72 = `Booleans.Start Meas`. Аналогично `Read Start Meas.vi nMux=302`. | `Parameters of measurement.Aq contol`: это enum другого типа; получен через неправильный обход только leaf полей. |
| `Measure_G.vi nMux=220 term=759` | Собственная структура, индекс 79 = `Parameters of measurement`. | `refs_controls_V0`. |
| `Measure_G.vi nMux=1130 term=1140` | Собственная структура, индекс 88 = `Parameters of measurement.repump_correction`. | `optical zero` / прежние неоднозначные подписи. |
| `Get exp param.vi nMux=189` | Индексы 24/23/25 = `#pp` / `repump_correction` / `All`; term 212/289/295 идут в корневые выходы 326/373/415, connector 5/1/2. | `wavelengths temp` / `All` / `Data OD`. |
| `Form time_delays.vi gRef=5384/7329` | `paramIdx=5`; raw FP `ddoList[5] uid=5351` = `minI`, DBL. `minI` получает `DL_param[2].min × 1`, uid=3533 → root term=5353. | `Experiment out`, хотя последний имеет class Refnum, не DBL. |
| `Form time_delays.vi aInsert=586/7372/5238` | Pane 2 — I32 insertion index, pane 3 — DBL/new subarray. Pane 2 не подключён; pane 3 получает задержку/хвост массива. | `element` у pane 2 и `index` у pane 3. |

Raw FP `ddoList[4] uid=15206` подтверждает local `paramIdx=4` как `Real Optical 0, ps`. Здесь совпадение имени корректно. Эти ручные квалификации не изменяют конвертер и ещё требуют native screenshots.

## 3. Запуск и продолжение

В `Write Start Meas.vi case=139` входная ошибка пропускает весь запуск. В No Error:

1. `nMux=238` записывает `Booleans.Start Meas` из входа `Start Meas`.
2. `case=194 False` вызывает `meas_start_stop.vi uid=333` с False.
3. `case=194 True`, sequence `1829`, копирует selected → measured, вызывает `meas_start_stop.vi uid=997` с True и читает текущий индекс `k` через `Read # point measuring.vi uid=798`.
4. `case=1295` проверяет `k==0`. При True выбирает `delays[0]` (`Index Array uid=950`), разрешает дальнейшую постановку движения.
5. При `k!=0` появляется `Three Button Dialog.vi uid=4573`; к входам 10/9 подключены строки `Continue`/`Overwrite`. Поведение ветвей задаётся таблицей ниже.
6. Публикуется `Extra:UPDATE` с OD, delays и wavelengths (`SendCommand.vi uid=1395`). Если `case=6034 True`, задержка переводится в mm (`uid=1537`); `case=1136 False` вызывает `Move Axis_G.vi uid=1969`. UI получает выбранный индекс и RDT через property `uid=2095/2064`.

| Dialog case `1927` | Наблюдаемое действие | Граница вывода |
| --- | --- | --- |
| `Center Button` | Сброс `k=0` (`uid=4095`), OD=[] (`5886`), RAW=[] (`858`), WCM=[] (`1096`), запись measuring объекта (`1517`); выбор первой задержки; движение разрешено. | По действию соответствует overwrite. |
| `Default` | Если `k < len(delays)-1`, выбор `k+1`; иначе `meas_start_stop(False) uid=2150` и запрет движения через `case=560`. | По действию соответствует continue. Выбранный `k+1` идёт в target/UI; явной записи этого нового индекса в Experiment в данной ветви не найдено. Согласованность resume с индексом записи OD требует native/replay проверки. |
| `Right Button` | Выбирает существующий `k`, сохраняет данные; `case=6034 False` пропускает движение. | По действию соответствует отмене запуска. Локальный Start Meas=True и `meas_start_stop(True)` выполнялись раньше; явного восстановления Boolean в этой ветви не найдено. |

В этой цепочке не обнаружена самостоятельная проверка непустой delay axis перед `Index Array`, полного согласования её размера с OD/RAW, подтверждённых remote connections или успешно открытого shutter. UI доступность Start и отсутствие входной ошибки не следует превращать в аппаратное подтверждение готовности. Классовый latch не меняется атомарно вместе с удалённой командой.

## 4. Один шаг измерения: move → read → запись → следующий move

```mermaid
flowchart LR
    A[Локальный Start Meas=True] --> B[Постановка Move Axis_G]
    B --> C[Входящее DL:CLIENT:MoveAxis]
    C --> D[Measure_G: CLIENT:DET:Read]
    D --> E[Входящее DET:CLIENT:Read]
    E --> F[OD Insert k; RAW append]
    F --> G{Есть следующая задержка?}
    G -->|Да| B
    G -->|Нет| H[Write Start Meas=False]
```

Это схема зависимости по названиям сообщений, а не доказательство аппаратного завершения каждого шага.

`Measure_G.vi case=1558` при `Internal=True` читает измеряемый Experiment и его `#pp`, `All`, `repump_correction`; при False использует входы вызова. `#pp` становится `# scans`, а параметры из Control-Client формируют cluster:

```text
{# scans, All, Parameters of measurement:
 {ODmin, ODmax, Aq contol, Wavelength_fix_index,
  repump_limits:{repump_min,repump_max,repump_value},
  repump_correction, #cycles max}}
```

`nMux=410 → Flatten To String uid=1029 → To Variant uid=276 → SendCommand.vi uid=6`, канал `Control`, строка `CLIENT:DET:Read`. Число scans задаёт запрос на одну delay point; это не отдельный цикл повторения delay axis.

В `Execute received commands.vi` sequence `10707` сначала проверяет локальный `Read Start Meas` (`case=6316`). При True:

- `case=6733 "DL:CLIENT:MoveAxis"` вызывает `Measure_G uid=3380`, `Internal=True` (connector 6), до последующего декодирования ответа движения.
- `case=6733 "DET:CLIENT:Read"` вызывает `ReadDet_G uid=455`; redraw выбранного эксперимента происходит только при равенстве selected/measured индексов (`uid=11209`, case=425).

Лишь затем `case=510 "DL:CLIENT:MoveAxis"`, sequence `10363`, декодирует `{axis, what was asked, where is is now, Moved, error in (no error)}` (`Variant To Data uid=1339`) и объединяет payload error (`Merge Errors uid=12154`). В просмотренных проводах `Moved=True` не является gate перед `Measure_G`. Следовательно, название события движения запускает read раньше проверки удалённого error/Moved. Без точного договора производителя нельзя считать такое событие гарантией settled position.

`ReadDet_G.vi` передаёт live `TRABS` и текущий `k` в `add_data_line#_exp.vi uid=882`: helper вставляет row в OD через Insert(k). RAW собирается в порядке `BGI,BGII,IeI,IeII,I0I,I0II` (`Build Array uid=1302 → add_data_raw_line_exp.vi uid=1364`) и добавляется в конец; явного delay index у RAW helper нет. `repump mean` передаётся в `Add WCM value.vi uid=1030`. Соответствие OD/RAW предполагает последовательные успешные ответы; эти вызовы не образуют атомарную запись с одним индексом. Далее:

- `k+1 < len(delays)`: `Write # point measuring uid=323` записывает `k+1`; состояние Experiment сохраняется, `Index Array uid=487` выбирает следующую задержку, `Move Axis_G uid=2451` ставит движение.
- `k+1 >= len(delays)`: сохраняется Experiment (`uid=1258`), `Write Start Meas uid=2313` получает False. Последний индекс остаётся индексом последней точки, а не счётчиком завершённых измерений.
- `SendCommand uid=1162`, `Extra:ADDROW`, публикует `{row:TRABS,timedelays}`.

Payload error детектора также разбирается позднее общего приёмного маршрута. `ReadDet_G` извлекает `Signals so Send` и работает с ошибкой преобразования Variant; включённый в ответ remote error не является ранним gate перед записью row в этой цепочке.

## 5. Линейная delay axis, единицы и пределы

`Set Exp Param and Set Delays.vi` читает UI `# points`, `OZ, ps`, `Step, ps`, `Real zero, ps`, `# par point` (property uid=3230/3319/3427/2132/620). Записывает count, start (`Pos0`), step (`deltaT`) и `#pp`; вызывает `Form time_delays.vi uid=653`, затем `Set_right_exp` и обновление графика. `Set Exp Param.vi` записывает только count/start/step выбранного объекта; вызова генерации delay axis в нём нет.

При переводе ps в позицию:

```text
c = 0.299792458 mm/ps
g = globalVarII.DL_n_passes
p(t) = -(t + z) * c / g
```

Подтверждение: `convertps-to-mm.vi Add=152 → Multiply=43 → Divide=66 → Multiply=-1 uid=131`. Global `gRef uid=167, paramIdx=7`; raw `globalVarII.vi FP ddoList[7] uid=189` = `DL_n_passes`. Активное значение g здесь не предполагалось равным 2.

`convertmm-to-ps.vi` выполняет `q*g/c-z`, без собственного минуса (`uid=158/40/248`). Поэтому это обратное преобразование для `q=-p`, а не прямого hardware p. В ветви clipping вызывающая VI действительно подаёт `q=-max` (`Form time_delays Multiply uid=958`). Знак и число проходов следует вынести в калибровку Tango adapter, с проверкой round trip.

`Form time_delays.vi` берёт limits из **`DL_param[2]`** (`Index Array uid=1846`, константа 2), независимо от последующего выбора оси перемещения. После проверки `p(start)>max` (`Greater uid=302`, case=334) слишком большой p заменяет start на `-max*g/c-z` и записывает новый `Pos0`. Начальная проверка p<min отдельно не найдена.

При `k==0 OR remake` (`uid=3672/1970`, case=3700 True):

- Сбрасывается `k=0` (`uid=1640`), очищается OD (`set_data_exp uid=3938`). В этой ветви не найден отдельный сброс RAW/WCM; он есть в overwrite запуска.
- For `uid=4371`, N terminal `4393`, рассчитывает `t_i = start + i*deltaT` (`Multiply=3653`, Add=3558), `i=0..N-1`.
- `p(t_i)<minI` (`Less uid=1732`, case=346 True) завершает цикл через stop terminal `4449` и не вставляет эту точку. Равенство нижнему position limit разрешено.
- Иначе `aInsert uid=586` добавляет t в shift array. Неподключённый insertion index не меняет порядок: array grows по последовательности i; это требует native подтверждения pane, но согласовано с I32/DBL типами.
- Последний принятый i, либо i−1 при первом отказе, идёт в `Increment uid=148`; записывается фактический count (`uid=794`), delays (`uid=6`).

Для **N>0, g>0, deltaT>0**, если исключить погрешность DBL на самой границе:

```text
t_limit = -min*g/c - z
count = min(N, max(0, floor((t_limit-start)/deltaT) + 1))
last_delay = start + (count-1)*deltaT, если count>0
```

Это вывод из цикла, не новая реализация. Источник сравнивает физический p напрямую; округление до floor в нём не выполняется. Для N=0, пустого результата, g=0, NaN и отрицательных count нативное поведение здесь не проверено.

Повторы и порядок:

- При deltaT=0 и допустимой позиции получается N одинаковых задержек. Unique/sort операций нет.
- При deltaT<0 delay order убывает. Проверка max находится до цикла; внутри найдена только проверка min. Без дополнительной проверки нельзя утверждать, что будущие точки этого режима останутся в [min,max].
- Отдельный logarithmic schedule и повторение всего scan не найдены в этой цепочке. `LogY` в главном VI меняет представление; `#pp` передаётся как scans на точку.

## 6. Изменение оси после начала и импорт

При `k!=0 AND remake=False`, case=3700 False сохраняет prefix исходной оси длиной `k+1` (`Array Subset uid=3642`); L — его фактическая длина.

- Если requested>L, extension loop `uid=1163` добавляет `old_delays[k] + (j+1)*deltaT`, j от 0 до requested−L−1. Проверка p<min и stop такие же (`uid=1662`, case=7337). Новый count = L + число добавленных точек (`uid=4554`); prefix и хвост объединяются через `aInsert uid=5238`.
- Если requested≤L, prefix обрезается до requested (`Array Subset uid=4901`). При `requested-1<k` текущий индекс уменьшается до последнего оставшегося (`uid=5135`, case=5461).

Это редактирование существующего schedule. Полной пересборки ранее измеренной части при изменении step нет. `remake=True` переводит в ветвь сброса k/OD. Главный event `[34]` передаёт remake в генератор и затем сбрасывает UI remake=False; event `[35] "# par point"` меняет #pp и вызывает генератор с непроводным remake.

Импорт delay axis: главный event `[36]`, case=18468 True:

1. `Open_abscisseSD.vi uid=9053` читает таблицу; внутри `Read Delimited Spreadsheet uid=224 → Transpose uid=5 → Index Array uid=270`, индекс 0: выбирается первый столбец исходной таблицы.
2. Axis напрямую идёт в `set_timedelays_exp.vi uid=15300`; UI `# points` получает Array Size (`uid=4250/2394`), `OZ, ps` — первый delay (`uid=15691/3020`).
3. `Set sel exp uid=16098` сохраняет выбранный объект; график обновляется (`uid=13294`).

В caller import нет sort, unique, log transform или вызова Form time_delays; сохранение введённого порядка и повторов — wire/type вывод. Не найдено отдельной синхронизации Experiment.numberpoints/Pos0/current index с UI count/start в этом event. Отдельная последующая генерация может изменить импортированную ось. Импорт с пустой таблицей, незавершённым OD или active acquisition требует проверки.

Курсоры обработки имеют другой смысл: delay/wavelength **pixel indices** задают включительные интервалы; значения ps/nm относятся к осям и отображению. Конвенции min/max и `count=last-first+1` разобраны отдельно в [TRANCON_CLEANING_ANALYSIS_2026-10-04.md](C:/dev/pyconlyse/docs/data-treatment/TRANCON_CLEANING_ANALYSIS_2026-10-04.md). Их нельзя использовать как physical move limits.

## 7. Остановка, закрытие и ошибочные ответы

`Write Start Meas(False)` записывает локальный latch и вызывает `meas_start_stop(False)`. Helper ставит `CLIENT:DAQmx:LaserShutter` с False через `Laser Shutter Open_Close.vi uid=659`; затем сообщает `Measurement is stopped`, читает alarm_path, запускает звук и пишет обычный UI `Start measurement.Value` (`uid=844`). Вызов accelerator shutter находится в Disabled frame структуры `404`. Команда shutter поставлена в очередь; подтверждение фактического закрытия не доказано.

В рассмотренной цепочке False не отправляет отдельную команду abort детектора/stop delay line. При StartMeas=False ранний измерительный dispatcher `case=6316` пропускает ReadDet/Measure; общая обработка/представление ответов остаются отдельным маршрутом. При новом запуске поздний ответ предыдущего измерения потенциально снова попадёт в ветвь True: в данном клиентском payload не найден run/point request identifier, который мог бы отличить два запуска.

Закрытие клиента управляется другой кнопкой: main `[3] "StartButton": Value Change`, case=3109 False, sequence=19806. Вызывается `Stop.vi uid=13977`, закрывается reference и ставится `Extra:SHUTDOWN uid=17206`; далее Wait 50 ms. **`Control-Client\Stop.vi case=139` пустой passthrough в обоих frames**. По этому helper нельзя утверждать, что аппаратное измерение прекращено. Отдельные loops главного VI завершаются собственным StartButton event; отсутствие данных о teardown ACK ограничивает вывод.

В общем приёмнике `Merge Errors → case=599 Error → Set error.vi uid=1811`. Отдельного `Write Start Meas(False)` в этом Error frame не найдено. Поэтому error recording, локальная остановка и аппаратное прекращение — три действия, связь между которыми нельзя предполагать автоматически.

## 8. Что переносить в V0 и как отличить верное поведение

Переносимый договор:

- Отдельные `selected_experiment_id`, `active_run_id`, `active_experiment_id`, `point_index`; run фиксирует группу и ось. UI selection не меняет владельца входящих данных.
- Delay plan имеет явный mode linear/custom; custom сохраняет порядок и повторяющиеся значения. #pp/scans хранится отдельно от числа delay points и повторов scan.
- Перед start валидируются непустая axis, размеры/владение данных, ps/mm calibration и пределы **каждой** физической позиции. Импорт и редактирование axis определяют политику сохранения/сброса OD, RAW, WCM явно.
- Движение выдаёт идентифицированный completion с фактической позицией/error; read запускается после принятия этого completion. Row принимается по run/point identity и валидируется перед записью.
- Continue/overwrite/cancel реализуются отдельными переходами. Cancel восстанавливает локальное состояние; continue синхронизирует move target и storage index.
- Stop отмечает stopping, отменяет дальнейшие steps, различает command sent и remote completed, игнорирует поздние ответы закрытого run. Аппаратные действия реализуются существующими Tango device servers.

Различающие проверки до переноса:

| Сценарий | Что должна выявить проверка |
| --- | --- |
| Начальный delay на max/min position и первый за пределом | Знак conversion, включение endpoint, фактический count. |
| deltaT=0; negative step; duplicate/nonmonotonic imported delays | Отсутствие неявной сортировки/dedup; проверку всех physical targets. |
| Изменение N/step при k>0, remake False/True | Prefix preservation, continuation count, политику сброса OD/RAW/WCM. |
| Continue при k=1 и k=last; Right Button cancel | Совпадение moved delay и storage index, восстановление latch. |
| `DL:CLIENT:MoveAxis` с Moved=False или remote error | Read не начинается до подтверждённого completion. Legacy gate сейчас недостаточен. |
| DET reply с remote error, malformed row, затем Stop/Restart | Отсутствие записи ошибочной/чужой row, изоляцию run. |
| Переключение Group/EXP во время acquisition | Данные остаются у зафиксированного run owner. |
| Stop и закрытие окна при ожидаемом DET reply | Раздельное завершение UI, client state и аппаратной операции. |

Проверки перечислены как необходимые различающие эксперименты; они **не выполнялись** в данном анализе. Числовой перенос cleaning/RAW рассматривается в соседних отчётах; runtime/frontend код в этой работе не менялся.

## 9. Native screenshots: ограниченный следующий шаг

Для сверки нужны Block Diagram `Write Start Meas.vi`, `Form time_delays.vi` (оба режима), `Execute received commands.vi` для DL/DET и `ReadDet_G.vi`. Особое внимание: nMux actual field names, paramIdx5=minI, aInsert pane2/3, resume index, Right Button latch и порядок decode/error gate. Native LabVIEW screenshot по этой проверке отсутствует; lvkit reconstruction его не заменяет.

Вывод ограничен сохранённой клиентской логикой: линейная/импортированная ось, клиентский latch, очереди команд и последовательное накопление установлены на уровне wire/type с указанными ручными квалификациями. Успешная аппаратная готовность, settled movement, безопасная отмена и корректность resume этим разбором не подтверждены.
