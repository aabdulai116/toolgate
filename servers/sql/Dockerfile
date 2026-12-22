# Build from the repo root: docker build -f servers/sql/Dockerfile .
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
COPY common/http_settings.py servers/sql/sql_server.py ./
# Listen on every address inside the container; docker-compose.yml decides
# what outside the container can reach it.
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8002
USER 10001
EXPOSE 8002
CMD ["python", "sql_server.py"]
