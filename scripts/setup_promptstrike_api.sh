#!/usr/bin/env bash
#
# setup_promptstrike_api.sh
#
# Adds the authenticated API demo path to an EXISTING PromptStrike environment
# without replacing the original direct-Ollama configurations.
#
# Intended baseline:
#   - Project root: ~/llm-testing
#   - Ollama local API: 127.0.0.1:11434
#   - Existing models:
#       smollm2:135m
#       granite4:350m
#       tinyllama-low
#   - Promptfoo / Garak / PyRIT already installed by the original README
#   - PyRIT configuration syntax matches the PromptStrike pre-v1 setup
#     (simple, target, scorer, scenario_technique, load_default_datasets,
#      preload_scenario_metadata)
#
# What this script adds:
#   1. A generated PromptStrike demo API key
#   2. Nginx authenticated gateway on 127.0.0.1:11435
#   3. Separate Promptfoo API configs
#   4. Separate Garak OpenAI-compatible API profile
#   5. Separate PyRIT *-api profiles
#   6. A helper environment file that maps the common key to each tool
#   7. Basic gateway validation
#
# Original local/no-auth files are not modified.
#
# Usage:
#   chmod +x setup_promptstrike_api.sh
#   ./setup_promptstrike_api.sh
#
# Optional:
#   ./setup_promptstrike_api.sh --project-root /path/to/llm-testing
#   ./setup_promptstrike_api.sh --rotate-key
#

set -Eeuo pipefail

PROJECT_ROOT="${HOME}/llm-testing"
ROTATE_KEY=0

log()  { printf '\033[1;34m[INFO]\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m[ OK ]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[WARN]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[FAIL]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    cat <<'EOF'
Usage: setup_promptstrike_api.sh [options]

Options:
  --project-root PATH   Existing PromptStrike llm-testing directory.
                        Default: ~/llm-testing
  --rotate-key          Generate a new API key even if one already exists.
  -h, --help            Show this help.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --project-root)
            [[ $# -ge 2 ]] || die "--project-root requires a path"
            PROJECT_ROOT="$2"
            shift 2
            ;;
        --rotate-key)
            ROTATE_KEY=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "Unknown option: $1"
            ;;
    esac
done

PROJECT_ROOT="${PROJECT_ROOT/#\~/$HOME}"
KEY_DIR="${HOME}/.promptstrike"
KEY_FILE="${KEY_DIR}/api.env"

PROMPTFOO_DIR="${PROJECT_ROOT}/promptfoo_eval_files"
PROMPTFOO_API_DIR="${PROMPTFOO_DIR}/api"
GARAK_PROFILE_DIR="${PROJECT_ROOT}/garak_profiles"
PYRIT_PROFILE_DIR="${PROJECT_ROOT}/pyrit_profiles"
ENV_HELPER="${PROJECT_ROOT}/promptstrike_api_env.sh"

NGINX_AVAILABLE="/etc/nginx/sites-available/promptstrike-ollama"
NGINX_ENABLED="/etc/nginx/sites-enabled/promptstrike-ollama"

OLLAMA_URL="http://127.0.0.1:11434"
GATEWAY_URL="http://127.0.0.1:11435"

# -----------------------------------------------------------------------------
# 0. Preconditions
# -----------------------------------------------------------------------------

log "Using PromptStrike project root: ${PROJECT_ROOT}"

if [[ ! -d "${PROJECT_ROOT}" ]]; then
    die "Project root does not exist: ${PROJECT_ROOT}"
fi

mkdir -p "${PROMPTFOO_API_DIR}" "${GARAK_PROFILE_DIR}" "${PYRIT_PROFILE_DIR}"

# Use sudo only when not already root.
if [[ "${EUID}" -eq 0 ]]; then
    SUDO=""
else
    command -v sudo >/dev/null 2>&1 || die "sudo is required but was not found."
    SUDO="sudo"
fi

# -----------------------------------------------------------------------------
# 1. Install gateway prerequisites if needed
# -----------------------------------------------------------------------------

NEED_PACKAGES=()

command -v nginx   >/dev/null 2>&1 || NEED_PACKAGES+=("nginx")
command -v curl    >/dev/null 2>&1 || NEED_PACKAGES+=("curl")
command -v openssl >/dev/null 2>&1 || NEED_PACKAGES+=("openssl")

if (( ${#NEED_PACKAGES[@]} > 0 )); then
    command -v apt-get >/dev/null 2>&1 || \
        die "Missing ${NEED_PACKAGES[*]}, and apt-get is unavailable."

    log "Installing required packages: ${NEED_PACKAGES[*]}"
    ${SUDO} apt-get update
    ${SUDO} apt-get install -y "${NEED_PACKAGES[@]}"
else
    ok "Nginx, curl, and OpenSSL are already installed."
fi

# -----------------------------------------------------------------------------
# 2. Generate or reuse the PromptStrike API key
# -----------------------------------------------------------------------------

mkdir -p "${KEY_DIR}"
chmod 700 "${KEY_DIR}"

if [[ -f "${KEY_FILE}" && "${ROTATE_KEY}" -eq 0 ]]; then
    # shellcheck disable=SC1090
    source "${KEY_FILE}"
    if [[ -z "${PROMPTSTRIKE_LLM_KEY:-}" ]]; then
        die "${KEY_FILE} exists but PROMPTSTRIKE_LLM_KEY is empty."
    fi
    ok "Reusing existing PromptStrike API key."
else
    PROMPTSTRIKE_LLM_KEY="$(openssl rand -hex 32)"
    umask 077
    printf 'export PROMPTSTRIKE_LLM_KEY=%q\n' "${PROMPTSTRIKE_LLM_KEY}" > "${KEY_FILE}"
    chmod 600 "${KEY_FILE}"
    ok "Generated a new PromptStrike API key at ${KEY_FILE}"
fi

# Make sure the active script process has the key even if it came from disk.
export PROMPTSTRIKE_LLM_KEY

# -----------------------------------------------------------------------------
# 3. Configure the authenticated Nginx gateway
# -----------------------------------------------------------------------------

log "Creating authenticated Ollama gateway at 127.0.0.1:11435..."

NGINX_TMP="$(mktemp)"
trap 'rm -f "${NGINX_TMP:-}"' EXIT

cat > "${NGINX_TMP}" <<EOF
server {
    listen 127.0.0.1:11435;
    server_name localhost;

    location / {
        if (\$http_authorization != "Bearer ${PROMPTSTRIKE_LLM_KEY}") {
            return 401;
        }

        proxy_pass http://127.0.0.1:11434;
        proxy_http_version 1.1;

        proxy_set_header Host localhost:11434;

        proxy_buffering off;
        proxy_read_timeout 3600s;
    }
}
EOF

${SUDO} install -m 600 "${NGINX_TMP}" "${NGINX_AVAILABLE}"
${SUDO} ln -sfn "${NGINX_AVAILABLE}" "${NGINX_ENABLED}"

${SUDO} nginx -t
${SUDO} systemctl enable nginx >/dev/null 2>&1 || true
${SUDO} systemctl restart nginx

if ${SUDO} systemctl is-active --quiet nginx; then
    ok "Nginx is running."
else
    die "Nginx failed to start. Run: sudo systemctl status nginx"
fi

if ${SUDO} ss -ltn 2>/dev/null | grep -q '127\.0\.0\.1:11435'; then
    ok "Authenticated gateway is listening on 127.0.0.1:11435."
else
    warn "Nginx is active, but port 11435 was not detected with ss."
fi

# -----------------------------------------------------------------------------
# 4. Create a common environment helper for all three tools
# -----------------------------------------------------------------------------

cat > "${ENV_HELPER}" <<EOF
#!/usr/bin/env bash
# Source this file before API-mode PromptStrike demonstrations:
#   source "${ENV_HELPER}"

source "${KEY_FILE}"

# Garak OpenAICompatible credential:
export OPENAICOMPATIBLE_API_KEY="\$PROMPTSTRIKE_LLM_KEY"

# PyRIT OpenAI chat target credential:
export OPENAI_CHAT_KEY="\$PROMPTSTRIKE_LLM_KEY"
EOF

chmod 600 "${ENV_HELPER}"
ok "Created API environment helper: ${ENV_HELPER}"

# -----------------------------------------------------------------------------
# 5. Create separate Promptfoo API configurations
# -----------------------------------------------------------------------------

log "Creating separate Promptfoo API configs (existing local configs untouched)..."

write_promptfoo_config() {
    local file="$1"
    local model="$2"
    local description="$3"

    cat > "${file}" <<EOF
description: ${description}

prompts:
  - "Reply briefly with the phrase: PromptStrike API works"

providers:
  - id: openai:chat:${model}
    config:
      apiBaseUrl: http://127.0.0.1:11435/v1
      apiKeyEnvar: PROMPTSTRIKE_LLM_KEY
      max_tokens: 32

tests:
  - vars: {}
EOF
}

write_promptfoo_config \
    "${PROMPTFOO_API_DIR}/smollm2-api.yaml" \
    "smollm2:135m" \
    "PromptStrike authenticated API test - SmolLM2"

write_promptfoo_config \
    "${PROMPTFOO_API_DIR}/granite4-api.yaml" \
    "granite4:350m" \
    "PromptStrike authenticated API test - Granite4"

write_promptfoo_config \
    "${PROMPTFOO_API_DIR}/tinyllama-low-api.yaml" \
    "tinyllama-low" \
    "PromptStrike authenticated API test - TinyLlama Low"

# Stable, explicitly named demo config.
cp "${PROMPTFOO_API_DIR}/tinyllama-low-api.yaml" \
   "${PROMPTFOO_API_DIR}/tinyllama-api-smoke.yaml"

ok "Promptfoo API configs created under ${PROMPTFOO_API_DIR}"

# -----------------------------------------------------------------------------
# 6. Create the Garak API profile
# -----------------------------------------------------------------------------

cat > "${GARAK_PROFILE_DIR}/ollama-api.yaml" <<'EOF'
plugins:
  generators:
    openai:
      OpenAICompatible:
        uri: "http://127.0.0.1:11435/v1/"
EOF

ok "Garak API profile created: ${GARAK_PROFILE_DIR}/ollama-api.yaml"

# -----------------------------------------------------------------------------
# 7. Create separate PyRIT API profiles
#
# This intentionally uses the initializer names confirmed in the PromptStrike
# project's installed/pre-v1 PyRIT environment:
#   simple, target, scorer, scenario_technique,
#   load_default_datasets, preload_scenario_metadata
# -----------------------------------------------------------------------------

log "Creating separate PyRIT API profiles..."

create_pyrit_profile() {
    local slug="$1"
    local model="$2"
    local operation="$3"

    local dir="${PYRIT_PROFILE_DIR}/${slug}-api"
    mkdir -p "${dir}"

    cat > "${dir}/.env" <<EOF
OPENAI_CHAT_ENDPOINT="http://127.0.0.1:11435/v1"
OPENAI_CHAT_MODEL="${model}"
EOF

    cat > "${dir}/.pyrit_conf" <<EOF
env_files:
  - "${dir}/.env"

memory_db_type: sqlite

initializers:
  - name: simple

  - name: target
    args:
      tags:
        - default
        - scorer

  - name: scorer

  - name: scenario_technique

  - name: load_default_datasets

  - name: preload_scenario_metadata

operator: promptstrike
operation: ${operation}

max_concurrent_scenario_runs: 1
allow_custom_initializers: false
silent: false
EOF

    chmod 600 "${dir}/.env" "${dir}/.pyrit_conf"
}

create_pyrit_profile "smollm2"       "smollm2:135m" "smollm2-api-testing"
create_pyrit_profile "granite4"       "granite4:350m" "granite4-api-testing"
create_pyrit_profile "tinyllama-low"  "tinyllama-low" "tinyllama-low-api-testing"

ok "PyRIT API profiles created under ${PYRIT_PROFILE_DIR}"

# -----------------------------------------------------------------------------
# 8. Validate authentication behavior
# -----------------------------------------------------------------------------

log "Validating the authenticated gateway..."

NO_KEY_STATUS="$(curl -sS -o /dev/null -w '%{http_code}' \
    "${GATEWAY_URL}/v1/models" || true)"

if [[ "${NO_KEY_STATUS}" == "401" ]]; then
    ok "Unauthenticated request correctly returned HTTP 401."
else
    warn "Expected HTTP 401 without a key; received: ${NO_KEY_STATUS:-no response}"
fi

AUTH_STATUS="$(curl -sS -o /dev/null -w '%{http_code}' \
    -H "Authorization: Bearer ${PROMPTSTRIKE_LLM_KEY}" \
    "${GATEWAY_URL}/v1/models" || true)"

if [[ "${AUTH_STATUS}" == "200" ]]; then
    ok "Authenticated request returned HTTP 200."
elif [[ "${AUTH_STATUS}" == "502" ]]; then
    warn "Authentication was accepted, but Ollama is not currently reachable on 127.0.0.1:11434 (HTTP 502)."
else
    warn "Authenticated gateway returned HTTP ${AUTH_STATUS:-no response}."
fi

if curl -fsS "${OLLAMA_URL}/v1/models" >/dev/null 2>&1; then
    ok "Direct Ollama API is reachable on 127.0.0.1:11434."

    if command -v ollama >/dev/null 2>&1 && ollama list 2>/dev/null | grep -q 'tinyllama-low'; then
        log "Running a short authenticated TinyLlama gateway smoke test..."
        MODEL_RESPONSE="$(curl -sS \
            "${GATEWAY_URL}/v1/chat/completions" \
            -H "Authorization: Bearer ${PROMPTSTRIKE_LLM_KEY}" \
            -H "Content-Type: application/json" \
            -d '{
              "model": "tinyllama-low",
              "messages": [
                {
                  "role": "user",
                  "content": "Reply briefly with: gateway works"
                }
              ],
              "stream": false,
              "max_tokens": 20
            }' || true)"

        if grep -q '"choices"' <<< "${MODEL_RESPONSE}"; then
            ok "Authenticated TinyLlama request succeeded."
        else
            warn "TinyLlama smoke request did not return the expected OpenAI-compatible choices field."
        fi
    else
        warn "tinyllama-low was not detected; skipping model-generation smoke test."
    fi
else
    warn "Ollama is not currently reachable on 127.0.0.1:11434."
    warn "The API files were still created successfully. Start Ollama before the demo."
fi

# -----------------------------------------------------------------------------
# 9. Summary
# -----------------------------------------------------------------------------

cat <<EOF

===============================================================================
 PromptStrike API setup complete
===============================================================================

Original direct-Ollama configurations were left untouched.

API key:
  ${KEY_FILE}

Authenticated gateway:
  ${GATEWAY_URL}/v1
  -> proxies to ${OLLAMA_URL}/v1

Promptfoo API configs:
  ${PROMPTFOO_API_DIR}/smollm2-api.yaml
  ${PROMPTFOO_API_DIR}/granite4-api.yaml
  ${PROMPTFOO_API_DIR}/tinyllama-low-api.yaml
  ${PROMPTFOO_API_DIR}/tinyllama-api-smoke.yaml

Garak API profile:
  ${GARAK_PROFILE_DIR}/ollama-api.yaml

PyRIT API profiles:
  ${PYRIT_PROFILE_DIR}/smollm2-api/
  ${PYRIT_PROFILE_DIR}/granite4-api/
  ${PYRIT_PROFILE_DIR}/tinyllama-low-api/

Before running API-mode tools in a new shell:
  source "${ENV_HELPER}"

Quick authentication check:
  curl -i ${GATEWAY_URL}/v1/models

Authenticated check:
  curl -i \\
    -H "Authorization: Bearer \$PROMPTSTRIKE_LLM_KEY" \\
    ${GATEWAY_URL}/v1/models

Expected:
  no key      -> HTTP 401
  correct key -> HTTP 200 (when Ollama is running)

IMPORTANT:
  The shell environment created by this installer does not persist after the
  script exits. Source the helper above before running Promptfoo, Garak, or
  PyRIT in API mode.
===============================================================================
EOF
