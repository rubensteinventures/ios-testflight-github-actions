import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

ALLOWED_REVERSE_DNS = {
    "com.example.myapp",
    "com.example.myapp.ShareExtension",
    "com.acme.notes",
    "com.acme.notes.ShareExtension",
    "com.googleusercontent.apps",
    "com.apple.security.application-groups",
    "com.apple.dt.Devices",
    "com.apple.iphonesimulator",
}

ALLOWED_URLS = {
    "https://api.example.com",
    "https://api.acme.com",
    "https://developer.apple.com/account/resources",
    "https://developer.apple.com/account/resources/profiles/list",
    "https://appstoreconnect.apple.com",
    "https://console.cloud.google.com/apis/credentials",
    "https://cli.github.com/",
    "http://www.apple.com/DTDs/PropertyList-1.0.dtd",
    "http://127.0.0.1",
    "http://localhost",
}


class RepoSanitizationAndScriptsTests(unittest.TestCase):
    def test_required_files_exist(self):
        required = [
            "README.md",
            "AGENTS.md",
            "LICENSE",
            ".gitignore",
            ".github/workflows/testflight.yml",
            "scripts/set-testflight-secrets.sh",
            "ios/run-simulator.sh",
            "ios/release-testflight.sh",
            "ios/scripts/configure_ci_signing.py",
            "ios/ExportOptions.plist",
            "ios/Shared/Config/Config.xcconfig",
        ]
        for rel in required:
            self.assertTrue((REPO_ROOT / rel).is_file(), f"Missing required file: {rel}")

    def test_only_placeholder_identifiers_and_urls_present(self):
        reverse_dns_pattern = re.compile(
            r"\bcom\.[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+\b"
        )
        url_pattern = re.compile(r"https?://[A-Za-z0-9._/-]+")

        for path in REPO_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in {".git", "__pycache__", ".pytest_cache"} for part in path.parts):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            rel = path.relative_to(REPO_ROOT)

            for match in reverse_dns_pattern.findall(text):
                if match.startswith("com.googleusercontent.apps."):
                    suffix = match.removeprefix("com.googleusercontent.apps.")
                    self.assertIn(
                        suffix,
                        {"123456-abcdef", "123456-abc", "12345-abc"},
                        f"Unexpected Google reversed scheme in {rel}: {match}",
                    )
                    continue
                self.assertIn(
                    match,
                    ALLOWED_REVERSE_DNS,
                    f"Unexpected reverse-DNS identifier in {rel}: {match}",
                )

            for url in url_pattern.findall(text):
                if url == "https://...":
                    continue
                cleaned = url.rstrip(").,`:'\"")
                self.assertIn(
                    cleaned,
                    ALLOWED_URLS,
                    f"Unexpected URL in {rel}: {cleaned}",
                )

    def test_shell_scripts_syntax_and_dry_run(self):
        subprocess.run(
            ["bash", "-n", str(REPO_ROOT / "scripts" / "set-testflight-secrets.sh")],
            check=True,
        )
        subprocess.run(
            ["zsh", "-n", str(REPO_ROOT / "ios" / "run-simulator.sh")],
            check=True,
        )
        subprocess.run(
            ["bash", "-n", str(REPO_ROOT / "ios" / "release-testflight.sh")],
            check=True,
        )
        subprocess.run(
            ["plutil", "-lint", str(REPO_ROOT / "ios" / "ExportOptions.plist")],
            check=True,
            stdout=subprocess.DEVNULL,
        )

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            p8 = tmp_dir / "AuthKey_TEST.p8"
            p12 = tmp_dir / "dist.p12"
            prof = tmp_dir / "app.mobileprovision"
            p8.write_text("-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----\n")
            p12.write_bytes(b"dummy-p12")
            prof.write_bytes(b"dummy-profile")

            env = os.environ.copy()
            env.update(
                {
                    "REPO": "your-org/your-repo",
                    "APP_STORE_CONNECT_API_KEY_ID": "KEY1234567",
                    "APP_STORE_CONNECT_ISSUER_ID": "00000000-0000-0000-0000-000000000000",
                    "APP_STORE_CONNECT_API_KEY_P8_PATH": str(p8),
                    "APPLE_TEAM_ID": "A1B2C3D4E5",
                    "BUILD_CERTIFICATE_P12_PATH": str(p12),
                    "P12_PASSWORD": "test-password",
                    "BUILD_PROVISION_PROFILE_PATH": str(prof),
                    "SKIP_SHARE_EXTENSION_PROFILE": "1",
                    "KEYCHAIN_PASSWORD": "temp-keychain-password",
                    "GID_CLIENT_ID": "12345-abc.apps.googleusercontent.com",
                }
            )
            proc = subprocess.run(
                [str(REPO_ROOT / "scripts" / "set-testflight-secrets.sh"), "--dry-run"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertIn("dry-run: would set APP_STORE_CONNECT_API_KEY_ID", proc.stderr)
            self.assertIn("dry-run: would set BUILD_PROVISION_PROFILE_BASE64", proc.stderr)
            self.assertIn("Skipped BUILD_SHARE_EXTENSION_PROVISION_PROFILE_BASE64", proc.stderr)


if __name__ == "__main__":
    unittest.main()
