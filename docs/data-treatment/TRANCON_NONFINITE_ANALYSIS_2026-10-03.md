# Nan_Inf_replaced.vi: провода, OpenG и кандидат Python

## Статус

Разобран следующий чистый helper клиента:
`C:\dev\TRANCON\dependecies\Nan_Inf_replaced.vi`.
SHA-256: `7e0fdc6eae10a1ad974d22d0324eadd1144e09043f497f280a60a5d301c206ef`.
Сохранены 45 связей между terminal UID, текст lvnet и две PNG/SVG диаграммы.
Все эти диаграммы восстановлены lvkit из файлов VI.

**Нативные скриншоты LabVIEW пока не получены.** Повторная попытка Computer Use
вернула `failed to activate captured window`. Свежая привязка также не помогла:
tree показывал disabled `0_ACQ_ELYSE.vi Front Panel *`, capture — окно Codex.
Навык computer-use требует прекратить ввод после неудачного восстановления
привязки. Такие изображения не считаются снимками исходных проводов.

## Диаграмма исходного helper

![Nan_Inf_replaced.vi — реконструкция lvkit](images/TRANCON_NAN_INF_REPLACED_LVKIT_2026-10-03.png)

Это изображение показывает расположение узлов и соединения, прочитанные
из сохранённого VI. Подтверждение расположения и иконок нативным окном
LabVIEW не выполнено. Полные endpoint UID:
`TRANCON_NONFINITE_WIRES_2026-10-03.csv`; структура:
`TRANCON_NAN_INF_REPLACED_2026-10-03.lvnet`.

| Ветка | Search UID | Константа | For loop UID | Replace UID | Новое значение |
|---|---:|---|---:|---:|---|
| NaN | 43 | NaN | 204 | 985 | Value |
| Положительная бесконечность | 99 | +Inf | 933 | 1136 | Value |
| Отрицательная бесконечность | 132 | −Inf | 959 | 1432 | −Value, Multiply UID 924 |

Connector pane: вход `IN with Inf and NaN` — 1D DBL array, вход `Value` — DBL
со сохранённым default `2.0`, выход `Out with NaN and Inf replaced` — 1D DBL.

Все три Search получают исходный массив, а не результат предыдущей замены.
Массивные outputs индексов поступают в auto-index входы For loops.
Shift registers проводят массив через циклы последовательно
`204 → 933 → 959`. Каждый Replace меняет отдельный element по найденному
индексу. При отсутствии индексов соответствующий For loop делает ноль
итераций и возвращает его initialized shift register.
Длина массива и порядок остальных элементов сохраняются. Маска изменений
или provenance результата отдельным выходом не выдаётся.

## Почему контракт NaN остаётся открытым

Наличие NaN constant и replacement branch подтверждено проводами. Ранее
записанное утверждение «NaN заменяется на Value» было сильнее этих данных:
оно требует знать, какие индексы вернёт отсутствующий OpenG helper.

Call sites указывают selected instance
`Search 1D Array (DBL)__ogtk.vi` по пути
`<userlib>/_OpenG.lib/array/array.llb/Search 1D Array (DBL)__ogtk.vi`.
Исходный установленный binary отсутствует в проверенных локальных источниках.
Без него обычная генерация заканчивается terminal-resolution error.

Для анализа использован публичный исторический исходник
[OpenG Search 1D Array (DBL), commit c6f61a9](https://github.com/vipm-io/OpenG-Array-Library/blob/c6f61a9350216cca8075158840aa8c819af3c1dd/source/library/Search%20Array/Search%201D%20Array%20%28DBL%29.vi).
Дата commit: 2010-12-19. Hash binary:
`e2cdcac50197d1a86873d04fe58c205d098a000076e19620e3b5b73affe947a9`.
Это явно подставленная зависимость; тождественность реальной установленной
версии TRANCON не доказана. Для разрешения имён созданы две byte-identical
копии с packaged `__ogtk` именами только в каталоге анализа.

![OpenG DBL search — реконструкция исторического исходника](images/TRANCON_OPENG_SEARCH_DBL_LVKIT_2026-10-03.png)

Исторический OpenG VI повторяет NI Search 1D Array с растущим Start Index,
добавляет найденный индекс в accumulator и заканчивает поиск при `−1`.
На изображении открыт default case; frame `−1` пропускает accumulator.
В этом helper нет отдельной проверки `isnan`.

Сгенерированный lvkit search использует обычное Python `==`; поиск NaN
возвращает пустой список. NI также документирует неравенство NaN самому себе
для [Equal?](https://www.ni.com/docs/en-US/bundle/labview-api-ref/page/functions/equal.html).
Однако этого достаточно только для гипотезы о поведении исходного клиента:
документация [NI Search 1D Array](https://www.ni.com/docs/en-US/bundle/labview-api-ref/page/functions/search-1d-array.html)
не устанавливает отдельный NaN contract, а установленный OpenG binary
ещё не найден и нативный пробный запуск не выполнен.

Различающий пример при `Value=2`:

```text
input:                          [1, NaN, +Inf, −Inf]
Python candidate with OpenG:     [1, NaN,    2,   −2]
alternative intended cleanup:   [1,   2,    2,   −2]
```

Нативный запуск этого вектора и просмотр реально используемого Search helper
разделят эти варианты. Замена NaN через `isnan` в новой web операции может
быть разумной явной политикой, но пока не является подтверждённым legacy
поведением.

## Кандидат Python и исправление lvkit

Кандидат сохранён в `legacy\trancon_client\candidates\nan_inf_replaced`.
Он не включён в публичные exports четырёх ранее проверенных numeric helper.
Три Python VI modules получены непосредственно lvkit, без правки формул
и тел циклов. OpenG BSD license сохранена в `OPENG_LICENSE`.

Обнаружена ошибка converter: NaN/Inf constants печатались как свободные
имена `nan`, `inf`, `-inf`, вызывающие `NameError`. В изолированной копии
`C:\dev\TRANCON-analysis\converter\lvkit-nonfinite` исправлен scalar numeric
formatter: выводит `float('nan')`, `float('inf')`, `float('-inf')`.
Numeric decimal и hex constants, decoded float и signed zero проверены;
String constant `nan` остаётся строкой. NaN payload bits не сохраняются.

Патч `tools\trancon_lvkit_nonfinite_2026-10-03.patch` применяется после
`tools\trancon_lvkit_overlay.patch` к lvkit base
`d8058677e15c47094e725439bd72417fe9527754`. Он повторно применён к replay copy;
три compiler regression tests прошли. Предыдущая numeric копия lvkit и её
зафиксированные hashes сохранены.

Проверки кандидата: **8 passed**. Проверены adjacent nonfinite elements,
default `2.0`, empty/single element arrays, отрицательный Value, signed zero,
нефинитный Value, original-input search indices и отсутствие мутации входа.
Случайный массив содержит 1001 element; маски сравнены с независимой NumPy
replacement operation, которая сохраняет NaN. Эти тесты подтверждают
кандидат с указанной подстановкой, без выполнения LabVIEW.

## Воспроизведение

Из `C:\dev\pyconlyse`:

```powershell
$env:PYTHONPATH='C:\dev\TRANCON-analysis\converter\lvkit-nonfinite\src'
& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/test_trancon_lvkit_nonfinite.py
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' tools/analysis/verify_trancon_nonfinite_candidate.py
```

Полная повторная генерация и растеризация:

```powershell
& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/build_trancon_nonfinite_candidate.py --converter 'C:\dev\TRANCON-analysis\converter\lvkit-nonfinite' --python 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' --work 'C:\dev\TRANCON-analysis\nonfinite-2026-10-03' --node 'C:\Users\elyse\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\bin\node.exe' --node-packages 'C:\Users\elyse\.cache\codex-runtimes\codex-primary-runtime\dependencies\node\node_modules'
```

Driver читает фиксированный исторический commit из клонированного публичного
репозитория `C:\dev\TRANCON-analysis\dependencies\OpenG-Array-Library`,
проверяет hash dependency, записывает original-source endpoints и генерирует
кандидат. PNG получены растеризацией SVG через bundled sharp.
`TRANCON_NONFINITE_PROVENANCE_2026-10-03.csv` содержит hashes исходного VI,
подстановок, неизменённых Python outputs, диаграмм, patches и drivers;
во всех records native screenshot verification равна False.
