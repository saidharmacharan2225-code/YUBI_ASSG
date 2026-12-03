# Reproducible runtime: base image pinned by digest, every Python dependency pinned
# by version AND sha256 hash (requirements.lock), tests executed at build time so
# an image that violates an invariant can never be produced.
FROM python:3.11-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PYTHONPATH=/app/src \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-deps --require-hashes -r requirements.lock

COPY pyproject.toml Makefile README.md ./
COPY src ./src
COPY data ./data
COPY tests ./tests
COPY benchmarks ./benchmarks

RUN useradd --create-home --uid 10001 engine && chown -R engine /app
USER engine

RUN python -m pytest -p no:cacheprovider -q

ENTRYPOINT ["python", "-m", "bondengine"]
CMD ["demo"]
