# Automated iOS Release & TestFlight CI/CD Guide

A drop-in toolkit and setup guide for building, testing, signing, verifying, and uploading native iOS and iPadOS apps (including optional Share/App Extensions) to **TestFlight** using **GitHub Actions**, native **`xcodebuild`**, and **`xcrun altool`**—plus one-command local Simulator and local TestFlight release scripts.

It eliminates the fragility of Ruby/Fastlane/Match setups and avoids global `xcodebuild` signing flags that break Swift Package Manager resource bundles on CI runners.

- **Zero external build tools.** Uses only native macOS/Xcode CLIs (`xcodebuild`, `xcrun simctl`, `xcrun altool`, `security`, `PlistBuddy`), Python 3 (`plistlib`), and GitHub CLI (`gh`).
- **SwiftPM-safe CI signing.** [`ios/scripts/configure_ci_signing.py`](ios/scripts/configure_ci_signing.py) patches manual code signing only on your app and extension targets inside `project.pbxproj`, leaving Swift Package Manager targets on automatic signing.
- **Single-target or App Extension ready.** Works out of the box for standalone iOS apps and automatically validates and signs an embedded Share/App Extension when `BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64` is configured.
- **Fail-fast preflight & post-export verification.** Validates `.mobileprovision` expiry, distribution type (`App Store Connect` vs. Development/Ad Hoc), Team ID, Bundle IDs, and App Group entitlements before archiving, then inspects the exported `.ipa` payload (`DTSDKName`, `PrivacyInfo.xcprivacy`, embedded entitlements) before uploading.
- **One-command local workflows.** Launch in Simulator (`./ios/run-simulator.sh`), upload a local Release archive (`./ios/release-testflight.sh`), or configure all GitHub Actions secrets (`./scripts/set-testflight-secrets.sh`).

```bash
# 1. Configure GitHub Actions TestFlight secrets interactively (or via env vars)
./scripts/set-testflight-secrets.sh

# 2. Trigger a signed TestFlight release via tag push
git tag ios-v1.0.0 && git push origin ios-v1.0.0
#=> Runs Simulator unit tests, archives & signs Release IPA, verifies entitlements, and uploads to TestFlight
```

---

## Table of Contents

- [Repository Structure](#repository-structure)
- [How the Automated Release Pipeline Works](#how-the-automated-release-pipeline-works)
- [Placeholders Reference](#placeholders-reference)
- [Local Development & Release Scripts](#local-development--release-scripts)
- [TestFlight CI/CD via GitHub Actions](#testflight-cicd-via-github-actions)
  - [Step 1: One-Time Apple Developer & App Store Connect Setup](#step-1-one-time-apple-developer--app-store-connect-setup)
  - [Step 2: Retrieve the Required Credentials & Secrets](#step-2-retrieve-the-required-credentials--secrets)
  - [Step 3: Add Secrets & Variables in GitHub](#step-3-add-secrets--variables-in-github)
  - [Step 4: Triggering a Build & TestFlight Deploy](#step-4-triggering-a-build--testflight-deploy)
- [Security Checklist](#security-checklist)

---

## Repository Structure

| Path | Purpose |
| --- | --- |
| [`.github/workflows/testflight.yml`](.github/workflows/testflight.yml) | GitHub Actions pipeline to select Xcode, cache/resolve SwiftPM packages, run Simulator tests, import signing credentials into an ephemeral keychain, archive & export the IPA, verify bundle metadata/entitlements, and upload to TestFlight. |
| [`ios/scripts/configure_ci_signing.py`](ios/scripts/configure_ci_signing.py) | Validates decoded `.mobileprovision` plists and patches `project.pbxproj`, `CIBuild.xcconfig`, `Info.plist` (optional Google OAuth URL scheme), and `ExportOptions.plist` for CI Release builds. |
| [`scripts/set-testflight-secrets.sh`](scripts/set-testflight-secrets.sh) | Interactive `gh secret set` helper that base64-encodes `.p8`, `.p12`, and `.mobileprovision` files and uploads all required GitHub Actions secrets (supports `--dry-run`). |
| [`ios/run-simulator.sh`](ios/run-simulator.sh) | Finds a booted (or boots an available) iPhone Simulator, opens `DeviceHub.app` / `Simulator.app`, builds Debug, installs `.app` (retrying after uninstall on bundle mismatch), and launches the app. |
| [`ios/release-testflight.sh`](ios/release-testflight.sh) | Builds a local Release archive and uploads directly to App Store Connect / TestFlight using local Xcode automatic signing and [`ios/ExportOptions.plist`](ios/ExportOptions.plist). |
| [`ios/ExportOptions.plist`](ios/ExportOptions.plist) | Export configuration (`destination: upload`, `method: app-store-connect`, `signingStyle: automatic`) used by `ios/release-testflight.sh`. |
| [`ios/Shared/Config/Config.xcconfig`](ios/Shared/Config/Config.xcconfig) | Shared build settings file (`APP_API_BASE_URL`, `GID_CLIENT_ID`) that optionally includes gitignored `DevSecrets.xcconfig` and `CIBuild.xcconfig`. |
| [`.gitignore`](.gitignore) | Prevents committing `.p8`, `.p12`, `.mobileprovision`, `.ipa`, `.xcarchive/`, `DevSecrets.xcconfig`, and `CIBuild.xcconfig`. |
| [`AGENTS.md`](AGENTS.md) | Step-by-step instructions for an AI coding agent to apply and customize this release automation in another iOS repository. |
| [`LICENSE`](LICENSE) | MIT License. |

---

## How the Automated Release Pipeline Works

```mermaid
flowchart TD
    A["Trigger: git tag ios-v* / v* or workflow_dispatch"] --> B["Validate Required GitHub Secrets"]
    B --> C["Resolve Marketing Version & Build Number (run_number + BUILD_NUMBER_OFFSET)"]
    C --> D["Select Latest Non-Beta Xcode >= 27 & Verify iOS SDK >= 27"]
    D --> E["Cache & Resolve Swift Package Manager Dependencies"]
    E --> F["Boot Available iPhone Simulator & Run XCTest Suite (CODE_SIGNING_ALLOWED=NO)"]
    F --> G["Import Apple Distribution .p12 into Ephemeral CI Keychain"]
    G --> H["Decode .mobileprovision Plists & Run configure_ci_signing.py"]
    H --> I["xcodebuild archive (Release) & xcodebuild -exportArchive"]
    I --> J["Unzip IPA & Verify SDK, Versions, PrivacyInfo.xcprivacy, and Entitlements"]
    J --> K["Upload IPA to TestFlight via xcrun altool (--apiKey / --apiIssuer)"]
    K --> L["Upload IPA Artifact, Wipe Ephemeral Keychain, Write Job Summary"]
```

### Why Target-Level `project.pbxproj` Patching Matters

Passing `CODE_SIGN_STYLE=Manual` and `PROVISIONING_PROFILE_SPECIFIER=...` as command-line arguments to `xcodebuild archive` overrides build settings globally across **all** targets—including Swift Package Manager targets and third-party resource bundles, which do not have provisioning profiles and will fail the archive.

Instead, [`ios/scripts/configure_ci_signing.py`](ios/scripts/configure_ci_signing.py) parses the `/* Begin XCBuildConfiguration section */` of `project.pbxproj` on the ephemeral CI runner and sets `CODE_SIGN_STYLE = Manual`, `CODE_SIGN_IDENTITY = "Apple Distribution"`, `DEVELOPMENT_TEAM`, `PROVISIONING_PROFILE_SPECIFIER`, `CURRENT_PROJECT_VERSION`, and `MARKETING_VERSION` **only** on the `Release` configurations matching `APP_BUNDLE_ID` (and `EXT_BUNDLE_ID` when an extension profile is provided).

---

## Placeholders Reference

All files in this repository use sanitized placeholders. Replace them with your project's values when adopting this workflow (or point your coding agent at [`AGENTS.md`](AGENTS.md)):

| Placeholder | Example Value | Description |
| --- | --- | --- |
| `MyApp` | `AcmeNotes` | Xcode project name (`ios/MyApp.xcodeproj`), scheme name, and main app target name |
| `MyAppShareExtension` | `AcmeNotesShareExtension` | Optional embedded Share/App Extension target name |
| `com.example.myapp` | `com.acme.notes` | Main iOS app `PRODUCT_BUNDLE_IDENTIFIER` |
| `com.example.myapp.ShareExtension` | `com.acme.notes.ShareExtension` | Optional Share/App Extension `PRODUCT_BUNDLE_IDENTIFIER` |
| `group.com.example.myapp` | `group.com.acme.notes` | Optional shared App Group identifier |
| `YOUR_TEAM_ID` | `A1B2C3D4E5` | 10-character Apple Developer Team ID |
| `your-org/your-repo` | `acme/acme-notes-ios` | GitHub `owner/repo` slug |
| `https://api.example.com` | `https://api.acme.com` | Production HTTPS backend base URL |
| `<YOUR_GOOGLE_CLIENT_ID>.apps.googleusercontent.com` | `123456-abc.apps.googleusercontent.com` | Optional Google OAuth 2.0 iOS Client ID |

---

## Local Development & Release Scripts

### 1. Run Unit Tests on Simulator

```bash
xcodebuild test \
  -project ios/MyApp.xcodeproj \
  -scheme MyApp \
  -destination 'platform=iOS Simulator,name=iPhone 18 Pro' \
  CODE_SIGNING_ALLOWED=NO
```

### 2. Launch on iOS Simulator (One Command)

[`ios/run-simulator.sh`](ios/run-simulator.sh) automatically detects a currently booted iOS Simulator (or selects and boots an available iPhone Pro simulator), opens the Simulator GUI (`DeviceHub.app` on Xcode 27 or `Simulator.app` on older Xcode), builds the `Debug` configuration, installs the `.app` bundle, and launches it:

```bash
./ios/run-simulator.sh
```

Override defaults via environment variables if needed:

```bash
APP_NAME=MyApp BUNDLE_ID=com.example.myapp ./ios/run-simulator.sh
```

### 3. Local TestFlight Upload (Without CI)

[`ios/release-testflight.sh`](ios/release-testflight.sh) archives the `Release` configuration locally using Xcode automatic signing (`-allowProvisioningUpdates`) and uploads directly to App Store Connect via [`ios/ExportOptions.plist`](ios/ExportOptions.plist). It also guards against accidentally archiving a build pointed at `http://localhost` or `http://127.0.0.1`:

```bash
./ios/release-testflight.sh
```

With optional overrides:

```bash
DEVELOPMENT_TEAM=YOUR_TEAM_ID \
API_BASE_URL=https://api.example.com \
MARKETING_VERSION=1.0.1 \
BUILD_NUMBER=42 \
./ios/release-testflight.sh
```

---

## TestFlight CI/CD via GitHub Actions

The [`.github/workflows/testflight.yml`](.github/workflows/testflight.yml) workflow builds, tests, archives, signs, verifies, and uploads your iOS app (and optional Share/App Extension) to **TestFlight** on `xcode-27` runners (Xcode 27 / iOS 27 SDK) using native `xcodebuild` and `xcrun altool`.

- **Bundle IDs:** `com.example.myapp` (main app) and optional `com.example.myapp.ShareExtension` (Share Extension)
- **App Group (optional):** `group.com.example.myapp`
- **Default Apple Team ID:** `YOUR_TEAM_ID` (overridable via the `APPLE_TEAM_ID` secret or repository variable)

### Step 1: One-Time Apple Developer & App Store Connect Setup

Complete these once in the [Apple Developer Portal](https://developer.apple.com/account/resources) and [App Store Connect](https://appstoreconnect.apple.com):

1. **(Optional) Create the App Group** (`Certificates, Identifiers & Profiles` -> `Identifiers` -> `+` -> **App Groups**):
   - Identifier: `group.com.example.myapp`
   - Description: `MyApp Shared Container`
2. **Register your App ID(s)** (`Identifiers` -> `+` -> **App IDs** -> **App**):
   - Main app: Explicit Bundle ID `com.example.myapp`
   - Share Extension (if your app includes one): Explicit Bundle ID `com.example.myapp.ShareExtension`
   - If using an App Group, enable the **App Groups** capability on **both** App IDs, click **Configure**, select `group.com.example.myapp`, and click **Save**.
3. **Create the App Record in App Store Connect** (`Apps` -> `+` -> **New App**):
   - Platform: **iOS**
   - Name: `MyApp`
   - Bundle ID: `com.example.myapp`
   - SKU: e.g. `myapp-ios`

### Step 2: Retrieve the Required Credentials & Secrets

#### 1. App Store Connect API Key (for TestFlight uploads)

1. Open [App Store Connect](https://appstoreconnect.apple.com) -> **Users and Access** -> **Integrations** -> **App Store Connect API** -> **Team Keys** (click **Request Access** first if not enabled).
2. Click **`+`** to generate a new key:
   - Name: `GitHub Actions TestFlight`
   - Access: **App Manager** (minimum required role to upload TestFlight builds)
3. Copy the **Issuer ID** shown at the top of the Team Keys table -> save as `APP_STORE_CONNECT_ISSUER_ID`.
4. Copy the **Key ID** from the new key's row -> save as `APP_STORE_CONNECT_API_KEY_ID`.
5. Click **Download** to save `AuthKey_<KEY_ID>.p8` (**Apple only allows downloading this file once**).
   - You can pass the file path directly to `./scripts/set-testflight-secrets.sh`, or copy the raw `.p8` file contents (including `-----BEGIN PRIVATE KEY-----` / `-----END PRIVATE KEY-----`) **or** its base64-encoded contents into `APP_STORE_CONNECT_API_KEY_CONTENT`:
     ```bash
     # Option A: copy raw PEM contents directly
     pbcopy < ~/Downloads/AuthKey_<KEY_ID>.p8

     # Option B: base64-encode (also supported by the workflow)
     base64 -i ~/Downloads/AuthKey_<KEY_ID>.p8 | tr -d '\n' | pbcopy
     ```

#### 2. Apple Distribution Certificate (`.p12`)

1. Ensure you have an **Apple Distribution** certificate for Team `YOUR_TEAM_ID` in your Mac's `login` keychain:
   - **Fastest way (via Xcode):** Open Xcode -> **Settings** -> **Accounts** -> select your Apple ID & team -> **Manage Certificates...** -> **`+`** -> **Apple Distribution**.
   - **Or via Apple Developer Portal:** `Certificates` -> `+` -> **Apple Distribution** -> upload a Certificate Signing Request created in **Keychain Access** (`Certificate Assistant` -> `Request a Certificate From a Certificate Authority...` -> Saved to disk) -> download the `.cer` and double-click it to import into Keychain Access.
2. Open **Keychain Access** -> **login** keychain -> **My Certificates**.
3. Locate `Apple Distribution: ... (YOUR_TEAM_ID)` (expand the arrow to verify a private key is attached underneath).
4. Right-click the certificate -> **Export "Apple Distribution: ..."** -> save as `distribution.p12` with a strong non-empty password.
5. Save that password as `P12_PASSWORD`, base64-encode the `.p12` into `BUILD_CERTIFICATE_BASE64`, and delete the local file afterward:
   ```bash
   base64 -i ~/Desktop/distribution.p12 | tr -d '\n' | pbcopy
   # Paste clipboard into BUILD_CERTIFICATE_BASE64, then remove the file:
   rm ~/Desktop/distribution.p12
   ```

#### 3. App Store Distribution Provisioning Profile(s)

Create your distribution profile(s) in [Apple Developer Portal](https://developer.apple.com/account/resources/profiles/list) -> **Profiles** -> **`+`**:

1. **Main App Profile (Required):**
   - Select **Distribution** -> **App Store Connect** -> **Continue**.
   - App ID: `com.example.myapp` -> **Continue**.
   - Select the **Apple Distribution** certificate you exported above -> **Continue**.
   - Name: `MyApp App Store` -> **Generate** -> **Download** (`MyApp_App_Store.mobileprovision`).
   - Encode and copy for `BUILD_PROVISION_PROFILE_BASE64`:
     ```bash
     base64 -i ~/Downloads/MyApp_App_Store.mobileprovision | tr -d '\n' | pbcopy
     ```
2. **Share/App Extension Profile (Optional — only if your app embeds an extension):**
   - Repeat **Distribution** -> **App Store Connect**.
   - App ID: `com.example.myapp.ShareExtension`.
   - Select the **same Apple Distribution** certificate.
   - Name: `MyApp ShareExtension App Store` -> **Generate** -> **Download** (`MyApp_ShareExtension_App_Store.mobileprovision`).
   - Encode and copy for `BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64`:
     ```bash
     base64 -i ~/Downloads/MyApp_ShareExtension_App_Store.mobileprovision | tr -d '\n' | pbcopy
     ```

> **Note:** Profiles must be **App Store Connect** distribution profiles (not Development or Ad Hoc) and, if `REQUIRED_APP_GROUP` is configured, must include `group.com.example.myapp`. The CI helper script ([`ios/scripts/configure_ci_signing.py`](ios/scripts/configure_ci_signing.py)) validates expiry, distribution type, bundle IDs, team ID, and App Group entitlements automatically before archiving.

#### 4. Google Sign-In iOS OAuth Client ID (Optional)

If your app uses Google Sign-In in Release/TestFlight builds:

1. Open [Google Cloud Console](https://console.cloud.google.com/apis/credentials) -> **APIs & Services** -> **Credentials** -> **+ Create Credentials** -> **OAuth client ID**.
2. Application type: **iOS**, Bundle ID: `com.example.myapp`.
3. Copy the resulting Client ID (`<YOUR_GOOGLE_CLIENT_ID>.apps.googleusercontent.com`) -> save as the `GID_CLIENT_ID` GitHub secret.
   - During CI builds, the workflow writes `GID_CLIENT_ID` to `ios/Shared/Config/CIBuild.xcconfig` and automatically injects the reversed client ID (`com.googleusercontent.apps.<YOUR_GOOGLE_CLIENT_ID>`) into `CFBundleURLTypes` in `ios/MyApp/Info.plist`.

### Step 3: Add Secrets & Variables in GitHub

Navigate to your repository on GitHub: **Settings** -> **Secrets and variables** -> **Actions**.

#### Repository Secrets (`Secrets` tab)

| Secret Name | Required | Description |
| --- | --- | --- |
| `BUILD_CERTIFICATE_BASE64` | Yes | Base64-encoded Apple Distribution `.p12` certificate (with private key). |
| `P12_PASSWORD` | Yes | Password used when exporting the `.p12` file. |
| `BUILD_PROVISION_PROFILE_BASE64` | Yes | Base64-encoded App Store Connect `.mobileprovision` for `com.example.myapp`. |
| `BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64` | Optional | Base64-encoded App Store Connect `.mobileprovision` for `com.example.myapp.ShareExtension` (omit for single-target apps). |
| `APP_STORE_CONNECT_API_KEY_ID` | Yes (for upload) | 10-character Key ID from App Store Connect Team Keys. |
| `APP_STORE_CONNECT_ISSUER_ID` | Yes (for upload) | UUID Issuer ID from App Store Connect Team Keys. |
| `APP_STORE_CONNECT_API_KEY_CONTENT` | Yes (for upload) | Base64-encoded (or raw PEM) contents of `AuthKey_<KEY_ID>.p8`. |
| `APPLE_TEAM_ID` | Optional | 10-character Apple Developer Team ID (defaults to `DEFAULT_TEAM_ID` in workflow). |
| `KEYCHAIN_PASSWORD` | Optional | Password for temporary CI keychain (auto-generated if omitted). |
| `GID_CLIENT_ID` | Optional | Google OAuth iOS Client ID (`<YOUR_GOOGLE_CLIENT_ID>.apps.googleusercontent.com`) for Google Sign-In in TestFlight builds. |

> Legacy secret aliases (`APP_STORE_CONNECT_API_ISSUER_ID`, `APP_STORE_CONNECT_API_PRIVATE_KEY`, `APPLE_DISTRIBUTION_CERTIFICATE_BASE64`, `APPLE_DISTRIBUTION_CERTIFICATE_PASSWORD`, `APPLE_PROVISIONING_PROFILE_APP_BASE64`, `APPLE_PROVISIONING_PROFILE_SHARE_EXT_BASE64`) are also accepted automatically as fallbacks in [`.github/workflows/testflight.yml`](.github/workflows/testflight.yml).

You can set all secrets in one command using the interactive helper script [`scripts/set-testflight-secrets.sh`](scripts/set-testflight-secrets.sh) (supports env vars, `*_PATH` files, and `--dry-run`) or directly via `gh`:

```bash
./scripts/set-testflight-secrets.sh
```

```bash
gh secret set BUILD_CERTIFICATE_BASE64 < <(base64 -i distribution.p12 | tr -d '\n')
gh secret set P12_PASSWORD
gh secret set BUILD_PROVISION_PROFILE_BASE64 < <(base64 -i MyApp_App_Store.mobileprovision | tr -d '\n')
# Only if your app includes a Share/App Extension:
gh secret set BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64 < <(base64 -i MyApp_ShareExtension_App_Store.mobileprovision | tr -d '\n')
gh secret set APP_STORE_CONNECT_API_KEY_ID --body "<KEY_ID>"
gh secret set APP_STORE_CONNECT_ISSUER_ID --body "<ISSUER_ID>"
gh secret set APP_STORE_CONNECT_API_KEY_CONTENT < <(base64 -i AuthKey_<KEY_ID>.p8 | tr -d '\n')
gh secret set APPLE_TEAM_ID --body "YOUR_TEAM_ID"
gh secret set GID_CLIENT_ID --body "<YOUR_GOOGLE_CLIENT_ID>.apps.googleusercontent.com"
```

#### Optional Repository Variables (`Variables` tab)

| Variable Name | Default | Description |
| --- | --- | --- |
| `BUILD_NUMBER_OFFSET` | `0` | Integer added to `github.run_number` when computing `CFBundleVersion` (useful if you already uploaded higher build numbers manually from Xcode). |
| `APP_API_BASE_URL` | `https://api.example.com` | Optional override for the backend URL baked into Release builds. |
| `XCODE_VERSION` | Latest GA Xcode ≥ 27 on `xcode-27` | Pin a specific preinstalled Xcode version (e.g. `27.2`) if needed. |

### Step 4: Triggering a Build & TestFlight Deploy

1. **Manual deploy (or dry run) from GitHub UI or CLI:**
   - Go to **Actions** -> **TestFlight** -> **Run workflow** (or run `gh workflow run testflight.yml`).
   - Optional inputs:
     - `changelog`: TestFlight what-to-test notes (default: `CI build`).
     - `marketing_version`: Override `CFBundleShortVersionString` (e.g. `1.0.1`). Leave blank to keep `MARKETING_VERSION` from `ios/MyApp.xcodeproj`.
     - `build_number`: Override `CFBundleVersion`. Leave blank to auto-increment (`github.run_number + BUILD_NUMBER_OFFSET`).
     - `run_tests`: Run unit tests on iOS Simulator before archiving (default: `true`).
     - `skip_upload`: Set to `true` for a full signed archive + export + IPA verification dry run without uploading to App Store Connect.
2. **Tag-triggered release deploy:**
   - Push a tag starting with `ios-v` or `v` (e.g. `ios-v1.0.0` or `v1.0.0-beta.1`):
     ```bash
     git tag ios-v1.0.0
     git push origin ios-v1.0.0
     ```
   - The workflow extracts the numeric marketing version (`1.0.0` / `1.0.1`), increments the build number, runs tests, archives, exports, and uploads to TestFlight.
3. **Distribute in App Store Connect:**
   - Once uploaded, Apple typically processes the build in 5–15 minutes under **App Store Connect** -> **MyApp** -> **TestFlight**.
   - Setting `ITSAppUsesNonExemptEncryption` to `false` in `ios/MyApp/Info.plist` and bundling a valid `PrivacyInfo.xcprivacy` file ensures builds clear export compliance automatically for internal TestFlight testing.

---

## Security Checklist

- [ ] No `.p8`, `.p12`, or `.mobileprovision` files committed to git
- [ ] Secrets stored only in GitHub Actions secrets (never committed in `.xcconfig` or source files)
- [ ] App Store Connect API key scoped to `App Manager` (minimum required privilege)
- [ ] `.gitignore` covers `*.ipa`, `*.xcarchive/`, `*.p8`, `*.p12`, `*.mobileprovision`, `ios/Shared/Config/DevSecrets.xcconfig`, and `ios/Shared/Config/CIBuild.xcconfig`
