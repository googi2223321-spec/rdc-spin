# 🎰 RADMAIL SPIN

Веб-приложение на Flask с игровой механикой «спина»: пользователи крутят рулетку,
получают награды, используют промокоды и следят за историей игр. Есть
административная панель для управления пользователями, балансами и статистикой.

Развёрнуто на [Render](https://render.com), база данных — [Neon](https://neon.tech) (PostgreSQL).

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-blue.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-black.svg)](https://flask.palletsprojects.com/)

---

## ✨ Возможности

- 🎡 **Спин-механика** — кручение рулетки с начислением наград
- 👤 **Аутентификация** — регистрация, вход, сессии на `HttpOnly`/`Secure` cookies
- 🎁 **Промокоды** — применение с проверкой лимитов и одноразовости
- 📜 **История игр** — просмотр прошлых спинов и выигрышей
- 👥 **Профили игроков** — статистика и история по каждому пользователю
- 🛠 **Админ-панель** — управление пользователями, балансами, промокодами
- 🛡 **CSRF-защита** — проверка токена для всех `POST`-запросов
- 🚦 **Rate limiting** — ограничение частоты запросов на критичных эндпоинтах
- ❤️ **Health-check** — эндпоинт `/health` для мониторинга

---

## 🧱 Стек

| Слой | Технология |
|---|---|
| Backend | Python 3.11+, Flask, Gunicorn |
| База данных | PostgreSQL (Neon) |
| Драйвер БД | `psycopg` + `psycopg-pool` |
| Аутентификация | Сессии на подписанных cookies |
| Шаблоны | Jinja2 |
| Деплой | Render (Web Service) |
| Статика | Встроенные CSS/JS |

---

## 📋 Требования

- Python **3.11+**
- PostgreSQL (локально — Docker или установленный сервер; в проде — Neon)
- `pip` и `venv`
- Опционально: `docker` и `docker-compose` для локальной БД

---

## 🚀 Быстрый старт (локально)

### 1. Клонировать репозиторий

```bash
git clone https://github.com/googi2223321-spec/rdc-spin.git
cd rdc-spin
```

### 2. Создать виртуальное окружение

```bash
python -m venv .venv
source .venv/bin/activate        # Linux/macOS
# .venv\Scripts\activate         # Windows
```

### 3. Установить зависимости

```bash
pip install -r requirements.txt
```

### 4. Поднять PostgreSQL (вариант с Docker)

```bash
docker run --name rdc-spin-db \
  -e POSTGRES_USER=spin \
  -e POSTGRES_PASSWORD=spin \
  -e POSTGRES_DB=spin \
  -p 5432:5432 -d postgres:16
```

### 5. Настроить переменные окружения

```bash
cp .env.example .env
# отредактируйте .env — см. раздел ниже
```

### 6. Инициализировать БД и админа

```bash
python setup_admin.py
```

Скрипт создаст таблицы (если их нет) и заведёт администратора
из `ADMIN_USERNAME` / `ADMIN_PASSWORD`.

### 7. Запустить приложение

```bash
flask --app app run --debug
# или как в проде:
gunicorn app:app
```

Приложение доступно на `http://127.0.0.1:5000`.

---

## 🔐 Переменные окружения

Все секреты задаются **только через переменные окружения** — никогда не коммитьте их в репозиторий.

| Переменная | Обязательна | Описание |
|---|---|---|
| `DATABASE_URL` | ✅ | Строка подключения к PostgreSQL. Neon: `postgresql://USER:PASS@HOST/DB?sslmode=require` |
| `APP_SECRET` | ✅ | Секрет для подписи сессий Flask. Случайная строка **≥ 32 символов** |
| `ADMIN_USERNAME` | ✅ | Логин администратора (минимум 3 символа) |
| `ADMIN_PASSWORD` | ✅ | Пароль администратора (минимум 14 символов) |
| `SECRET_ADMIN_LOGIN` | ❌ | Логин тайного администратора (по умолчанию `Skobka`) |
| `SECRET_ADMIN_PASSWORD` | ❌ | Необязательно. Если пуст — пароль аккаунта не меняется |
| `COOKIE_SECURE` | ⚠️ | `1` в проде (HTTPS), `0` — локально |
| `FLASK_ENV` | ❌ | `production` / `development` |
| `PORT` | ❌ | Порт для Gunicorn (Render задаёт автоматически) |

**Сгенерировать надёжный `APP_SECRET`:**

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### Пример `.env.example`

```dotenv
DATABASE_URL=postgresql://spin:spin@localhost:5432/spin
APP_SECRET=change-me-to-a-long-random-string-at-least-32-chars
ADMIN_USERNAME=admin
ADMIN_PASSWORD=change-me-to-a-strong-password
COOKIE_SECURE=0
FLASK_ENV=development
```

---

## 🕵️ Тайный администратор

В начале `app.py` есть поля `SECRET_ADMIN_LOGIN` и `SECRET_ADMIN_PASSWORD` — можно
вписать значения прямо туда или задать одноимённые переменные окружения (env имеет
приоритет). По умолчанию логин — `Skobka`: если такой аккаунт уже есть, он при
запуске получает скрытые права владельца, а его пароль не меняется (пароль меняется,
только если задать `SECRET_ADMIN_PASSWORD` от 14 символов). Права задаются только
в коде: в базе аккаунт остаётся обычным игроком с ролью `user` (если колонка
`secret_admin` осталась от прошлой версии — она удаляется автоматически).

- имеет полные права владельца по прямому адресу `/admin`;
- везде выглядит как обычный игрок: роль в чате, топе, профиле и истории — «Игрок»,
  ссылка «Админ» в шапке не показывается;
- в списке игроков админ-панели выглядит как самый обычный аккаунт без меток и
  признаков особых прав — ни владелец, ни другой администратор не увидят разницы;
- пустой логин или логин короче 3 символов отключает доступ при следующем запуске;
- не храните пароль в публичном репозитории — используйте переменные окружения.

---

## ☁️ Деплой на Render

1. В Render создайте **Web Service** и подключите репозиторий.
2. **Build Command:**
   ```bash
   pip install -r requirements.txt
   ```
3. **Start Command:**
   ```bash
   gunicorn app:app --bind 0.0.0.0:$PORT
   ```
4. В разделе **Environment** добавьте `DATABASE_URL`, `APP_SECRET`,
   `ADMIN_USERNAME`, `ADMIN_PASSWORD`, `COOKIE_SECURE=1`.
5. В настройках Neon разрешите подключения с Render (при необходимости — IP allowlist).
6. После первого деплоя проверьте `https://<ваш-сервис>.onrender.com/health` —
   должен вернуться `200 OK`.

> ⚠️ Убедитесь, что в коде **выключен** `debug=True`, а `APP_SECRET` не равен
> значению по умолчанию.

---

## 📁 Структура проекта

```text
rdc-spin/
├── app.py                 # Точка входа Flask-приложения
├── setup_admin.py         # Инициализация БД и создание админа
├── requirements.txt       # Зависимости Python
├── Procfile               # Команда запуска для Render
├── templates/             # Jinja2-шаблоны
│   ├── base.html
│   ├── index.html
│   ├── login.html
│   ├── profile.html
│   └── admin.html
├── static/                # CSS, JS, изображения
├── data/                  # Локальные данные (не коммитить!)
├── .env.example           # Пример переменных окружения
├── .gitignore
├── LICENSE
└── README.md
```

---

## 🔌 Основные эндпоинты

| Метод | Путь | Описание |
|---|---|---|
| `GET` | `/` | Главная страница / спин |
| `GET` | `/health` | Health-check (`200 OK`) |
| `POST` | `/login` | Вход пользователя |
| `POST` | `/logout` | Выход |
| `POST` | `/spin` | Выполнить спин |
| `GET` | `/history` | История игр пользователя |
| `POST` | `/promo` | Применить промокод |
| `GET` | `/profile-view/<user_id>` | Профиль игрока |
| `GET` | `/admin` | Админ-панель (требует прав администратора) |

---

## 🛡 Безопасность

Реализованные меры:

- ✅ Секреты — только в переменных окружения, не в коде
- ✅ Cookies сессий с флагами `HttpOnly`, `SameSite=Lax`, `Secure` (в проде)
- ✅ CSRF-токен для всех `POST`-запросов
- ✅ Параметризованные SQL-запросы
- ✅ Заголовки безопасности (`X-Frame-Options`, `X-Content-Type-Options`,
  `Referrer-Policy`, `CSP`)
- ✅ Rate limiting на критичных эндпоинтах
- ✅ HTTPS в продакшене (Render)

Перед публичным запуском рекомендуется дополнительно:

- запустить `bandit -r .` и `pip-audit`
- проверить заголовки на [securityheaders.com](https://securityheaders.com)
- убедиться, что в истории коммитов нет утёкших секретов
  (`gitleaks detect`)

Если нашли уязвимость — **не открывайте публичный issue**.
Свяжитесь с авторами напрямую.

---

## 🧪 Линтеры и проверки

```bash
pip install bandit pip-audit
bandit -r .
pip-audit
```

---

## 🤝 Вклад

1. Форкните репозиторий
2. Создайте ветку: `git checkout -b feature/your-feature`
3. Закоммитьте изменения: `git commit -m "feat: ..."`
4. Отправьте PR с описанием изменений

---

## 📄 Лицензия

Проект распространяется под лицензией **MIT**.
См. файл [LICENSE](LICENSE).

Copyright (c) 2026 googi2223321-spec
Copyright (c) 2026 SkobkaDev418

---

## 📬 Контакты

- Автор: **googi2223321-spec**
- Соавтор: **SkobkaDev418**
- Репозиторий: https://github.com/googi2223321-spec/rdc-spin
