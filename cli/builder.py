import json
import subprocess
import sys
import tempfile
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path

from . import config, diagnostics, manifest, patches, strings, toolchain, verification, workspace
from .manifest import LAYERS, ROOT, Error, matches, require, safe_path


def preflight(assets):
    if "strings_file" in assets:
        try:
            strings.parse(assets["strings_file"])
        except (OSError, ValueError, Error):
            raise Error("Invalid CAT_LOCALIZATION_STRINGS_FILE") from None
    if "logo_file" in assets:
        try:
            with assets["logo_file"].open("rb") as stream:
                require(stream.read(8) == b"\x89PNG\r\n\x1a\n", "Invalid CAT_APP_LOGO_FILE")
        except OSError:
            raise Error("Cannot read CAT_APP_LOGO_FILE") from None


def prepare(data, steps, product, assets, directory, report, mode="development"):
    source = directory / "source"
    workspace.checkout(data, source)
    patches.apply(source, data, steps, product, assets, report, mode=mode)
    workspace.verify_layer(source, data["layer"])
    return source


def build_command(bazel, settings, profiles, mode, number, output, *, experimental=False):
    toolchain.check_override(experimental, mode)
    configuration = "release_arm64" if mode == "release" else "debug_arm64"
    if mode == "unsigned":
        require(profiles is None, "Unsigned builds do not accept --signing")
        signing = ["--xcodeManagedCodesigning"]
    else:
        require(mode in manifest.SIGNED_MODES and profiles, "Missing signing directory")
        signing = ["--codesigningInformationPath", str(profiles)]
    override = ["--overrideXcodeVersion"] if experimental else []
    return [sys.executable, "build-system/Make/Make.py", "--bazel", str(bazel),
            "--bazelUserRoot", str(settings.parent / "bazel"), *override, "build",
            "--configurationPath", str(settings), *signing,
            "--configuration", configuration, "--buildNumber", str(number),
            "--outputBuildArtifactsPath", str(output)]


@contextmanager
def record(data, steps, mode, number, run_id=None):
    manifest.check_device_steps(data, steps, mode)
    require(type(number) is int and 1 <= number <= 9999, "Build number must be 1–9999")
    run_id = run_id or uuid.uuid4().hex
    require(matches(run_id, r"[a-zA-Z0-9_-]{1,80}"), "Invalid run ID")
    folder = safe_path(ROOT, f"build/{data['layer']}/{run_id}")
    folder.mkdir(mode=0o700, parents=True)
    print(f"Run {run_id} → build/{data['layer']}/{run_id}", flush=True)
    info = {"run_id": run_id, "layer": data["layer"], "upstream": data["upstream"],
            "versions": data["versions"], "toolchain": {}, "infrastructure_commit": None,
            "mode": mode, "build_number": number, "configuration": {},
            "patches": [s["id"] for s in steps], "input_hashes": {},
            "status": "started", "stage": "configuration", "exit_code": None,
            "source_prepared": False, "patches_applied": False, "compiled": False,
            "ipa_generated": False, "package_verified": False, "signature_verified": False,
            "installation_verified": False, "connectivity_verified": False, "smoke_tests_verified": False}
    log = folder / "build.log"
    metadata = folder / "build-info.json"
    config.private_file(log, f"Layer {data['layer']} / {mode} / build {number}\n".encode())
    config.private_file(metadata, json.dumps(info, indent=2).encode())
    try:
        info["input_hashes"]["manifest"] = config.digest(LAYERS / str(data["layer"]) / "cli.json")
        yield folder, info
        info.update(status="package-verified" if mode == "unsigned" else "verified", stage="complete")
        verification.checksums(folder, info)
    except BaseException as exc:
        info.update(status="failed", failure=type(exc).__name__)
        if info["exit_code"] in (None, 0):
            info["exit_code"] = getattr(exc, "returncode", None) or 1
        try:
            metadata.write_text(json.dumps(info, indent=2) + "\n")
            with log.open("a") as stream:
                print(f"Failed at {info['stage']} (exit {info['exit_code']})", file=stream)
        except OSError:
            print("Could not update failure evidence", file=sys.stderr)
        raise


def build(data, steps, inputs, mode, number, signing, run_id=None, *, xcode_path=None, allow=False):
    toolchain.check_override(allow, mode)
    with record(data, steps, mode, number, run_id) as (folder, info):
        with inputs as (product, assets, _):
            execute(data, steps, product, assets, signing, folder, info, xcode_path=xcode_path, allow=allow)
    return folder


def execute(data, steps, product, assets, signing, folder, info, *, xcode_path=None, allow=False):
    mode = info["mode"]
    toolchain.check_override(allow, mode)
    manifest.check_device_steps(data, steps, mode)
    info["configuration"] = config.public(product)
    preflight(assets)
    info["stage"] = "source"
    require(not workspace.git(ROOT, "status", "--porcelain"), "Commit infrastructure changes before building")
    info["infrastructure_commit"] = workspace.git(ROOT, "rev-parse", "HEAD")
    info["stage"] = "toolchain"
    bazel, actual, issues = workspace.toolchain(data, xcode_path=xcode_path, allow=allow)
    developer = actual.get("developer_dir")
    # Installation paths may identify the operator. Persist only approved toolchain facts.
    info["toolchain"] = {k: actual[k] for k in ("architecture", "macos", "python", "xcode", "bazel",
                          "bazel_checksum_verified", "ios_sdks", "experimental", "selection")
                         if k in actual}
    info["toolchain"]["expected_xcode"] = data["versions"]["xcode"]
    require(not issues, "; ".join(issues))
    require(developer, "No selected Xcode developer directory")
    experimental = actual["experimental"]
    if experimental:
        print(f"Experimental Xcode {actual['xcode']} (required {data['versions']['xcode']})", flush=True)
    if mode == "unsigned":
        require(not signing and not product["app"].get("team_id"), "Unsigned mode requires unsigned inputs")
        require(not toolchain.in_ci(), "Unsigned builds are local only")
    else:
        info["stage"] = "signing-preflight"
        require(signing and (signing / "profiles").is_dir(), "Missing --signing directory with profiles/")
        verification.check_profiles(signing, product["app"], mode)
    info["stage"] = "checkout"
    # Make.py also writes variables.bzl and profile copies inside the source tree.
    temp = tempfile.TemporaryDirectory(prefix="build-", dir=workspace.WORK)
    directory = Path(temp.name)
    try:
        source = directory / "source"
        settings = directory / "config.json"
        output = directory / "export"
        workspace.checkout(data, source)
        info.update(source_prepared=True, stage="patches")
        patches.apply(source, data, steps, product, assets, folder / "patch-report.json", mode=mode)
        workspace.verify_layer(source, data["layer"])
        info.update(patches_applied=True, stage="configuration")
        config.write_build_config(product, settings, mode)
        args = build_command(bazel, settings, signing, mode, info["build_number"], output, experimental=experimental)
        with (folder / "build.log").open("a") as stream:
            print("Source verified and patches applied. Starting Make.py.", file=stream)
            if experimental:
                print("Experimental Xcode version override", file=stream)
            code = diagnostics.run(args, source, folder, product, info, developer_dir=developer)
            print(f"Make.py exit code {code}", file=stream)
        require(code == 0, f"Make.py failed at {info['stage']} (exit {code}). Review local diagnostics.")
        info.update(compiled=True, stage="packaging")
        ipa = output / "Telegram.ipa"
        require(ipa.is_file() and not ipa.is_symlink(), "Missing exported IPA")
        info.update(ipa_generated=True, stage="artifact-verification")
        root = verification.inspect_ipa(ipa, info, product["app"])
        info["package_verified"] = True
        if mode != "unsigned":
            info["stage"] = "signature-verification"
            verification.signature(ipa, root, info, product["app"])
            info["signature_verified"] = True
        info["stage"] = "artifacts"
        symbols = output / "Telegram.DSYMs.zip"
        if symbols.is_file():
            with zipfile.ZipFile(symbols) as archive:
                if any(".dSYM/Contents/Resources/DWARF/" in name for name in archive.namelist()):
                    require(archive.testzip() is None, "Invalid dSYM archive")
                    symbols.rename(folder / "Cat.DSYMs.zip")
        require(mode != "release" or (folder / "Cat.DSYMs.zip").is_file(), "Release dSYMs missing")
        ipa.rename(folder / "Cat.ipa")
    finally:
        failed = sys.exc_info()[0] is not None
        if not failed:
            info["stage"] = "cleanup"
        try:
            if (directory / "bazel").exists():
                workspace.command([str(bazel), f"--output_user_root={directory / 'bazel'}",
                                   "shutdown"], directory / "source")
        except (Error, OSError, subprocess.SubprocessError):
            info["shutdown_failed"] = True
            if not failed:
                raise
        finally:
            try:
                temp.cleanup()
            except OSError:
                info["cleanup_failed"] = True
                if not failed and not info.get("shutdown_failed"):
                    raise
