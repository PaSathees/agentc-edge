# One image for the whole app: the logger, the jobs and the web inbox (see compose.yaml).
# images pinned by digest: the same bytes every build; Dependabot proposes each update
FROM python:3.15-slim-bookworm@sha256:498829c717b1e59fc42f0e7865eafe4e04ca0f70a3769d4ae70ba218df54507c
# the app installs with uv and never runs pip: drop it, and its known holes (SECURITY.md)
RUN python -m pip uninstall -y pip
COPY --from=ghcr.io/astral-sh/uv:0.13.1@sha256:4a1f3666816dafadd20ceb71eac9a7d56d7ef30279f7d64048519ab901ada336 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 \
    WATTSITTER_CONFIG=/config/config.toml WATTSITTER_DATA=/data
# the libraries first, so a code change does not reinstall them
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev
USER 1000:1000
ENTRYPOINT ["wattsitter"]
CMD ["--help"]
