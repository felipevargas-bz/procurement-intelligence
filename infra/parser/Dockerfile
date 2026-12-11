FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
RUN --mount=type=bind,from=security_updates,target=/patches sh /patches/apply-bookworm.sh
RUN apt-get update -qq && apt-get install -y --no-install-recommends \
    poppler-utils=22.12.0-2+deb12u3 tesseract-ocr=5.3.0-2 \
    tesseract-ocr-eng=1:4.1.0-2 tesseract-ocr-spa=1:4.1.0-2 && \
    rm -rf /var/lib/apt/lists/*
WORKDIR /parser
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
RUN groupadd -g 10001 spool && useradd -u 10002 -g spool -M parser
COPY parser.py .
ENV OMP_THREAD_LIMIT=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 LC_ALL=C.UTF-8
USER 10002:10001
CMD ["python", "/parser/parser.py"]
