# ${name}

A small FastAPI service with a `GET /healthz` endpoint.

## Develop

```sh
uv sync
uv run pytest
uv run uvicorn ${package}.app:app --reload
```

## Container

```sh
docker build -t ${name} .
docker run --rm -p 8000:8000 ${name}
```

The image is built from `python:3.12-slim`, so it builds for both amd64 and arm64
(`docker buildx build --platform linux/amd64,linux/arm64 .`).
