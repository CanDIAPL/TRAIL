FROM node:22-bookworm-slim AS copilot
WORKDIR /opt/trail-copilot
COPY src/trail/copilot/package.json src/trail/copilot/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund \
    && node --input-type=module -e "await import('@github/copilot-sdk')"

# The native SDK handoff test has a loopback provider and no external network.
FROM copilot AS copilot-handoff
# Native HTTP initialization requires the same CA store as the runtime image.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/trail
COPY src/trail/copilot/helper.mjs src/trail/copilot/context.mjs ./src/trail/copilot/
COPY tests/copilot-native-handoff.test.mjs ./tests/
RUN ln -s /opt/trail-copilot/node_modules ./src/trail/copilot/node_modules
USER node
CMD ["node", "--test", "tests/copilot-native-handoff.test.mjs"]

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TRAIL_STATE_DIR=/var/lib/trail
WORKDIR /opt/trail
RUN apt-get update \
    && apt-get install -y --no-install-recommends libstdc++6 ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=copilot /usr/local/bin/node /usr/local/bin/node
COPY requirements.lock pyproject.toml LICENSE ./
RUN pip install --no-cache-dir -r requirements.lock
COPY src ./src
COPY --from=copilot /opt/trail-copilot/node_modules ./src/trail/copilot/node_modules
ENV TRAIL_COPILOT_HELPER=/opt/trail/src/trail/copilot/helper.mjs
RUN pip install --no-cache-dir --no-deps . \
    && useradd --uid 65532 --create-home --shell /usr/sbin/nologin trail \
    && mkdir -p /var/lib/trail \
    && chown trail:trail /var/lib/trail \
    && chmod 0700 /var/lib/trail
ARG BUILD_COMMIT=unknown
ENV TRAIL_BUILD_COMMIT=$BUILD_COMMIT
USER 65532:65532
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz',timeout=3).read()"]
CMD ["trail", "serve", "--host", "0.0.0.0", "--port", "8000"]
