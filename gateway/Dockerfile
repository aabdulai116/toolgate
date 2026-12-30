# Build from the repo root: docker build -f gateway/Dockerfile .
# Stage 1 installs the Python libraries into a virtual environment.
FROM python:3.14.11-slim-trixie@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS build
COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

# Stage 2 runs the service. It gets the finished libraries and this service's
# own files, and nothing else: no pip cache, no tests, no other services.
FROM python:3.14.11-slim-trixie@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
RUN useradd --system --uid 10001 --no-create-home toolgate
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY common/http_settings.py gateway/gateway_server.py gateway/gateway_config.py gateway/policy.py gateway/rate_limit.py gateway/audit_log.py gateway/audit_queue.py gateway/connection_age.py gateway/auth.py gateway/rules.py gateway/metrics.py ./
# Listen on every address inside the container; docker-compose.yml decides
# what outside the container can reach it.
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    TOOLGATE_CONFIG=/config/toolgate.yaml
USER 10001
# 8000 is MCP, for agents. 9000 is /metrics, for Prometheus only.
EXPOSE 8000 9000
CMD ["python", "gateway_server.py"]
