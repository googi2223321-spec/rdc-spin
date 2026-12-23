# RADMAIL SPIN

Веб-игра «Колесо удачи» на виртуальные ₽, без депозитов и вывода денег.

Стек: Rust (axum, sqlx, minijinja), PostgreSQL.

## Что работает

- Регистрация, вход и выход
- Колесо удачи, ставка от 1 до 100 000 ₽
- Проверка состояния: `GET /health`

**Пока не реализовано:** монетка, Crash, минное поле, топ, профиль, настройки, уведомления, чат, подарки, промокоды и админка. Их пункты убраны из интерфейса.

## Переменные окружения

| Переменная | Обязательна | Назначение |
|---|---|---|
| `DATABASE_URL` | да | Строка подключения к PostgreSQL |
| `SECRET_KEY` | да | Случайная строка для шифрования cookie, минимум 32 символа |
| `PORT` | нет | Порт, по умолчанию `8000` |
| `COOKIE_SECURE` | нет | `0` для локального запуска по HTTP |
| `SECRET_ADMIN_LOGIN` | нет | Логин, который запрещено регистрировать |

## Локальный запуск

```bash
export DATABASE_URL=postgres://user:password@localhost:5432/spin
export SECRET_KEY=замените-на-случайную-строку-минимум-32-символа
export COOKIE_SECURE=0
cargo run --release
```

Запускать из корня проекта: папки `templates/` и `static/` ищутся относительно него. Таблицы и призы создаются при старте из `schema.sql`.

## Деплой на Render

1. Создайте базу: **New → Postgres**. Скопируйте **Internal Database URL**. Регион базы и сервиса должен совпадать.
2. У существующего сервиса откройте **Settings → Build → Source → Edit** и выберите runtime **Rust**. Либо создайте новый **Web Service** с языком Rust.
3. Укажите команды:
   - Build Command: `cargo build --release && ./build-wasm.sh` (важно: на первом деплое не добавляйте `--locked`, потому что после добавления `client-wasm` файл `Cargo.lock` нужно обновить).
   - Start Command: `./target/release/rdc-spin`
4. В **Environment** добавьте `DATABASE_URL` и `SECRET_KEY`.
5. Если `Cargo.toml` лежит в подпапке репозитория, укажите её в **Root Directory**.

У бесплатной базы Render ограничен срок жизни, проверьте его в панели.



### Если Render сообщает `cannot update the lock file ... because --locked was passed`

В **Settings → Build → Build Command** удалите флаг `--locked`. Используйте ровно:

```bash
cargo build --release && ./build-wasm.sh
```

В корневом `Cargo.toml` теперь есть workspace с пакетом `client-wasm`, но текущий `Cargo.lock` ещё не содержит зависимости этого нового workspace member. Флаг `--locked` запрещает Cargo обновить lock-файл, поэтому сборка останавливается ещё до компиляции. Без `--locked` Cargo обновит lock-файл в рабочей копии Render и продолжит сборку. Для полностью воспроизводимых последующих сборок обновлённый `Cargo.lock` следует сгенерировать и закоммитить в репозиторий; для этого нужна среда с установленным Rust toolchain.

## Пополнение баланса

Новый аккаунт получает 0 ₽, а пополнения в интерфейсе нет. Выполните SQL (замените `LOGIN` и сумму):

```sql
WITH u AS (
  UPDATE users SET balance = balance + 1000
  WHERE username = 'LOGIN'
  RETURNING id, balance
)
INSERT INTO balance_transactions(user_id, delta, balance_after, source, description, created_at)
SELECT id, 1000, balance, 'manual', 'Ручное пополнение', extract(epoch FROM now())::bigint
FROM u;
```

Подключиться к базе можно командой `psql` со значением **External Database URL**.

## Лицензия

MIT, см. `LICENSE`.


## Проверка безопасности и ограничения текущей версии

См. `SECURITY_REVIEW.md`. Выполнен дополнительный статический проход по проверке паролей, конфигурации призов, арифметики баланса и rate limiter. Rust toolchain в среде подготовки недоступен, поэтому `cargo test`, `cargo build`, `cargo fmt` и браузерные проверки не запускались. Не считайте эту сборку полностью проверенной до прохождения этих команд в CI.

Клиентская логика перенесена в `client-wasm/` на Rust/WASM. Для запуска именно этой версии обязательно собрать и положить `static/pkg/` в deployment artifact; без сборки включится JS fallback.


## Rust/WASM-клиент

Клиентская логика вынесена в `client-wasm/` и написана на Rust. После сборки через `./build-wasm.sh` wasm-pack создаёт `static/pkg/rdc_spin_client.js` и WebAssembly-модуль. `static/app.js` остаётся только загрузчиком; если WASM ещё не собран, сайт использует сохранённый JS fallback (`legacy-app.js`, `legacy-tg-miniapp.js`), чтобы не ломать текущую работу. Для production-деплоя обязательно включите `./build-wasm.sh` в build command. Генерируемая папка `static/pkg/` не хранится в исходниках.
