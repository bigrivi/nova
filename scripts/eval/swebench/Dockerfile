# Nova runner image for the SWE-bench pilot.
#
# This image carries *Nova itself* so a task can run hermetically in a
# container instead of directly on the host. It is NOT the environment
# image of the repository under test: that one is supplied by the
# SWE-bench harness per instance, and the two must not be conflated.
# The harness prepares the target repo's working copy; this image only
# needs to run `nova run` against it (mounted or copied in).
#
# Build (context = repository root):
#   docker build -f scripts/eval/swebench/Dockerfile -t nova-swebench:pilot .
#
# Single-stage on purpose: a multi-stage build would have to relocate a
# venv across stages (paths in pyvenv.cfg/bin entry points are not
# relocatable), which is fiddly for a pilot whose priority is "Nova
# runs", not image size. Upgrade path when size matters: build a venv
# in a builder stage pinned to the same interpreter and copy it whole.
#
# Base tag: python:3.12-slim matches pyproject's requires-python >=3.12.
# Before real runs, align with the target repos' official base images
# and re-verify (e.g. system libs the tested repo's tests need).
FROM python:3.12-slim

# git: the agent inspects the workspace with git and the caller harvests
# `git diff` from it. coreutils: GNU `timeout` is the wall clock in
# run_task.sh and is absent from slim images by default. bash: run_task.sh.
RUN apt-get update \
 && apt-get install -y --no-install-recommends bash coreutils git ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Nova (Python package only; pyproject.toml is the dependency truth).
# README.md / LICENSE are referenced by pyproject metadata and must be
# present for the build. Frontend/TUI/Desktop assets are not needed for
# headless `nova run` and are deliberately not copied.
COPY pyproject.toml README.md LICENSE ./
COPY nova ./nova
RUN pip install --no-cache-dir .

# The pilot wrapper rides along so a task can run entirely in-container:
#   SOURCE_CONFIG=/run/config.json /opt/swebench/run_task.sh /work/<repo> "..."
COPY scripts/eval/swebench/run_task.sh scripts/eval/swebench/permissions.example.json /opt/swebench/
RUN chmod +x /opt/swebench/run_task.sh

# Smoke entrypoint: `import nova` is intentionally lazy (see
# nova/__init__.py), so it proves the package installed and parses, not
# that every dependency imports. A fuller check is
# `nova run --help`-level parsing plus a real run_task.sh invocation;
# for the pilot this cheap import is the agreed smoke test.
CMD ["python", "-c", "import nova.__main__; print(nova.__version__)"]
