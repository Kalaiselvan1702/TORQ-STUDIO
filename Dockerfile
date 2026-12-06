# Multi-stage Dockerfile for TORQ STUDIO Application
# Stage 1: Builder
FROM python:3.11-slim AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src/ ./src/

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir build && \
    python -m build --wheel

# Stage 2: Runtime
FROM python:3.11-slim AS runtime

# Security: Create non-root user and group
RUN groupadd -g 1000 torqgroup && \
    useradd -u 1000 -g torqgroup -s /bin/bash -m torquser

WORKDIR /app

# Install wheel from builder stage
COPY --from=builder /build/dist/*.whl /tmp/
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir /tmp/*.whl && \
    rm -rf /tmp/*.whl

# Create workspace mount point
RUN mkdir -p /workspace && chown -R torquser:torqgroup /workspace /app

USER torquser

# Default workspace
WORKDIR /workspace

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD torq-studio doctor || exit 1

ENTRYPOINT ["torq-studio"]
CMD ["doctor"]
