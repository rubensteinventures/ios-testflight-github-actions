# AGENTS.md — Applying Automated iOS Release & TestFlight CI/CD to Any Project

This guide instructs an AI coding agent on how to adopt and customize the automated iOS Simulator, local TestFlight, and GitHub Actions TestFlight CI/CD pipeline from this repository into a target iOS project.

---

## 1. Inspect the Target Repository First

Before copying or editing any files in the target repository, discover its existing structure and identifiers:

1. **Locate the Xcode project, schemes, and targets:**
   - Find `.xcodeproj` (e.g., `ios/AppName.xcodeproj` or `AppName.xcodeproj`).
   - Run `xcodebuild -list -json -project <path/to/AppName.xcodeproj>` to identify:
     - Main app scheme name (`SCHEME`)
     - Main app target name (`APP_NAME`)
     - Any embedded App Extension / Share Extension / Widget targets (`EXT_TARGET_NAME`)
     - Unit test target(s) included in the scheme
2. **Extract Bundle IDs, Team ID, and App Groups from `project.pbxproj` and `.entitlements`:**
   - Inspect `PRODUCT_BUNDLE_IDENTIFIER` values in `<AppName>.xcodeproj/project.pbxproj` for the main app (`APP_BUNDLE_ID`) and any extension target (`EXT_BUNDLE_ID`).
   - Inspect `DEVELOPMENT_TEAM` in `project.pbxproj` (`DEFAULT_TEAM_ID`). If none is set yet, ask the user for their 10-character Apple Developer Team ID or keep `YOUR_TEAM_ID` as an explicit placeholder and flag it for the user.
   - Search `.entitlements` files for `com.apple.security.application-groups` (`REQUIRED_APP_GROUP`). If the app does not use App Groups, leave `REQUIRED_APP_GROUP` empty (`""`).
3. **Check `.xcconfig`, `Info.plist`, and `PrivacyInfo.xcprivacy`:**
   - Check whether the project uses a shared `.xcconfig` file for build settings (such as an API base URL or Google OAuth Client ID).
   - Check the main app's `Info.plist` for `<key>ITSAppUsesNonExemptEncryption</key><false/>` so TestFlight builds clear export compliance without manual prompts.
   - Verify every shipped target (app and any extension) bundles a `PrivacyInfo.xcprivacy` resource file in its `PBXResourcesBuildPhase`.
4. **Determine the GitHub repository slug:**
   - Run `gh repo view --json nameWithOwner -q .nameWithOwner` or `git remote get-url origin` to find `owner/repo`.

---

## 2. Copy the Pipeline Files into the Target Repository

Copy the following files into the target repository (adjusting the `ios/` prefix if the target repository stores its `.xcodeproj` at the repository root instead of under `ios/`):

| Source File in This Template | Target Path | Notes |
| --- | --- | --- |
| `.github/workflows/testflight.yml` | `.github/workflows/testflight.yml` | GitHub Actions workflow |
| `ios/scripts/configure_ci_signing.py` | `ios/scripts/configure_ci_signing.py` | CI manual-signing & plist/xcconfig patcher (`chmod +x`) |
| `scripts/set-testflight-secrets.sh` | `scripts/set-testflight-secrets.sh` | Interactive GitHub secret uploader (`chmod +x`) |
| `ios/run-simulator.sh` | `ios/run-simulator.sh` | Local one-command Simulator build & launch (`chmod +x`) |
| `ios/release-testflight.sh` | `ios/release-testflight.sh` | Local Release archive & TestFlight upload (`chmod +x`) |
| `ios/ExportOptions.plist` | `ios/ExportOptions.plist` | Used by `ios/release-testflight.sh` |
| `ios/Shared/Config/Config.xcconfig` | `ios/Shared/Config/Config.xcconfig` | Copy if the project does not already have a base `.xcconfig`; ensure it ends with `#include? "DevSecrets.xcconfig"` and `#include? "CIBuild.xcconfig"` |

Merge the following entries into the target repository's `.gitignore` (never overwrite existing project-specific ignore rules):

```gitignore
# Xcode / Swift CI & Local Secrets
ios/Build/
ios/build/
ios/DerivedData/
*.xcuserdata/
*.xcworkspace/xcuserdata/
**/xcuserdata/
ios/Shared/Config/DevSecrets.swift
ios/Shared/Config/DevSecrets.xcconfig
ios/Shared/Config/CIBuild.xcconfig
*.ipa
*.xcarchive/
*.p8
*.p12
*.mobileprovision
```

---

## 3. Replace Placeholders Across All Adopted Files

Update the placeholders consistently across `.github/workflows/testflight.yml`, `ios/scripts/configure_ci_signing.py`, `scripts/set-testflight-secrets.sh`, `ios/run-simulator.sh`, `ios/release-testflight.sh`, and documentation:

| Placeholder | Replace With | Where It Appears |
| --- | --- | --- |
| `MyApp` | Target app / scheme / `.xcodeproj` basename | `.github/workflows/testflight.yml` (`APP_NAME`, `XCODEPROJ_PATH`, `SCHEME`, `APP_INFO_PLIST`), `ios/run-simulator.sh`, `ios/release-testflight.sh` |
| `com.example.myapp` | Main app `PRODUCT_BUNDLE_IDENTIFIER` | `.github/workflows/testflight.yml` (`APP_BUNDLE_ID`), `ios/scripts/configure_ci_signing.py` (`DEFAULT_APP_BUNDLE_ID`), `ios/run-simulator.sh` (`BUNDLE_ID`), `scripts/set-testflight-secrets.sh` |
| `MyAppShareExtension` | Extension target name (or `""` if single-target) | `.github/workflows/testflight.yml` (`EXT_TARGET_NAME`) |
| `com.example.myapp.ShareExtension` | Extension `PRODUCT_BUNDLE_IDENTIFIER` (or `""` if single-target) | `.github/workflows/testflight.yml` (`EXT_BUNDLE_ID`), `ios/scripts/configure_ci_signing.py` (`DEFAULT_EXT_BUNDLE_ID`), `scripts/set-testflight-secrets.sh` |
| `group.com.example.myapp` | Shared App Group ID (or `""` if not using App Groups) | `.github/workflows/testflight.yml` (`REQUIRED_APP_GROUP`), `ios/scripts/configure_ci_signing.py` (`DEFAULT_REQUIRED_APP_GROUP`) |
| `YOUR_TEAM_ID` | 10-character Apple Developer Team ID | `.github/workflows/testflight.yml` (`DEFAULT_TEAM_ID`), `ios/release-testflight.sh` (`DEVELOPMENT_TEAM`), `scripts/set-testflight-secrets.sh` (`DEFAULT_TEAM_ID`) |
| `your-org/your-repo` | GitHub `owner/repo` slug | `scripts/set-testflight-secrets.sh` (`REPO`) |
| `APP_API_BASE_URL` / `https://api.example.com` | Project's `.xcconfig` backend URL key & production URL | `.github/workflows/testflight.yml`, `ios/release-testflight.sh`, `ios/Shared/Config/Config.xcconfig` |
| `APP_DEV_BOOTSTRAP_TOKEN` | Project's debug token key (cleared in Release builds) | `.github/workflows/testflight.yml`, `ios/release-testflight.sh`, `ios/Shared/Config/Config.xcconfig` |

### Single-Target vs. Multi-Target (App Extension) Handling

- **Single-target apps (no Share/App Extension):**
  - Set `EXT_BUNDLE_ID: ""` and `EXT_TARGET_NAME: ""` in `.github/workflows/testflight.yml`.
  - Set `SKIP_SHARE_EXTENSION_PROFILE=1` as the default in `scripts/set-testflight-secrets.sh` (or leave it interactive; the script defaults to `N` when asked about an extension profile).
  - `configure_ci_signing.py` automatically runs in single-target mode when `--ext-profile-plist` is empty.
- **Apps with a Share/App Extension:**
  - Set `EXT_BUNDLE_ID` and `EXT_TARGET_NAME` to match the extension's bundle ID and target name.
  - If the app and extension share data via an App Group, set `REQUIRED_APP_GROUP` to `group.<your.bundle.id>` so CI verifies the App Group entitlement on both `.mobileprovision` files and both signed bundles inside the exported `.ipa`.
- **Apps with more than one extension (e.g., Share Extension + Widget Extension):**
  - Extend `configure_ci_signing.py` and `.github/workflows/testflight.yml` to accept a repeatable `--ext-profile` or a third profile secret following the exact pattern used for `EXT_PROFILE_BASE64`.

---

## 4. Verify Xcode Project Readiness for Non-Interactive TestFlight Uploads

Before finishing, check and fix these common App Store Connect / TestFlight blockers in the target iOS project:

1. **Export Compliance (`Info.plist`):**
   Ensure the main app's `Info.plist` includes:
   ```xml
   <key>ITSAppUsesNonExemptEncryption</key>
   <false/>
   ```
   (Unless the app uses custom/non-exempt encryption outside standard iOS/HTTPS APIs.)
2. **Privacy Manifest (`PrivacyInfo.xcprivacy`):**
   Ensure `PrivacyInfo.xcprivacy` exists and is included in the target's Copy Bundle Resources phase. The GitHub Actions workflow verifies `$APP_BUNDLE/PrivacyInfo.xcprivacy` inside the exported `.ipa`.
3. **Version & Build Number Settings (`project.pbxproj`):**
   Ensure the main app (and any extension target) either uses `GENERATE_INFOPLIST_FILE = YES` or references `$(MARKETING_VERSION)` for `CFBundleShortVersionString` and `$(CURRENT_PROJECT_VERSION)` for `CFBundleVersion` in its `Info.plist`, so `configure_ci_signing.py` updates propagate into the built `.ipa`.
4. **Optional `.xcconfig` Inclusion:**
   If the project uses a `.xcconfig` file, ensure it ends with:
   ```xcconfig
   #include? "DevSecrets.xcconfig"
   #include? "CIBuild.xcconfig"
   ```
   The `?` makes the include optional so local builds succeed when `CIBuild.xcconfig` is absent.

---

## 5. Run Verification Checks

Always execute these verification commands and confirm they pass before reporting completion to the user:

1. **Syntax check all shell scripts and Python helpers:**
   ```bash
   bash -n scripts/set-testflight-secrets.sh
   zsh -n ios/run-simulator.sh
   bash -n ios/release-testflight.sh
   python3 -m py_compile ios/scripts/configure_ci_signing.py
   plutil -lint ios/ExportOptions.plist
   ```
2. **Verify no residual `com.example.myapp`, `MyApp`, `YOUR_TEAM_ID`, or `your-org/your-repo` placeholders remain** in the target repository after customization:
   ```bash
   grep -rnE "com\.example\.myapp|MyApp|YOUR_TEAM_ID|your-org/your-repo|api\.example\.com" \
     .github/workflows/testflight.yml \
     scripts/set-testflight-secrets.sh \
     ios/run-simulator.sh \
     ios/release-testflight.sh \
     ios/scripts/configure_ci_signing.py
   ```
3. **Test `set-testflight-secrets.sh --help`:**
   ```bash
   ./scripts/set-testflight-secrets.sh --help
   ```
4. **Verify local Simulator build & test (when running on a Mac with Xcode installed):**
   ```bash
   xcodebuild test \
     -project "ios/<AppName>.xcodeproj" \
     -scheme "<AppName>" \
     -destination 'platform=iOS Simulator,name=iPhone 18 Pro' \
     CODE_SIGNING_ALLOWED=NO
   ```
5. **Document the setup in the target repo's `README.md`:**
   Copy the customized "TestFlight CI/CD via GitHub Actions" section from this repo's [`README.md`](README.md) into the target repo's `README.md` (or `docs/testflight-ci.md`).
