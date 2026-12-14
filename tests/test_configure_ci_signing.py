import datetime
import importlib.util
import plistlib
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT_PATH = REPO_ROOT / "ios" / "scripts" / "configure_ci_signing.py"


def load_module():
    if not SCRIPT_PATH.exists():
        raise ModuleNotFoundError(f"Missing {SCRIPT_PATH}")
    spec = importlib.util.spec_from_file_location("configure_ci_signing", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


SAMPLE_PBXPROJ = """// !$*UTF8*$!
{
\tobjectVersion = 56;
\tobjects = {
/* Begin XCBuildConfiguration section */
\t\t111111111111111111111111 /* Release */ = {
\t\t\tisa = XCBuildConfiguration;
\t\t\tbuildSettings = {
\t\t\t\tDEVELOPMENT_TEAM = OLDTEAM123;
\t\t\t};
\t\t\tname = Release;
\t\t};
\t\t222222222222222222222222 /* Release */ = {
\t\t\tisa = XCBuildConfiguration;
\t\t\tbuildSettings = {
\t\t\t\tCODE_SIGN_STYLE = Automatic;
\t\t\t\tCURRENT_PROJECT_VERSION = 1;
\t\t\t\tDEVELOPMENT_TEAM = OLDTEAM123;
\t\t\t\tMARKETING_VERSION = 1.0;
\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.example.myapp;
\t\t\t};
\t\t\tname = Release;
\t\t};
\t\t333333333333333333333333 /* Release */ = {
\t\t\tisa = XCBuildConfiguration;
\t\t\tbuildSettings = {
\t\t\t\tCODE_SIGN_STYLE = Automatic;
\t\t\t\tCURRENT_PROJECT_VERSION = 1;
\t\t\t\tDEVELOPMENT_TEAM = OLDTEAM123;
\t\t\t\tMARKETING_VERSION = 1.0;
\t\t\t\tPRODUCT_BUNDLE_IDENTIFIER = com.example.myapp.ShareExtension;
\t\t\t};
\t\t\tname = Release;
\t\t};
/* End XCBuildConfiguration section */
\t};
}
"""


def write_profile(
    path: Path,
    *,
    uuid: str = "11111111-2222-3333-4444-555555555555",
    name: str = "MyApp App Store",
    team_id: str = "A1B2C3D4E5",
    bundle_id: str = "com.example.myapp",
    app_groups: list[str] | None = None,
    get_task_allow: bool = False,
    provisioned_devices: list[str] | None = None,
    days_until_expiry: int = 30,
) -> None:
    entitlements = {
        "application-identifier": f"{team_id}.{bundle_id}",
        "get-task-allow": get_task_allow,
    }
    if app_groups is not None:
        entitlements["com.apple.security.application-groups"] = app_groups
    payload = {
        "UUID": uuid,
        "Name": name,
        "TeamIdentifier": [team_id],
        "Entitlements": entitlements,
        "ExpirationDate": datetime.datetime.now(datetime.timezone.utc)
        + datetime.timedelta(days=days_until_expiry),
    }
    if provisioned_devices is not None:
        payload["ProvisionedDevices"] = provisioned_devices
    with path.open("wb") as fh:
        plistlib.dump(payload, fh)


class ConfigureCISigningTests(unittest.TestCase):
    def test_single_target_mode_without_extension_profile(self):
        mod = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pbx_path = tmp_dir / "project.pbxproj"
            pbx_path.write_text(SAMPLE_PBXPROJ, encoding="utf-8")

            info_path = tmp_dir / "Info.plist"
            with info_path.open("wb") as fh:
                plistlib.dump({"CFBundleIdentifier": "$(PRODUCT_BUNDLE_IDENTIFIER)"}, fh)

            app_profile_path = tmp_dir / "app_profile.plist"
            write_profile(
                app_profile_path,
                name="MyApp Single Target Profile",
                team_id="A1B2C3D4E5",
                bundle_id="com.example.myapp",
            )

            export_plist = tmp_dir / "ExportOptions.plist"
            ci_xcconfig = tmp_dir / "CIBuild.xcconfig"

            profile_info = mod.load_and_validate_profile(
                app_profile_path,
                expected_bundle_id="com.example.myapp",
                label="Main App",
                expected_team_id="A1B2C3D4E5",
                required_app_group=None,
            )
            self.assertEqual(profile_info["name"], "MyApp Single Target Profile")

            version = mod.patch_pbxproj(
                pbxproj_path=pbx_path,
                app_bundle_id="com.example.myapp",
                app_profile_name=profile_info["name"],
                team_id="A1B2C3D4E5",
                build_number="42",
                marketing_version="1.2.0",
                ext_bundle_id=None,
                ext_profile_name=None,
            )
            self.assertEqual(version, "1.2.0")

            mod.write_export_options_plist(
                output_path=export_plist,
                app_bundle_id="com.example.myapp",
                app_profile_name=profile_info["name"],
                team_id="A1B2C3D4E5",
                ext_bundle_id=None,
                ext_profile_name=None,
            )
            with export_plist.open("rb") as fh:
                export_data = plistlib.load(fh)
            self.assertEqual(
                export_data["provisioningProfiles"],
                {"com.example.myapp": "MyApp Single Target Profile"},
            )

            mod.configure_ci_xcconfig_and_google_url_scheme(
                ci_xcconfig_path=ci_xcconfig,
                app_info_plist_path=info_path,
                gid_client_id="123456-abcdef.apps.googleusercontent.com",
                api_base_url="https://api.example.com",
            )
            xcconfig_text = ci_xcconfig.read_text(encoding="utf-8")
            self.assertIn("APP_API_BASE_URL = https:/$()/api.example.com", xcconfig_text)
            self.assertIn("GID_CLIENT_ID = 123456-abcdef.apps.googleusercontent.com", xcconfig_text)

            with info_path.open("rb") as fh:
                info_data = plistlib.load(fh)
            schemes = info_data["CFBundleURLTypes"][0]["CFBundleURLSchemes"]
            self.assertIn("com.googleusercontent.apps.123456-abcdef", schemes)

    def test_multi_target_mode_with_extension_and_app_group(self):
        mod = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            pbx_path = tmp_dir / "project.pbxproj"
            pbx_path.write_text(SAMPLE_PBXPROJ, encoding="utf-8")

            app_profile_path = tmp_dir / "app_profile.plist"
            ext_profile_path = tmp_dir / "ext_profile.plist"
            write_profile(
                app_profile_path,
                uuid="AAAA-1111",
                name="MyApp App Store",
                team_id="A1B2C3D4E5",
                bundle_id="com.example.myapp",
                app_groups=["group.com.example.myapp"],
            )
            write_profile(
                ext_profile_path,
                uuid="BBBB-2222",
                name="MyApp ShareExt App Store",
                team_id="A1B2C3D4E5",
                bundle_id="com.example.myapp.ShareExtension",
                app_groups=["group.com.example.myapp"],
            )

            app_info = mod.load_and_validate_profile(
                app_profile_path,
                expected_bundle_id="com.example.myapp",
                label="Main App",
                expected_team_id="A1B2C3D4E5",
                required_app_group="group.com.example.myapp",
            )
            ext_info = mod.load_and_validate_profile(
                ext_profile_path,
                expected_bundle_id="com.example.myapp.ShareExtension",
                label="Share Extension",
                expected_team_id=app_info["team_id"],
                required_app_group="group.com.example.myapp",
            )

            mod.patch_pbxproj(
                pbxproj_path=pbx_path,
                app_bundle_id="com.example.myapp",
                app_profile_name=app_info["name"],
                team_id="A1B2C3D4E5",
                build_number="99",
                marketing_version="2.0.1",
                ext_bundle_id="com.example.myapp.ShareExtension",
                ext_profile_name=ext_info["name"],
            )
            patched_pbx = pbx_path.read_text(encoding="utf-8")
            self.assertIn('PROVISIONING_PROFILE_SPECIFIER = "MyApp App Store";', patched_pbx)
            self.assertIn('PROVISIONING_PROFILE_SPECIFIER = "MyApp ShareExt App Store";', patched_pbx)
            self.assertIn("CURRENT_PROJECT_VERSION = 99;", patched_pbx)

            export_plist = tmp_dir / "ExportOptions.plist"
            mod.write_export_options_plist(
                output_path=export_plist,
                app_bundle_id="com.example.myapp",
                app_profile_name=app_info["name"],
                team_id="A1B2C3D4E5",
                ext_bundle_id="com.example.myapp.ShareExtension",
                ext_profile_name=ext_info["name"],
            )
            with export_plist.open("rb") as fh:
                export_data = plistlib.load(fh)
            self.assertEqual(
                export_data["provisioningProfiles"],
                {
                    "com.example.myapp": "MyApp App Store",
                    "com.example.myapp.ShareExtension": "MyApp ShareExt App Store",
                },
            )

    def test_rejects_expired_or_development_profile(self):
        mod = load_module()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            expired_path = tmp_dir / "expired.plist"
            write_profile(expired_path, days_until_expiry=-1)
            with self.assertRaisesRegex(ValueError, "expired"):
                mod.load_and_validate_profile(
                    expired_path,
                    expected_bundle_id="com.example.myapp",
                    label="Main App",
                )

            dev_path = tmp_dir / "dev.plist"
            write_profile(dev_path, get_task_allow=True)
            with self.assertRaisesRegex(ValueError, "Development or Ad Hoc"):
                mod.load_and_validate_profile(
                    dev_path,
                    expected_bundle_id="com.example.myapp",
                    label="Main App",
                )


if __name__ == "__main__":
    unittest.main()
