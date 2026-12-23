# RADMAIL SPIN — аудит исходной Rust-сборки

Дата проверки: 2026-12-23. Основание: загруженный пользователем `RADMAIL_SPIN_RUST_MIGRATION_WORK(1).zip`.

## Подтверждённое состояние архива

- Cargo binary target: `src/main.rs`.
- Rust HTTP backend: Axum 0.7 + SQLx/PostgreSQL.
- Исходный Flask backend сохранён в `legacy/app.py` (это эталон логики, а не допустимый production runtime для полной Rust-миграции).
- В Rust router зарегистрировано 13 явных HTTP маршрутов (плюс `nest_service` для `/static`).
- В исходном Flask-приложении 31 route decorator.
- В архиве только четыре MiniJinja-шаблона: `base.html`, `login.html`, `register.html`, `wheel.html`.
- В Rust-файле фактически вызывается только `wheel.html` как игровая страница; `login.html` и `register.html` — страницы авторизации.

## Сопоставление Flask-маршрутов

| Исходный Flask маршрут | Состояние в загруженной Rust-сборке |
|---|---|
| `/settings` GET/POST | Частично: Rust JSON API, нет HTML страницы |
| `/profile-view/<id>` | Отсутствует |
| `/profile/<username>` | Частично: JSON API по Axum `/profile/:username`, нет исходной страницы |
| `/chat/messages` | Частично: JSON API есть |
| `/chat/gift` POST | Отсутствует |
| `/chat/send` POST | Частично: JSON API есть |
| `/online-ping` | Есть |
| `/` | Только redirect на `/wheel`; исходная главная страница не перенесена |
| `/crash` и `/crash/*` | Отсутствуют |
| `/mines` и `/mines/*` | Отсутствуют |
| `/wheel` | Есть |
| `/spin` POST | Есть |
| `/coinflip` GET/POST | Отсутствует |
| `/promo` POST | Отсутствует |
| `/gift` POST | Отсутствует |
| `/register` GET/POST | Есть |
| `/login` GET/POST | Есть |
| `/logout` POST | Есть |
| `/admin` GET/POST | Отсутствует |
| `/notifications` | Частично: JSON API, нет HTML страницы |
| `/leaderboard` | Частично: JSON API, нет HTML страницы |
| `/telegram/webhook` POST | Отсутствует |
| `/health` | Есть |

## Проверки, выполненные в этой среде

- ZIP прошёл `unzip -t` без ошибок.
- `node --check static/app.js` — успешно.
- `node --check static/tg-miniapp.js` — успешно.
- `python3 -m py_compile legacy/app.py` — успешно (проверяет только сохранённый Python-эталон, не Rust backend).
- `cargo` и `rustc` не установлены; Rust compile/test/clippy/fmt выполнить невозможно.

## Приоритеты дальнейшей миграции

1. Сверить и перенести денежные операции в общие транзакционные helper-функции: списание, начисление, журнал, защита от переполнения, идемпотентность.
2. Перенести Crash и Mines с теми же state transitions, блокировками и семантикой выплат, что в `legacy/app.py`.
3. Перенести Coinflip, promo, gift и chat gift.
4. Перенести все административные операции с проверкой эффективной роли и secret-admin правил.
5. Перенести Telegram webhook с независимой проверкой webhook secret и проверкой update payload.
6. Перенести HTML-страницы, согласовать API-контракты с `static/app.js`, проверить каждую ссылку и форму.
7. Выполнить `cargo fmt --check`, `cargo test`, `cargo clippy --all-targets -- -D warnings`, `cargo build --release`, затем интеграционные и конкурентные тесты на отдельной PostgreSQL базе.

## Важное замечание

Предыдущие сообщения в чате описывали дополнительные реализации, но загруженный архив их не содержит. Поэтому они не считаются выполненными и не включены в статус проекта.
