"""The apt repository, so that new versions arrive with the system's updates (published by .github/workflows/apt.yml).

    python3 packaging/build_apt.py due <release tag>          # prints the version to publish, or nothing
    python3 packaging/build_apt.py build <deb> <out> <key>    # makes the repository in <out>, signed with GPG key <key>

It holds one version of the package: the latest release, built again whenever
yt-dlp has a new one (YouTube changes often). Such a build is called
<release>+ytdlp<yt-dlp's version>: newer than the release, older than the next.
Needs dpkg-deb and gpg.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

URL = "https://gluontools.github.io/musiqiya"
SUITE, COMPONENT, ARCHITECTURE = "stable", "main", "amd64"
PACKAGES = f"dists/{SUITE}/{COMPONENT}/binary-{ARCHITECTURE}/Packages"
KEY_FILE = "musiqiya.gpg"
SOURCES = f"""Types: deb
URIs: {URL}
Suites: {SUITE}
Components: {COMPONENT}
Architectures: {ARCHITECTURE}
Signed-By: /etc/apt/keyrings/{KEY_FILE}
"""
PAGE = f"""<!DOCTYPE html>
<html lang="en"><meta charset="utf-8"><title>Musiqiya for apt</title>
<p>This is Musiqiya's apt repository.
<a href="https://github.com/GluonTools/musiqiya#install">How to use it</a>.</p></html>
"""


def plain(version: str) -> str:
    """2026.01.05 and 2026.1.5 are the same version, written by yt-dlp and by PyPI."""
    return ".".join(part.lstrip("0") or "0" for part in version.split("."))


def full_version(release: str, yt_dlp: str) -> str:
    return f"{release}+ytdlp{plain(yt_dlp)}"


def _get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "musiqiya", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode()


def due(tag: str, get=_get) -> str:
    """The version to publish now, "" if it is the one published."""
    wanted = full_version(tag.removeprefix("v"), json.loads(get("https://pypi.org/pypi/yt-dlp/json"))["info"]["version"])
    try:
        published = get(f"{URL}/{PACKAGES}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        published = ""          # the first time
    return "" if f"Version: {wanted}" in published.splitlines() else wanted


def _hashes(path: Path) -> tuple[int, str, str]:
    data = path.read_bytes()
    return len(data), hashlib.sha256(data).hexdigest(), hashlib.sha512(data).hexdigest()


def build(deb: Path, out: Path, key: str) -> None:
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f"{out} is not empty")
    pool = out / "pool" / deb.name
    pool.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(deb, pool)
    control = subprocess.run(["dpkg-deb", "-f", str(deb)], check=True, capture_output=True, text=True).stdout
    size, sha256, sha512 = _hashes(pool)
    packages = out / PACKAGES
    packages.parent.mkdir(parents=True)
    packages.write_text(f"{control.rstrip()}\nFilename: pool/{deb.name}\nSize: {size}\n"
                        f"SHA256: {sha256}\nSHA512: {sha512}\n\n")
    compressed = packages.with_suffix(".gz")
    compressed.write_bytes(gzip.compress(packages.read_bytes(), mtime=0))

    dist = out / "dists" / SUITE
    indexes = [(path.relative_to(dist), _hashes(path)) for path in (packages, compressed)]
    lines = ["Origin: GluonTools", "Label: Musiqiya", f"Suite: {SUITE}", f"Codename: {SUITE}",
             f"Date: {datetime.now(timezone.utc):%a, %d %b %Y %H:%M:%S} UTC",
             f"Architectures: {ARCHITECTURE}", f"Components: {COMPONENT}", "Description: Musiqiya, for Debian and Ubuntu"]
    for name, position in (("SHA256", 1), ("SHA512", 2)):
        lines += [f"{name}:"] + [f" {hashes[position]} {hashes[0]} {path}" for path, hashes in indexes]
    release = dist / "Release"
    release.write_text("\n".join(lines) + "\n")
    gpg = ["gpg", "--batch", "--yes", "--local-user", key, "--digest-algo", "SHA512"]
    subprocess.run([*gpg, "--clearsign", "--output", str(dist / "InRelease"), str(release)], check=True)
    subprocess.run([*gpg, "--armor", "--detach-sign", "--output", str(dist / "Release.gpg"), str(release)], check=True)
    subprocess.run(["gpg", "--batch", "--yes", "--output", str(out / KEY_FILE), "--export", key], check=True)
    (out / "musiqiya.sources").write_text(SOURCES)
    (out / "index.html").write_text(PAGE)


def main() -> None:
    match sys.argv[1:]:
        case ["due", tag]:
            print(due(tag))
        case ["build", deb, out, key]:
            build(Path(deb), Path(out), key)
        case _:
            sys.exit(__doc__)


if __name__ == "__main__":
    main()
