# The load test, run as a Kubernetes Job (k8s/loadtest.sh).
# Build from the repo root: docker build -f loadtest/Dockerfile .
# Stage 1 installs Locust into a virtual environment.
FROM python:3.14.11-slim-trixie@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS build
COPY loadtest/requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

# Stage 2 gets the finished libraries and the test's own two files.
FROM python:3.14.11-slim-trixie@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
RUN useradd --system --uid 10001 --no-create-home toolgate
COPY --from=build /opt/venv /opt/venv
WORKDIR /app
COPY loadtest/locustfile.py loadtest/mcp_calls.py loadtest/added_latency.py ./
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER 10001
ENTRYPOINT ["locust", "-f", "/app/locustfile.py"]
