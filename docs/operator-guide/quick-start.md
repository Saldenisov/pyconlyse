# Pyconlyse Web · Карточки оператора

## Подготовить VD2

1. **Prepare Experiment → VD2 → Prepare VD2**.
2. Выберите **Standard preparation** и нажмите **Prepare VD2** в окне выбора.
3. Дождитесь результата → **Open VD2 controls**.

![Окно выбора профиля подготовки VD2](images/vd2-prepare-choice.jpg)

## Записать образец VD2

1. **Acquisition → Everest folder → Sample name → Frames / HIS**.
2. Проверьте **Noise Source** → **Do Measurement**. Следуйте запросам на экране.
3. Дождитесь сохранения → **Project Manifest**.

![Поля проекта и кнопки съёмки VD2](images/vd2-acquisition.jpg)

## Запустить скан V0

1. **Prepare Experiment → V0 → Prepare V0**. Дождитесь готовности.
2. **Pump-Probe V0 → Acquisition → tango** для реального измерения.
3. **Sample name → Folder → Scan settings → Start**. В ходе записи проверяйте спектры и OD.

![Экран V0 с настройками скана](images/v0-controls.jpg)

## Остановить установку

1. Завершите запись → **Prepare Experiment** → выберите свой эксперимент.
2. Нажмите **Unprepare VD2** или **Unprepare V0**. На проверенной сборке VD2 остановка начинается сразу.
3. Дождитесь итогового статуса. Ошибка в **Last operation** требует проверки указанного этапа.

![Экран в ходе остановки VD2](images/vd2-unprepare-progress.jpg)

## Рассчитать OD

1. **Project Manifest** или **Data Treatment → Select Folder**.
2. Проверьте входные файлы → **Preview → Cleaning**.
3. **Calculation mode → Calculate OD**. Сохраните результат и проверьте папку вывода.

![Просмотр и расчёт в Data Treatment](images/data-treatment.jpg)