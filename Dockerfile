# Stable production runtime: the original Flask backend contains the complete
# game/admin/Telegram behavior. The Rust migration remains in src/ for staged
# work, but is not used as the production entrypoint until parity tests pass.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=10000

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# app.py is the complete, existing Flask application; templates are embedded
# with render_template_string and static assets are served from /static.
COPY app.py ./app.py
COPY static ./static

RUN useradd --system --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 10000
CMD ["sh", "-c", "exec gunicorn --bind 0.0.0.0:${PORT:-10000} --worker-class gthread --workers 1 --threads 8 --timeout 120 --graceful-timeout 30 --access-logfile - --error-logfile - app:app"]
