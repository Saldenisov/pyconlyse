# TRANCON Client: lvkit → Python, 2026-10-03

## Результат и граница подтверждения

Четыре численных входа получены генерацией lvkit и сохранены в
`C:\dev\pyconlyse\legacy\trancon_client`. После генерации изменён только
импорт runtime. Формулы и тела циклов вручную не переписаны. Runtime извлечён
из модифицированной копии lvkit; лицензия сохранена в `LVKIT_LICENSE`.

Прошли 10 тестов с независимыми численными ожиданиями и 10 регрессионных тестов
конвертера. Патч повторно применён к чистой копии исходного commit; те же
10 тестов конвертера прошли там. Перерасчёт трёх архивных RAW/ZIP сравнен
с NumPy и соответствующими DAT. Это Python-проверки, без запуска исходных VI.

**Подтверждение нативными скриншотами VI не выполнено.** Computer Use вернул
`failed to activate captured window`. После повторного получения списка окон
и запуска установленного LabVIEW целевое окно осталось недоступным:
accessibility tree показывал disabled `0_ACQ_ELYSE.vi Front Panel *`,
а capture запрошенного LabVIEW возвращал изображение foreground Codex.
Эти изображения не использованы как доказательство диаграммы.
Навык `computer-use:computer-use` требует прекратить ввод при неустранённой
ошибке привязки окна; поэтому клики, ввод и закрытие VI не выполнялись.
Перечень ожидающих проверки диаграмм записан в
`TRANCON_NATIVE_CONFIRMATION_2026-10-03.csv`.

## Перенесённые численные входы

| VI | Python export | Подтверждённая область |
|---|---|---|
| `Raw_data_to_data.vi` | `raw_data(...).exp_data` | RAW → среднее OD по shot; непустой precalc имеет приоритет |
| `-log bis_SD.vi` | `log_transmission(...).output_logxlog1x` | `log10(1 / Transmission)` с отдельной обработкой IEEE значений |
| `ScaleUp_corrSD.vi` | `scale(...).data_corrected` | Поэлементное умножение 2D карты на скаляр |
| `Raw_BG_corrSD.vi` | `raw_background(...).data_corrected` | Дополнительные два detector background перед перерасчётом OD |

`Raw_BG_corrSD.vi` — отдельный численный helper. Активная операция клиента
`Classes\Control\Control-Client\Raw_BG_correction_.vi` включает получение
selected experiment и мутации состояния; её перенос этим helper не завершается.

Пример использования:

```python
from legacy.trancon_client import raw_data, raw_background, scale, log_transmission

od = raw_data(raw_data=raw_lists, trabs_precalc=[]).exp_data
with_extra_bg = raw_background(data_raw=raw_lists, raw_bg=[7, -3]).data_corrected
scaled = scale(scaleup=2.5, data=od).data_corrected
negative_log = log_transmission(transmission=[1.0, 0.25]).output_logxlog1x
```

Вход RAW: вложенные Python lists `[delay, channel, shot, wavelength]`, порядок
`BGI, BGII, IeI, IeII, I0I, I0II`. Квалификация ограничена прямоугольными
массивами, counts `0..65535` и промежуточными integer difference в пределах
I32. Для extra background проверены обычные I32 значения без переполнения.
SGL, complex, переполнение I32, произвольный polymorphic dispatch и сохранение
размерности пустого LabVIEW массива не подтверждены. Пакет возвращает lists
и NamedTuple; NumPy нужен только для проверок.

## Формула и политика shot slots

`Raw_data_to_data.vi` вычисляет отдельно для каждого shot:

```text
QI  = (I0I  - BGI)  / (IeI  - BGI)
QII = (I0II - BGII) / (IeII - BGII)
OD(delay, wavelength) = mean_shots(log10(QI / QII))
```

Для `raw_background` дополнительно вычитаются `raw_bg[0]` из числителя
и знаменателя QI, `raw_bg[1]` — из QII. При пустом списке helper использует
нулевые defaults Index Array. Раздельные loop accumulators сохраняют
OD отдельно от четырёх диагностических массивов difference.

Порядок деления сохранён: алгебраическое объединение дробей меняет NaN/Inf
при нулевых знаменателях. `abs`, `nanmean`, whole-shot rejection и удаление
нулевых slots внутри сгенерированного RAW helper отсутствуют.
Непустой `trabs_precalc` возвращается непосредственно, RAW не пересчитывается.

| Проверка трёх архивов | Все slots, как в RAW VI | Явно исключены полностью нулевые slots |
|---|---:|---:|
| Saved finite DAT pixels | 306987 | 306987 |
| Computed finite pixels | 304989 | 306987 |
| Различия классов finite/NaN/+Inf/−Inf против DAT | 2439 | 0 |
| Максимальная finite ошибка против DAT, OD | 5.00176122364554e-5 | 5.00176122364554e-5 |
| Максимальная finite ошибка против NumPy, OD | 1.1102230246251565e-16 | 1.1102230246251565e-16 |

Проверены `12_TO-200ps-6-06 PM.zip`, `13_TO-200ps-6-13 PM.zip`,
`14_TO-200ps-6-17 PM.zip` из `C:\dev\DATA\water`, каждый
`101 × 6 × 4 × 1024`. Полностью нулевых slots соответственно 5, 3, 6.
Допуск DAT `5.1e-5` соответствует сохранению OD с четырьмя знаками после
запятой. Исключение slots применяется только в проверочном driver и является
отдельной явной политикой. Agreement с DAT не доказывает, где именно старый
producer отбросил или дополнил slots. Исходные ZIP/DAT не изменялись.

Полные результаты и hashes:
`TRANCON_GENERATED_PAIR_AUDIT_2026-10-03.csv`.

## Изменения lvkit

Изолированная копия: `C:\dev\TRANCON-analysis\converter\lvkit`.
Основа lvkit `0.8.6`, commit
`d8058677e15c47094e725439bd72417fe9527754`.
Исходный общий checkout Acquisition/Supervision не изменён.

| Ошибка | Исправление |
|---|---|
| Index Array терял shot index и несколько channel outputs | Отдельная генерация `(output, N index terminals)` для каждого результата; unwired disabled axes сохраняются |
| I32 arrays → DBL Divide оставался обычным Python `/` | DBL output с допустимыми integer/DBL operands направлен в IEEE helper |
| Single-consumer expression обходил array rewrite | Array expression проходит elementwise conversion перед возможной оптимизацией |
| Пять auto-index output tunnels имели одно имя accumulator | Имена disambiguated и немедленно reserved в текущем scope |
| NI Mean (DBL) требовал отсутствующий external DLL graph | Строго ограниченное преобразование выбранного NI VI и connector signature; wired numeric error запрещён |
| Windows path с `\N` ломал wrapper docstring | String literal экранирован через `repr` |
| Неподгруженные polymorphic варианты возвращали `None` | Такие варианты исключены из dispatch и явно вызывают `NotImplementedError` |

Index Array проверен для отдельных channel/shot indices, disabled leading
axis, implicit 1D increments и scalar default. Неясный implicit multidimensional
layout вызывает ошибку генерации. Базовые правила documented в
[NI Index Array](https://www.ni.com/docs/en-US/bundle/labview-api-ref/page/functions/index-array.html).

Mean mapping распознаёт именно
`<vilib>/analysis/baseanly.llb/Mean (DBL).vi`, не локальный одноимённый VI.
Проверены DBL array input, DBL output, I32 unwired numeric error.
Empty numeric input → NaN соответствует
[NI Mean (DBL)](https://www.ni.com/docs/en-US/bundle/labview-api-ref/page/vi-lib/analysis/baseanly-llb/mean-dbl-vi.html).
Полный numeric error/status contract NI не переносился.

## Воспроизведение

`tools\trancon_lvkit_overlay.patch` содержит полный overlay относительно
указанного upstream commit, включая прежний зафиксированный numeric baseline.
Применять его к чистому commit; отдельно добавлять
`acq_numeric_lvkit_overlay.patch` к нему не требуется.
Проверено применение к `C:\dev\TRANCON-analysis\converter\replay-check`.

```powershell
$env:PYTHONPATH='C:\dev\TRANCON-analysis\converter\lvkit\src'
& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/test_trancon_lvkit_converter.py

& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/build_trancon_client_numeric.py --converter 'C:\dev\TRANCON-analysis\converter\lvkit' --python 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' --work 'C:\dev\TRANCON-analysis\generated\2026-10-03\packaged'

& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' tools/analysis/verify_trancon_generated_numeric.py --zip 'C:\dev\DATA\water\12_TO-200ps-6-06 PM.zip' --zip 'C:\dev\DATA\water\13_TO-200ps-6-13 PM.zip' --zip 'C:\dev\DATA\water\14_TO-200ps-6-17 PM.zip'
```

Команды запускаются из `C:\dev\pyconlyse`.
Build проверяет семь source VI hashes и base commit. Manifest
`TRANCON_LVKIT_PROVENANCE_2026-10-03.csv` фиксирует source, converter Python
files, patches, generated originals, packaged files и проверочные drivers.
Для каждого сгенерированного файла сохранены hash оригинала CLI и hash
версии с адаптированным runtime import. Python численные проверки:
`3.12.14`, NumPy `1.26.4`; генерация и compiler gates: Python `3.13`.

## Что ещё требует восстановления

- Нативная сверка пяти diagram regions из screenshot ledger и запуск
  различающих vectors в исходном LabVIEW.
- `Nan_Inf_replaced.vi`: генерация остановилась на unresolved
  `Search Array__ogtk.vi`; OpenG исходник отсутствует в проверенных TRANCON
  и установленной `vi.lib`. Последующий анализ получил отдельный candidate
  с фиксированным публичным историческим OpenG source. В candidate NaN
  сохраняется; установленная dependency и нативный cleanup не подтверждены.
  См. [TRANCON_NONFINITE_ANALYSIS_2026-10-03.md](TRANCON_NONFINITE_ANALYSIS_2026-10-03.md).
- `Raw_BG_correction_.vi`: unresolved `Get sel exp.vi` в class/UI context.
  Численный helper отделён, lifecycle selected experiment ещё не перенесён.
- Полный wrapper dispatch, NI SG, kinetic editing, average/merge boundaries
  и взаимодействие с существующим web preview/apply state.

Пакет пока используется для offline анализа. Web операции и Tango adapters
не подключались к нему. Полная совместимость клиента не заявляется;
следующий обязательный gate — реальные скриншоты исходных диаграмм.
