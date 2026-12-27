import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from . import builder, config, github, manifest, strings, verification, workspace
from .manifest import ROOT, Error, require, safe_path


def show(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def parser():
    root = argparse.ArgumentParser(prog="python3 -m cli", allow_abbrev=False)
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("list")
    commands.add_parser("validate")
    for name in ("doctor", "source", "plan", "prepare", "build", "verify", "download", "translations"):
        sub = commands.add_parser(name, allow_abbrev=False)
        sub.add_argument("--layer", required=True)
        if name in ("doctor", "plan", "prepare", "build", "verify", "download", "translations"):
            sub.add_argument("--env-file", type=Path,
                             help="Private dotenv (chmod 600), ignored by Git or outside the repo. Process variables win.")
        if name in ("doctor", "plan", "prepare", "build"):
            sub.add_argument("--patches", help="exact comma-separated IDs in any order")
        if name in ("build", "plan"):
            sub.add_argument("--mode", choices=["development", "release"], default="development")
        if name == "build":
            sub.add_argument("--runner", choices=["local", "github"], required=True)
            sub.add_argument("--build-number", type=int, required=True)
            sub.add_argument("--signing", type=Path)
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
            print(" ", step["id"], "required" if step["required"] else "optional", step["title"])
    return layers


def plan(data, steps, path=None):
    with config.inputs(steps, path, strict=False) as (product, _, missing):
        summary = config.public(product)
    show({"layer": data["layer"], "status": data["status"], "upstream": data["upstream"],
          "versions": data["versions"], "patches": [s["id"] for s in steps],
          "configuration": summary, "missing": missing})
    return missing


def interactive():
    layers = list_layers()
    layer = input("Layer: ").strip()
    require(layer in {str(d["layer"]) for d in layers}, "Unknown layer")
    data = manifest.load(layer)
    if not data["modes"]:
        print("Reference only")
        return ["doctor", "--layer", layer]
    ids = []
    for step in data["steps"]:
        enabled = step["default"]
        if not step["required"]:
            answer = input(f"{step['id']} — {step['title']} [{'Y/n' if enabled else 'y/N'}]: ").strip().lower()
            require(answer in ("y", "n", ""), "Expected y or n")
            enabled = answer == "y" if answer else enabled
        if enabled:
            ids.append(step["id"])
    selection = ",".join(ids)
    steps = manifest.select(data, selection)
    plan(data, steps)
    operation = input("Operation [doctor/prepare/build/verify/download]: ").strip()
    require(operation in ("doctor", "prepare", "build", "verify", "download"), "Unknown operation")
    args = [operation, "--layer", layer]
    if operation in ("verify", "download"):
        return args + ["--run-id", input("Run ID: ").strip()]
    args += ["--patches", selection]
    if operation == "build":
        runner = input("Runner [github/local]: ").strip()
        mode = input(f"Mode [{' / '.join(data['modes'])}]: ").strip()
        args += ["--runner", runner, "--mode", mode, "--build-number", input("Build number: ").strip()]
        if runner == "local":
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
            verification.verify(folder, data, args.run_id, config.identity(args.env_file))
            print(f"Verified package and signature: {folder}")
        return
    if action == "doctor" and data["status"] == "reference":
        show(data)
        return
    mode = getattr(args, "mode", "development")
    steps = manifest.select(data, args.patches, mode)
    path = args.env_file
    if action == "plan":
        plan(data, steps, path)
    elif action == "doctor":
        missing = plan(data, steps, path)
        _, actual, issues = workspace.toolchain(data)
        show({"actual": actual, "toolchain_issues": issues})
        if not missing:
            with config.inputs(steps, path) as (_, assets, _):
                builder.preflight(assets)
        require(not missing and not issues, "Missing inputs or incompatible toolchain")
    elif action == "prepare":
        with workspace.locked(), config.inputs(steps, path) as (product, assets, _):
            builder.preflight(assets)
            directory = workspace.new_workspace(data)
            print(f"Workspace: {directory}")
            source = builder.prepare(data, steps, product, assets, directory, directory / "patch-report.json")
            print(f"Patched source: {source}")
    elif action == "build":
        require(0 < args.build_number <= 9999, "Build number must be 1–9999")
        require(len(steps) == len(data["steps"]), "IPA builds require every patch")
        if args.runner == "github":
            require(not args.signing, "Use protected GitHub environments for remote signing")
            print(github.dispatch(data, steps, args.build_number, mode, args.github_runner, path))
        else:
            with workspace.locked(build=True), workspace.locked(), config.inputs(steps, path) as (product, assets, _):
                signing = args.signing.resolve() if args.signing else None
                run_id = os.environ.get("GITHUB_RUN_ID") if os.environ.get("GITHUB_ACTIONS") == "true" else None
                print(builder.build(data, steps, product, assets, mode, args.build_number, signing, run_id))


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
