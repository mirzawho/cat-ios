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

from . import builder, config, manifest, workspace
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
                            env={**config.child_env(), "GH_TOKEN": token}, capture_output=True)
    require(result.returncode == 0 and hashlib.sha256(result.stdout).hexdigest() ==
            os.environ["CAT_ASSETS_SHA256"], "Private assets unavailable or digest mismatch")
    return result.stdout


def security_line(args):
    # Apple's split_line treats each quoted segment as one argument. Backslash
    # escapes the next byte even inside quotes. Adjacent segments never concatenate.
    require(0 < len(args) <= 32 and all(not re.search(r"[\0\r\n]", arg) for arg in args),
            "Invalid keychain arguments")
    quoted = ['"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"' for arg in args]
    line = (" ".join(quoted) + "\n").encode("utf-8")
    require(len(line) < 4096, "Keychain command exceeds the interactive input limit")
    return line


def security(*args):
    result = subprocess.run(["/usr/bin/security", "-i"], input=security_line(args),
                            capture_output=True, env=config.child_env())
    require(result.returncode == 0 and not re.search(rb"returned -?[1-9]\d*", result.stderr),
            f"Keychain operation failed: {args[0]}")
    return result.stdout.decode("utf-8")


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true", "GitHub Actions only")
    os.umask(0o077)
    data = manifest.load(os.environ["CAT_LAYER"])
    mode = os.environ["CAT_MODE"]
    require(mode in manifest.SIGNED_MODES, "Only signed builds are permitted in CI")
    steps = manifest.device_plan(data, os.environ.get("CAT_PATCHES") or None, mode)
    require(re.fullmatch(r"[1-9][0-9]{0,3}", os.environ.get("CAT_NUMBER", "")), "Invalid CAT_NUMBER")
    number = int(os.environ["CAT_NUMBER"])
    names = ("CAT_ASSETS_TOKEN", "CAT_PROFILES_B64", "CAT_P12_B64", "CAT_P12_PASSWORD")
    values = [os.environ.pop(name, "") for name in names]
    missing = [name for name, value in zip(names, values) if not value]
    missing.extend(name for name in ("CAT_ASSETS_REPO", "CAT_ASSETS_ID", "CAT_ASSETS_SHA256", config.KEY_B64)
                   if not os.environ.get(name))
    token, profiles, cert, password = values
    with workspace.locked(build=True), workspace.locked(), \
            builder.record(data, steps, mode, number, os.environ["GITHUB_RUN_ID"]) as (folder, info):
        require(not missing, "Missing protected inputs: " + ", ".join(missing))
        stage_inputs(data, steps, token, profiles, cert, password, folder, info)


def stage_inputs(data, steps, token, profiles, cert, password, folder, info):
    with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as tmp:
        directory = Path(tmp)
        unpack(product_assets(token), directory / "config", r"logo\.png|fa\.strings")
        unpack(base64.b64decode(profiles, validate=True), directory / "profiles", r"[a-zA-Z0-9_.-]+\.mobileprovision")
        with config.inputs(steps, asset_root=directory) as (product, assets, _):
            builder.preflight(assets)
            info["stage"] = "signing-preflight"
            sign_and_build(data, steps, product, assets, directory, cert, password, folder, info)


def sign_and_build(data, steps, product, assets, directory, cert, password, folder, info):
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
        builder.execute(data, steps, product, assets, directory, folder, info)
    finally:
        failed = sys.exc_info()[0] is not None
        try:
            security("list-keychains", "-d", "user", "-s", *original)
        except (manifest.Error, OSError, subprocess.SubprocessError):
            info["keychain_cleanup_failed"] = True
            if not failed:
                raise
        finally:
            try:
                security("delete-keychain", keychain)
            except (manifest.Error, OSError, subprocess.SubprocessError):
                info["keychain_cleanup_failed"] = True
                if not failed:
                    raise


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(exc if isinstance(exc, manifest.Error) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
