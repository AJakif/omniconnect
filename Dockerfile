FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY core ./core
RUN pip install .

# Run as an unprivileged user; the SQLite token vault lives on the /data volume.
RUN useradd --system --uid 10001 --no-create-home omniconnect \
    && mkdir /data && chown omniconnect /data
USER omniconnect
ENV OMNICONNECT_DB=/data/omniconnect.db
VOLUME /data
EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"

CMD ["uvicorn", "core.api.app:app_factory", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
