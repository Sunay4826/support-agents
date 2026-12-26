# Step 1: build the website. Node is only needed here, so it is not in the final image.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

# Step 2: the Python app, used for both the API and the worker.
FROM ghcr.io/astral-sh/uv:python3.13-trixie-slim
RUN useradd --create-home app
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER app
# Download the small embedding model now, so the first search is not slow.
RUN python -c "from chromadb.utils.embedding_functions import DefaultEmbeddingFunction as E; E()(['hi'])"
COPY desk ./desk
COPY policies ./policies
COPY evals ./evals
COPY --from=web /web/dist ./web/dist
EXPOSE 8000
CMD ["uvicorn", "desk.api:app", "--host", "0.0.0.0", "--port", "8000"]
