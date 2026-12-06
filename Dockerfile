# Pinned interpreter: exact patch release of the official slim image.
FROM python:3.13.18-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PYTHONPATH=/app/src \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first so this layer is cached between code changes.
COPY requirements-dev.lock ./
RUN pip install -r requirements-dev.lock

COPY pyproject.toml ./
COPY src ./src
COPY scripts ./scripts
COPY tests ./tests

# Run as an unprivileged user.
RUN useradd --create-home app && chown -R app:app /app
USER app

# Generate sample data -> run the test suite -> price the book -> benchmark.
CMD ["sh", "scripts/run_all.sh"]
