#!/usr/bin/env zsh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP_NAME="${APP_NAME:-MyApp}"
PROJECT_PATH="${PROJECT_PATH:-$REPO_ROOT/ios/${APP_NAME}.xcodeproj}"
SCHEME="${SCHEME:-$APP_NAME}"
BUNDLE_ID="${BUNDLE_ID:-com.example.myapp}"
DERIVED_DATA_PATH="${DERIVED_DATA_PATH:-/tmp/${APP_NAME}DerivedData}"

# 1. Try to find a currently booted iOS simulator UDID
SIM_ID="$(xcrun simctl list devices booted -j | python3 -c '
import json, sys
data = json.load(sys.stdin)
for runtime, devices in data.get("devices", {}).items():
    if "iOS" not in runtime and "SimRuntime.iOS" not in runtime:
        continue
    for d in devices:
        if d.get("state") == "Booted" and d.get("isAvailable", True):
            print(d["udid"])
            sys.exit(0)
')"

if [[ -n "$SIM_ID" ]]; then
  echo "Using currently running simulator: $SIM_ID"
else
  # 2. Otherwise pick an available iPhone simulator (preferring iPhone Pro) and boot it
  SIM_ID="$(xcrun simctl list devices available -j | python3 -c '
import json, sys
data = json.load(sys.stdin)
candidates = []
for runtime, devices in data.get("devices", {}).items():
    if "iOS" not in runtime and "SimRuntime.iOS" not in runtime:
        continue
    for d in devices:
        name = d.get("name", "")
        if d.get("isAvailable", True) and "iPhone" in name:
            score = (2 if "Pro" in name else 1, runtime, name)
            candidates.append((score, d["udid"], name))
if not candidates:
    sys.exit(1)
candidates.sort(reverse=True)
print(candidates[0][1])
')"

  if [[ -z "$SIM_ID" ]]; then
    echo "Error: No available iPhone simulator found." >&2
    exit 1
  fi

  echo "No running simulator found. Booting simulator $SIM_ID..."
  xcrun simctl boot "$SIM_ID" 2>/dev/null || true
fi

# Open the visible Simulator GUI window (Xcode 27 uses DeviceHub.app; older Xcode uses Simulator.app)
DEVICE_HUB_APP="$(xcode-select -p)/../Applications/DeviceHub.app"
LEGACY_SIM_APP="$(xcode-select -p)/Applications/Simulator.app"
if [[ -d "$DEVICE_HUB_APP" ]]; then
  open -a "$DEVICE_HUB_APP" --args -CurrentDeviceUDID "$SIM_ID"
elif [[ -d "$LEGACY_SIM_APP" ]]; then
  open -a "$LEGACY_SIM_APP" --args -CurrentDeviceUDID "$SIM_ID"
else
  open -b com.apple.dt.Devices --args -CurrentDeviceUDID "$SIM_ID" 2>/dev/null || \
  open -b com.apple.iphonesimulator --args -CurrentDeviceUDID "$SIM_ID" 2>/dev/null || true
fi
xcrun simctl bootstatus "$SIM_ID" -b

echo "Building $SCHEME for simulator $SIM_ID..."
xcodebuild \
  -project "$PROJECT_PATH" \
  -scheme "$SCHEME" \
  -destination "id=$SIM_ID" \
  -derivedDataPath "$DERIVED_DATA_PATH" \
  -configuration Debug \
  build

APP_PATH="$DERIVED_DATA_PATH/Build/Products/Debug-iphonesimulator/${APP_NAME}.app"
echo "Installing $APP_PATH onto $SIM_ID..."
if ! xcrun simctl install "$SIM_ID" "$APP_PATH"; then
  echo "Retrying install after uninstalling previous $BUNDLE_ID build..."
  xcrun simctl uninstall "$SIM_ID" "$BUNDLE_ID" 2>/dev/null || true
  xcrun simctl install "$SIM_ID" "$APP_PATH"
fi

echo "Launching $BUNDLE_ID on $SIM_ID..."
xcrun simctl launch "$SIM_ID" "$BUNDLE_ID"
