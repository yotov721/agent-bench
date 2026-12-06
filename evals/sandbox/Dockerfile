# The container `agent-bench-eval --sandbox docker` runs the agent's shell commands in.
# Build it once, from the repository root:
#   docker build -t agent-bench-sandbox evals/sandbox
#
# Each command gets a fresh container from this image, with only the trial's work folder mounted at /work,
# no network, a read-only root filesystem and capped CPU, memory and processes (see DockerShell in tools.py).
# There is no network at run time, so anything a task's commands need must be installed here.
FROM python:3.13-slim

RUN pip install --no-cache-dir pytest==9.2.0

WORKDIR /work
