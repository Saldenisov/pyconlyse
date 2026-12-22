# TRANCON Client: обработка данных и границы переноса в Web V0

Дата: 2026-10-05. Источник: `C:\dev\TRANCON`. Вопрос: какие клиентские
операции изменяют RAW, OD, оси и состояние эксперимента, какие относятся
только к графикам и какая часть уже перенесена в Pyconlyse Web V0.

## 1. Результат и доказательная граница

Непосредственные вызовы обработки найдены в `TRANCON-Client.vi`,
`Event Structure uid=2711`. Они отделены ниже от зависимостей, для которых
активный клиентский путь не установлен. Статический вызов доказывает наличие
ветки программы; факт её исполнения в конкретном эксперименте здесь не проверен.

Использованы сохранённые JSON/XML из `C:\dev\TRANCON-analysis\reports`,
ранее полученные lvkit, и квалификации от 2026-10-02–04. SHA256 проверенных
VI повторно вычислены и сопоставлены с историческим реестром. CSV рядом
с отчётом содержит отдельные хеши источника и конкретной JSON-выгрузки,
UID, case, изменение состояния и уровень доказательства. Новые численные
тесты и повторная массовая выгрузка не выполнялись.

Проверка охватила 36 evidence rows и 33 уникальных исходных VI:
source SHA mismatches — 0, исторические export SHA mismatches — 0,
native wire confirmations — 0. Это проверка неизменности файлов и
выгрузок, а не новое доказательство корректности интерпретации каждого узла.

Нативная проверка проводов LabVIEW остаётся незавершённой. PNG/SVG,
сгенерированные lvkit, являются реконструкциями и не независимыми
скриншотами исходной диаграммы. Сокращённые названия net и подписи полей
JSON могут быть неверны; спорные интерпретации отдельно ограничены.

На дату отчёта Web V0 поддерживает `raw_od`, `raw_background`, `scale`.
Baseline, SG, kinetic delete/approx и nonfinite replacement остаются вне
доступного V0 recipe. Наличие Python candidate не означает завершённый перенос.

## 2. Данные, происхождение и точность

| Представление | Контракт |
| --- | --- |
| RAW в клиентском Experiment | `[delay, detector-group, shot, wavelength]`; I32 storage |
| TRANCON archive RAW | Шесть групп `BGI, BGII, IeI, IeII, I0I, I0II`; сохранённые counts uint16 |
| OD в клиентском Experiment | `[delay,wavelength]`, SGL storage через DVR |
| OD на графике с wavelength по первой оси | Транспонированная карта; orientation определяется конкретным caller |
| OD Web V0 | `[delay,wavelength]`, DBL calculation/storage; JSON отображения округлён |
| Новый V0 emulator RAW | Отдельная схема `BG1, Ir1, Is1, BG2, Ir2, Is2`, фон по pulse state |

`set_data_exp.vi` принимает `[[DBL]]` на connector index `10`, выполняет
`To Single Precision Float uid=230`, затем `DVR Write uid=445`.
`get_data_exp.vi` возвращает `[[SGL]]`. Следовательно, принятие OD в старом
классе добавляет округление до SGL. DBL candidate и DBL Web результат не
следует объявлять побайтово равными сохранённому клиентскому OD без учёта
этой границы. Kinetic caller candidate уже требует вход, представленный в SGL.

Live TRABS и RAW reload имеют разное происхождение. `ReadDet_G.vi`
вставляет producer TRABS в OD по delay index; RAW добавляется в коллекцию
без отдельного аргумента delay index. Соответствие этих двух продуктов
следует из последовательности штатного обхода, а не из атомарной записи
индексированного OD/RAW record. Producer может применять отбор shot и
WCM/repump correction. RAW reload не получает явно восстановленную
accepted-shot mask. У отдельных producer классов также различается знак
log ratio. Полное совпадение live и reload не установлено.

Для Web/Tango нужен payload с `experiment_id`, delay/shot indices, обеими
осями, raw layout, действительным count, producer/calculation version,
правилом принятия shot и применённой коррекцией. Этот контракт является
проектным требованием переноса, а не описанием уже существующего Tango API.

## 3. Активные операции и их место в UI

Названия ниже приведены по сохранённым кадрам событий. Неизвестный event
code не переименован в предположительную мышиную операцию. Идентификатор
кадра и UID вызова позволяют перейти к точному участку схемы.

| Операция | Вызов из `uid=2711` | Численный путь | Статус V0 |
| --- | --- | --- | --- |
| Усреднение экспериментов | Frame `[28] Value Change`, call `14842` | `Average experiments.vi → average_with_corrections_expSD.vi → remove-dev-pointsSD.vi` | Отдельного legacy режима нет |
| Baseline Aver / SG | Frame `[29] "polynom order": Value Change`, call `13050` | `BG correction.vi → BG_corrSD.vi` | Aver candidate; scalar tunnel требует native проверки; SG не квалифицирован |
| Detector RAW background | Frame `[30] "correct raw BG": Value Change` | `Raw_BG_correction.vi → Raw_BG_correction_.vi`, собственные log/average loops | `raw_background` через отдельный numeric `Raw_BG_corrSD.vi` подключён |
| Kinetic delete / approx | Frame `[31] "Kinetics": <unknown event 0x40000029>`, call `8884` | `CursorKinGraphMove.vi → Calc_clean.vi → clean-kinetics-SD.vi` | Candidate; native проверка и atomic axes/result API нужны |
| Nonfinite correction | Frame `[48] Value Change`, call `14779` | `NaNCorrect.vi → Nan_Inf_replaced.vi → OpenG Search` | Candidate с подставленной зависимостью |
| Scale whole OD | Frame `[53] "Scale_up": Value Change`, call `5593` | `ScaleUp correction.vi → ScaleUp_corrSD.vi` | `scale` подключён |
| VD2 absorption | Frame `[56] "VD2_calc_abs": Value Change` | `VD2_TRABS_Calc.vi` | Existing Python role calculation имеет другой CEREN contract |
| Merge | Frame `[57] "Merge": Value Change`, call `2287` | `Merge experiments.vi → merge_two_exp.vi` | Existing stitch — другой алгоритм |
| Merge editing | Frames `[59] Right`, `[60] scale`, `[61] Fix`, `[62] Cut`, `[63] aver` | `Move/ScaleUp/Fix/Cut/Aver merged.vi` | Ручные pixel команды не перенесены |
| Plot normalization / shift | Frames `[20] Value Change`, `[21] Value Change` | `Norm graph.vi`, `Shift X kinetics.vi` | Отдельные presentation операции |

### 3.1. RAW → OD и дополнительный detector background

`Raw_data_to_data.vi` возвращает непустую `Trabs precalc` без перерасчёта.
При пустой precalc выполняется следующая последовательность для каждого shot:

```text
QI  = (I0I  − BGI)  / (IeI  − BGI)
QII = (I0II − BGII) / (IeII − BGII)
OD  = mean_shots(log10(QI / QII))
```

Порядок: вычитание фона → отдельные деления → отношение → log10 → mean.
`abs`, `nanmean` и автоматический отбор плохих shot в helper не обнаружены.
Логарифм среднего отношения представляет другой алгоритм.

Detector RAW background добавляет два offsets до вычисления QI/QII:
`offset[0]` вычитается из обоих detector-I signals, `offset[1]` — из обоих
detector-II signals. Сами RAW counts не перезаписываются этим class/UI путём;
получается новая OD из исходного RAW. Это отличается от baseline subtraction
готовой OD и от фона OFF/ON нового emulator.

Class wrapper `Raw_BG_correction_.vi` читает RAW (`uid=2248`) и содержит
свою log/mean цепочку (`uid=747`, `906`). Прямого вызова отдельного
`Raw_BG_corrSD.vi` в этой диаграмме нет. V0 использует преобразованный numeric
helper с той же восстановленной формулой; это два разных source code paths.

Web qualification от 2026-10-04 сохраняет эту формулу и raw layout.
На трёх архивах независимый oracle и API совпали до
`1.1102230246251565e-16 OD`. Исключение 14 полностью нулевых slots задано
явной политикой; только с ней DAT masks совпали, максимальная конечная
ошибка составила `5.00176122364554e-5 OD`, в пределах округления старого DAT.
Происхождение этих slots в архиве отдельной меткой не задано.

### 3.2. OD baseline и сглаживание фона

`BG_corrSD.vi` транспонирует `[delay,wavelength]`, выбирает включительный
delay interval и вычисляет средний spectrum. Границы сортируются; при равных
границах нижняя увеличивается на один pixel. При `Savitzky-Golay=1`
фильтруется baseline spectrum вдоль wavelength; polynomial order и side
points читаются из `globalVarSD`. Это не temporal smoothing кинетики.

Ключевая неоднозначность: у subtraction loop `uid=2207` background tunnel
имеет тип `[DBL] → DBL` (`outer=2380`, `inner=2377`). Aver candidate вычитает
scalar `b[i]` из строки `D[i,:]` и ограничивает число строк
`min(Ndelay,Nwavelength)`. Ожидаемое вычитание полного `b[:]` из каждой
строки является другим вариантом. Типы и генерация поддерживают первый
вариант, но native screenshot/численный пробный запуск необходимы для
различения ошибки VI и ошибки интерпретации туннеля. Исправлять это молча нельзя.

SG dependency не разрешена генератором; точные coefficients и края не
квалифицированы. Python Aver candidate изолирован и не импортируется V0.

### 3.3. Ручная kinetic cleaning

`Calc_clean.vi` суммирует выбранные wavelength columns и делит на их число:

```text
K[i] = mean(D[i,a:b+1])
P = {i: p_min ≤ i ≤ p_max AND (K[i] < OD_min OR K[i] > OD_max)}
```

Маска формируется один раз и распространяется на все wavelengths. OD bounds
строгие, delay interval включительный. NaN не удовлетворяет `<`/`>`; ±Inf
помечается при конечных OD bounds.

- `delete`: удаляются row `P[k]−k` и та же delay entry; компенсация `−k`
  учитывает предшествующие удаления.
- `approx`: внутри массива `(left+right)/2`, первая точка копирует следующую,
  последняя — предыдущую. Замены последовательные: уже изменённый сосед
  участвует в следующем шаге. Физические delay distances не взвешиваются.
- Helper возвращает `[wavelength,delay]` в обоих режимах;
  `CursorKinGraphMove uid=348` транспонирует обратно в `[delay,wavelength]`.
- Source default — `approx=1`; lvkit enum-default исправлен в изолированном fork.

Кандидаты и NumPy oracle уже квалифицированы 2026-10-04: шесть сравнений
на трёх картах `101×1024` дали finite error `0.0 OD` и одинаковые NaN/±Inf
masks/axes. Native wires и class/UI execution этим не проверены.

Существующие Python SAM и temporal outlier correction не являются этой
операцией: они используют другие единицы отбора и другие правила исправления.

### 3.4. NaN/Inf correction

Helper ищет исходные NaN, +Inf и −Inf тремя Search, затем последовательно
меняет найденные элементы. +Inf → `Value`, −Inf → `−Value`, default Value=2.
Реальный установленный `Search 1D Array (DBL)__ogtk.vi` не найден. Candidate
использует явно подставленный исторический OpenG binary; обычный `==`
не находит NaN, поэтому NaN в candidate сохраняется. Это не подтверждает
NaN replacement оригинального клиента.

`NaNCorrect.vi` отличается от остальных коррекций: `CorrectAll=False`
сразу пишет selected OD (`set_data_exp uid=348`); True после диалога
обходит experiments одной прочитанной группы (`For uid=1636`, write `1739`).
`Read Element of Exp Groups.vi` имеет `Group #=-1` default; его `Equal uid=394`
и case `359=True` читают текущий `Group #` (`uid=507`). Следовательно,
«all» здесь относится к текущей группе, а не ко всем группам приложения.

В просмотренной NaNCorrect диаграмме отсутствуют отдельные preview/apply,
suffix и вызов `set_saved_exp.vi`. Сам `set_data_exp.vi` обновляет DVR,
но не saved flag. Из этого не следует гарантия, что никакой внешний caller
не меняет flag; наследовать BG lifecycle этой команде нельзя.

## 4. Preview/apply и реальные изменения состояния

| Команда | Preview / промежуточное состояние | Принятие | RAW / axes / saved |
| --- | --- | --- | --- |
| BG correction | Redraw candidate; `Change?=False` без OD write | Case `2307=True`: OD write `2806`, name/comments suffix `-BG` | RAW и axes не записываются; saved=False `310` |
| RAW BG | Redraw recomputed candidate | Case `2307=True`: OD write `2806`, suffix `-BG` | RAW остаётся исходным; axes не записываются; saved=False `310` |
| ScaleUp correction | Redraw scaled map | Case `1504=True`: OD write `131`, suffix `-scaleUp` | Axes/RAW не записываются; saved=False `310` |
| Kinetic cleanup | Calc_clean уже временно меняет delay axis; Redraw candidate | Case `984=True`: OD write `4539`, suffix `-C` | Delete меняет delays; saved=False `1887`; False восстанавливает old delays `5110` и selected exp `7610` |
| NaNCorrect | Immediate write либо подтверждение whole-current-group | OD write `348/1111`, group write `1739` | Axes/RAW не записываются; отдельный dirty write не найден |
| ScaleUp merged | Масштабирует выбранный сегмент committed OD, затем только Redraw | При последующем Fix graph становится OD | В ScaleUp merged собственный OD/axis write не найден |
| Move/Aver merged | Graph candidate + temp wavelength/segment state | Fix принимает graph + обе temp структуры | Изменяются temp axes/sizes; точные граничные правила остаются открытыми |
| Cut merged | Удаляет выбранный включительный wavelength interval | Сразу OD write `2806`, λ write `1921`, size write `3589` | Delay axis не записывается; saved/suffix write не найден |
| Fix merge | Читает Value графика | Transpose `1843` → OD write `2806`; sizes `417(True) → 658(False default)`; λ `659(True) → 400(False default)` | Принимает OD, λ и sizes совместно; saved/suffix write не найден |

Для BG/RAW BG/Scale comments сначала проходят `String Subset` длиной
`String Length−1`, затем дописывается suffix; name получает suffix напрямую.
Это существенная legacy деталь, если требуется точное воспроизведение metadata.
Предположение о специальном завершающем символе comments отдельно не проверено.

Preview Web V0 оставляет applied dataset прежним; Apply принимает карту
в памяти страницы; Cancel/reset восстанавливают исходное состояние. Экспорт
считает recipe заново из полного source, проверяет SHA256 и не использует
округлённую браузерную карту. RAW recalculation начинает новый recipe от source.
Эти гарантии относятся к трём доступным операциям, а не к описанным выше
legacy class mutations.

## 5. Усреднение, VD2 и объединение экспериментов

| Команда | Восстановленный алгоритм | Изменение результата / ограничение |
| --- | --- | --- |
| Average experiments | Longest delay axis; при равенстве остаётся первая. Точный Search delay в остальных; interpolation/union нет. Затем `remove-dev-pointsSD` по каждому wavelength | Новый Experiment, `-AVERAGED`, name дополнительно time string; λ от первого source; source RAW не объединяется |
| remove-dev-pointsSD | Для singleton возвращает значение. Иначе nonfinite helper Value=10, NI mean/sd, bounds `mu±sigma*sd` с множителями `0.9999/1.0001` или `±0.0001` при нуле; Range outlier removal → Mean | Один проход; NI sd/range edge contracts и NaN Search не квалифицированы; нельзя заменять MAD и называть эквивалентом |
| VD2_TRABS_Calc | `log10((BASE−BRUIT)/(ABS−BRUIT−CEREN))` | Новый Experiment. Роли выбираются по substring приоритетом ABS→BASE→BRUIT→CEREN; последний source роли перезаписывает предыдущий; missing role даёт zero map |
| merge_two_exp | Конкатенация λ и соответствующих OD wavelength rows; хранение sizes исходных сегментов | Новый Experiment_merged, `-MERGED`; delay axis от выбранного source; проверка равенства delay axes и overlap interpolation в helper не найдена |
| Aver merged | Пары λ в выбранном overlap при `abs(Δλ)<0.05`; mean двух OD rows, λ первой сохраняется | Независимая проверка segment membership не найдена; suffix с q при inclusive q, N+1 поиск и size bookkeeping требуют native edge cases |
| Move merged | Горизонтальные/вертикальные pixel branches, delete/reorder/padding | Не сводится к обычному сдвигу физической delay/λ axis; полная численная спецификация не готова |

Для Average/VD2/Merge восстанавливается создание нового объекта и DVR,
запись axes/OD/name/group, добавление в группу и выбор нового эксперимента.
Отсутствие объединённого исходного RAW означает, что «recalculate from RAW»
нельзя автоматически предлагать для такого derived result.

Existing Web VD2 `_calc_abs_base_noise` использует ABS/BASE/NOISE и не учитывает
CEREN; ненулевая CEREN меняет результат. Existing `build_od_stitch` проверяет
delays и интерполирует overlap: он имеет собственный контракт и не является
буквальным переносом ручных TRANCON merge-команд.

## 6. Представление и helpers без доказанного активного пути

`Norm graph.vi` нормирует выбранную отображаемую кривую на её max value
(`Divide uid=1164/2282`), меняет XY Graph Value и legend `_NORM_`.
`Shift X kinetics.vi` прибавляет shift к x-vector (`Add uid=3940/4626`),
оставляя y-vector и записывая XY Graph Value. В этих диаграммах отсутствует
запись Experiment OD/axes: это plot operations. Zero/negative max и nonfinite
normalization ещё не квалифицированы.

| Helper / зависимость | Что установлено | Активность |
| --- | --- | --- |
| `Clean exp.vi` | Существуют class wrapper и dependency `clean-expSD.vi` | Прямой caller в просмотренных main/client/data/experiment exports не найден; dynamic invocation не исключён |
| `-log bis_SD.vi` | `log10(1/Transmission)`, Divide `63`, Log `202`; generated numeric module есть | Вызов из `TRABS-calc.vi uid=251` найден; активный путь из главного клиента не установлен; в V0 recipe не подключён |
| `HIS_to_DAT_to_TRABS` | Отдельный workflow ABS/BASE/BRUIT/CERENKOV; умеет усреднять выбранные role maps | Direct main-client call не подтверждён; не смешивать с VD2_TRABS_Calc |
| `average_expSD`, `average_exp_simpleSD`, `averageSD`, старые event helpers | Наличие файлов/выгрузок | Не все являются активным численным путём Average experiments; primary chain приведена выше |
| SG / camera cleaning зависимости | Наличие `Savitzky-Golay Filter` внутри baseline и отдельных camera VI | Общая client smoothing/automatic cleaning команда не подтверждена |

## 7. Приоритеты частичного переноса

1. **Atomic cleaning result.** Для delete результат должен содержать OD,
   новую delay axis и исходные row indices. Current `apply_recipe` возвращает
   OD, сохраняя прежние axes; это конкретный препятствующий контракт.
   Approx требует явного имени legacy policy и записи последовательного порядка.
2. **Native baseline/nonfinite discrimination.** Для baseline проверить
   loop tunnel на короткой карте `3×2`; для Search проверить
   `[1,NaN,+Inf,−Inf]`. До этого baseline и NaN replacement остаются недоступными.
3. **Derived dataset lifecycle.** Average/VD2/Merge требуют parent IDs,
   axes validation, typed role assignment, counts и отсутствующего RAW status.
   Legacy name substrings/suffixes не заменяют provenance.
4. **Отдельные policies.** Разделить exact-delay legacy averaging и modern
   interpolation/MAD/stitch; отличия должны входить в recipe version.
5. **Presentation state.** Plot normalize/shift не меняют scientific source;
   их можно хранить отдельно от processing recipe.

Для обработки достаточно client data contract. Расширение серверного разбора
нужно только для producer sign, accepted-shot mask, WCM/repump provenance и
live payload. Tango transport и аппаратные команды в этой работе не запускались.

## 8. Связанные артефакты

- [Проверенные sources, hashes, UID и mutations](TRANCON_PROCESSING_INVENTORY_2026-10-05.csv)
- [Основной client анализ](TRANCON_CLIENT_ANALYSIS_2026-10-02.md)
- [Web V0 qualification](TRANCON_WEB_V0_INTEGRATION_2026-10-04.md)
- [Baseline types и candidate](TRANCON_BASELINE_ANALYSIS_2026-10-04.md)
- [Nonfinite dependency и candidate](TRANCON_NONFINITE_ANALYSIS_2026-10-03.md)
- [Cleaning candidate и caller orientation](TRANCON_CLEANING_ANALYSIS_2026-10-04.md)
- [Исторический source ledger](TRANCON_CLIENT_SOURCE_LEDGER_2026-10-02.csv)
- [Main event frames](TRANCON_CLIENT_EVENTS_2026-10-02.csv)

Квалификации 2026-10-04 цитируются как выполненные ранее проверки. Настоящий
инвентарь добавляет повторную проверку хешей и class/UI integration evidence;
runtime и frontend не изменялись.
