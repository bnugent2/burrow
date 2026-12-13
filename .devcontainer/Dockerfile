FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv
FROM ghcr.io/jdx/mise:2026.12.6@sha256:69dd5e24afd791466468353c293028f47ec9e6cf198f27924285c539db8d01ee AS mise
FROM python:3.15-slim@sha256:41ffdbb4535cfbbf0217721cee1e491b961b3e72f2bd53b5504317a11f3ad381

COPY --from=uv /uv /uvx /usr/local/bin/
COPY --from=mise /usr/local/bin/mise /usr/local/bin/mise
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git procps sudo \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash developer \
    && install -d -o developer -g developer /home/developer/.cache/uv
RUN UV_TOOL_BIN_DIR=/usr/local/bin UV_TOOL_DIR=/opt/burrow-devtools \
    uv tool install --python /usr/local/bin/python rust-just==1.59.0

ENV UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/home/developer/.burrow-venv
USER developer
WORKDIR /workspaces/burrow
