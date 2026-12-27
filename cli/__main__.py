import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import builder, config, github, manifest, strings, toolchain, verification, workspace
from .manifest import ROOT, Error, require, safe_path


def show(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def parser():
    root = argparse.ArgumentParser(prog="python3 -m cli", allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("validate")
    for name in ("setup", "doctor", "source", "plan", "prepare", "build", "verify", "download", "translations"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--layer", required=True)
        if name in ("setup", "doctor", "prepare", "build"):
            sub.add_argument("--xcode-path", type=Path, help="Local Xcode.app or Contents/Developer path")
        if name in ("setup", "doctor", "build"):
            sub.add_argument("--allow-xcode-version-mismatch", action="store_true",
                             help="Experimental, local development or unsigned only. Repeat per command.")
        if name == "setup":
            group = sub.add_mutually_exclusive_group()
            group.add_argument("--dry-run", action="store_true", help="Inspect requirements without modifying the workspace")
            group.add_argument("--non-interactive", action="store_true", help="Never prompt or install Xcode")
            sub.add_argument("--allow-downloads", action="store_true", help="Authorize pinned Git and Bazel downloads only")
            sub.add_argument("--xcode-archive", type=Path, help="Official Apple .xip or .aea for interactive installation")
        if name in ("doctor", "plan", "prepare", "build", "verify", "download", "translations"):
            sub.add_argument("--env-file", type=Path,
                             help="Private dotenv (chmod 600), ignored by Git or outside the repo. Process variables win.")
        if name in ("doctor", "plan", "prepare", "build"):
            sub.add_argument("--patches", help="exact comma-separated IDs. See list for device requirements and defaults.")
        if name in ("doctor", "build"):
            sub.add_argument("--signing", type=Path, help="directory containing profiles/ for local device builds")
        if name in ("build", "plan", "doctor", "prepare"):
            modes = manifest.MODES if name in ("build", "plan") else ("development", "unsigned")
            sub.add_argument("--mode", choices=modes, default="development")
        if name == "verify":
            sub.add_argument("--mode", choices=manifest.MODES, help="Use unsigned for package-only checks")
        if name == "build":
            sub.add_argument("--runner", choices=["local", "github"], required=True)
            sub.add_argument("--build-number", type=int, required=True)
            sub.add_argument("--github-runner", choices=["hosted", "self-hosted"], default="hosted")
        if name in ("verify", "download"):
            sub.add_argument("--run-id", required=True)
        if name == "translations":
            sub.add_argument("--source", required=True, type=Path)
            sub.add_argument("--catalog", type=Path, help="Override CAT_LOCALIZATION_STRINGS_FILE")
            sub.add_argument("--previous", type=Path)
    return root


def list_layers():
    layers = manifest.discover()
    require(layers, "No layer manifests")
    for data in layers:
        ref = data["upstream"]
        print(data["layer"], data["status"], ref["tag"], ref["commit"])
        for step in data["steps"]:
            role = "required" if step["required"] else "device-required" if step["id"] in data["device_required"] else "optional"
            print(" ", step["id"], role, "on" if step["default"] else "off", step["title"])
    return layers


def plan(data, steps, path=None, mode="development"):
    with config.inputs(steps, path, strict=False, mode=mode) as (product, _, missing):
        summary = config.public(product)
    show({"layer": data["layer"], "mode": mode, "status": data["status"], "upstream": data["upstream"],
          "versions": data["versions"], "patches": [s["id"] for s in steps],
          "configuration": summary, "missing": missing,
          "missing_device_patches": [name for name in data["device_required"]
                                     if name not in {step["id"] for step in steps}]})
    return missing


def doctor(data, steps, path, signing, mode="development", *, xcode_path=None, allow=False):
    toolchain.check_override(allow, mode)
    report = toolchain.inventory(data, xcode_path=xcode_path, allow=allow)
    actual = report["actual"]
    issues = report["toolchain_issues"]
    source_issues = report["source_issues"]
    signing_issues = []
    if mode == "unsigned":
        require(not signing, "Unsigned builds do not accept --signing")
    elif not signing:
        signing_issues.append("Supply --signing with profiles/ to check the seven development profiles")
    elif not (signing / "profiles").is_dir():
        signing_issues.append("Missing profiles/ in --signing")
    if actual["macos"] and mode != "unsigned":
        try:
            actual["valid_signing_identities"] = len(verification.signing_identities())
            if not actual["valid_signing_identities"]:
                signing_issues.append("No valid code-signing identities in the active keychains")
        except (Error, OSError):
            signing_issues.append("Cannot inspect signing identities")
    show({**report, "signing_issues": signing_issues})
    missing = plan(data, steps, path, mode)
    if not missing:
        with config.inputs(steps, path, mode=mode) as (product, assets, _):
            builder.preflight(assets)
            if signing and not signing_issues:
                verification.check_profiles(signing, product["app"], "development")
                print("Development profiles and common signing identity checked.")
    require(not missing and not issues and not source_issues and not signing_issues,
            "Resolve reported prerequisites before building")


def interactive():
    layers = list_layers()
    layer = input("Layer: ").strip()
    require(layer in {str(d["layer"]) for d in layers}, "Unknown layer")
    data = manifest.load(layer)
    operation = input("Operation [setup/doctor/prepare/build/verify/download]: ").strip()
    require(operation in ("setup", "doctor", "prepare", "build", "verify", "download"), "Unknown operation")
    if operation == "setup":
        return ["setup", "--layer", layer]
    ids = []
    for step in data["steps"]:
        enabled = step["default"]
        if not step["required"]:
            role = " (required for devices)" if step["id"] in data["device_required"] else ""
            answer = input(f"{step['id']} — {step['title']}{role} [{'Y/n' if enabled else 'y/N'}]: ").strip().lower()
            require(answer in ("y", "n", ""), "Expected y or n")
            enabled = answer == "y" if answer else enabled
        if enabled:
            ids.append(step["id"])
    selection = ",".join(ids)
    args = [operation, "--layer", layer]
    if operation == "verify" and input("Unsigned package only? [y/N]: ").strip().lower() == "y":
        args += ["--mode", "unsigned"]
    if operation in ("verify", "download"):
        return args + ["--run-id", input("Run ID: ").strip()]
    args += ["--patches", selection]
    modes = data["modes"] if operation == "build" else [m for m in data["modes"] if m != "release"]
    mode = input(f"Mode [{' / '.join(modes)}] (development): ").strip() or "development"
    require(mode in modes, "Unsupported mode")
    args += ["--mode", mode]
    steps = manifest.select(data, selection, mode)
    plan(data, steps, mode=mode)
    if operation == "build":
        runner = input("Runner [local/github]: ").strip()
        manifest.device_plan(data, selection, mode)
        require(mode != "unsigned" or runner == "local", "Unsigned builds are local only")
        args += ["--runner", runner, "--build-number", input("Build number: ").strip()]
        if runner == "local" and mode != "unsigned":
            args += ["--signing", input("Signing directory: ").strip()]
        require(input("Start build? [y/N]: ").strip().lower() == "y", "Build cancelled")
    return args


def run(args):
    action = args.command
    if action == "list":
        list_layers()
        return
    if action == "validate":
        workspace.canonical_submodule()
        config.validate_example()
        for data in list_layers():
            for step in data["steps"]:
                for item in step["inputs"]:
                    require(item in config.VARIABLES, f"Unknown input {item}")
                compile((manifest.LAYERS / str(data["layer"]) / step["script"]).read_bytes(),
                        step["script"], "exec")
        return
    data = manifest.load(args.layer)
    if action == "setup":
        toolchain.setup(data, args)
        return
    if action == "source":
        with workspace.locked():
            source = workspace.new_workspace(data) / "source"
            workspace.checkout(data, source)
            print(f"Verified upstream checkout: {source}")
        return
    if action == "translations":
        english = args.source / strings.ENGLISH
        require(workspace.git(args.source, "hash-object", "--no-filters", str(english.resolve())) ==
                data["blobs"][strings.ENGLISH], "Wrong English catalog")
        if args.catalog is None:
            with config.inputs([{"inputs": ["localization.strings_file"]}], args.env_file) as (_, assets, _):
                args.catalog = assets["strings_file"]
        require(args.catalog.is_file(), "Missing translation catalog")
        previous = strings.parse(args.previous, upstream=True) if args.previous else None
        report = strings.compare(strings.parse(english, upstream=True), strings.parse(args.catalog), previous)
        show(report)
        require(not any(v for k, v in report.items() if not k.endswith("_since_previous")), "Review catalog differences")
        return
    if action in ("download", "verify"):
        folder = safe_path(ROOT, f"build/{args.layer}/{args.run_id}")
        if action == "download":
            print(github.download(data, github.repo(), args.run_id, env_file=args.env_file))
        else:
            verification.verify(folder, data, args.run_id, config.identity(args.env_file, args.mode),
                                expected_mode=args.mode)
            if args.mode == "unsigned":
                print(f"Package verified for external signing. Signature and installation unverified: {folder}")
            else:
                print(f"Verified package and signature: {folder}")
        return
    mode = getattr(args, "mode", "development")
    select = manifest.device_plan if action in ("doctor", "build") else manifest.select
    steps = select(data, args.patches, mode)
    path = args.env_file
    if action == "plan":
        plan(data, steps, path, mode)
    elif action == "doctor":
        doctor(data, steps, path, args.signing, mode, xcode_path=args.xcode_path,
               allow=args.allow_xcode_version_mismatch)
    elif action == "prepare":
        with workspace.locked(), toolchain.preparation_environment(data, args.xcode_path), \
                config.inputs(steps, path, mode=mode) as (product, assets, _):
            builder.preflight(assets)
            directory = workspace.new_workspace(data)
            print(f"Workspace: {directory}")
            source = builder.prepare(data, steps, product, assets, directory, directory / "patch-report.json", mode)
            print(f"Patched source: {source}")
    elif action == "build":
        toolchain.check_override(args.allow_xcode_version_mismatch, mode, args.runner)
        require(0 < args.build_number <= 9999, "Build number must be 1–9999")
        if mode == "unsigned":
            require(args.runner == "local" and not args.signing and not toolchain.in_ci(),
                    "Unsigned builds require --runner local without --signing and outside CI")
        if args.runner == "github":
            require(not args.xcode_path, "Local Xcode paths cannot be used for GitHub builds")
            require(not args.signing, "Use protected GitHub environments for remote signing")
            print(github.dispatch(data, steps, args.build_number, mode, args.github_runner, path))
        else:
            with workspace.locked(build=True), workspace.locked():
                signing = args.signing.resolve() if args.signing else None
                run_id = os.environ.get("GITHUB_RUN_ID") if os.environ.get("GITHUB_ACTIONS") == "true" else None
                print(builder.build(data, steps, config.inputs(steps, path, mode=mode),
                                    mode, args.build_number, signing, run_id,
                                    xcode_path=args.xcode_path, allow=args.allow_xcode_version_mismatch))


def main():
    try:
        args = parser().parse_args(sys.argv[1:] or interactive())
        run(args)
    except (EOFError, KeyboardInterrupt):
        print("Cancelled", file=sys.stderr)
        return 130
    except (Error, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError,
            verification.zipfile.BadZipFile) as exc:
        print("Error:", exc if isinstance(exc, Error) else type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
