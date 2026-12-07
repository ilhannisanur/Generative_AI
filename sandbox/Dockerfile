# Execution environment for agent-generated code. One container per run.
FROM python:3.12-slim-bookworm

ARG NODE_MAJOR=24

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl git gnupg ripgrep \
    && mkdir -p /etc/apt/keyrings \
    && curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key \
        | gpg --dearmor -o /etc/apt/keyrings/nodesource.gpg \
    && echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_${NODE_MAJOR}.x nodistro main" \
        > /etc/apt/sources.list.d/nodesource.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends nodejs \
    && apt-get purge -y gnupg \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pytest

RUN useradd --create-home --uid 1000 sandbox \
    && mkdir /workspace \
    && chown sandbox:sandbox /workspace

USER sandbox
WORKDIR /workspace

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/home/sandbox/.local/bin:${PATH}" \
    GIT_AUTHOR_NAME="DevTeam Agent" \
    GIT_AUTHOR_EMAIL="agent@devteam.local" \
    GIT_COMMITTER_NAME="DevTeam Agent" \
    GIT_COMMITTER_EMAIL="agent@devteam.local"

CMD ["sleep", "infinity"]
