# TRANCON Client: потоки данных и граница переноса в Web V0

**Обн**овление 2026-10-09: [связанные циклы и native ledger](C:/dev/pyconlyse/docs/data-treatment/client-coverage-2026-10-09/README.md). **Нат**ивно **све**рены **вы**бранные **ве**тки **гла**вных **ци**клов, **то**чки **и** `Visualize_exp`. **П**о **про**водам `Faux/Default` **да**ёт `stop=False`, **от**дельный `SHUTDOWN` — `True`; **ста**рое **до**пущение **о** **за**вершении **п**о **не**известной **ко**манде **н**е **под**тверждено. **Ста**тус **ни**же **от**носится **к** **сн**имку 2026-10-05.

Дата: 2026-10-05. Источник: `C:\dev\TRANCON`. Область: клиентские очереди,
состояние эксперимента, поступление результатов и представление данных.
Аппаратные команды и сервер не исполнялись; runtime и frontend не изменены.

## 1. Что установлено и как читать доказательства

Клиент разделяет получение ответов, разбор результатов, отправку команд и
дополнительную визуализацию. Данные эксперимента и графики имеют разные
хранилища. Поэтому перенос отдельных численных VI недостаточен: Web должен
сохранять привязку ответа к запуску, согласование OD/RAW/осей и границу между
накоплением результатов и их показом.

Уровни доказательств:

- **Статический провод/тип**: соединение или connector type извлечены из VI;
  для трёх `Insert Into Array` дополнительно проверены номера терминалов и
  их типы через замороженный граф lvkit.
- **Вывод модели**: смысл индекса, осей, очередности или риска восстановлен
  из нескольких соединений. Такое заключение не является результатом
  выполнения LabVIEW.
- **Нативная проверка ожидается**: новые screenshots проводов и контрольный
  прогон в LabVIEW отсутствуют. Reconstruction lvkit не считается нативным
  снимком.

Свежие SHA256 исходников и отдельных JSON-выгрузок, совпадение с реестром
2026-10-02, UID, frame, terminal и net записаны в
[реестре доказательств](C:/dev/pyconlyse/docs/data-treatment/TRANCON_CLIENT_DATAFLOW_EVIDENCE_2026-10-05.csv).
Проверены 34 исходных VI: 28 SHA256 совпали с предыдущим реестром, 6 VI
добавлены впервые; несовпадений 0. CSV содержит 2883 записи, включая
connector types, input wires, scope outputs и уточнённые terminal types.
Новые выгрузки Message helpers и трёх накопителей выполнены через
`C:\dev\TRANCON-analysis\converter\replay-cleaning-2026-10-04\src`.
Сам конвертер и ранее сохранённые отчёты не менялись.

## 2. Циклы и каналы сообщений

`TRANCON-Client.vi` содержит следующие независимые ветви главной sequence.
Наличие соседних while loops подтверждено статически; реальное расписание
потоков и частота Timeout здесь не измерены.

| Контур | Scope / вызов | Назначение |
| --- | --- | --- |
| UI и dispatcher | while `3783`, event `2711`, Timeout → `Execute received commands.vi uid2278` | UI-команды, выбранный эксперимент, разбор входной очереди и изменение состояния |
| Исходящие команды | while `15008`, event `4025`, Timeout → `Send client commands.vi uid10947` | Снять сообщение из `Control`, сериализовать и отправить |
| Приём ответов | while `17959`, event `10510`, Timeout → `Recieve server commands.vi uid10661` | Читать транспорт, декодировать тип ответа, положить в `Data` |
| Дополнительное изображение | while `16404`, event `16457`; ветка `image=True` | Отдельный ZeroMQ receive; не является OD/RAW acquisition loop |
| Дополнительное представление | `Start.vi uid3647` → asynchronous `Visualize_exp.vi`; while `1020`, event `1090` | Читать очередь `Extra`, накапливать локальную копию карты, обновлять графики |

`INIT.vi`, sequence `2318`, создаёт три объекта `Message`:

| Ключ | Queue UID | User event UID | Notifier UID | Фактически прослеженная роль |
| --- | --- | --- | --- | --- |
| `Control` | `1317` | `1265` | `1279` (`Controlnotifier`) | Исходящие запросы; событие `UPDATE:Control` переносит snapshot состояния в транспортные циклы |
| `Data` | `1421` | `1525` | `1539` (`Controldatanotifier`) | Декодированные ответы от оборудования → dispatcher |
| `Extra` | `2784` | `2900` | `2914` (`ControlExtranotifier`) | `UPDATE`, `ADDROW`, `REINIT`, `SHUTDOWN` → `Visualize_exp` |

Очередь, событие и notifier — разные поля `Message`, а не три названия одного
механизма. `SendCommand.vi uid351 → uid707` формирует Variant
`{command, data}` и вызывает `Add to queue.vi`. В этом helper используется
`Enqueue Element uid307`; уведомление или генерация события не обнаружены.
`Get from queue.vi uid287` вызывает `Dequeue Element`; timeout становится
ошибкой `code 5000: "TimeOut queue"` через case `160`.

Исходящий consumer (`Send client commands.vi uid1632`), dispatcher
(`Execute received commands.vi uid377`) и `Visualize_exp.vi uid1349`
передают timeout `0`: один вызов снимает одно доступное сообщение и не
ожидает нового. `SendCommand` не задаёт timeout enqueue; connector default
`Add to queue.vi` равен `-1`. Предел размера очереди в `INIT` не установлен
из доступной выгрузки; ограничение памяти или backpressure не доказаны.

`Generate Event.vi uid604 → uid436` формирует отдельный event cluster
`{command, data}`. В `Init connection with server.vi` и `Status Det.vi`
команда `UPDATE:Control` несёт Variant объекта `Control-Client`. Главная VI
декодирует его в outbound case `14194` и inbound case `7761`, заменяя
соответствующие shift registers. Notifier создаётся и имеет helpers
`Notify.vi`, `Read Status Notifier.vi`; его активный consumer в рассмотренном
OD-пути не установлен. Нельзя приписывать notifier доставку всех результатов.

## 3. Кто владеет измеряемыми данными

`Get sel exp.vi` и `Get measuring exp.vi` выбирают разные индексы в массиве
`Experiments_group.experiments`:

- выбранный: `Get sel exp #.vi` → `Index Array uid378`;
- измеряемый: `Get measuring exp #.vi` → `Index Array uid378`;
- начало запуска: `Set_measuring_exp#.vi uid325 → uid6` копирует выбранный
  индекс в поле measured exp выбранной группы;
- запись обновлённого измеряемого объекта: `Set_measuring_ exp.vi uid485`
  заменяет элемент массива и `uid534` записывает группу обратно.

Это отдельные **индексы**, а не доказанные неизменяемые глобальные ссылки.
Оба getter вызывают `Read Element of Exp Groups.vi` без аргумента `Group #`.
Его default `-1` выбирает текущий `Read Group #.vi uid507`, затем группу через
`Index Array uid113`. Следовательно, измеряемый объект разрешается внутри
текущей группы. Защита от смены группы во время acquisition здесь не
доказана. При переносе необходим явный `run_id → experiment_id`, независимый
от того, какую группу или карту пользователь сейчас просматривает.

OD и RAW находятся в Data Value References: `get_data_exp.vi` читает OD через
`DVR Read uid494`; `add_data_line#_exp.vi` изменяет тот же вид хранилища через
in-place scopes `291/401`; RAW изменяется отдельно через scopes `214/204/590`
в `add_data_raw_line_exp.vi`. Копирование class wire поэтому не доказывает
независимость массивов. `Visualize_exp` хранит ещё одну карту в собственном
shift register `loop_1020.shift0`; это кэш представления.

| Представление | Тип и оси | Доказательство |
| --- | --- | --- |
| OD в Experiment | `SGL`, 2D, модель `[delay, wavelength]` | `add_data_line#` input `[SGL]`, terminal0/1 uid2971: Array rank2 NumFloat32; `get_data_exp` output `[[SGL]]` |
| Новый OD из DBL helper | Приведение DBL → SGL перед записью DVR | `set_data_exp.vi uid230 → uid445` |
| RAW в памяти Experiment | `I32`, rank4; модель `[delay, channel, shot, wavelength]` | RAW accumulator terminal0/1 uid669: Array rank4 NumInt32; input rank3 |
| RAW на одну задержку | 6 каналов, каждый 2D | `ReadDet_G.vi Build Array uid1302`: BGI, BGII, IeI, IeII, I0I, I0II |
| Карта главного графика | Transpose OD | `Redraw graphs.vi uid874 → Property Node uid639` |
| Дополнительная карта | Локально накопленные строки и отдельные оси | `Visualize_exp.vi` shift0/shift1 и case1490 |
| DAT / RAW ZIP на диске | Производные сериализованные представления | `Save exp.vi`, `Data_raw-save.vi`; типы памяти нельзя выводить из дискового формата |

## 4. Путь одного результата и порядок обновления

`Recieve server commands.vi` сначала читает транспорт через `Read Message.vi
uid527`, проверяет команду (`uid9461`) и разбирает payload в case `953`.
Для `DET:CLIENT:Read` это `Unflatten From String uid3250 → To Variant uid3211`.
В case `1265=True` сообщение формируется (`uid8040`) и enqueue выполняется
через `uid629` в `Data`. Ошибка транспорта с кодом `66` отдельно создаёт
команду `ConnectionBreak` (`uid3880 → uid4406`).

`Execute received commands.vi` снимает `Data`, декодирует cluster, читает
`Start Meas` и в sequence `10707`, case `6316=True`, case `6733`:

1. `DL:CLIENT:MoveAxis` → `Measure_G.vi uid3380`.
2. `DET:CLIENT:Read` → `ReadDet_G.vi uid455`.
3. После результата сравнивает selected и measured indices (`uid11209`).
   Только при равенстве вызывает основной `Redraw graphs.vi uid692`.

У `ReadDet_G.vi` sequence `752` прослежена цепочка class/error wires:

| Шаг | UID | Что меняется |
| --- | --- | --- |
| Decode ответа | `43 → 272 → 8` | Получены xscale, TRABS, шесть RAW групп, repump mean |
| Найти measured Experiment и индекс | `1154 → 362` | `k = # point measuring`; отдельно рассчитан `k+1 uid401` |
| Записать OD | `882` | `add_data_line#_exp(TRABS, k)` |
| Собрать и добавить RAW | `1302 → 1364` | RAW batch без явно переданного `k` |
| Добавить repump/WCM | `1030` | Метаданные точки |
| Получить задержки и wavelength | `409 → 1065` | xscale записан в Experiment; `uid879` проверяет `k+1 >= len(delays)` |
| Следующая точка | case `627=False`: `323 → 284 → 2451` | Индекс `k+1` записан; следующая задержка converted ps→mm; поставлена команда перемещения |
| Последняя точка | case `627=True`: `1258 → 2313` | Experiment записан; `Start Meas=False` |
| Публикация представлению | `1107 → 1664 → 1162` | Queue `Extra`, команда `ADDROW`, payload `{row: TRABS, timedelays: full_axis}` |

Уточнение к прежнему описанию «RAW на том же индексе»: OD использует
`Insert Into Array uid2971`, а не `Replace Array Subset`. Terminal2 (`uid2983`,
I32) принимает индекс; terminal4 (`uid2990`, Array1D SGL) принимает строку.
Подпись `element` у terminal2 в JSON ошибочна. RAW uid669 принимает новый
rank3 batch в terminal6 (`uid683`) и не имеет проводов к индексам2–5.
Модель этого пути — вставка OD по k и append RAW. Совпадение позиций
следует лишь при последовательном получении каждой точки ровно один раз.
Повторный ответ может увеличить массив; идемпотентность не обнаружена.

`Add WCM value.vi uid476` имеет аналогичную ошибку подписи: terminal2
(`uid488`) — I32 без входного провода, terminal3 (`uid491`) — SGL с проводом
`repump value`. Значение repump нельзя трактовать как индекс на основании
JSON-имени `index`; по типам это добавляемый элемент.

### Ограничения порядка и обработки ошибки

`ReadDet_G` в рассмотренной цепочке распаковывает `Signals so Send`, но не
использует поле producer `error` перед записью OD/RAW. В dispatcher обработка
`DET:CLIENT:Read` в case `510`, sequence `2818/6938` отдельно декодирует
reply и объединяет его `error` (`uid2749`) после sequence `10707`.
Следовательно, на уровне этих проводов producer error не является
предварительной проверкой перед изменением Experiment.

Аналогично `Measure_G uid3380` в sequence `10707` запускается по имени
`DL:CLIENT:MoveAxis` и `Start Meas`, тогда как decode `{Moved,error,...}`
находится позднее в case `510`, sequence `10363` (`uid1339`). Проверка
`Moved=True` перед этим запуском в рассматриваемом пути не найдена.
Это статические ограничения старого dispatcher; runtime поведение устройства
и возможность других проверок внутри отдельных subVI здесь не утверждаются.

OD, RAW и metadata записываются последовательно в отдельные хранилища.
Нативная атомарность совокупной записи, rollback после ошибки и согласование
с параллельным сохранением не доказаны. Новый backend должен сначала
валидировать целый результат точки, затем фиксировать его как один commit.

## 5. Представление и его несогласованности

`Extra` payload `ADDROW` не содержит experiment ID, run ID, row index,
wavelength или frame count. `Visualize_exp.vi`, case `1490`:

- `ADDROW`: `uid359` вставляет row в локальную карту; `uid842`
  транспонирует карту для графика; full delays заменяет shift1.
- `UPDATE`: декодирует `{Data,timedelays,wavelength}` (`uid1801 → uid4573`),
  заменяет shift0/shift1 и показывает Data напрямую (`uid672`).
  Явный transpose, присутствующий в ADDROW, в UPDATE-ветке не найден.
- `REINIT`: очищает карту и график, но сохраняет delay shift1.
- `SHUTDOWN`: case output1 становится True и завершает while1020.

Ориентация UPDATE и ADDROW различается по извлечённым проводам; текущий вид
оси/graph settings требует нативной сверки. Главное представление через
`Redraw graphs` транспонирует OD явно. Web должен выбирать одну внутреннюю
ориентацию карты и транспонировать только в адаптере представления.

В протоколе Extra нельзя различить устаревшую строку предыдущего запуска
и строку текущего. Сохранение full delay axis также не означает, что все её
точки уже измерены. Для Web нужен completed mask или explicit acquired
indices, отдельные от planned delays; нельзя изображать ненакопленные точки
как измеренный нулевой OD.

## 6. Диск, пересчёт и остановка

`Save exp.vi` работает с **selected** Experiment (`uid607`), получает OD,
RAW reference, name, wavelength, delays и comments. `Data-to-string.vi uid1495`
формирует DAT; RAW читается из отдельного DVR (`uid4361`) и сериализуется
другим путём. Saved flag и filepath обновляются только в ветке успеха
(`uid166 → uid626 → uid854`). Такой флаг не доказывает атомарность двух
файлов или принадлежность RAW уже скорректированной карте.

`Read_data_from_saved_exp.vi`, case `zip`, вызывает unzip (`uid3382`),
`Data_raw-open.vi uid834`, затем `Raw_data_to_data.vi uid5374` с RAW и precalc.
Повторно вычисленная OD является отдельным происхождением по отношению к
producer TRABS. При ручной коррекции OD исходный RAW и параметры пересчёта
должны оставаться различимыми; plain source filename недостаточен.

Главная `StartButton=False` ветка (`event2711 frame3`, case3109) вызывает
`Stop.vi uid13977`, reinitializes front-panel controls, отправляет
`Extra/SHUTDOWN uid17206` и ждёт 50 ms (`uid26783`). В static export `Stop.vi`
имеет только pass-through class/error. Транспортные циклы имеют собственный
`StartButton` event и Stop condition. Явный join Visualize, drain очередей,
release всех ресурсов и единая отмена pending аппаратного запроса по этим
выгрузкам не установлены. Остановка клиента и остановка измерения
`Start Meas=False` должны стать разными backend-командами.

## 7. Контракт частичного переноса

Это требования к адаптеру и controller, а не заявленная реализация Web:

| Контракт | Причина из старого клиента |
| --- | --- |
| `run_id`, `experiment_id`, `point_index`, `sequence_id` в результате | Измеряемый индекс зависит от current Group; Extra не содержит ID; append не идемпотентен |
| Planned delay axis отдельно от completed mask | ADDROW передаёт всю ось при одной новой строке |
| Одна проверка payload и один commit OD/RAW/metadata | Producer error разбирается после mutation; отдельные DVR writes |
| Измерение после подтверждённого move/settled | В старом dispatcher имя MoveAxis reply запускает Measure_G до decode Moved/error |
| Snapshot представления по experiment/version | UI selection и run acquisition используют разные индексы и разные cache paths |
| RAW неизменяемый; OD revision и recipe отдельно | Save и reload идут через разные representations и могут пересчитать исходный RAW |
| Axis order, dtype, source channel order в metadata | Main graph transpose, Extra UPDATE/ADDROW расходятся, память SGL/I32 |
| Явный state machine и завершение consumer | Старые loops, StartMeas и UI shutdown имеют разные причины завершения |

Проверка эквивалентности требует нативных diagrams для `ReadDet_G`,
`Execute received commands`, двух RAW/OD накопителей, `Visualize_exp`,
`Read Element of Exp Groups` и `Start-Stop-Exp-Lock_UnLock`. Различающие
сценарии: смена selected experiment и группы, повторный/запаздывающий ответ,
producer error при непустых данных, `Moved=False`, отмена между move и read,
resume после частично накопленной карты, UPDATE перед ADDROW. Эти сценарии
перечислены как необходимая проверка контракта; они не исполнялись.
