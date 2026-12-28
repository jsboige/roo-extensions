# MyIA MCP Proxy - Custom image
# Extends tbxark/mcp-proxy with sk-agent Python dependencies
# so sk-agent can run as a stdio subprocess alongside mcp-searxng.
# NB (22/09+): the live /sk-agent/ route is an HTTP relay to the dedicated
# sk-agent container :8100/mcp — this baked-in copy only serves a stdio route
# in config.json if one is declared there (the template declares the HTTP relay
# for sk-agent since #1357, 14/11).
#
# Build context must be the repo root (set in docker-compose.yml)
# Build:  cd docker && docker compose build mcp-proxy --no-cache
# Result: Single container serving all MCPs via SSE on port 9090

# Base pinned by tag AND digest. A floating `:latest` silently changes the accepted config
# shape (measured 25/12, #5799): v1.x rejects a numeric duration ("duration must be a string
# like \"30s\""), v0.43.2 rejects a string one ("cannot unmarshal string into ... of type
# time.Duration"). The two forms are mutually exclusive, so config.template.json follows the
# version pinned here.
FROM ghcr.io/tbxark/mcp-proxy:v1.8.0@sha256:fae31965cc8ce002ef804380d66a7a435a7c4dcc248f402a5ef868ee46254eeb

# Pre-install mcp-searxng at build time.
# It used to be launched with `npx -y mcp-searxng`, which installs into the shared
# /root/.npm/_npx cache on every container start. A partial install left behind by an
# interrupted start makes every later install fail with ENOTEMPTY (rename of node_modules/hono),
# the searxng child never starts, and mcp-proxy serves 404 on /searxng/* while the other
# routes stay healthy — a failure that looks like a lost config entry but is not one.
RUN npm install -g mcp-searxng

# Install sk-agent Python dependencies
COPY mcps/internal/servers/sk-agent/requirements.txt /tmp/sk-agent-requirements.txt
RUN pip install --no-cache-dir -r /tmp/sk-agent-requirements.txt && \
    rm /tmp/sk-agent-requirements.txt

# Copy sk-agent source code: the local import closure of sk_agent.py — the same
# list as the submodule's own Dockerfile (mcps/internal/servers/sk-agent, #4085).
# This relay Dockerfile has no guard test of its own and had drifted: a missing
# module killed the stdio route at container start, after the previous image was
# already replaced (measured 25/12, #5799).
COPY mcps/internal/servers/sk-agent/sk_agent.py \
     mcps/internal/servers/sk-agent/sk_agent_config.py \
     mcps/internal/servers/sk-agent/sk_agent_schemas.py \
     mcps/internal/servers/sk-agent/sk_agent_specs.py \
     mcps/internal/servers/sk-agent/sk_agent_capacity_gate.py \
     mcps/internal/servers/sk-agent/sk_agent_runtimes.py \
     mcps/internal/servers/sk-agent/sk_conversations.py \
     mcps/internal/servers/sk-agent/sk_context_condensation.py \
     mcps/internal/servers/sk-agent/sk_agent_turns.py \
     mcps/internal/servers/sk-agent/sk_agent_dotenv.py \
     mcps/internal/servers/sk-agent/sk_agent_trio.py \
     mcps/internal/servers/sk-agent/github_plugin.py \
     mcps/internal/servers/sk-agent/nb_coder_plugin.py \
     mcps/internal/servers/sk-agent/unit_tests_plugin.py \
     mcps/internal/servers/sk-agent/document_processing.py \
     mcps/internal/servers/sk-agent/media_processing.py \
     /opt/sk-agent/

# Guard: fail the BUILD when the COPY list drifts from the real import graph.
RUN PYTHONPATH=/opt/sk-agent python -c "import sk_agent" > /dev/null
