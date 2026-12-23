"""The apt repository (packaging/build_apt.py): made for a tiny package, and read by the real apt in a private folder."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging"))

import build_apt  # noqa: E402


class TestDue(unittest.TestCase):
    def answers(self, published):
        def get(url):
            if "pypi.org" in url:
                return json.dumps({"info": {"version": "2026.1.5"}})
            if published is None:
                raise urllib.error.HTTPError(url, 404, "not found", {}, None)
            return f"Package: musiqiya\nVersion: {published}\nArchitecture: amd64\n"
        return get

    def test_published_when_the_release_or_yt_dlp_is_new(self):
        wanted = "0.2.0+ytdlp2026.1.5"
        for published, expected in ((None, wanted), ("0.1.0+ytdlp2026.1.5", wanted),
                                    ("0.2.0+ytdlp2026.1.4", wanted), (wanted, "")):
            self.assertEqual(build_apt.due("v0.2.0", self.answers(published)), expected, published)

    def test_an_error_is_not_taken_for_an_empty_repository(self):
        def get(url):
            if "pypi.org" in url:
                return self.answers(None)(url)
            raise urllib.error.HTTPError(url, 503, "later", {}, None)
        self.assertRaises(urllib.error.HTTPError, build_apt.due, "v0.2.0", get)

    def test_versions(self):
        self.assertEqual(build_apt.full_version("0.2.0", "2026.01.05"), "0.2.0+ytdlp2026.1.5")

    @unittest.skipUnless(shutil.which("dpkg"), "needs dpkg")
    def test_a_rebuild_is_newer_than_its_release_and_older_than_the_next(self):
        order = ["0.2.0", "0.2.0+ytdlp2026.1.5", "0.2.0+ytdlp2026.1.10", "0.2.0+ytdlp2026.12.1", "0.2.1"]
        for older, newer in zip(order, order[1:]):
            subprocess.run(["dpkg", "--compare-versions", older, "lt", newer], check=True)


@unittest.skipUnless(all(map(shutil.which, ("apt-get", "apt-cache", "dpkg-deb", "gpg"))), "needs apt and gpg")
class TestRepository(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        home = self.tmp / "gpg"
        home.mkdir(mode=0o700)
        patcher = mock.patch.dict(os.environ, {"GNUPGHOME": str(home), "LC_ALL": "C"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(subprocess.run, ["gpgconf", "--kill", "all"], capture_output=True)
        self.key = self.new_key("Test <test@example.org>")
        tree = self.tmp / "tree"
        (tree / "DEBIAN").mkdir(parents=True)
        (tree / "DEBIAN" / "control").write_text(
            "Package: musiqiya\nVersion: 0.2.0+ytdlp2026.1.5\nArchitecture: amd64\nMaintainer: Test <t@example.org>\n"
            "Description: Test\n Two\n .\n paragraphs\n")
        self.deb = self.tmp / "musiqiya_0.2.0+ytdlp2026.1.5_amd64.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(tree), str(self.deb)], check=True,
                       capture_output=True)
        self.out = self.tmp / "public"
        build_apt.build(self.deb, self.out, self.key)

    def new_key(self, name: str) -> str:
        subprocess.run(["gpg", "--batch", "--passphrase", "", "--quick-gen-key", name, "ed25519", "sign", "never"],
                       check=True, capture_output=True)
        listing = subprocess.run(["gpg", "--batch", "--list-secret-keys", "--with-colons", name], check=True,
                                 capture_output=True, text=True).stdout
        return next(line.split(":")[9] for line in listing.splitlines() if line.startswith("fpr"))

    def apt(self, *command, key: Path | None = None) -> subprocess.CompletedProcess:
        """apt, with nothing of this system's: its own sources, lists, cache and installed packages."""
        root = self.tmp / "apt"
        for folder in ("etc/sources.list.d", "etc/apt.conf.d", "etc/preferences.d", "etc/trusted.gpg.d",
                       "state/lists/partial", "cache/archives/partial"):
            (root / folder).mkdir(parents=True, exist_ok=True)
        (root / "status").touch()
        source = (self.out / "musiqiya.sources").read_text()
        source = source.replace(build_apt.URL, f"file:{self.out}")
        source = source.replace("/etc/apt/keyrings/musiqiya.gpg", str(key or self.out / build_apt.KEY_FILE))
        (root / "etc/sources.list.d/musiqiya.sources").write_text(source)
        options = {"Dir::Etc": root / "etc", "Dir::State": root / "state", "Dir::State::status": root / "status",
                   "Dir::Cache": root / "cache", "APT::Architecture": "amd64", "APT::Sandbox::User": "",
                   "APT::Update::Error-Mode": "any"}
        config = root / "apt.conf"       # read before the system's own, which it replaces
        config.write_text("".join(f'{name} "{value}";\n' for name, value in options.items()))
        return subprocess.run(command, capture_output=True, text=True, cwd=self.tmp,
                              env={**os.environ, "APT_CONFIG": str(config)})

    def test_apt_reads_it_and_downloads_the_package(self):
        update = self.apt("apt-get", "update")
        self.assertEqual(update.returncode, 0, update.stdout + update.stderr)
        self.assertNotIn("W:", update.stderr)
        self.assertIn("Candidate: 0.2.0+ytdlp2026.1.5", self.apt("apt-cache", "policy", "musiqiya").stdout)
        download = self.apt("apt-get", "download", "musiqiya")
        self.assertEqual(download.returncode, 0, download.stderr)

    def test_a_repository_changed_or_signed_by_someone_else_is_refused(self):
        other = self.tmp / "other.gpg"
        subprocess.run(["gpg", "--batch", "--output", str(other), "--export", self.new_key("Other <o@example.org>")],
                       check=True, capture_output=True)
        self.assertNotEqual(self.apt("apt-get", "update", key=other).returncode, 0)
        packages = self.out / build_apt.PACKAGES
        for path in (packages, packages.with_suffix(".gz")):
            path.write_bytes(path.read_bytes() + b"\n")
        self.assertNotEqual(self.apt("apt-get", "update").returncode, 0)


if __name__ == "__main__":
    unittest.main()
