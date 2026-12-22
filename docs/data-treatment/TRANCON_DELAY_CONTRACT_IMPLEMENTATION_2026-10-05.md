# TRANCON → Web V0: контракт импортированных задержек

Дата: 2026-10-05. Этап: устранение первого разрыва из [карты переноса](C:/dev/pyconlyse/docs/data-treatment/TRANCON_WEB_MIGRATION_MAP_2026-10-05.md). Поведение импорта TRANCON установлено через lvkit/XML: первый столбец сохраняется в исходном порядке, включая повторяющиеся задержки. Основание — [lifecycle analysis](C:/dev/pyconlyse/docs/data-treatment/TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.md). Нативная квалификация VI остаётся незавершённой; данный этап проверяет собственный контракт Web через Python/React tests.

## 1. Проверенный результат

Ранее React отправлял `[0,2,9]` вместе с `point_count=3`, `scan_start_ps=0`, `delay_step_ps=2`; backend сбрасывал custom axis и строил `[0,2,4]`. Теперь полный такой payload проходит настоящий Flask `/config` и возвращает `[0,2,9]` в `state.delays` и `settings.delay_points_ps`. Нелинейный порядок, отрицательные задержки, дубликаты и нулевой шаг также проверены.

## 2. Правила конфигурации

| Вход | Результат |
|---|---|
| Непустой `delay_points_ps` | Авторитетная ось; scalar поля линейной сетки в том же payload не заменяют её |
| `delay_points_ps: null` или `[]` внутри объекта | Переход в generated mode |
| `point_count`, `scan_start_ps`, `delay_step_ps` без `delay_points_ps` | Переход в generated mode |
| Только pulses/real zero/hardware или пустой объект | Существующая custom axis сохраняется |
| Custom list с 2–400 конечными числами | Порядок и повторы сохраняются; metadata count/start/first step/span выводится из списка |
| Singleton, >400 points, bool/string/nonfinite внутри custom list | HTTP 400; список не обрезается |
| Дробный count или pulses | HTTP 400; скрытое округление до целого удалено |
| Malformed JSON либо JSON `null`, `false`, `0`, `[]`, строка | HTTP 400 JSON error; до configure не доходит |

2–400 — политика V0, а не доказанный лимит старого клиента. Для generated scalar count сохранён существующий clamp 2–400, для pulses — 1–200. Step может быть нулевым или отрицательным. `scan_span_ps` вычисляется из окончательной оси; отдельное scalar span не перестраивает custom axis.

Проверяется конечность generated points, первого шага, span и `delay + real_zero`. Configure создаёт и валидирует копию настроек до изменения hardware config, reset и записи настроек. Проверяется также численный диапазон существующей синтетической V0 preview formula; функция используется и валидатором, и самим preview. Например, `[-1e6,-999999]` раньше мог привести к `math.exp` overflow после частичного reset; теперь возвращается HTTP 400 с сохранением прежних settings, hardware config, axis и heatmap. Это численная проверка preview, не установление оптической калибровки.

Активный emulator writer отклоняет config до продвижения run. Обязательная аппаратная авторизация сохраняется в существующем маршруте; проверка JSON object выполняется до вызова конфигурации.

## 3. TXT и отображение ошибки

- Поддержаны обычные и экспоненциальные числа: `1e3`, `-1E-3`, `.5`, `5.`, decimal comma.
- В numeric table с пробелами/табуляцией берётся первый столбец. Ненумерические столбцы, подписи и header rows отвергаются; универсальный comma-separated CSV здесь не заявляется.
- Пустые строки и строки `# comment` пропускаются. Поддержаны BOM, CRLF, LF, CR.
- Ошибочный числовой токен, переполнение, недостаточное число строк и >400 rows отклоняют весь импорт до изменения UI settings. Прежняя фильтрация неверных строк и `.slice(0,400)` удалены.
- Проверки derived metadata, preview и delay offset согласованы с backend; обработчик передаёт текущий `settings.realZeroPs`.
- Ошибка хранится в отдельном `delayImportError`, отображается как alert и не стирается успешным `/state` polling. Успешный новый импорт очищает её.
- Sample-marker textarea имеет отдельный parser с прежним permissive поведением: пустой ввод, одна позиция и промежуточные строки сохраняют свой существующий контракт.

## 4. Код и доказательства

- [Чистый validator](C:/dev/pyconlyse/web/backend/pump_probe_v0_delays.py).
- [Controller и HTTP routes](C:/dev/pyconlyse/web/backend/pump_probe_v0_api.py).
- [TXT parser](C:/dev/pyconlyse/web/frontend/src/pump-probe-v0/shared.js).
- [Import handler и persistent error](C:/dev/pyconlyse/web/frontend/src/PumpProbeV0.js).
- [Sample parser callsite](C:/dev/pyconlyse/web/frontend/src/pump-probe-v0/components.js).
- [Python contracts](C:/dev/pyconlyse/tests/web/test_pump_probe_v0_delays.py) и [frontend contracts](C:/dev/pyconlyse/web/frontend/src/pump-probe-v0/delays.test.js).
- [SHA-256 снимок семи изменённых/новых исходников](C:/dev/pyconlyse/docs/data-treatment/TRANCON_DELAY_IMPLEMENTATION_SOURCES_2026-10-05.csv).

Оркестратор выполнил read-only review исходного контракта, реализации и исправлений. Выявленные проблемы с preview overflow, derived metadata overflow, JSON type coercion, sample parser reuse и transient error display устранены в указанных границах. Subagents не редактировали runtime и не запускали дополнительную численную квалификацию VI.

## 5. Проверка

```powershell
& 'C:/Users/elyse/miniconda3/envs/pyconlyse312/python.exe' -m pytest --deny-network -q tests/web/test_pump_probe_v0_delays.py tests/web/test_pump_probe_v0_api.py
```

Результат: **58 passed, 1 warning**. Проверяется также существующий emulator run с публикацией H5/DAT/manifest в temporary folder. Сетевые обращения запрещены test guard; device proxy в новых HTTP tests дополнительно отвергается.

Из `C:/dev/pyconlyse/web/frontend`:

```powershell
& 'C:/Users/elyse/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe' node_modules/react-scripts/bin/react-scripts.js test --watchAll=false --runInBand --runTestsByPath src/pump-probe-v0/delays.test.js src/pump-probe-v0/shared.test.js
```

Результат: **56 passed**, 2 suites. Проверяются import syntax, API payload, metadata/numeric limits, sample parser separation и существующие CSRF/hardware-request helpers.

Frontend production build завершён с exit code **0**. Итоговый JS bundle: `build/static/js/main.6ffdf345.js`, 1.56 MB gzip. Семь ESLint warnings относятся к прежним hook dependencies в `AndorSpectrographClient.js`, `CameraClient.js`, `DSNetioPDUClient.js`, `DSStandaMotorsClient.js`, `DeviceControl.js`; в файлах этого изменения предупреждений сборки нет. Также выведены Node `DEP0176` и сообщение об устаревшей Browserslist database. Проверка build не устанавливает обновление уже запущенного backend process.

## 6. Граница этапа и следующий контракт

Исправлена передача и проверка оси задержек в рабочем коде. Полный frozen ScanPlan, optical calibration, проверка физических targets вместо прежнего clamp, связывание разрешённого Tango plan с аппаратными действиями и run/dataset ownership требуют следующего этапа. Существующие `/config` effect и `/run` ещё обновляются независимо: этот этап не устанавливает подтверждённую версию плана запуска.

Следующий шаг — backend ScanPlan с неизменяемыми ordered delays/positions и явной calibration; start должен ссылаться на подтверждённый plan. Native screenshots нужны для отдельной квалификации legacy wiring и остальных VI операций.
