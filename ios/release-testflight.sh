#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_NAME="${APP_NAME:-MyApp}"
PROJECT_PATH="${PROJECT_PATH:-$SCRIPT_DIR/${APP_NAME}.xcodeproj}"
CONFIG_XCCONFIG="${CONFIG_XCCONFIG:-$SCRIPT_DIR/Shared/Config/Config.xcconfig}"
CI_XCCONFIG="${CI_XCCONFIG:-$SCRIPT_DIR/Shared/Config/CIBuild.xcconfig}"
EXPORT_OPTIONS_PLIST="${EXPORT_OPTIONS_PLIST:-$SCRIPT_DIR/ExportOptions.plist}"
SCHEME="${SCHEME:-$APP_NAME}"
ARCHIVE_PATH="${ARCHIVE_PATH:-/tmp/${APP_NAME}.xcarchive}"
EXPORT_PATH="${EXPORT_PATH:-/tmp/${APP_NAME}Export}"
API_BASE_URL_KEY="${API_BASE_URL_KEY:-APP_API_BASE_URL}"
DEV_BOOTSTRAP_TOKEN_KEY="${DEV_BOOTSTRAP_TOKEN_KEY:-APP_DEV_BOOTSTRAP_TOKEN}"

# Optional overrides:
#   DEVELOPMENT_TEAM=YOUR_TEAM_ID    (10-character Apple Developer Team ID)
#   API_BASE_URL=https://...         (Production backend API URL)
#   GID_CLIENT_ID=<id>.apps...       (Google OAuth iOS Client ID)
#   MARKETING_VERSION=1.0.0          (Optional CFBundleShortVersionString override)
#   BUILD_NUMBER=42                  (Optional CFBundleVersion override)
#   ALLOW_LOCALHOST_API=1            (Skip check that API URL is not localhost)

RESTORE_CI_CONFIG=0
CI_CONFIG_BACKUP=""

cleanup() {
  if [[ "$RESTORE_CI_CONFIG" -eq 1 ]]; then
    if [[ -n "$CI_CONFIG_BACKUP" && -f "$CI_CONFIG_BACKUP" ]]; then
      mv -f "$CI_CONFIG_BACKUP" "$CI_XCCONFIG"
    else
      rm -f "$CI_XCCONFIG"
    fi
  fi
}
trap cleanup EXIT

read_default_api_url() {
  if [[ ! -f "$CONFIG_XCCONFIG" ]]; then
    return 0
  fi
  awk -F'=' -v key="$API_BASE_URL_KEY" '$1 ~ "^[[:space:]]*" key "[[:space:]]*$" {
    val=$2
    gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
    gsub(/\/\$()\//, "//", val)
    print val
    exit
  }' "$CONFIG_XCCONFIG"
}

EFFECTIVE_API_URL="${API_BASE_URL:-$(read_default_api_url)}"
if [[ "$EFFECTIVE_API_URL" == http://127.0.0.1* || "$EFFECTIVE_API_URL" == http://localhost* ]]; then
  if [[ "${ALLOW_LOCALHOST_API:-0}" != "1" ]]; then
    echo "Error: ${API_BASE_URL_KEY} is set to '$EFFECTIVE_API_URL'." >&2
    echo "A physical iPhone on TestFlight requires a deployed HTTPS backend URL." >&2
    echo "Run with API_BASE_URL=https://api.example.com $0 (or set ALLOW_LOCALHOST_API=1 if your app has no backend)." >&2
    exit 1
  fi
fi

if [[ -n "${API_BASE_URL:-}" || -n "${GID_CLIENT_ID:-}" ]]; then
  mkdir -p "$(dirname "$CI_XCCONFIG")"
  if [[ -f "$CI_XCCONFIG" ]]; then
    CI_CONFIG_BACKUP="$(mktemp)"
    cp "$CI_XCCONFIG" "$CI_CONFIG_BACKUP"
  fi
  RESTORE_CI_CONFIG=1
  : > "$CI_XCCONFIG"
  if [[ -n "${API_BASE_URL:-}" ]]; then
    echo "Overriding ${API_BASE_URL_KEY} for archive: $API_BASE_URL"
    ESCAPED_API_URL="${API_BASE_URL//\/\//\/\$()\/}"
    printf '%s = %s\n' "$API_BASE_URL_KEY" "$ESCAPED_API_URL" >> "$CI_XCCONFIG"
  fi
  if [[ -n "${GID_CLIENT_ID:-}" ]]; then
    echo "Overriding GID_CLIENT_ID for archive..."
    printf 'GID_CLIENT_ID = %s\n' "$GID_CLIENT_ID" >> "$CI_XCCONFIG"
  fi
fi

XCODE_ARGS=(
  -project "$PROJECT_PATH"
  -scheme "$SCHEME"
  -configuration Release
  -destination "generic/platform=iOS"
  -archivePath "$ARCHIVE_PATH"
  -allowProvisioningUpdates
  "${DEV_BOOTSTRAP_TOKEN_KEY}="
)

DEVELOPMENT_TEAM="${DEVELOPMENT_TEAM:-YOUR_TEAM_ID}"
if [[ -n "$DEVELOPMENT_TEAM" && "$DEVELOPMENT_TEAM" != "YOUR_TEAM_ID" ]]; then
  XCODE_ARGS+=("DEVELOPMENT_TEAM=$DEVELOPMENT_TEAM")
fi

if [[ -n "${MARKETING_VERSION:-}" ]]; then
  XCODE_ARGS+=("MARKETING_VERSION=$MARKETING_VERSION")
fi

if [[ -n "${BUILD_NUMBER:-}" ]]; then
  XCODE_ARGS+=("CURRENT_PROJECT_VERSION=$BUILD_NUMBER")
fi

IOS_SDK_VERSION="$(xcrun --sdk iphoneos --show-sdk-version)"
echo "Using $(xcodebuild -version | tr '\n' ' ') (iOS SDK ${IOS_SDK_VERSION})"
if [[ "${IOS_SDK_VERSION%%.*}" -lt 27 && "${ALLOW_LEGACY_SDK:-0}" != "1" ]]; then
  echo "Error: Active iOS SDK is '${IOS_SDK_VERSION}', but Xcode 27 / iOS 27 SDK or later is required (ITMS-90725)." >&2
  echo "Select Xcode 27 with 'sudo xcode-select -s /Applications/Xcode.app/Contents/Developer' or set ALLOW_LEGACY_SDK=1 to bypass." >&2
  exit 1
fi

echo "Cleaning previous archive at $ARCHIVE_PATH..."
rm -rf "$ARCHIVE_PATH" "$EXPORT_PATH"

echo "Archiving $SCHEME (Release)..."
xcodebuild "${XCODE_ARGS[@]}" archive

echo "Exporting and uploading archive to App Store Connect / TestFlight..."
xcodebuild -exportArchive \
  -archivePath "$ARCHIVE_PATH" \
  -exportPath "$EXPORT_PATH" \
  -exportOptionsPlist "$EXPORT_OPTIONS_PLIST" \
  -allowProvisioningUpdates

echo "Done! Check App Store Connect -> TestFlight for the uploaded build."
