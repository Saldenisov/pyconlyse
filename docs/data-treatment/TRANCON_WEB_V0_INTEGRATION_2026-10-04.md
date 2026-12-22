# TRANCON Client → Pyconlyse Web V0: численная интеграция

## Результат и границы

В V0 подключены три численные операции из ранее полученного lvkit Python:
`Raw_data_to_data.vi`, `Raw_BG_corrSD.vi`, `ScaleUp_corrSD.vi`. Чтение RAW
сохраняет импульсы; OD вычисляется перед усреднением. Интерфейс поддерживает
preview/apply/cancel/reset и скачивание отдельного DAT с рецептом.

Это перенос численных helper и границы принятия коррекции. Полные class/UI
операции старого клиента, baseline/SG, kinetic delete/approx, объединение
экспериментов и аппаратный TRANCON server остаются за пределами этой интеграции.
`Nan_Inf_replaced.vi` candidate не подключён: точная установленная OpenG
зависимость и поведение NaN пока не подтверждены.

Нативные LabVIEW скриншоты не получены. 2026-10-04 обнаружено новое окно
`0_ACQ_ELYSE.vi Block Diagram *`, но захват вновь вернул foreground Codex,
а одно повторное привязывание завершилось `failed to activate captured window`.
После этого ввод в LabVIEW прекращён согласно навыку Computer Use.
Скриншот ниже показывает работающий Web V0; он не является доказательством
нативной эквивалентности VI.

## 1. Наблюдение → численное правило

Прежний emulator writer вычислял логарифм отношения средних интенсивностей.
TRANCON Client вычисляет логарифм для каждого импульса, затем усредняет OD:

```text
QI  = (I0I  - BGI)  / (IeI  - BGI)
QII = (I0II - BGII) / (IeII - BGII)
OD(delay,wavelength) = mean_shots(log10(QI / QII))
```

Порядок делений сохранён. На различающем векторе отношения 1 и 4 результат
равен `log10(4)/2 = 0.3010299956639812`; логарифм среднего даёт
`log10(2.5) = 0.3979400086720376`. Разность составляет `0.0969100130080564 OD`.
Поэтому средние спектры сохранены как отдельный продукт отображения,
а новый streaming writer накапливает сумму импульсных OD.

## 2. Две схемы RAW

| Схема | Порядок групп | Фон |
| --- | --- | --- |
| `trancon-detectors-v1` | `BGI, BGII, IeI, IeII, I0I, I0II` | Два детектора; каждый фон общий для его двух pulse states |
| `v0-pulse-states-v1` | `BG1, Ir1, Is1, BG2, Ir2, Is2` | OFF/ON; каждый фон общий для signal/reference своего state |

Современный ZIP RAW читается как `[delay, group, shot, wavelength]` с шестью
последовательными группами на диске. Прежние имена `Ir1, Is1` не используются
для интерпретации оригинального TRANCON архива. Число импульсов может отличаться
между delay blocks. Неполный block, несовпадающая длина спектров и counts вне
целочисленного диапазона `0..65535` отвергаются.

Для существующего V0 emulator сохранено его физическое соглашение OFF/ON:

```text
mean_shots(log10(((Is1-BG1)/(Ir1-BG1)) / ((Is2-BG2)/(Ir2-BG2))))
```

Это отдельная схема каналов; она не объявлена перестановкой оригинального
TRANCON detector RAW. Detector background correction для неё не предлагается.
Новые HDF5 содержат `metadata/raw_layout`, `metadata/od_algorithm` и DBL `od`.

HDF5 loader читает только `frame_counts` действительно приобретённых импульсов,
без использования NaN padding. Обычная загрузка сохраняет stored/precalculated
OD, включая старые файлы, рассчитанные по mean spectra. Перерасчёт выбирается
явно. Неизвестные или переставленные HDF5 группы разрешают просмотр stored OD
и scaling; RAW reconstruction блокируется.

## 3. Коррекции и состояние

| Операция | Вход и действие |
| --- | --- |
| `raw_od` | Исходные RAW; подписанное отношение; mean per-shot logs |
| `raw_background` | Исходные TRANCON RAW; две целочисленные поправки фона вычитаются из числителя и знаменателя до ratio/log |
| `scale` | Текущая OD карта × finite scalar через lvkit `ScaleUp_corrSD.vi` |

`raw_background` квалифицирован для двух offsets `-65535..65535`, counts
`0..65535`, прямоугольных спектров и DBL арифметики. I32 overflow, complex,
альтернативные polymorphic instances и ошибки NI на проводах не моделируются.

Путь интерфейса: **Files → двойной клик ZIP/H5/DAT → Corrections**.

- Preview показывает результат и оставляет applied dataset прежним.
- Cancel, смена параметра или закрытие окна снимают preview.
- Apply заменяет OD в памяти страницы; RAW и файлы acquisition не изменяются.
- Scale дописывается к applied recipe. RAW recalculation начинает новый рецепт
  от исходных импульсов; предыдущие scale steps в него не включаются.
- Reset to source возвращает исходную загруженную карту и пустой recipe.
- Поздний ответ после закрытия окна игнорируется; запрос отменяется.
- Download DAT повторяет applied recipe из полного исходного файла;
  округлённая карта браузера не используется для экспорта.
- Download recipe сохраняет путь, SHA-256 источника, схему RAW, алгоритм OD
  и упорядоченные параметры операций.

`POST /api/pump-probe-v0/data/treat` повторно читает разрешённый data path
и проверяет SHA-256 источника. Изменение файла требует reload. Запрос не хранит
глобальное состояние эксперимента и не вызывает Tango. Существующая mutation
authentication/CSRF и проверка data root распространяются на новый endpoint.

## 4. Zero slots и nonfinite

По умолчанию каждый хранимый RAW slot участвует в расчёте. NaN, +Inf и -Inf
сохраняются внутренне и в DAT. Для Plotly они представлены разрывами `null`,
а количества трёх классов показаны отдельно. Автоматические absolute ratio,
`nanmean`, whole-shot rejection, clipping и replacement не применяются.

Политика `drop_whole_zero` явно исключает импульс только при нулевых значениях
всех wavelength pixels всех шести групп. Число исключений сообщается для каждого
delay. Это отдельная обработка padding старых архивов, а не новая семантика VI.

## 5. Проверки

| Проверка | Результат |
| --- | --- |
| Python integration/API и существующие V0 tests | 22 passed |
| React corrections и V0 shared request tests | 37 passed |
| Ранее generated lvkit numerical suite | 10 passed |
| Исходный lvkit provenance manifest | 355 записей, 0 несовпадений SHA-256 |
| Web load/treat/DAT export на 3 ZIP/DAT парах | Все 15 HTTP запросов load/treat/export успешны; 6 policy rows |
| Обычная production build | Exit 0; существующие warnings React hooks в 5 device components |
| Строгая build с `CI=true` | Exit 1 из-за тех же существующих warnings; новых предупреждений V0 нет |
| Browser: ZIP load, scale preview/cancel, RAW zero policy, apply | Пройдено на реальном архиве |
| Browser: ожидание download event | Таймаут; окно вернулось в idle без ошибки. DAT transport/числа проверены API и React tests |
| Нативный LabVIEW diagram | Не подтверждён; ошибка захвата окна |

Три пары: `12_TO-200ps-6-06 PM`, `13_TO-200ps-6-13 PM`,
`14_TO-200ps-6-17 PM`; каждая содержит `101×6×4×1024` RAW values.
Расчёт через Web endpoint и DAT download расходится с независимым NumPy oracle
не более чем на `1.1102230246251565e-16 OD`; классы nonfinite совпадают.

При retain всех slots сохранённые DAT имеют 2439 отличий класса pixel суммарно:
786, 484, 1169 по архивам. После явного исключения полностью нулевых slots
(5, 3, 6; всего 14) классы совпадают с DAT, а максимальное finite расхождение
составляет `5.00176122364554e-5 OD`, в пределах допуска четырёх десятичных знаков
`5.1e-5 OD`. Это проверка Python и архивов, без исполнения LabVIEW.

Полная таблица:
[TRANCON_WEB_V0_AUDIT_2026-10-04.csv](TRANCON_WEB_V0_AUDIT_2026-10-04.csv).
Source fingerprints предыдущей генерации:
[TRANCON_LVKIT_PROVENANCE_2026-10-03.csv](TRANCON_LVKIT_PROVENANCE_2026-10-03.csv).

![Web V0: applied RAW correction](images/TRANCON_WEB_V0_CORRECTIONS_2026-10-04.jpg)

### Воспроизведение

```powershell
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' -m pytest tests/web/test_trancon_v0_processing.py tests/web/test_pump_probe_v0_api.py --deny-network -q

cd web/frontend
$env:CI='true'
& 'C:\Users\elyse\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe' node_modules/react-scripts/bin/react-scripts.js test --watchAll=false --runInBand --runTestsByPath src/pump-probe-v0/TreatmentPanel.test.js src/pump-probe-v0/shared.test.js
```

```powershell
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' tools/analysis/audit_trancon_web_v0.py 'C:\dev\DATA\water\12_TO-200ps-6-06 PM.zip' 'C:\dev\DATA\water\13_TO-200ps-6-13 PM.zip' 'C:\dev\DATA\water\14_TO-200ps-6-17 PM.zip' --output docs/data-treatment/TRANCON_WEB_V0_AUDIT_2026-10-04.csv
```
