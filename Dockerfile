FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIPETASK_STATE_DIR=/var/lib/pipetask-auto
WORKDIR /opt/pipetask-auto
COPY requirements.lock pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.lock
COPY src ./src
RUN pip install --no-cache-dir --no-deps . \
    && useradd --uid 65532 --create-home --shell /usr/sbin/nologin pipetask \
    && mkdir -p /var/lib/pipetask-auto \
    && chown pipetask:pipetask /var/lib/pipetask-auto \
    && chmod 0700 /var/lib/pipetask-auto
ARG BUILD_COMMIT=unknown
ENV PIPETASK_BUILD_COMMIT=$BUILD_COMMIT
USER 65532:65532
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=3).read()"]
CMD ["pipetask-auto", "serve", "--host", "0.0.0.0", "--port", "8000"]
