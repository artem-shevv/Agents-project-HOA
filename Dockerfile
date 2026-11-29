FROM ghcr.io/astral-sh/uv:0.11.8 AS uv
FROM python:3.12-slim-bookworm
COPY --from=uv /uv /uvx /bin/
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy PATH="/app/.venv/bin:$PATH" HF_HUB_DISABLE_SYMLINKS_WARNING=1 HOA_ROOT=/app
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable
COPY demo/public ./demo/public
COPY .streamlit ./.streamlit
RUN useradd --uid 10001 --create-home hoa && mkdir /app/runtime /app/generated \
    && chown -R hoa:hoa /app/runtime /app/generated /home/hoa
USER hoa
CMD ["uvicorn", "hoa.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
