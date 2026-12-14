#!/usr/bin/env python3
"""Configure iOS Xcode project signing, versioning, and ExportOptions.plist for CI TestFlight builds.

This script modifies only the Release build configurations of the main app target (and optional
App/Share Extension target) inside project.pbxproj on the ephemeral CI runner so that Swift
Package Manager targets (such as third-party resource bundles) keep their native signing settings
without being overridden by global xcodebuild flags.
"""

from __future__ import annotations

import argparse
import datetime
import json
import plistlib
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_APP_BUNDLE_ID = "com.example.myapp"
DEFAULT_EXT_BUNDLE_ID = "com.example.myapp.ShareExtension"
DEFAULT_REQUIRED_APP_GROUP = ""


def pbx_quote(value: str) -> str:
    """Format a build setting value using OpenStep plist quoting rules."""
    if re.fullmatch(r"[A-Za-z0-9_./-]+", value):
        return value
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def xcconfig_escape_url(url: str) -> str:
    """Escape '://' in xcconfig values because '//' begins a comment."""
    return url.replace("://", ":/$()/")


def reverse_google_client_id(client_id: str) -> str:
    """Convert '<id>.apps.googleusercontent.com' to 'com.googleusercontent.apps.<id>'."""
    parts = [p.strip() for p in client_id.strip().split(".") if p.strip()]
    if len(parts) < 2:
        raise ValueError(
            f"GID_CLIENT_ID '{client_id}' does not look like a valid Google OAuth Client ID "
            "(expected '<id>.apps.googleusercontent.com')."
        )
    return ".".join(reversed(parts))


def load_and_validate_profile(
    plist_path: Path,
    expected_bundle_id: str,
    label: str,
    expected_team_id: str | None = None,
    required_app_group: str | None = None,
) -> dict[str, str]:
    with plist_path.open("rb") as fh:
        data = plistlib.load(fh)

    uuid = str(data.get("UUID", "")).strip()
    name = str(data.get("Name", "")).strip()
    team_ids = data.get("TeamIdentifier") or []
    team_id = str(team_ids[0]).strip() if team_ids else ""
    entitlements: dict[str, Any] = data.get("Entitlements") or {}
    app_id = str(entitlements.get("application-identifier", "")).strip()
    get_task_allow = bool(entitlements.get("get-task-allow", False))
    provisioned_devices = data.get("ProvisionedDevices")
    expiration = data.get("ExpirationDate")

    if not uuid or not name or not team_id:
        raise ValueError(f"{label} provisioning profile is missing UUID, Name, or TeamIdentifier.")

    if isinstance(expiration, datetime.datetime):
        now = (
            datetime.datetime.now(datetime.timezone.utc)
            if expiration.tzinfo is not None
            else datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        )
        if expiration <= now:
            raise ValueError(
                f"{label} provisioning profile '{name}' expired on {expiration.isoformat()}. "
                "Generate a new App Store Connect distribution profile in the Apple Developer portal."
            )

    if get_task_allow or provisioned_devices:
        raise ValueError(
            f"{label} provisioning profile '{name}' is a Development or Ad Hoc profile "
            "(get-task-allow=true or ProvisionedDevices present). "
            "TestFlight requires an 'App Store Connect' Distribution provisioning profile."
        )

    if expected_team_id and team_id != expected_team_id:
        raise ValueError(
            f"{label} provisioning profile '{name}' belongs to Team ID '{team_id}', "
            f"expected '{expected_team_id}'."
        )

    expected_app_id = f"{team_id}.{expected_bundle_id}"
    if app_id != expected_app_id:
        raise ValueError(
            f"{label} provisioning profile '{name}' has application-identifier '{app_id}', "
            f"expected '{expected_app_id}'. Check that you did not swap the App and Extension secrets."
        )

    if required_app_group:
        app_groups = entitlements.get("com.apple.security.application-groups") or []
        if required_app_group not in app_groups:
            raise ValueError(
                f"{label} provisioning profile '{name}' does not include App Group '{required_app_group}' "
                f"(found: {app_groups}). Enable the App Groups capability for '{expected_bundle_id}' "
                "in Apple Developer Portal and regenerate the provisioning profile."
            )

    return {
        "uuid": uuid,
        "name": name,
        "team_id": team_id,
        "app_id": app_id,
    }


def find_matching_brace(text: str, open_brace_idx: int) -> int:
    """Return index of matching '}' for '{' at open_brace_idx, respecting quoted strings and comments."""
    depth = 0
    i = open_brace_idx
    n = len(text)
    in_string = False
    in_line_comment = False
    in_block_comment = False

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
            i += 1
            continue

        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue

        if in_string:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue

        if ch == "/" and nxt == "/":
            in_line_comment = True
            i += 2
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch == '"':
            in_string = True
            i += 1
            continue

        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1

    raise ValueError("Unbalanced braces while parsing project.pbxproj")


def set_build_setting(settings_body: str, key: str, raw_value: str) -> str:
    """Insert or replace a scalar build setting inside a buildSettings = { ... } block."""
    formatted_value = pbx_quote(raw_value)
    pattern = re.compile(
        rf"^([ \t]*)(?:\"{re.escape(key)}\"|{re.escape(key)})[ \t]*=[ \t]*[^;]*;[ \t]*$",
        re.MULTILINE,
    )
    if pattern.search(settings_body):
        return pattern.sub(rf"\g<1>{key} = {formatted_value};", settings_body, count=1)

    indent_match = re.search(r"\n([ \t]+)[A-Za-z_]", settings_body)
    indent = indent_match.group(1) if indent_match else "\t\t\t\t"
    insertion = f"{indent}{key} = {formatted_value};\n"
    if settings_body.endswith("\n"):
        return settings_body + insertion
    return settings_body + "\n" + insertion


def extract_scalar_setting(settings_body: str, key: str) -> str | None:
    match = re.search(
        rf"^[ \t]*(?:\"{re.escape(key)}\"|{re.escape(key)})[ \t]*=[ \t]*\"?([^;\"]+?)\"?;[ \t]*$",
        settings_body,
        re.MULTILINE,
    )
    return match.group(1).strip() if match else None


def patch_pbxproj(
    pbxproj_path: Path,
    app_bundle_id: str,
    app_profile_name: str,
    team_id: str,
    build_number: str,
    marketing_version: str | None = None,
    ext_bundle_id: str | None = None,
    ext_profile_name: str | None = None,
) -> str:
    """Patch Release XCBuildConfiguration blocks for the main app and optional extension target."""
    text = pbxproj_path.read_text(encoding="utf-8")

    section_start_marker = "/* Begin XCBuildConfiguration section */"
    section_end_marker = "/* End XCBuildConfiguration section */"
    sec_start = text.index(section_start_marker)
    sec_end = text.index(section_end_marker)
    section = text[sec_start:sec_end]

    entry_pattern = re.compile(r"([ \t]*[A-F0-9]{24} /\*[^*]*\*/ = \{)")
    replacements: list[tuple[int, int, str]] = []
    matched_targets: dict[str, int] = {app_bundle_id: 0}
    if ext_bundle_id and ext_profile_name:
        matched_targets[ext_bundle_id] = 0
    resolved_marketing_version = marketing_version or ""

    pos = 0
    while True:
        m = entry_pattern.search(section, pos)
        if not m:
            break
        open_brace = m.end() - 1
        close_brace = find_matching_brace(section, open_brace)
        block = section[open_brace : close_brace + 1]
        pos = close_brace + 1

        if "isa = XCBuildConfiguration;" not in block:
            continue
        name_match = re.search(r"^[ \t]*name[ \t]*=[ \t]*\"?([^;\"]+)\"?;", block, re.MULTILINE)
        if not name_match or name_match.group(1).strip() != "Release":
            continue

        bs_match = re.search(r"buildSettings[ \t]*=[ \t]*\{", block)
        if not bs_match:
            continue
        bs_open = bs_match.end() - 1
        bs_close = find_matching_brace(block, bs_open)
        settings_body = block[bs_open + 1 : bs_close]

        bundle_id = extract_scalar_setting(settings_body, "PRODUCT_BUNDLE_IDENTIFIER")
        if bundle_id == app_bundle_id:
            profile_name = app_profile_name
            matched_targets[app_bundle_id] += 1
        elif ext_bundle_id and ext_profile_name and bundle_id == ext_bundle_id:
            profile_name = ext_profile_name
            matched_targets[ext_bundle_id] += 1
        elif bundle_id is None and extract_scalar_setting(settings_body, "DEVELOPMENT_TEAM"):
            # Project-level Release configuration: keep DEVELOPMENT_TEAM synced.
            updated_body = set_build_setting(settings_body, "DEVELOPMENT_TEAM", team_id)
            updated_block = block[: bs_open + 1] + updated_body + block[bs_close:]
            replacements.append((open_brace, close_brace + 1, updated_block))
            continue
        else:
            continue

        updated_body = settings_body
        updated_body = set_build_setting(updated_body, "CODE_SIGN_STYLE", "Manual")
        updated_body = set_build_setting(updated_body, "CODE_SIGN_IDENTITY", "Apple Distribution")
        updated_body = set_build_setting(updated_body, "DEVELOPMENT_TEAM", team_id)
        updated_body = set_build_setting(updated_body, "PROVISIONING_PROFILE_SPECIFIER", profile_name)
        updated_body = set_build_setting(updated_body, "CURRENT_PROJECT_VERSION", build_number)
        if marketing_version:
            updated_body = set_build_setting(updated_body, "MARKETING_VERSION", marketing_version)
        elif bundle_id == app_bundle_id:
            resolved_marketing_version = extract_scalar_setting(updated_body, "MARKETING_VERSION") or "1.0"

        updated_block = block[: bs_open + 1] + updated_body + block[bs_close:]
        replacements.append((open_brace, close_brace + 1, updated_block))

    for bid, count in matched_targets.items():
        if count != 1:
            raise RuntimeError(
                f"Expected exactly 1 Release XCBuildConfiguration for '{bid}', found {count}."
            )

    new_section = section
    for start, end, replacement in reversed(replacements):
        new_section = new_section[:start] + replacement + new_section[end:]

    new_text = text[:sec_start] + new_section + text[sec_end:]
    pbxproj_path.write_text(new_text, encoding="utf-8")
    return resolved_marketing_version or "1.0"


def write_export_options_plist(
    output_path: Path,
    app_bundle_id: str,
    app_profile_name: str,
    team_id: str,
    ext_bundle_id: str | None = None,
    ext_profile_name: str | None = None,
) -> None:
    profiles: dict[str, str] = {
        app_bundle_id: app_profile_name,
    }
    if ext_bundle_id and ext_profile_name:
        profiles[ext_bundle_id] = ext_profile_name

    payload = {
        "destination": "export",
        "manageAppVersionAndBuildNumber": False,
        "method": "app-store-connect",
        "provisioningProfiles": profiles,
        "signingCertificate": "Apple Distribution",
        "signingStyle": "manual",
        "stripSwiftSymbols": True,
        "teamID": team_id,
        "uploadSymbols": True,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("wb") as fh:
        plistlib.dump(payload, fh, fmt=plistlib.FMT_XML, sort_keys=True)


def configure_ci_xcconfig_and_google_url_scheme(
    ci_xcconfig_path: Path,
    app_info_plist_path: Path,
    gid_client_id: str | None = None,
    api_base_url: str | None = None,
    api_base_url_key: str = "APP_API_BASE_URL",
    dev_bootstrap_token_key: str = "APP_DEV_BOOTSTRAP_TOKEN",
) -> None:
    lines = [
        "// Auto-generated by GitHub Actions TestFlight workflow (gitignored).",
        f"{dev_bootstrap_token_key} =",
    ]
    if api_base_url:
        lines.append(f"{api_base_url_key} = {xcconfig_escape_url(api_base_url.strip())}")
    if gid_client_id:
        lines.append(f"GID_CLIENT_ID = {gid_client_id.strip()}")
    ci_xcconfig_path.parent.mkdir(parents=True, exist_ok=True)
    ci_xcconfig_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    if gid_client_id and app_info_plist_path.exists():
        reversed_scheme = reverse_google_client_id(gid_client_id)
        with app_info_plist_path.open("rb") as fh:
            plist_data = plistlib.load(fh)

        url_types = list(plist_data.get("CFBundleURLTypes") or [])
        already_present = any(
            reversed_scheme in (entry.get("CFBundleURLSchemes") or [])
            for entry in url_types
            if isinstance(entry, dict)
        )
        if not already_present:
            url_types.append(
                {
                    "CFBundleTypeRole": "Editor",
                    "CFBundleURLName": "GoogleSignIn",
                    "CFBundleURLSchemes": [reversed_scheme],
                }
            )
            plist_data["CFBundleURLTypes"] = url_types
            with app_info_plist_path.open("wb") as fh:
                plistlib.dump(plist_data, fh, fmt=plistlib.FMT_XML, sort_keys=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pbxproj", required=True, type=Path)
    parser.add_argument("--app-info-plist", required=True, type=Path)
    parser.add_argument("--ci-xcconfig", required=True, type=Path)
    parser.add_argument("--export-options-plist", required=True, type=Path)
    parser.add_argument("--app-profile-plist", required=True, type=Path)
    parser.add_argument("--ext-profile-plist", default="", help="Optional extension profile plist path")
    parser.add_argument("--app-bundle-id", default=DEFAULT_APP_BUNDLE_ID)
    parser.add_argument("--ext-bundle-id", default=DEFAULT_EXT_BUNDLE_ID)
    parser.add_argument("--required-app-group", default=DEFAULT_REQUIRED_APP_GROUP)
    parser.add_argument("--build-number", required=True)
    parser.add_argument("--marketing-version", default="")
    parser.add_argument("--expected-team-id", default="")
    parser.add_argument("--gid-client-id", default="")
    parser.add_argument("--api-base-url", default="")
    parser.add_argument("--api-base-url-key", default="APP_API_BASE_URL")
    parser.add_argument("--dev-bootstrap-token-key", default="APP_DEV_BOOTSTRAP_TOKEN")
    parser.add_argument("--github-output", default="")
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    build_number = args.build_number.strip()
    if not re.fullmatch(r"[0-9]+", build_number):
        raise ValueError(f"--build-number must be a positive integer, got '{build_number}'.")

    marketing_version = args.marketing_version.strip() or None
    if marketing_version and not re.fullmatch(r"[0-9]+(\.[0-9]+){1,2}", marketing_version):
        raise ValueError(
            f"--marketing-version must be MAJOR.MINOR or MAJOR.MINOR.PATCH (e.g. 1.0 or 1.2.3), "
            f"got '{marketing_version}'."
        )

    expected_team_id = args.expected_team_id.strip() or None
    if expected_team_id == "YOUR_TEAM_ID":
        expected_team_id = None

    app_bundle_id = args.app_bundle_id.strip() or DEFAULT_APP_BUNDLE_ID
    ext_bundle_id = args.ext_bundle_id.strip() or None
    required_app_group = args.required_app_group.strip() or None
    ext_profile_arg = str(args.ext_profile_plist).strip()
    ext_profile_path = Path(ext_profile_arg) if ext_profile_arg else None

    app_profile = load_and_validate_profile(
        args.app_profile_plist,
        expected_bundle_id=app_bundle_id,
        label="Main App",
        expected_team_id=expected_team_id,
        required_app_group=required_app_group,
    )
    team_id = app_profile["team_id"]

    ext_profile: dict[str, str] | None = None
    if ext_profile_path and ext_profile_path.exists():
        if not ext_bundle_id:
            raise ValueError("--ext-bundle-id is required when --ext-profile-plist is provided.")
        ext_profile = load_and_validate_profile(
            ext_profile_path,
            expected_bundle_id=ext_bundle_id,
            label="App Extension",
            expected_team_id=team_id,
            required_app_group=required_app_group,
        )

    resolved_version = patch_pbxproj(
        pbxproj_path=args.pbxproj,
        app_bundle_id=app_bundle_id,
        app_profile_name=app_profile["name"],
        team_id=team_id,
        build_number=build_number,
        marketing_version=marketing_version,
        ext_bundle_id=ext_bundle_id if ext_profile else None,
        ext_profile_name=ext_profile["name"] if ext_profile else None,
    )
    write_export_options_plist(
        output_path=args.export_options_plist,
        app_bundle_id=app_bundle_id,
        app_profile_name=app_profile["name"],
        team_id=team_id,
        ext_bundle_id=ext_bundle_id if ext_profile else None,
        ext_profile_name=ext_profile["name"] if ext_profile else None,
    )
    configure_ci_xcconfig_and_google_url_scheme(
        ci_xcconfig_path=args.ci_xcconfig,
        app_info_plist_path=args.app_info_plist,
        gid_client_id=args.gid_client_id.strip() or None,
        api_base_url=args.api_base_url.strip() or None,
        api_base_url_key=args.api_base_url_key.strip() or "APP_API_BASE_URL",
        dev_bootstrap_token_key=args.dev_bootstrap_token_key.strip() or "APP_DEV_BOOTSTRAP_TOKEN",
    )

    result = {
        "team_id": team_id,
        "marketing_version": resolved_version,
        "build_number": build_number,
        "app_profile_uuid": app_profile["uuid"],
        "app_profile_name": app_profile["name"],
        "ext_profile_uuid": ext_profile["uuid"] if ext_profile else "",
        "ext_profile_name": ext_profile["name"] if ext_profile else "none",
    }

    if args.github_output:
        with Path(args.github_output).open("a", encoding="utf-8") as fh:
            for key, value in result.items():
                fh.write(f"{key}={value}\n")

    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
