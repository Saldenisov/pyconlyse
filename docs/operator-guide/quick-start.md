# Pyconlyse Web · Карточки оператора

## Войти и сменить пароль

1. Введите **Username** и **Password** → **Sign in**.
2. При первом входе в **Temporary password** повторите временный пароль. Для смены действующего пароля нажмите на своё имя → **Change password** → **Current password**.
3. Заполните **New password** и **Confirm new password** → **Save password**. Войдите заново с новым паролем.
4. Для тренировки откройте **Help → Getting started**. [Подробности и ошибки входа](general.md).

## Подготовить VD2

1. **Prepare Experiment → VD2 → Prepare VD2**.
2. Выберите **Standard preparation** и нажмите **Prepare VD2** в окне выбора.
3. Дождитесь результата → **Open VD2 controls**.

![Окно выбора профиля подготовки VD2](images/vd2-prepare-choice.jpg)

## Записать образец VD2

1. **Acquisition → Everest folder → Sample name**. Проверьте папку проекта и выберите режим.
2. **5 Гц**. Укажите **Frames / HIS** и проверьте **Noise Source**.
3. **10 Гц**. Выберите число пар или целевую ошибку в ROI. Проверьте, какой кадр пары соответствует ABS, и нужен ли новый фон **Measure Bruit**.
4. Нажмите **Do Measurement**. Подтверждайте запросы только после проверки положения Faraday и затворов. Дождитесь сохранения → **Project Manifest**. [Оба режима VD2](vd2.md).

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

1. Откройте **Project manifest** или выберите папку в **Data Treatment**. Для старых проектов проверьте назначения **ABS**, **BASE** и **NOISE**.
2. Проверьте **Preview → Cleaning**. Для спектральной коррекции выделите на ABS опорное окно до импульса.
3. Выберите метод расчёта. Для папки нажмите **Calculate OD**, для манифеста запустите очередь. Проверьте сохранённые DAT в папке вывода. [Подробности и ошибки обработки](data-treatment.md).

![Просмотр и расчёт в Data Treatment](images/data-treatment.jpg)
