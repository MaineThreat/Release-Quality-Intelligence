# Execution environment for benchmark tasks. Hardened at run time as well: no network, read-only filesystem,
# non-root user, memory/CPU/PID limits, no capabilities (see src/rqi/executor.py DockerExecutor).
ARG BASE_IMAGE=python:3.12-slim
FROM ${BASE_IMAGE}
RUN pip install --no-cache-dir pytest==8.3.4 \
 && useradd -u 10001 -M -d /nonexistent -s /usr/sbin/nologin runner
USER 10001
WORKDIR /work
HEALTHCHECK NONE
