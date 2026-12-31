FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src \
    PATH="/app/.venv/bin:$PATH" GRIDPEAK_DATA=/state \
    MLFLOW_ENABLE_TELEMETRY=false MLFLOW_DISABLE_AGENT_HINT=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.14.0 \
    && uv sync --locked --no-dev --no-cache --no-python-downloads \
    && useradd --uid 10001 --create-home gridpeak \
    && mkdir /state && chown gridpeak:gridpeak /state
COPY src/ src/
USER gridpeak
CMD ["python", "-m", "gridpeak", "schedule"]
