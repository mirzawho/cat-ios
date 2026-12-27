import json
import subprocess
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path

from . import config, patches, strings, verification, workspace
from .manifest import LAYERS, ROOT, Error, matches, require, safe_path


def preflight(assets):
    if "strings_file" in assets:
        try:
            strings.parse(assets["strings_file"])
        except (OSError, ValueError, Error):
            raise Error("Invalid CAT_LOCALIZATION_STRINGS_FILE") from None
    if "logo_file" in assets:
        with assets["logo_file"].open("rb") as stream:
            require(stream.read(8) == b"\x89PNG\r\n\x1a\n", "Invalid CAT_APP_LOGO_FILE")


def prepare(data, steps, product, assets, directory, report):
    source = directory / "source"
    workspace.checkout(data, source)
    patches.apply(source, data, steps, product, assets, report)
    workspace.verify_layer(source, data["layer"])
    return source


def build_command(bazel, settings, profiles, mode, number, output):
    configuration = "debug_arm64" if mode == "development" else "release_arm64"
    return [sys.executable, "build-system/Make/Make.py", "--bazel", str(bazel),
            "--bazelUserRoot", str(settings.parent / "bazel"), "build",
            "--configurationPath", str(settings), "--codesigningInformationPath", str(profiles),
            "--configuration", configuration, "--buildNumber", str(number),
            "--outputBuildArtifactsPath", str(output)]


def build(data, steps, product, assets, mode, number, signing, run_id=None):
    preflight(assets)
    require(signing and (signing / "profiles").is_dir(), "Missing --signing directory with profiles/")
    require(len(steps) == len(data["steps"]), "Device builds require all patches")
    require(not workspace.git(ROOT, "status", "--porcelain"), "Commit infrastructure changes before building")
    head = workspace.git(ROOT, "rev-parse", "HEAD")
    bazel, actual, issues = workspace.toolchain(data, download=True)
    require(not issues, "; ".join(issues))
    verification.check_profiles(signing, product["app"], mode)
    run_id = run_id or uuid.uuid4().hex
    require(matches(run_id, r"[a-zA-Z0-9_-]{1,80}"), "Invalid run ID")
    folder = safe_path(ROOT, f"build/{data['layer']}/{run_id}")
    folder.mkdir(mode=0o700, parents=True)
    print(f"Run {run_id} → build/{data['layer']}/{run_id}", flush=True)
    report = folder / "patch-report.json"
    info = {"run_id": run_id, "layer": data["layer"], "upstream": data["upstream"],
            "versions": data["versions"], "toolchain": actual, "infrastructure_commit": head,
            "mode": mode, "build_number": number, "configuration": config.public(product),
            "patches": [], "input_hashes": {},
            "status": "started", "source_prepared": False, "patches_applied": False,
            "compiled": False, "ipa_generated": False, "signature_verified": False,
            "installation_verified": False, "connectivity_verified": False, "smoke_tests_verified": False}
    info["input_hashes"]["manifest"] = config.digest(LAYERS / str(data["layer"]) / "cli.json")
    log = folder / "build.log"
    try:
        log.write_text(f"Layer {data['layer']} / {mode} / build {number}\n")
        # Make.py writes variables.bzl and copies profiles into the checkout.
        # Isolate the whole build, including Bazel output and action logs.
        with tempfile.TemporaryDirectory(prefix="build-", dir=workspace.WORK) as tmp:
            directory = Path(tmp)
            settings = directory / "config.json"
            output = directory / "export"
            source = directory / "source"
            workspace.checkout(data, source)
            info["source_prepared"] = True
            results = patches.apply(source, data, steps, product, assets, report)
            workspace.verify_layer(source, data["layer"])
            info["patches"] = [r["id"] for r in results]
            info["patches_applied"] = True
            config.write_build_config(product, settings, mode)
            args = build_command(bazel, settings, signing, mode, number, output)
            # Upstream output can contain credentials. Persist only controlled milestones.
            try:
                with log.open("a") as stream:
                    print("Source verified and patches applied. Starting Make.py.", file=stream, flush=True)
                    proc = subprocess.run(args, cwd=source, env=config.child_env(),
                                          stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
                    print(f"Make.py exit code {proc.returncode}", file=stream)
            finally:
                settings.unlink(missing_ok=True)
                if (directory / "bazel").exists():
                    workspace.command([str(bazel), f"--output_user_root={directory / 'bazel'}",
                                       "shutdown"], source)
            require(proc.returncode == 0, "Make.py failed; inspect the local runner in a trusted session")
            info["compiled"] = True
            ipa = output / "Telegram.ipa"
            require(ipa.is_file() and not ipa.is_symlink(), "Missing exported IPA")
            info["ipa_generated"] = True
            root = verification.inspect_ipa(ipa, info, product["app"])
            verification.signature(ipa, root, info, product["app"])
            info["signature_verified"] = True
            ipa.rename(folder / "Cat.ipa")
            symbols = output / "Telegram.DSYMs.zip"
            if symbols.is_file():
                with zipfile.ZipFile(symbols) as archive:
                    if any(".dSYM/Contents/Resources/DWARF/" in name for name in archive.namelist()):
                        require(archive.testzip() is None, "Invalid dSYM archive")
                        symbols.rename(folder / "Cat.DSYMs.zip")
            require(mode != "release" or (folder / "Cat.DSYMs.zip").is_file(), "Release dSYMs missing")
            info["status"] = "verified"
            verification.checksums(folder, info)
    except BaseException as exc:
        info["status"] = "failed"
        info["failure"] = type(exc).__name__
        (folder / "build-info.json").write_text(json.dumps(info, indent=2) + "\n")
        raise
    return folder
