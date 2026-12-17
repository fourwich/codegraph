FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[serve]"
ENV CODEGRAPH_HOST=0.0.0.0
WORKDIR /workspace
EXPOSE 8080
CMD ["codegraph", "serve", "--port", "8080", "--no-open-browser"]
