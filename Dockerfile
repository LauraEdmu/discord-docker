# --- Stage 1: Build wheels for dependencies --- #
FROM python:3.12 AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY requirements.txt .

# Build wheels for all deps (including transitives) into /wheels
RUN python -m pip install -U pip \
 && python -m pip wheel --wheel-dir /wheels -r requirements.txt
# If you want to force source builds instead:
# && python -m pip wheel --no-binary :all: --wheel-dir /wheels -r requirements.txt

# --- Stage 2: Final runtime image --- #
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore

# App user
RUN useradd -u 10001 -m -s /usr/sbin/nologin appuser

WORKDIR /app
RUN chown appuser:appuser /app

# Bring in wheels and the exact requirements list
COPY --from=builder /wheels /wheels
COPY requirements.txt .

# Install strictly from local wheels, no network, no cache
RUN python -m pip install -U pip \
 && python -m pip install --no-cache-dir --no-index --find-links=/wheels -r requirements.txt \
 && rm -rf /wheels

# Copy app code with correct ownership
COPY --chown=appuser:appuser app/ /app/

USER appuser
CMD ["python", "-u", "main.py"]