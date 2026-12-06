# Hardened Minimal Sandbox Image for Disposable Job Execution
FROM python:3.11-slim

# Security: create non-root sandbox runner
RUN groupadd -g 1000 sandboxgroup && \
    useradd -u 1000 -g sandboxgroup -s /bin/sh -m sandboxuser

# Install standard testing tools (pytest)
RUN pip install --no-cache-dir pytest

# Create restricted workspace directory
RUN mkdir -p /workspace && chown -R sandboxuser:sandboxgroup /workspace

USER sandboxuser
WORKDIR /workspace

# Default command
CMD ["pytest", "-v"]
