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
   - Build Command: `cargo build --release --locked`
   - Start Command: `./target/release/rdc-spin`
4. В **Environment** добавьте `DATABASE_URL` и `SECRET_KEY`.
5. Если `Cargo.toml` лежит в подпапке репозитория, укажите её в **Root Directory**.

У бесплатной базы Render ограничен срок жизни, проверьте его в панели.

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
