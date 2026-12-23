# 🎰 RADMAIL SPIN

**Веб-игра «Колесо удачи» на виртуальные ₽ — без депозитов и вывода реальных денег.**

[![Rust](https://img.shields.io/badge/Rust-stable-000000?style=for-the-badge&logo=rust&logoColor=white)](https://www.rust-lang.org/)
[![Axum](https://img.shields.io/badge/Axum-0.7-000000?style=for-the-badge&logo=rust&logoColor=white)](https://github.com/tokio-rs/axum)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![WebAssembly](https://img.shields.io/badge/WebAssembly-654FF0?style=for-the-badge&logo=webassembly&logoColor=white)](https://webassembly.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)

---

## 📖 О проекте

**RADMAIL SPIN** — развлекательная веб-игра, в которой пользователи делают ставки виртуальной валютой и вращают колесо удачи.

Проект не поддерживает реальные денежные транзакции, депозиты или вывод средств. Вся валюта является виртуальной и используется только в игровых целях.

Серверная часть написана на **Rust** с использованием **Axum**, **SQLx** и **MiniJinja**. Клиентская логика вынесена в отдельный **Rust/WASM**-пакет `client-wasm/`.

---

## ✨ Что работает

На текущий момент реализованы:

- ✅ **Регистрация, вход и выход** — аутентификация пользователей.
- ✅ **Колесо удачи** — ставки от **1 до 100 000 ₽** (виртуальных), вращение колеса и начисление выигрыша.
- ✅ **Проверка состояния** — эндпоинт `GET /health` для мониторинга.
- ✅ **Rust/WASM-клиент** — браузерная логика собирается в WebAssembly.
- ✅ **Безопасность** — scrypt, параметризованные SQL-запросы, CSRF-защита, rate limiting, CSP, HSTS и другие меры.

### 🚧 Пока не реализовано

- 🪙 Монетка
- 📉 Crash
- 💣 Минное поле
- 🏆 Топ игроков
- 👤 Профиль пользователя
- ⚙️ Настройки
- 🔔 Уведомления
- 💬 Чат
- 🎁 Подарки
- 🎟️ Промокоды
- 🛠️ Админ-панель

Пункты этих разделов убраны из интерфейса, чтобы не вводить пользователей в заблуждение. Схема базы данных при этом содержит таблицы для будущего развития.

---

## 🧱 Технологический стек

| Слой | Технологии |
|------|------------|
| Бэкенд | Rust, Axum, Tokio, SQLx |
| База данных | PostgreSQL |
| Шаблонизация | MiniJinja |
| Аутентификация | Сессионные cookie, scrypt |
| Клиент | Rust / WebAssembly (`client-wasm/`) |
| Сборка WASM | `build-wasm.sh` |
| Деплой | Render |

---

## 📂 Структура проекта

```text
rdc-spin/
├── Cargo.toml              # Корневой манифест (workspace с client-wasm)
├── Cargo.lock
├── build-wasm.sh           # Скрипт сборки WASM-клиента
├── schema.sql              # Схема БД и начальные данные (призы)
├── README.md
├── RUST_MIGRATION.md       # Документация по миграции клиентской логики на Rust/WASM
├── SECURITY_REVIEW.md      # Отчёт о проверке безопасности
├── LICENSE
├── src/                    # Серверный код на Rust
├── templates/              # HTML-шаблоны MiniJinja
├── static/                 # Статические файлы (CSS, JS, изображения)
└── client-wasm/            # Исходники клиентской логики на Rust/WASM
    ├── Cargo.toml
    └── src/lib.rs
```

При старте приложения таблицы и призы создаются автоматически из `schema.sql`. Папки `templates/` и `static/` ищутся относительно корня проекта, поэтому запускать бинарник нужно из корневой директории.

---

## ⚙️ Переменные окружения

| Переменная | Обязательна | Назначение |
|------------|:---:|------------|
| `DATABASE_URL` | **Да** | Строка подключения к PostgreSQL |
| `SECRET_KEY` | **Да** | Случайная строка для шифрования cookie, минимум 32 символа |
| `PORT` | Нет | Порт сервера (по умолчанию `8000`) |
| `COOKIE_SECURE` | Нет | `0` — для локального запуска по HTTP |
| `SECRET_ADMIN_LOGIN` | Нет | Логин, который запрещено регистрировать |

---

## 🚀 Локальный запуск

### Предварительные требования

- Установленный **Rust** (stable toolchain).
- Запущенный **PostgreSQL** (локально или в контейнере).

### Шаги

1. **Создайте базу данных** (например, `spin`) и убедитесь, что PostgreSQL доступен.

2. **Экспортируйте переменные окружения:**

```bash
export DATABASE_URL=postgres://user:password@localhost:5432/spin
export SECRET_KEY=замените-на-случайную-строку-минимум-32-символа
export COOKIE_SECURE=0
```

3. **Запустите приложение** из корня проекта:

```bash
cargo run --release
```

После старта сервер будет доступен по адресу `http://localhost:8000` (или по порту из `PORT`).

### Сборка WASM-клиента

Для production-режима рекомендуется собрать WASM-клиент:

```bash
./build-wasm.sh
```

Скрипт собирает `client-wasm/` и помещает результат в `static/pkg/`.

---

## ☁️ Деплой на Render

Проект можно развернуть на [Render](https://render.com/).

### Шаги

1. **Создайте PostgreSQL** в Render: **New → Postgres**.
2. Скопируйте **Internal Database URL**.
3. **Создайте Web Service** или отредактируйте существующий.
4. В **Settings → Build → Source → Edit** выберите runtime **Rust**.
5. Укажите команды:

```bash
# Build Command
cargo build --release && ./build-wasm.sh

# Start Command
./target/release/rdc-spin
```

6. Добавьте переменные окружения:

```text
DATABASE_URL=...
SECRET_KEY=...
```

7. Если `Cargo.toml` находится в подпапке, укажите её в **Root Directory**.

### Важно про `--locked`

На первом деплое не добавляйте `--locked` в Build Command, если `Cargo.lock` не содержит зависимостей нового workspace-члена `client-wasm`. Без `--locked` Cargo обновит lock-файл и продолжит сборку. Для последующих воспроизводимых сборок закоммитьте обновлённый `Cargo.lock`.

---

## 🔐 Безопасность и ограничения

Подробный отчёт доступен в [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md). Ключевые меры:

- **Scrypt** для хеширования паролей.
- **Параметризованные SQL-запросы** через SQLx.
- **CSRF-защита** и private cookie для сессий.
- **Rate limiting** для защиты от брутфорса.
- **CSP, HSTS, Permissions-Policy** и другие заголовки безопасности.
- **Валидация призов** и защита от переполнения 64-битных целых при расчёте выигрышей.

### ⚠️ Ограничения текущей версии

- В среде подготовки не запускались `cargo test`, `cargo build`, `cargo fmt` и браузерные проверки. Сборку нельзя считать полностью проверенной до прохождения этих команд в CI.
- In-memory rate limiter сбрасывается при перезапуске и не разделяется между экземплярами. Для production с несколькими инстансами нужен общий rate limiter, например на Redis, и корректная обработка доверенных прокси/IP.
- Функции, не реализованные в репозитории, остаются вне области ответственности. Новые игровые системы не добавлялись.

---

## 🧪 Проверка и тестирование

Рекомендуется выполнять в CI или локально:

```bash
cargo fmt --check
cargo test
cargo build --release
./build-wasm.sh
```

Также желательно:

- запускать `cargo audit` в CI;
- проводить интеграционные тесты с реальной базой данных;
- выполнять end-to-end проверки в браузере и Telegram Mini App.

---

## 🤝 Вклад в проект

1. Форкните репозиторий.
2. Создайте ветку для изменения:

```bash
git checkout -b feature/amazing-feature
```

3. Внесите изменения.
4. Убедитесь, что код соответствует стилю проекта.
5. Отправьте pull request с подробным описанием изменений.

Перед изменениями, касающимися безопасности, ознакомьтесь с [`SECURITY_REVIEW.md`](SECURITY_REVIEW.md).

---

## 📄 Лицензия

Проект распространяется под лицензией **MIT**. Подробности см. в файле [`LICENSE`](LICENSE).
