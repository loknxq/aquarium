FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
RUN groupadd --system --gid 10001 aquarium \
    && useradd --system --uid 10001 --gid aquarium --no-create-home \
       --home-dir /app --shell /usr/sbin/nologin aquarium \
    && chown aquarium:aquarium /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=aquarium:aquarium app ./app
USER 10001:10001

# An isolated test target; the final/default target stays production-only.
FROM base AS test
USER root
COPY requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY --chown=aquarium:aquarium tests ./tests
COPY --chown=aquarium:aquarium pytest.ini ./pytest.ini
USER 10001:10001
CMD ["pytest", "-v"]

FROM base AS runtime
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
