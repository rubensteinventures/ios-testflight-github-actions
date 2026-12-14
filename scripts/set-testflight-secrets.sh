#!/usr/bin/env bash
# Set GitHub Actions secrets required for the iOS TestFlight CI workflow.
#
# Usage:
#   ./scripts/set-testflight-secrets.sh
#   REPO=your-org/your-repo ./scripts/set-testflight-secrets.sh
#
# Values can come from:
#   - Environment variables (same names as the secrets, or *_PATH for files)
#   - Interactive prompts (secret input is not echoed)
#   - File paths for .p8 / .p12 / .mobileprovision (base64-encoded automatically)
#
# Required secrets:
#   APP_STORE_CONNECT_API_KEY_ID
#   APP_STORE_CONNECT_ISSUER_ID
#   APP_STORE_CONNECT_API_KEY_CONTENT               (base64 of AuthKey_*.p8)
#   APPLE_TEAM_ID                                   (10-character Apple Developer Team ID)
#   BUILD_CERTIFICATE_BASE64                        (base64 of Apple Distribution .p12)
#   P12_PASSWORD
#   BUILD_PROVISION_PROFILE_BASE64                  (base64 of com.example.myapp .mobileprovision)
#
# Optional secrets:
#   BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64  (base64 of com.example.myapp.ShareExtension .mobileprovision, if app has an extension)
#   KEYCHAIN_PASSWORD
#   GID_CLIENT_ID
#
# File-path env helpers (preferred over pasting raw secret material):
#   APP_STORE_CONNECT_API_KEY_P8_PATH
#   BUILD_CERTIFICATE_P12_PATH
#   BUILD_PROVISION_PROFILE_PATH
#   BUILD_SHARE_EXTENSION_PROVISION_PROFILE_PATH
#
# Never commit real .p8 / .p12 / .mobileprovision files or secret values.
# See README.md for full setup instructions.
#
# Options:
#   --dry-run   Validate inputs and print which secrets would be set (no values)
#   --help      Show this help

set -euo pipefail

REPO="${REPO:-your-org/your-repo}"
DEFAULT_TEAM_ID="${DEFAULT_TEAM_ID:-}"
DRY_RUN=0

usage() {
  sed -n '2,38p' "$0" | sed 's/^# \{0,1\}//'
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "$DRY_RUN" -eq 0 ]]; then
  if ! command -v gh >/dev/null 2>&1; then
    echo "Error: GitHub CLI (gh) is required. Install from https://cli.github.com/" >&2
    exit 1
  fi

  if ! gh auth status >/dev/null 2>&1; then
    echo "Error: gh is not authenticated. Run: gh auth login" >&2
    exit 1
  fi

  if [[ "$REPO" == "your-org/your-repo" ]]; then
    DETECTED_REPO="$(gh repo view --json nameWithOwner -q .nameWithOwner 2>/dev/null || true)"
    if [[ -n "$DETECTED_REPO" ]]; then
      REPO="$DETECTED_REPO"
    fi
  fi
fi

b64_file() {
  local path="$1"
  if [[ ! -f "$path" ]]; then
    echo "Error: file not found: $path" >&2
    return 1
  fi
  if base64 -w0 /dev/null >/dev/null 2>&1; then
    base64 -w0 <"$path"
  elif [[ "$(uname -s)" == "Darwin" ]]; then
    base64 -i "$path" | tr -d '\n'
  else
    base64 <"$path" | tr -d '\n'
  fi
}

prompt_secret() {
  local var_name="$1"
  local prompt="$2"
  local default="${3-}"
  local current="${!var_name-}"
  local value=""

  if [[ -n "${current}" ]]; then
    printf -v "$var_name" '%s' "$current"
    echo "Using existing env for ${var_name}." >&2
    return 0
  fi

  if [[ -n "$default" ]]; then
    read -r -s -p "${prompt} [default: ${default}]: " value
    echo >&2
    if [[ -z "$value" ]]; then
      value="$default"
    fi
  else
    while [[ -z "$value" ]]; do
      read -r -s -p "${prompt}: " value
      echo >&2
      if [[ -z "$value" ]]; then
        echo "Value required." >&2
      fi
    done
  fi
  printf -v "$var_name" '%s' "$value"
}

prompt_text() {
  local var_name="$1"
  local prompt="$2"
  local default="${3-}"
  local current="${!var_name-}"
  local value=""

  if [[ -n "${current}" ]]; then
    printf -v "$var_name" '%s' "$current"
    echo "Using existing env for ${var_name}." >&2
    return 0
  fi

  if [[ -n "$default" ]]; then
    read -r -p "${prompt} [${default}]: " value
    if [[ -z "$value" ]]; then
      value="$default"
    fi
  else
    while [[ -z "$value" ]]; do
      read -r -p "${prompt}: " value
      if [[ -z "$value" ]]; then
        echo "Value required." >&2
      fi
    done
  fi
  printf -v "$var_name" '%s' "$value"
}

prompt_optional_text() {
  local var_name="$1"
  local prompt="$2"
  local current="${!var_name-}"
  local value=""

  if [[ -n "${current}" ]]; then
    printf -v "$var_name" '%s' "$current"
    echo "Using existing env for ${var_name}." >&2
    return 0
  fi

  read -r -p "${prompt} (leave blank to skip): " value
  printf -v "$var_name" '%s' "$value"
}

prompt_file_path() {
  local var_name="$1"
  local prompt="$2"
  local current="${!var_name-}"
  local value=""

  if [[ -n "${current}" ]]; then
    printf -v "$var_name" '%s' "$current"
    echo "Using existing env for ${var_name}." >&2
    return 0
  fi

  while [[ -z "$value" || ! -f "$value" ]]; do
    read -r -p "${prompt}: " value
    value="${value/#\~/$HOME}"
    if [[ -z "$value" ]]; then
      echo "Path required." >&2
    elif [[ ! -f "$value" ]]; then
      echo "File not found: $value" >&2
      value=""
    fi
  done
  printf -v "$var_name" '%s' "$value"
}

set_secret() {
  local name="$1"
  local value="$2"

  if [[ -z "$value" ]]; then
    echo "Error: refusing to set empty secret ${name}" >&2
    return 1
  fi

  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "dry-run: would set ${name} (${#value} bytes)" >&2
    return 0
  fi

  if printf '%s' "$value" | gh secret set "$name" --repo "$REPO"; then
    echo "Set ${name}" >&2
  else
    echo "Error: failed to set ${name}" >&2
    return 1
  fi
}

echo "Target repository: ${REPO}" >&2
echo "This will set TestFlight CI secrets via \`gh secret set\`." >&2
echo "Secret values are never printed." >&2
echo >&2

# --- App Store Connect API key ---
prompt_text APP_STORE_CONNECT_API_KEY_ID \
  "APP_STORE_CONNECT_API_KEY_ID (Key ID)"

prompt_text APP_STORE_CONNECT_ISSUER_ID \
  "APP_STORE_CONNECT_ISSUER_ID (Issuer UUID)"

if [[ -n "${APP_STORE_CONNECT_API_KEY_CONTENT-}" ]]; then
  echo "Using existing env for APP_STORE_CONNECT_API_KEY_CONTENT." >&2
elif [[ -n "${APP_STORE_CONNECT_API_KEY_P8_PATH-}" ]]; then
  echo "Encoding .p8 from APP_STORE_CONNECT_API_KEY_P8_PATH..." >&2
  APP_STORE_CONNECT_API_KEY_CONTENT="$(b64_file "$APP_STORE_CONNECT_API_KEY_P8_PATH")"
else
  prompt_file_path APP_STORE_CONNECT_API_KEY_P8_PATH \
    "Path to AuthKey_XXXXXX.p8 (will be base64-encoded into APP_STORE_CONNECT_API_KEY_CONTENT)"
  APP_STORE_CONNECT_API_KEY_CONTENT="$(b64_file "$APP_STORE_CONNECT_API_KEY_P8_PATH")"
fi

# --- Team ---
prompt_text APPLE_TEAM_ID \
  "APPLE_TEAM_ID (10-character Apple Developer Team ID)" \
  "$DEFAULT_TEAM_ID"

# --- Distribution certificate ---
if [[ -n "${BUILD_CERTIFICATE_BASE64-}" ]]; then
  echo "Using existing env for BUILD_CERTIFICATE_BASE64." >&2
elif [[ -n "${BUILD_CERTIFICATE_P12_PATH-}" ]]; then
  echo "Encoding .p12 from BUILD_CERTIFICATE_P12_PATH..." >&2
  BUILD_CERTIFICATE_BASE64="$(b64_file "$BUILD_CERTIFICATE_P12_PATH")"
else
  prompt_file_path BUILD_CERTIFICATE_P12_PATH \
    "Path to Apple Distribution .p12 (will be base64-encoded into BUILD_CERTIFICATE_BASE64)"
  BUILD_CERTIFICATE_BASE64="$(b64_file "$BUILD_CERTIFICATE_P12_PATH")"
fi

prompt_secret P12_PASSWORD \
  "P12_PASSWORD (password used when exporting the .p12)"

# --- Provisioning profiles (Main App + Optional Share/App Extension) ---
if [[ -n "${BUILD_PROVISION_PROFILE_BASE64-}" ]]; then
  echo "Using existing env for BUILD_PROVISION_PROFILE_BASE64." >&2
elif [[ -n "${BUILD_PROVISION_PROFILE_PATH-}" ]]; then
  echo "Encoding profile from BUILD_PROVISION_PROFILE_PATH..." >&2
  BUILD_PROVISION_PROFILE_BASE64="$(b64_file "$BUILD_PROVISION_PROFILE_PATH")"
else
  prompt_file_path BUILD_PROVISION_PROFILE_PATH \
    "Path to App Store .mobileprovision for main app (e.g. com.example.myapp)"
  BUILD_PROVISION_PROFILE_BASE64="$(b64_file "$BUILD_PROVISION_PROFILE_PATH")"
fi

if [[ -n "${BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64-}" ]]; then
  echo "Using existing env for BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64." >&2
elif [[ -n "${BUILD_SHARE_EXTENSION_PROVISION_PROFILE_PATH-}" ]]; then
  echo "Encoding Share Extension profile from BUILD_SHARE_EXTENSION_PROVISION_PROFILE_PATH..." >&2
  BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64="$(b64_file "$BUILD_SHARE_EXTENSION_PROVISION_PROFILE_PATH")"
elif [[ "${SKIP_SHARE_EXTENSION_PROFILE:-0}" == "1" ]]; then
  BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64=""
else
  read -r -p "Configure an optional Share/App Extension provisioning profile? [y/N] " ext_yn
  ext_yn="${ext_yn:-N}"
  case "$ext_yn" in
    [Yy]*)
      prompt_file_path BUILD_SHARE_EXTENSION_PROVISION_PROFILE_PATH \
        "Path to App Store .mobileprovision for extension (e.g. com.example.myapp.ShareExtension)"
      BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64="$(b64_file "$BUILD_SHARE_EXTENSION_PROVISION_PROFILE_PATH")"
      ;;
    *)
      BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64=""
      ;;
  esac
fi

# --- Optional keychain password & Google OAuth Client ID ---
if [[ -z "${KEYCHAIN_PASSWORD-}" ]]; then
  read -r -p "Set optional KEYCHAIN_PASSWORD? [Y/n] " yn
  yn="${yn:-Y}"
  case "$yn" in
    [Nn]*)
      KEYCHAIN_PASSWORD=""
      ;;
    *)
      read -r -p "Generate a random KEYCHAIN_PASSWORD? [Y/n] " gen
      gen="${gen:-Y}"
      case "$gen" in
        [Nn]*)
          prompt_secret KEYCHAIN_PASSWORD "KEYCHAIN_PASSWORD"
          ;;
        *)
          if command -v openssl >/dev/null 2>&1; then
            KEYCHAIN_PASSWORD="$(openssl rand -base64 24 | tr -d '\n')"
            echo "Generated KEYCHAIN_PASSWORD (not displayed)." >&2
          else
            prompt_secret KEYCHAIN_PASSWORD "KEYCHAIN_PASSWORD (openssl unavailable; enter manually)"
          fi
          ;;
      esac
      ;;
  esac
else
  echo "Using existing env for KEYCHAIN_PASSWORD." >&2
fi

prompt_optional_text GID_CLIENT_ID \
  "GID_CLIENT_ID (optional iOS Google OAuth Client ID, e.g. <id>.apps.googleusercontent.com)"

echo >&2
echo "Uploading secrets to ${REPO}..." >&2

set_secret APP_STORE_CONNECT_API_KEY_ID "$APP_STORE_CONNECT_API_KEY_ID"
set_secret APP_STORE_CONNECT_ISSUER_ID "$APP_STORE_CONNECT_ISSUER_ID"
set_secret APP_STORE_CONNECT_API_KEY_CONTENT "$APP_STORE_CONNECT_API_KEY_CONTENT"
set_secret APPLE_TEAM_ID "$APPLE_TEAM_ID"
set_secret BUILD_CERTIFICATE_BASE64 "$BUILD_CERTIFICATE_BASE64"
set_secret P12_PASSWORD "$P12_PASSWORD"
set_secret BUILD_PROVISION_PROFILE_BASE64 "$BUILD_PROVISION_PROFILE_BASE64"

if [[ -n "${BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64:-}" ]]; then
  set_secret BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64 "$BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64"
else
  echo "Skipped BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64 (single-target app or omitted)." >&2
fi

if [[ -n "${KEYCHAIN_PASSWORD:-}" ]]; then
  set_secret KEYCHAIN_PASSWORD "$KEYCHAIN_PASSWORD"
else
  echo "Skipped KEYCHAIN_PASSWORD (optional)." >&2
fi

if [[ -n "${GID_CLIENT_ID:-}" ]]; then
  set_secret GID_CLIENT_ID "$GID_CLIENT_ID"
else
  echo "Skipped GID_CLIENT_ID (optional)." >&2
fi

echo >&2
if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "Dry run complete. No secrets were changed." >&2
else
  echo "Done. Verify with: gh secret list --repo ${REPO}" >&2
  echo "Then run Actions -> TestFlight (or push an ios-v* / v* tag)." >&2
fi
