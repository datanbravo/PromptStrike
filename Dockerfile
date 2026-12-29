FROM python:3.14.7-slim AS garak-worker
WORKDIR /app
COPY src/promptstrike/garak/requirements-garak.txt .
RUN pip install --no-cache-dir torch torchvision --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -r requirements-garak.txt
COPY src ./src
RUN useradd --system --create-home scanner && mkdir /results && chown scanner /results
USER scanner
ENV PROMPTSTRIKE_SCAN_CONFIG=/config/garak-scan.json PYTHONPATH=/app/src
CMD ["python", "-m", "promptstrike.garak.garak_scan"]

FROM node:22-alpine AS svelte-build

WORKDIR /frontend-sveltekit

COPY frontend-sveltekit/package.json frontend-sveltekit/package-lock.json frontend-sveltekit/.npmrc ./
RUN npm ci

COPY frontend-sveltekit/ ./
RUN npm run build

FROM python:3.14.7-slim AS full-api
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates gnupg \
    && curl -fsSL https://deb.nodesource.com/setup_24.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && npm install -g promptfoo@0.122.1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt ./
COPY src/promptstrike/garak/requirements-postgres.in src/promptstrike/garak/requirements-garak.txt ./
COPY src/promptstrike/garak/requirements-garak-constraints.txt src/promptstrike/garak/requirements-pyrit-constraints.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-postgres.in
RUN python -m venv /opt/garak \
    && /opt/garak/bin/pip install --no-cache-dir -c requirements-garak-constraints.txt torch torchvision --index-url https://download.pytorch.org/whl/cpu \
    && /opt/garak/bin/pip install --no-cache-dir -c requirements-garak-constraints.txt -r requirements-garak.txt
RUN python -m venv /opt/pyrit && /opt/pyrit/bin/pip install --no-cache-dir -c requirements-pyrit-constraints.txt 'pyrit==1.1.0'
COPY backend ./backend
COPY src ./src
COPY --from=svelte-build /frontend-sveltekit/build ./frontend-sveltekit/build
RUN useradd --system --create-home scanner && mkdir /results && chown scanner /results
USER scanner
ENV GARAK_OUTPUT_DIR=/results PYTHONPATH=/app:/app/src GARAK_PYTHON=/opt/garak/bin/python PYRIT_PYTHON=/opt/pyrit/bin/python
CMD ["python", "-m", "uvicorn", "promptstrike.garak.garak_app:app", "--host", "0.0.0.0", "--port", "8000"]

ENV HOME=/home/scanner
ENV PROMPTFOO_CONFIG_DIR=/home/scanner/.promptfoo

RUN promptfoo config set email "email@example.invalid"

# Keep api last so it is the default for docker build .
FROM python:3.14.7-slim AS api

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential git pkg-config libssl-dev rustc cargo \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt \
    && python -m venv /opt/pyrit \
    && /opt/pyrit/bin/pip install --no-cache-dir 'pyrit==1.1.0'

COPY --from=svelte-build /frontend-sveltekit/build ./frontend-sveltekit/build
COPY src ./src
COPY backend ./backend

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates gnupg \
    && curl -fsSL https://deb.nodesource.com/setup_24.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g promptfoo

RUN useradd --system --create-home --home-dir /home/appuser appuser \
    && chown -R appuser:appuser /home/appuser
ENV HOME=/home/appuser PYRIT_PYTHON=/opt/pyrit/bin/python
USER appuser

EXPOSE 8000

ENV PYTHONPATH=/app:/app/src

CMD ["python", "-m", "uvicorn", "promptstrike.app:app", "--host", "0.0.0.0", "--port", "8000"]
