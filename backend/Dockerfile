FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
RUN --mount=type=bind,from=security_updates,target=/patches sh /patches/apply-bookworm.sh
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
RUN groupadd -g 10001 app && useradd -u 10001 -g app -M app && \
    install -d -m 0700 -o app -g app /storage && \
    install -d -m 0755 -o app -g app /spool/input && \
    install -d -m 0755 -o 10002 -g app /spool/output
COPY app app
COPY migrations migrations
COPY alembic.ini .
USER 10001:10001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-proxy-headers"]
