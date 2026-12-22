# TRANCON Client: координация разбора поведения

**Обн**овление 2026-10-09: [шесть связанных циклов](C:/dev/pyconlyse/docs/data-treatment/client-coverage-2026-10-09/README.md), **ре**естр **до**ступных **исх**одников **и** **огр**аничений. **Исо**лированный LVKit **ис**правлен **п**о **нат**ивным **ве**ткам Case Default; **исх**одные VI **н**е **мен**ялись. **Ис**торический **ста**тус **ни**же **сох**ранён.

Дата: 2026-10-05. Источник: `C:\dev\TRANCON`. Цель — восстановить поведение клиента для частичного переноса в Pyconlyse Web V0: потоки данных, жизненный цикл эксперимента, ось задержек и обработку измерений.

## Область и распределение

| Ветка | Ответственность | Выход |
| --- | --- | --- |
| Dataflow | Очереди, события, передача строк, память экспериментов, RAW/OD и представление | `TRANCON_CLIENT_DATAFLOW_2026-10-05.md` |
| Lifecycle | Подготовка, start/stop/error, запрос–ответ, создание и применение задержек | `TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.md` |
| Processing | Очистка, коррекции, объединение, preview/apply/cancel, точность и ограничения | `TRANCON_PROCESSING_INVENTORY_2026-10-05.md` |
| Orchestrator | Согласование выводов и причинная модель поведения | `TRANCON_CLIENT_BEHAVIOR_2026-10-05.md` |
| Основная задача | Проверка доступности LabVIEW и соответствия нынешней Web V0 | Отдельная карта переноса и статус native-проверки |

Все аналитические ветки читают исходные VI и сохранённые lvkit-выгрузки. Конвертер, исходные VI, исторические provenance-файлы и runtime веб-приложения не изменяются. Аппаратные команды и выполнение эксперимента в эту работу не входят.

## Доказательная граница

- Прямой статический вывод должен содержать исходный VI, UID/терминал/ветку и направление провода. При новой проверке фиксируется SHA256.
- Подписи портов проверяются по индексам и типам; описательная подпись не исправляет противоположную проводку.
- Восстановленные PNG lvkit не считаются скриншотами LabVIEW. Нативное подтверждение проверяет основная задача.
- Численная квалификация предыдущих RAW/OD, scale и cleaning этапов используется как существующее свидетельство. Повторная широкая генерация и повторный прогон этих функций не требуются.

## Сохранившиеся ограничения

1. У `BG_corrSD.vi` экспорт фона показывает индексируемый scalar tunnel; результат может усекать delay axis. Стандартное вычитание целого спектра из каждой строки не установлено.
2. Для NaN-search отсутствует установленный исходный OpenG helper. Публичная замена даёт сохранение NaN; это не устанавливает поведение отсутствующей зависимости.
3. Cleaning использует один список задержек, строгие OD bounds, включительный pixel interval и последовательное изменение соседей. Helper/caller имеют разные ориентации карты.
4. Старый Experiment хранит карту в SGL; численный контур cleaning и V0-карта используют DBL. Неявное смешение точности не является совместимостью.
5. Live TRABS и RAW recalculation имеют отдельное происхождение. RAW использует среднее логарифмов отдельных shot и исходный порядок каналов.

## Состояние

| Ветка | Состояние |
| --- | --- |
| Dataflow | Готовы report и evidence CSV: 2883 записей, 34 sources/exports; 28 source hashes совпали с историческим ledger, 6 новых источников; 0 несовпадений |
| Lifecycle | Готовы report и CSV: 24 источника, 46 source/export hashes проверены; 22 source и 22 export hashes совпали с историческим ledger, 2 новых source-only; 0 несовпадений |
| Processing | Готовы report и CSV: 36 evidence rows, 33 VI; source/export hash mismatches=0; 8 ссылок проверены |
| Web migration map | Получена и прочитана: `TRANCON_WEB_MIGRATION_MAP_2026-10-05.md`; snapshot CSV содержит 9 sources: 8 Web файлов и cleaning caller candidate |
| Нативные скриншоты LabVIEW | Проверено 2026-10-05: `0_ACQ_ELYSE.vi Block Diagram *` возвращает `window (disabled)`; ввод не выполнялся; подтверждение ожидается |
| Согласованный итог | Готов `TRANCON_CLIENT_BEHAVIOR_2026-10-05.md`; три ветки интегрированы с Web map |

Объединение трёх branch CSV содержит 80 уникальных source paths. Hash conflicts между ветками: 0. Это покрытие выбранных источников, а не утверждение ручной проверки всех 1422 VI проекта. Новые numerical tests и native executions в этом этапе не выполнялись.

## Согласованные выводы

- Измеряемый и выбранный эксперименты представлены разными индексами группы; чтение использует текущую группу. Независимое закрепление acquisition за неизменяемым объектом и блокировка смены группы не установлены.
- В client receive-path ответ перемещения вызывает запрос детектора при активном Start Meas до декодирования motion payload. Подтверждённого successful-motion gate в этом участке не найдено. Producer error также разбирается после изменения данных.
- `Form time_delays.vi` содержит линейный генератор. Импорт готовой оси сохраняет её порядок; источник logarithmic mode в этом helper не найден.
- Обработчики имеют разные границы записи: NaNCorrect и Cut merged изменяют данные непосредственно; ScaleUp merged изменяет график; Fix merge фиксирует результат. Все операции нельзя описывать одной legacy preview/apply схемой.
- Основная задача нашла конкретный разрыв нынешней Web V0: imported/custom delay axis сохраняет порядок внутри backend, но configure с параметрами линейной оси очищает custom axis; frontend отправляет эти параметры вместе. `[0,2,9]` статически превращается в `[0,2,4]`; на действующем контроллере пример не запускался.
- OD Insert(k), RAW append и WCM writes выполняются отдельно. Совпадение их позиции зависит от последовательного получения каждой точки один раз; correlation/idempotence/atomic commit не установлены.

## Итоговые артефакты

- [Согласованная модель поведения](TRANCON_CLIENT_BEHAVIOR_2026-10-05.md)
- [Dataflow](TRANCON_CLIENT_DATAFLOW_2026-10-05.md) · [2883 evidence records](TRANCON_CLIENT_DATAFLOW_EVIDENCE_2026-10-05.csv)
- [Lifecycle и delays](TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.md) · [Source/export ledger](TRANCON_EXPERIMENT_LIFECYCLE_2026-10-05.csv)
- [Processing inventory](TRANCON_PROCESSING_INVENTORY_2026-10-05.md) · [Operations evidence](TRANCON_PROCESSING_INVENTORY_2026-10-05.csv)
- [Карта переноса в существующую Web V0](TRANCON_WEB_MIGRATION_MAP_2026-10-05.md) · [9 sources: 8 Web файлов и cleaning caller candidate](TRANCON_WEB_MIGRATION_SOURCES_2026-10-05.csv)

Следующая реализация начинается с однозначного delay config и frozen ScanPlan, затем run ownership/correlation/motion validation, затем result с согласованными изменяемыми осями и отдельная qualification очистки. Нативная сверка проводов сохраняется как незавершённая часть квалификации VI.

## Продолжение: контракт delays реализован

После аналитического снимка исправлены explicit-axis priority, TXT parsing, numeric/type validation и сохранение состояния при отказе. Оркестратор выполнил read-only review; основная задача внесла код и проверки. Результат: 58 Python tests с network guard, 56 frontend tests; production build завершён с exit code 0. [Отчёт реализации](C:/dev/pyconlyse/docs/data-treatment/TRANCON_DELAY_CONTRACT_IMPLEMENTATION_2026-10-05.md). Полный frozen ScanPlan, calibration и run binding остаются следующими этапами; источник старых VI и native status этим не изменены.
