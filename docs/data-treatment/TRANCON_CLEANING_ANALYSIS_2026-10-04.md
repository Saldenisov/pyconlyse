# TRANCON client: Calc_clean → clean-kinetics-SD → CursorKinGraphMove

**Обн**овление 2026-10-09: [связанные циклы и native ledger](C:/dev/pyconlyse/docs/data-treatment/client-coverage-2026-10-09/README.md). **Све**рены 8 **ка**дров **про**водов 4 VI. Case `Default` **от**носится **к** `delete`, **сох**ранённый **вх**од `CleanMode=1` — `approx`; **вы**зывающий UI **за**даёт **ре**жим **про**водом. **Ни**же **сох**ранён **сн**имок 2026-10-04; **пре**жнее **на**значение **ве**тки `approx` **ка**к Case Default **ис**правлено **в** **но**вом **ре**естре. **Чис**ленный **нат**ивный **за**пуск **н**е **вы**полнялся.

Дата: 2026-10-04. Граница разбора — численное выделение и исправление
точек готовой OD-карты. Сервер и оборудование в расчёте не участвуют.

**Статус:** helper и численный участок caller преобразованы lvkit в отдельный
Python candidate. 20 новых тестов, 12 существующих проверок и 6 сравнений
с NumPy прошли. Нативные скриншоты проводки не получены; kinetic cleaning
ещё не подключена к Web V0.

## 1. Источники и доказательства

| VI | SHA256 | Проверенная роль |
| --- | --- | --- |
| `clean-kinetics-SD.vi` | `7a5e0eec379fa662b7d34a2b8ae4367fe9e0ddb979aad05a898e89bc685144db` | Маска, delete, approx |
| `Calc_clean.vi` | `11fce4bdea3d6c67a941687ba06ae2575c6ac15f1e9994fb1d6654ddb5007521` | Средняя кинетика выбранных столбцов |
| `CursorKinGraphMove.vi` | `5d1cf2a0a035f07407bf3905a24f12a4b42d0193d1972b7585df39e45a50f5ee` | Обратное транспонирование, preview/apply |
| `get_data_exp.vi` | `8761960884a220be26bccfdb43d7c29945249829232f61895d3780917bc79487` | Чтение сохранённой `[[SGL]]` через DVR |

Парсер сохранил 394 endpoint-связи: 190 helper, 71 Calc_clean,
105 CursorKinGraphMove, 28 getter. Эти числа включают связи между гранями
туннелей, восстановленные lvkit; это не число отдельных экранных проводов.
Паны, типы, defaults и цепочки heap → consolidated → flat для loop tunnels
записаны в [topology JSON](TRANCON_CLEANING_TOPOLOGY_2026-10-04.json).
Endpoint-связи сохранены в [CSV](TRANCON_CLEANING_WIRES_2026-10-04.csv).

У pylabview сохраняются предупреждения чтения VICD/VITS и отдельных link
sections. Экспорт типов, реконструкция схемы и Python тесты не устанавливают
полную нативную эквивалентность.

## 2. Представительская кинетика и маска

В численном контуре `D[i,j]` строка соответствует delay pixel, столбец —
wavelength pixel. `Calc_clean` получает SGL-карту; накопитель и выходная
кинетика имеют DBL precision. Для включительного интервала `[a,b]`:

```text
n = b − a + 1
K[i] = sum(D[i,j], j=a..b) / n
P = {i: p_min ≤ i ≤ p_max AND (K[i] < OD_min OR K[i] > OD_max)}
```

`Index Array uid=91`: первый индекс unwired, второй — `a + loop_i`;
выбирается целый столбец. Shift register суммирует столбцы, Divide
делит сумму на число выбранных wavelength pixels. Прежнее описание
«wavelength rows» уточнено в основном отчёте.

Helper строит список `P` в возрастающем порядке. У `Insert Into Array
uid=1583` index unwired, new element — текущий delay pixel. Старые
шаблонные названия терминалов могли создать ошибочное впечатление,
что добавляется default zero; проводка и специализированный обработчик
lvkit показывают добавление текущего индекса в конец.

Равенство границе OD не помечает точку. NaN не проходит ни `<`, ни `>`;
при конечных границах ±Inf помечаются. Маска вычисляется один раз по
исходной кинетике и применяется ко всем длинам волн.

## 3. Delete, approx и ориентация

В `delete` на шаге `k` удаляется строка `P[k] − k` и соответствующая
задержка. Вычитание `k` компенсирует предыдущие удаления. У 2D Delete From
Array второй индекс unwired; в этом источнике удаляется первая ось.

В `approx` для каждого wavelength последовательно обрабатываются `P`:

```text
i = 0:       value[i] = value[i+1]
i = N−1:     value[i] = value[i−1]
иначе:       value[i] = (value[i−1] + value[i+1]) / 2
```

Чтения используют текущее состояние shift register. Пример:
`[0,100,300,8]`, помечены `1,2` → `[0,150,79,8]`.
Замена второй точки по исходным соседям дала бы `54`.
Физические расстояния между задержками в формулу не входят.

Helper возвращает `[wavelength,delay]` в обоих режимах, включая случай
без помеченных точек. `CursorKinGraphMove uid=348` транспонирует результат
обратно перед Redraw graphs и apply-веткой. Поэтому адаптер эксперимента
возвращает `[delay,wavelength]`.

`Calc_clean` устанавливает новую ось задержек в Experiment уже при расчёте
кандидата. Cancel-ветка CursorKinGraphMove восстанавливает старую ось и
selected experiment; apply-ветка записывает карту, добавляет `-C`, сбрасывает
saved flag и обновляет представление. Python candidate сохраняет только
численный контур. Классовые записи и точность сохранения после apply
не воспроизводятся этим модулем.

## 4. Исправление lvkit и граница candidate

Исходный FP default `Clean mode = 1` означает `approx`. Ранее lvkit
генерировал `clean_mode=0`: enum хранится как `UnitUInt32`, а обработчик
scalar defaults распознавал `NumUInt*`. Новый обработчик читает сохранённое
целое default для `LVTypeKind.ENUM`; тело алгоритма не менялось.

Отдельная копия lvkit основана на commit
`d8058677e15c47094e725439bd72417fe9527754`. Последовательность патчей:

1. `tools/trancon_lvkit_overlay.patch` — предыдущие numeric nodes.
2. `tools/trancon_lvkit_baseline_2026-10-04.patch` — многомерный Array Subset.
3. `tools/trancon_lvkit_cleaning_2026-10-04.patch` — enum FP default.

Повторное применение всех трёх патчей в отдельном checkout
`C:\dev\TRANCON-analysis\converter\replay-cleaning-2026-10-04` воспроизвело
оба generated modules и runtime subset байтово. SHA256:

| Файл | SHA256 |
| --- | --- |
| `calc_clean_kinetics.py` | `6feb2473d9d3b1e6260e3f181368b07fd8c04a568e2c2f50418acf0f880bcf2e` |
| `clean_kinetics_sd.py` | `d32c20a53cda7b0eac4bc448a36922f3e1ebf25fe119a518d54c2859d3c585cf` |
| `_runtime.py` | `23a2b22f66773fe2a2fd4690973f3389c247d2341f64d9395be53760a5dd3bd7` |

У helper `Array Subset uid=43` все index/length unwired: нужна копия всего
2D массива. Патч предыдущего этапа сохраняет обе оси. Исходные TRANCON
и Acquisition/Supervision копии конвертера не изменены.

Файлы в `legacy/trancon_client/candidates/cleaning`:

- `clean_kinetics_sd.py`: полный численный helper, включая исходный default.
- `calc_clean_kinetics.py`: lvkit projection 12 исходных numeric/constant nodes.
  Чтение класса и UI заменено входными aliases, выход — Divide uid=140.
  Driver проверяет сохранение внутренних endpoint-связей участка.
- `_runtime.py`: необходимые функции lvkit, извлечённые через AST.
- `__init__.py`: проверка формы/границ и композиция с возвратным transpose.

`candidate(...)` принимает DBL-карту, готовую кинетику и delay axis;
возвращает буквальный helper result. `experiment_candidate(...)` вычисляет
кинетику и воспроизводит возвратный transpose caller. Для caller требуется
карта, уже представленная в SGL, без неявного округления входа. Audit явно
приводит архивный OD к SGL до вызова. Точность старого Experiment и новой
DBL-карты V0 поэтому не смешивается автоматически.

Проверяются прямоугольный непустой вход, длины kinetics/delay axis,
упорядоченные pixel intervals и конечные OD bounds. У caller требуется
минимум два wavelength columns: uid=151 определяет длину накопителя по
столбцу index 1. Этот край массива ещё не проверен нативно.
В буквальном helper singleton approx читает default zero для отсутствующего
следующего соседа; удаление всех строк возвращает пустую Python карту.
Нативная форма пустого 2D массива остаётся открытой.

## 5. Проверки и воспроизведение

| Проверка | Результат |
| --- | --- |
| Новые compiler/candidate tests | 17 passed |
| V0 release gate | 3 passed; capability отсутствует, recipes отклоняются |
| Существующие baseline/subset tests на новой копии | 12 passed |
| Три архивные карты × два режима | 6 сравнений; finite error `0.0 OD`; NaN/±Inf masks совпали |

Каждая архивная карта содержит `101×1024` OD values. Stress thresholds —
15-й и 85-й процентили средней кинетики wavelength pixels `100..199`,
после явного приведения SGL → DBL. Процентили нужны только для выбора
тестовых границ. Каждый файл содержит 30 помеченных задержек: delete
оставляет `71×1024`, approx сохраняет `101×1024`. Delay axes совпали
с NumPy, SHA256 исходных DAT не изменились.
[Archive audit CSV](TRANCON_CLEANING_AUDIT_2026-10-04.csv) содержит результаты.

```powershell
& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/build_trancon_cleaning_candidate.py --converter 'C:\dev\TRANCON-analysis\converter\replay-cleaning-2026-10-04'
$env:PYTHONPATH='C:\dev\TRANCON-analysis\converter\replay-cleaning-2026-10-04\src'
& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/test_trancon_cleaning_candidate.py
& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/test_trancon_baseline_candidate.py
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' -m pytest tests/web/test_trancon_cleaning_gate.py -q
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' tools/analysis/audit_trancon_cleaning.py 'C:\dev\DATA\water\12_TO-200ps-6-06 PM.dat' 'C:\dev\DATA\water\13_TO-200ps-6-13 PM.dat' 'C:\dev\DATA\water\14_TO-200ps-6-17 PM.dat' --output docs/data-treatment/TRANCON_CLEANING_AUDIT_2026-10-04.csv
```

## 6. Схемы и условие подключения V0

PNG/SVG восстановлены lvkit из сохранённого VI. Видимые case frames
выбраны для показа отбора, delete и внутреннего approx. Это **реконструкции
проводки, не printscreen нативного LabVIEW**.

![Calc_clean reconstruction](images/CALC_CLEAN_LVKIT_2026-10-04.png)

![Delete reconstruction](images/CLEAN_KINETICS_MODE0_LVKIT_2026-10-04.png)

![Approx reconstruction](images/CLEAN_KINETICS_MODE1_LVKIT_2026-10-04.png)

Computer Use снова прочитал `0_ACQ_ELYSE.vi Block Diagram *` как
`window (disabled)`. Предыдущее восстановление активации завершилось
`failed to activate captured window`. Правило Recovery навыка computer-use
требует остановить UI ввод после неудачного восстановления; текущий этап
не вводил команды в заблокированное окно. Причина блокировки не установлена.

Для подключения V0 остаётся сверить нативную проводку helper/caller,
прогнать различающий adjacent/edge пример и определить явную политику SGL
совместимости. Delete должен обновлять OD и delay axis одной операцией;
preview/cancel не должны менять исходный dataset. Это требует расширения
нынешнего recipe result, который возвращает OD без изменённых осей.

RAW после OD cleaning сохраняется; будущая RAW recalculation должна
начинать новый рецепт, как и текущие RAW operations. Пока код доступен
только в `candidates`; Web capability `kinetic_clean` отсутствует.
Полные hashes: [provenance CSV](TRANCON_CLEANING_PROVENANCE_2026-10-04.csv).
