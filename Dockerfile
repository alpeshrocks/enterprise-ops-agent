FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.16 /uv /usr/local/bin/
WORKDIR /app
ENV UV_LINK_MODE=copy PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock .python-version README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --extra claude
COPY --from=web /web/dist ./web/dist
RUN useradd --create-home app && mkdir .data && chown app .data
USER app
EXPOSE 8000
CMD ["/app/.venv/bin/opsagent", "serve", "--host", "0.0.0.0"]
