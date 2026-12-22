# BG_corrSD.vi: разбор Aver и граница переноса в Web V0

Дата: 2026-10-04. Источник: `C:\dev\TRANCON\dependecies\BG_corrSD.vi`.
SHA256: `fd598d757b70af95e25020ccb759d963e7dee0a35e887c51a4bc9ed027b73e39`.

## Результат

lvkit преобразовал ограниченную ветку `Aver` в исполняемый Python-кандидат.
Исправлено преобразование многомерного `Array Subset`: индексы и длины
каждой оси теперь передаются отдельными парами. Патч применён только
в отдельном fork конвертера; прежний численный пакет RAW/scale сохранён.

Полная baseline-коррекция не подключена к V0. Проводка и цепочка типов
указывают на вычитание одного scalar на строку карты, с возможным усечением
числа задержек. Это отличается от ранее описанного вычитания всего
среднего спектра. Визуальная проверка в родном LabVIEW не выполнена.

## Наблюдения по источнику

Вход `Data` — двумерный DBL-массив. При ориентации `[delay, wavelength]`
проводка до узла вычитания задаёт:

1. `Transpose 2D Array uid=257`: `[wavelength, delay]`.
2. `Equal? uid=1579` и `Case uid=1607`: при одинаковых границах
   увеличивается `lower pixel` на 1 (`Increment uid=1778`).
3. `Greater? uid=1030` и `Case uid=990`: сортировка границ.
4. `Subtract uid=598` и `Increment uid=692`: `n = max − min + 1`.
5. `Array Subset uid=43`: первая ось целиком; вторая — `min, n`.
6. `For Loop uid=77`: суммирование выбранных задержек отдельно для каждой
   wavelength и деление на запрошенное `n`. `nanmean` отсутствует.
7. `Case uid=1444`: `Aver=0` попадает в `Default`; `Savitzky-Golay=1`
   фильтрует полученный фон перед отдельным циклом вычитания.

Для допустимых целых границ внутри массива средний спектр имеет вид

\[
b_j = \frac{1}{n}\sum_{d=l}^{u} D_{d,j}.
\]

При одинаковых границах `p < N_delay−1` интервал становится `[p, p+1]`.
Кандидат отклоняет одинаковые границы на последнем pixel: там запрошенная
длина равна 2, хотя доступна одна точка. Native поведение края не квалифицировано.
Дробные, отрицательные и выходящие за пределы массива границы также отклоняются.

## Различие при вычитании

У `For Loop uid=2207` экспортированы следующие стороны туннелей:

| Назначение | Outer terminal | Inner terminal | Тип снаружи → внутри |
| --- | --- | --- | --- |
| Data | 2213 | 2216 | `[[DBL]] → [DBL]` |
| Corrected Data | 2219 | 2222 | `[[DBL]] ← [DBL]` |
| Background | 2380 | 2377 | `[DBL] → DBL` |

Для фона heap TypeID `69 → consolidated 239 → flat 86` задаёт Array DBL;
heap TypeID `70 → consolidated 240 → flat 15` задаёт scalar NumFloat64.
`TunnelType=01` присутствует. В то же время `innerObjFlags=16777216`
не содержит бит `0x400000`, применяемый lvkit для другого представления
индексации. Поэтому типы и исходное кодирование сохранены отдельно от
интерпретации режима конвертером.

lvkit трактует этот вход как индексируемый и генерирует

\[
R_{i,j}=D_{i,j}-b_i,\qquad
0\le i<\min(N_{delay},N_{wavelength}).
\]

Это наблюдение о сгенерированном кандидате, а не результат запуска native VI.
Возможны исходная ошибка VI или ошибка интерпретации туннеля. Скриншот
родной диаграммы и численный native запуск должны различить эти варианты.
Автоматически заменить scalar tunnel на передачу всего спектра означало бы
изменить источник без подтверждения.

Различающий пример:

```text
Data = [[1,10], [3,30], [9,90]], delay pixels 0..1
Mean background = [2,20]
Generated candidate = [[-1,8], [-17,10]]          # 2 delay rows
Spectrum subtraction = [[-1,-10], [1,10], [7,70]] # 3 delay rows
```

## Граница генерации

- Global read `uid=807`, terminal `814`, заменён явным входом `baseline_mode`.
  Адаптер всегда передаёт `Aver=0`.
- До codegen исключены 8 узлов внутри ветки SG, включая её вложенный цикл.
  Арифметические узлы и режимы туннелей Aver не изменены.
- Запись preview-графика в `globalVarSD` не воспроизводится в чистой функции.
  Служебные массивы построения графика могут остаться локальными вычислениями.
- Generated body изменён только в импорте локального runtime. Формула
  не переписана вручную. Runtime извлечён из fork через AST.
- Полный VI по-прежнему не преобразуется: исходный запуск `lvkit generate`
  остановился на `Terminal resolution needed for vilib VI 'Savitzky-Golay Filter.vi'.`
- Кандидат находится в `legacy/trancon_client/candidates/baseline`;
  основной пакет и Web backend его не импортируют.

## Проверки

- 12 compiler/candidate tests passed: отдельные оси subset, незаданные длины,
  отказ на неизвестной структуре терминалов, scalar subtraction, размеры карты,
  обратные и одинаковые границы, NaN/Inf, неизменность входных строк.
- 18 Web processing tests passed, 1 warning. Рецепт `baseline` отклоняется;
  он не может применить неквалифицированный кандидат к V0.
- В чистом checkout повторно применены основной overlay и новый патч.
  Три изменённых файла конвертера совпадают после нормализации CRLF/LF;
  повторно сгенерированный Python совпадает побайтно.
- SHA256 generated module:
  `85442c977f729de4b42bb91de03cb5aa12be8bbc3273e23e312a786f3b997c8c`.

Последняя native проверка 2026-10-04: Computer Use видит
`0_ACQ_ELYSE.vi Block Diagram *` как `window (disabled)`.
`BG_corrSD.vi` в доступных окнах отсутствует. Ранее восстановление активации
завершилось `failed to activate captured window`; правило Recovery навыка
Computer Use требует прекратить ввод после неудачной попытки восстановления.
Клавиши и клики в LabVIEW не отправлялись. Ни одно изображение ниже
не является native printscreen.

## Артефакты и воспроизведение

- [Generated Python](../../legacy/trancon_client/candidates/baseline/bg_corrsd.py)
- [Ограничивающий адаптер](../../legacy/trancon_client/candidates/baseline/__init__.py)
- [115 исходных соединений](TRANCON_BASELINE_WIRES_2026-10-04.csv)
- [Кодирование туннелей и TypeID chain](TRANCON_BASELINE_TUNNELS_2026-10-04.json)
- [Описание проекции Aver](TRANCON_BASELINE_PROJECTION_2026-10-04.json)
- [Provenance SHA256](TRANCON_BASELINE_PROVENANCE_2026-10-04.csv)
- [Incremental lvkit patch](../../tools/trancon_lvkit_baseline_2026-10-04.patch)

lvkit base commit: `d8058677e15c47094e725439bd72417fe9527754`.
Порядок патчей: `tools/trancon_lvkit_overlay.patch`, затем
`tools/trancon_lvkit_baseline_2026-10-04.patch`.

```powershell
& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/build_trancon_baseline_candidate.py --converter 'C:\dev\TRANCON-analysis\converter\replay-baseline-2026-10-04'
$env:PYTHONPATH='C:\dev\TRANCON-analysis\converter\replay-baseline-2026-10-04\src'
& 'C:\dev\TRANCON-analysis\.venv-lvkit\Scripts\python.exe' tools/analysis/test_trancon_baseline_candidate.py
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' -m pytest tests/web/test_trancon_v0_processing.py --deny-network -q
```

### Реконструкция проводки из VI через lvkit

Изображение показывает сохранённую ветку `Default`. Это реконструкция,
которая использует ту же интерпретацию туннелей, что и конвертер; она
не служит независимым подтверждением native поведения.

![lvkit reconstruction, not native LabVIEW screenshot](images/BG_CORRSD_LVKIT_2026-10-04.png)
