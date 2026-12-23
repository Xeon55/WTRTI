<h1 align="center">WTRTI v2.3.4 — Stability Proxy Fork</h1>

<p align="center">
  <strong>For Ukrainian / Russian scroll down</strong><br>
  <a href="#english">English</a> • <a href="#українська">Українська</a> • <a href="#русский">Русский</a>
</p>

<p align="center">
  <img src="images/wtrti_osd.png" alt="WTRTI OSD" width="720" />
</p>

---

## English

Community stability fork and standalone companion toolkit for **WTRTI v2.3.4** (originally by [MeSoftHorny/WTRTI](https://github.com/MeSoftHorny/WTRTI)).

### What This Fork Fixes

- **Fixes WTRTI getting stuck on "In hangar" (`В ангаре`)**: War Thunder occasionally starts with `/indicators` returning `{"valid": false}` while `/state` streams live flight data (`{"valid": true}`). **`WTRTI_proxy.exe`** sits locally on `127.0.0.1:8112 -> 127.0.0.1:8111`, detects this mismatch, synthesizes valid `/indicators` from `/state`, and automatically resolves the aircraft FM type from `FM/fm_data_db.csv`.
- **Fixes the native Fuel Timer (`Fuel, min:sec`) on newer jets**: Modern aircraft like `mig_35` and `su_35s` omit fractional `indicators.fuel` and only emit integer `Mfuel, kg` in `/state`. **`fuel_estimator.py`** estimates instantaneous fuel burn from live thrust/power/throttle, calibrates dry and WEP SFC on every 1 kg drop, and injects smooth fractional `fuel` into `/indicators` (no 10-second moving-average lag).
- **Updated FM Database (`1,241` aircraft)**: Includes missing modern jets such as **`su_35s`**, **`f_35a`**, **`j_15`**, **`j_35`**, **`mig_29m2`**, and more, pulled from [gszabi99/War-Thunder-Datamine](https://github.com/gszabi99/War-Thunder-Datamine) via the Git Trees API (no 1,000-file truncation).
- **1-Click FM Updater (`Update_FM_DB.exe`)**: Standalone console utility to pull new aircraft after War Thunder patches.
- **Ukrainian Localization (`Localization/Ukrainian`)**: Full UI and OSD translation (2,479 lines, including crisp Ukrainian HUD abbreviations like `ВИС`, `РВИС`, `КУРС`, `КЛІМБ`, `КШВ`, `КЗКР`, `КШАС`, `ПАЛ`, `ТЯГА`).
- **Live Status & Manual Override UI**: Open `http://127.0.0.1:8112/_status` while running to inspect proxy mode (`PASSTHROUGH` / `FALLBACK_SYNTH` / `HANGAR` / `OFFLINE`), auto-matched aircraft candidates, fuel estimator telemetry, or manually override the aircraft (useful with external drop tanks).
- **Zero-Python Standalone Bundle**: Ready-to-run `.exe` launchers — no Python installation, no `.bat`/`.vbs` scripts, no memory reading, and no game file modifications.

### Quick Start (Standalone Release)

1. Download the latest archive from [Releases](https://github.com/Xeon55/WTRTI/releases/latest) and extract it to any folder.
2. Launch **`WTRTI_proxy.exe`** (you can pin a shortcut to your desktop).
   - Starts the silent proxy in the background (no console window).
   - Automatically launches **`WTRTI.exe`**.
   - Automatically shuts down when you close WTRTI.
3. After major War Thunder updates, run **`Update_FM_DB.exe`** to add any newly released aircraft to `FM/`.

> **Important:** Always launch via **`WTRTI_proxy.exe`**, not `WTRTI.exe` directly — `Profiles/WTRTI.cfg` is configured to use `wt_server=127.0.0.1:8112`.

### Known Limitations

- **Radar Altitude (`RALT`)**: On modern jets that display radar altitude on digital MFDs/HUDs (`f_15ex`, `mig_35`, `su_35s`), War Thunder does not export `radio_altitude` on port `8111`. This cannot be recovered via HTTP telemetry.
- **Compass in broken sessions**: Available only when `/map_obj.json` contains a `Player` entry with `dx`/`dy`.

### Running Tests & Building from Source

Requires **Python 3.10+** (standard library only for runtime/tests; PyInstaller for building `.exe`):

```powershell
# Run unit tests (15 tests)
python -m unittest discover -s tests -v

# Update FM database from War-Thunder-Datamine
python update_fm_db.py

# Build standalone executables
pyinstaller --onefile --noconsole --name WTRTI_proxy launcher.py
pyinstaller --onefile --console --name Update_FM_DB update_fm_db.py
```

### Credits

- Original WTRTI overlay: [MeSoftHorny/WTRTI](https://github.com/MeSoftHorny/WTRTI)
- Flight model datamines: [gszabi99/War-Thunder-Datamine](https://github.com/gszabi99/War-Thunder-Datamine)

---

## Українська

Спільнотний форк стабільності та автономний набір інструментів для **WTRTI v2.3.4** (оригінал: [MeSoftHorny/WTRTI](https://github.com/MeSoftHorny/WTRTI)).

### Що виправлено й додано

- **Фікс зависання в «В ангаре»**: War Thunder інколи запускається зі зламаним `/indicators` (`{"valid": false}`), коли `/state` уже віддає живу телеметрію (`{"valid": true}`). **`WTRTI_proxy.exe`** працює локально на `127.0.0.1:8112 -> 127.0.0.1:8111`, визначає цю ситуацію, синтезує валідний `/indicators` із `/state` та автоматично підбирає модель літака за `FM/fm_data_db.csv`.
- **Робочий рідний таймер палива (`Паливо, хв:сек`)**: на нових джетах (`mig_35`, `su_35s` тощо) гра не передає дробовий `indicators.fuel`, а шле лише цілі кілограми `Mfuel, kg` у `/state`. Модуль **`fuel_estimator.py`** рахує витрату від живої тяги/потужності/газу, калібрує питому витрату окремо для сухого режиму й форсажу при кожному скиді 1 кг та підставляє плавний дробовий `fuel` у `/indicators` (без 10-секундного запізнення).
- **Оновлена база FM (`1 241` літак)**: додано відсутні сучасні літаки (**`su_35s`**, **`f_35a`**, **`j_15`**, **`j_35`**, **`mig_29m2`** та інші) із [gszabi99/War-Thunder-Datamine](https://github.com/gszabi99/War-Thunder-Datamine) через Git Trees API (без обрізки на 1000 файлах).
- **Оновлення бази в 1 клік (`Update_FM_DB.exe`)**: окрема консольна утиліта для підтягування нових літаків після патчів War Thunder.
- **Українська локалізація (`Localization/Ukrainian`)**: повний переклад інтерфейсу й OSD (2479 рядків, із короткими авіаційними позначками `ВИС`, `РВИС`, `КУРС`, `КЛІМБ`, `КШВ`, `КЗКР`, `КШАС`, `ПАЛ`, `ТЯГА`).
- **Веб-панель статусу та ручного вибору**: відкрийте `http://127.0.0.1:8112/_status` під час роботи — видно режим (`PASSTHROUGH` / `FALLBACK_SYNTH` / `HANGAR` / `OFFLINE`), підібраних кандидатів, стан оцінювача палива та ручний override літака (зручно, якщо є ПТБ).
- **Повна автономність без Python**: готові `.exe` без скриптів `.bat`/`.vbs`, без читання пам'яті гри та без змін ігрових файлів.

### Швидкий старт (готовий реліз)

1. Завантажте останній архів із розділу [Releases](https://github.com/Xeon55/WTRTI/releases/latest) і розпакуйте в будь-яку папку.
2. Запускайте **`WTRTI_proxy.exe`** (можна винести ярлик на робочий стіл).
   - Тихо запускає проксі у фоні (без вікна консолі).
   - Автоматично відкриває **`WTRTI.exe`**.
   - Сам завершується після закриття WTRTI.
3. Після великих патчів War Thunder запускайте **`Update_FM_DB.exe`**, щоб додати нові літаки в `FM/`.

> **Важливо:** запускайте саме **`WTRTI_proxy.exe`**, а не `WTRTI.exe` напряму — у `Profiles/WTRTI.cfg` вказано `wt_server=127.0.0.1:8112`.

### Відомі обмеження

- **Радіовисота (`RALT`)**: на сучасних джетах (`f_15ex`, `mig_35`, `su_35s`) War Thunder не експортує `radio_altitude` на порт `8111`. Через HTTP-телеметрію її відновити неможливо.
- **Компас у зламаній сесії**: доступний лише якщо `/map_obj.json` містить об'єкт `Player` з координатами `dx`/`dy`.

### Запуск тестів і збірка з вихідного коду

Потрібен **Python 3.10+** (зовнішні пакети для роботи не потрібні; для збірки `.exe` — PyInstaller):

```powershell
# Запуск тестів (15 тестів)
python -m unittest discover -s tests -v

# Оновлення бази FM із War-Thunder-Datamine
python update_fm_db.py

# Збірка автономних .exe
pyinstaller --onefile --noconsole --name WTRTI_proxy launcher.py
pyinstaller --onefile --console --name Update_FM_DB update_fm_db.py
```

### Подяки

- Оригінальний WTRTI: [MeSoftHorny/WTRTI](https://github.com/MeSoftHorny/WTRTI)
- Датамайни польотних моделей: [gszabi99/War-Thunder-Datamine](https://github.com/gszabi99/War-Thunder-Datamine)

---

## Русский

Форк стабильности и автономный набор утилит для **WTRTI v2.3.4** (оригинал: [MeSoftHorny/WTRTI](https://github.com/MeSoftHorny/WTRTI)).

### Что исправлено и добавлено

- **Фикс зависания в «В ангаре»**: War Thunder иногда запускается со сломанным `/indicators` (`{"valid": false}`), пока `/state` нормально отдаёт телеметрию (`{"valid": true}`). **`WTRTI_proxy.exe`** работает локально на `127.0.0.1:8112 -> 127.0.0.1:8111`, распознаёт эту ситуацию, синтезирует валидный `/indicators` из `/state` и автоматически подбирает самолёт по базе `FM/fm_data_db.csv`.
- **Рабочий родной таймер топлива (`Топливо, мин:сек`)**: на новых джетах (`mig_35`, `su_35s` и др.) игра не отдаёт дробный `indicators.fuel`, а шлёт только целые килограммы `Mfuel, kg` в `/state`. **`fuel_estimator.py`** оценивает мгновенный расход по тяге/мощности/газу, калибруется на каждом сбросе 1 кг отдельно для сухого режима и форсажа и подставляет плавный дробный `fuel` в `/indicators` (без 10-секундной задержки).
- **Обновлённая база FM (`1 241` самолёт)**: добавлены недостающие современные самолёты (**`su_35s`**, **`f_35a`**, **`j_15`**, **`j_35`**, **`mig_29m2`** и др.) из [gszabi99/War-Thunder-Datamine](https://github.com/gszabi99/War-Thunder-Datamine) через Git Trees API (без обрезки на 1000 файлах).
- **Обновление базы в 1 клик (`Update_FM_DB.exe`)**: консольная утилита для загрузки новых самолётов после патчей War Thunder.
- **Украинская локализация (`Localization/Ukrainian`)**: полный перевод интерфейса и OSD (2479 строк).
- **Веб-панель статуса и ручного выбора**: откройте `http://127.0.0.1:8112/_status` во время работы — видны режим (`PASSTHROUGH` / `FALLBACK_SYNTH` / `HANGAR` / `OFFLINE`), кандидаты самолёта, статус расчёта топлива и ручной выбор модели (удобно при использовании ПТБ).
- **Полностью автономная сборка**: готовые `.exe` без требования Python, без `.bat`/`.vbs`, без чтения памяти и модификации файлов игры.

### Быстрый старт (готовый релиз)

1. Скачайте последний архив из раздела [Releases](https://github.com/Xeon55/WTRTI/releases/latest) и распакуйте в любую папку.
2. Запускайте **`WTRTI_proxy.exe`** (можно вынести ярлык на рабочий стол).
   - Тихо поднимает прокси в фоне (без окна консоли).
   - Автоматически открывает **`WTRTI.exe`**.
   - Сам завершается после закрытия WTRTI.
3. После крупных патчей War Thunder запускайте **`Update_FM_DB.exe`**, чтобы добавить новые самолёты в `FM/`.

> **Важно:** запускайте именно **`WTRTI_proxy.exe`**, а не `WTRTI.exe` напрямую — в `Profiles/WTRTI.cfg` указан порт `wt_server=127.0.0.1:8112`.

### Известные ограничения

- **Радиовысота (`RALT`)**: на современных джетах (`f_15ex`, `mig_35`, `su_35s`) War Thunder не экспортирует `radio_altitude` на порт `8111`. Через HTTP-телеметрию её восстановить нельзя.
- **Компас в сломанной сессии**: доступен только если `/map_obj.json` содержит запись `Player` с `dx`/`dy`.

### Тесты и сборка из исходников

Нужен **Python 3.10+** (внешние зависимости для работы не нужны; для сборки `.exe` — PyInstaller):

```powershell
# Запуск тестов (15 тестов)
python -m unittest discover -s tests -v

# Обновление базы FM из War-Thunder-Datamine
python update_fm_db.py

# Сборка автономных .exe
pyinstaller --onefile --noconsole --name WTRTI_proxy launcher.py
pyinstaller --onefile --console --name Update_FM_DB update_fm_db.py
```

### Благодарности

- Оригинальный WTRTI: [MeSoftHorny/WTRTI](https://github.com/MeSoftHorny/WTRTI)
- Датамайны лётных моделей: [gszabi99/War-Thunder-Datamine](https://github.com/gszabi99/War-Thunder-Datamine)
