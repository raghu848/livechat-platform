FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
# Run as an unprivileged user. /run/secrets-data holds the generated JWT secret (a shared volume).
RUN useradd --uid 10001 --no-create-home app && mkdir -p /run/secrets-data && chown app /run/secrets-data
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--timeout-keep-alive", "75", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header", "--ws-max-size", "65536"]
