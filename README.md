# RADMAIL SPIN — Render Free + Neon PostgreSQL

## Deploy
1. Upload this project to a GitHub repository.
2. In Render create a **Web Service** from that repository.
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app --bind 0.0.0.0:$PORT --threads 64`
5. In Render → Environment add the variables below.

Required environment variables:
- `DATABASE_URL` — Neon PostgreSQL connection string. In Neon Console open the project → **Connect** → choose branch `production`, database `neondb`, and copy the connection string. Prefer the pooled connection string if Neon offers a pooled option.
- `APP_SECRET` — a random secret of at least 32 characters. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

Recommended admin bootstrap variables:
- `ADMIN_USERNAME` — admin login (at least 3 characters).
- `ADMIN_PASSWORD` — admin password (at least 14 characters). The configured account is made administrator at startup. Use a unique password.

Optional:
- `COOKIE_SECURE=1` (default; keep enabled on Render HTTPS).

## Database behavior
The application creates its PostgreSQL tables automatically on startup. It does not use a local SQLite file, so Render Free restarts do not erase account and game data. Neon remains the persistent database. The first launch creates the default wheel sectors.

This package starts with a **new empty game database**. Existing users, balances, promo codes, and game history are not included. Do not share `DATABASE_URL`, passwords, or `APP_SECRET` publicly or commit them to GitHub.

## Health check
After deployment, open `/health`; it should return `{"status":"ok"}`.


## Обновлённая мобильная навигация
На телефонах используется нижняя панель: Главная, Топ, Чат и Профиль. Чат закрыт при загрузке страницы и открывается только по нажатию. В профиле доступен баланс, история игр и выход из аккаунта.

## Обновление
- Загрузите в репозиторий `app.py`, `requirements.txt` и всю папку `static/`.
- Права админа больше не выдаются по нику `radmail`: задайте `ADMIN_USERNAME` и `ADMIN_PASSWORD`.
- Чтобы задержка была меньше, держите Render и Neon в одном регионе.
