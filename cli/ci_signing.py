"""Protected GitHub job only. Stage secrets outside the repository and remove the keychain."""

import base64
import hashlib
import io
import os
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from . import builder, manifest, workspace
from .manifest import require


def unpack(raw, folder, pattern):
    folder.mkdir(mode=0o700)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for item in archive.infolist():
            require(re.fullmatch(pattern, item.filename) and item.file_size <= 8_000_000,
                    "Unexpected protected archive entry")
            with (folder / item.filename).open("xb") as stream:
                stream.write(archive.read(item))


def product_assets(token):
    repo = os.environ["CAT_ASSETS_REPO"]
    asset = os.environ["CAT_ASSETS_ID"]
    require(re.fullmatch(r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+", repo) and
            re.fullmatch("[1-9][0-9]*", asset), "Invalid private asset reference")
    result = subprocess.run(["gh", "api", f"repos/{repo}/releases/assets/{asset}",
                             "-H", "Accept: application/octet-stream"],
                            env={**os.environ, "GH_TOKEN": token}, capture_output=True)
    require(result.returncode == 0 and hashlib.sha256(result.stdout).hexdigest() ==
            os.environ["CAT_ASSETS_SHA256"], "Private assets unavailable or digest mismatch")
    return result.stdout


def security(*args):
    result = subprocess.run(["security", *args], capture_output=True, text=True)
    require(result.returncode == 0, f"Keychain operation failed: {args[0]}")
    return result.stdout


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true", "GitHub Actions only")
    os.umask(0o077)
    data = manifest.load(os.environ["CAT_LAYER"])
    mode = os.environ["CAT_MODE"]
    steps = manifest.select(data, os.environ.get("CAT_PATCHES") or None, mode)
    require(len(steps) == len(data["steps"]), "All device patches required")
    number = int(os.environ["CAT_NUMBER"])
    require(0 < number <= 9999, "Invalid build number")
    names = ("CAT_CONFIG_B64", "CAT_ASSETS_TOKEN", "CAT_PROFILES_B64", "CAT_P12_B64", "CAT_P12_PASSWORD")
    values = [os.environ.pop(name, "") for name in names]
    require(all(values), "Missing protected environment secrets")
    inputs, token, profiles, cert, password = values
    with workspace.locked(build=True), workspace.locked(), tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        directory = Path(tmp)
        unpack(product_assets(token), directory / "product", r"logo\.png|fa\.strings|server_rsa_public_key\.pem")
        unpack(base64.b64decode(profiles, validate=True), directory / "profiles", r"[a-zA-Z0-9_.-]+\.mobileprovision")
        path = directory / "product/config.json"
        path.write_bytes(base64.b64decode(inputs, validate=True))
        builder.preflight(steps, path)
        p12 = directory / "certificate.p12"
        p12.write_bytes(base64.b64decode(cert, validate=True))
        keychain = str(directory / "cat.keychain-db")
        token = secrets.token_hex(32)
        original = shlex.split(security("list-keychains", "-d", "user"))
        security("create-keychain", "-p", token, keychain)
        try:
            security("set-keychain-settings", "-lut", "14400", keychain)
            security("unlock-keychain", "-p", token, keychain)
            security("import", str(p12), "-P", password, "-k", keychain, "-T", "/usr/bin/codesign")
            p12.unlink()
            security("set-key-partition-list", "-S", "apple-tool:,apple:,codesign:", "-s", "-k", token, keychain)
            security("list-keychains", "-d", "user", "-s", keychain, *original)
            builder.build(data, steps, path, mode, number, directory, os.environ["GITHUB_RUN_ID"])
        finally:
            try:
                security("list-keychains", "-d", "user", "-s", *original)
            finally:
                security("delete-keychain", keychain)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(exc if isinstance(exc, manifest.Error) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
