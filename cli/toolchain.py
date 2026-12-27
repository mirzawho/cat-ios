"""Read-only inventory and explicit preparation for a layer's pinned tools."""

import os
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import config, workspace
from .manifest import Error, require, safe_path

APPLE_DOWNLOADS = "https://developer.apple.com/download/all/"
UTILITIES = ("git", "xcode-select", "xcodebuild", "xcrun", "security", "codesign", "ditto",
             "sips", "openssl", "curl", "plutil")


def installer_env():
    # Native prompts must not inherit product, GitHub or XCODES credentials.
    return workspace.public_env()


def in_ci():
    return any(os.environ.get(k, "").lower() not in ("", "0", "false") for k in ("CI", "GITHUB_ACTIONS"))


def check_override(allow, mode="development", runner="local"):
    if allow:
        require(mode in ("development", "unsigned") and runner == "local"
                and not in_ci(),
                "Experimental Xcode overrides are only allowed for local development and unsigned builds")


def developer_dir(path):
    candidate = Path(path).expanduser().resolve()
    if candidate.name.endswith(".app"):
        candidate /= "Contents/Developer"
    return candidate


def xcode_version(directory):
    try:
        with (directory.parent / "Info.plist").open("rb") as stream:
            info = plistlib.load(stream)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    version = info.get("CFBundleShortVersionString")
    if (info.get("CFBundleIdentifier") == "com.apple.dt.Xcode" and directory.is_dir()
            and isinstance(version, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,2}", version)):
        return version
    return None


def installations():
    return [developer_dir(app) for root in (Path("/Applications"), Path.home() / "Applications")
            for app in sorted(root.glob("*.app"))]


def select_xcode(required, actual, issues, xcode_path, allow):
    override = xcode_path or os.environ.get("DEVELOPER_DIR")
    active = None
    if not override:
        try:
            active = developer_dir(workspace.command(["xcode-select", "-p"], env=installer_env()))
        except (OSError, Error):
            pass
    preferred = developer_dir(override) if override else active
    candidates = dict.fromkeys([preferred, *installations()])
    versions = {p: version for p in candidates if p and (version := xcode_version(p))}
    actual["installed_xcode"] = [{"app": str(p.parent.parent), "version": v} for p, v in versions.items()]
    selected = preferred
    if not override:
        selected = next((p for p, v in versions.items() if v == required), preferred)
    if selected not in versions:
        actual["xcode_status"] = "missing"
        issues.append("Invalid explicit Xcode path" if override else f"Missing Xcode {required}. Run setup.")
        return
    actual["developer_dir"] = str(selected)
    actual["xcode_status"] = "incompatible"
    actual["selection"] = "--xcode-path" if xcode_path else "DEVELOPER_DIR" if override else (
        "xcode-select" if active == selected else "automatic")
    env = {**installer_env(), "DEVELOPER_DIR": str(selected)}
    try:
        resolved = developer_dir(workspace.command(["xcode-select", "-p"], env=env))
        require(resolved == selected, "xcode-select did not resolve the requested developer directory")
        version = workspace.command(["xcodebuild", "-version"], env=env).splitlines()[0].removeprefix("Xcode ")
        require(version == versions[selected], "Xcode tool and application versions disagree")
        actual["xcode"] = version
        actual["ios_sdks"] = re.findall(r"-sdk (iphoneos[0-9.]+)",
                                        workspace.command(["xcodebuild", "-showsdks"], env=env))
        require(actual["ios_sdks"], "Missing iOS device SDK. Install it in Xcode Settings > Components.")
        actual["first_launch"] = "requires interaction"
        workspace.command(["xcodebuild", "-checkFirstLaunchStatus"], env=env)
        actual["first_launch"] = "ready"
    except (Error, OSError, IndexError) as exc:
        actual["xcode_status"] = "requires interaction"
        if actual.get("first_launch") == "requires interaction":
            issues.append("Open the selected Xcode to finish first launch and review any license or administrator prompts")
        else:
            issues.append(str(exc) if isinstance(exc, Error) else "Inspect the selected Xcode and its iOS SDK")
        return
    if version != required and not allow:
        issues.append(f"Xcode {required} required, found {version}. Run setup or select an exact Xcode.")
        return
    actual["experimental"] = version != required
    actual["xcode_status"] = "experimental override" if actual["experimental"] else "ready"


@contextmanager
def preparation_environment(data, xcode_path):
    """Source preparation can run without Xcode. Scope any selection to patch subprocesses."""
    previous = os.environ.get("DEVELOPER_DIR")
    selected = {}
    if platform.system() == "Darwin":
        select_xcode(data["versions"]["xcode"], selected, [], xcode_path, False)
    if xcode_path:
        require(selected.get("xcode"), "Invalid Xcode path for preparation")
    if selected.get("developer_dir"):
        os.environ["DEVELOPER_DIR"] = selected["developer_dir"]
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("DEVELOPER_DIR", None)
        else:
            os.environ["DEVELOPER_DIR"] = previous


def bazel_path(data):
    version = data["versions"]["bazel"].split(":")[0]
    return safe_path(workspace.WORK, f"bazel-{version}-darwin-arm64")


def check_bazel(path, data, actual):
    version, sha = data["versions"]["bazel"].split(":")
    actual["bazel_status"] = "missing"
    if not path.exists():
        return f"Missing pinned {path.name}. Run setup."
    actual["bazel_status"] = "incompatible"
    if not path.is_file() or path.is_symlink() or config.digest(path) != sha:
        return "Bazel SHA-256 mismatch. Inspect the existing binary before retrying."
    actual["bazel_checksum_verified"] = True
    if not os.access(path, os.X_OK):
        return "Pinned Bazel is not executable"
    try:
        output = workspace.command([str(path), "--version"], env=installer_env())
    except (Error, OSError):
        return "Pinned Bazel could not report its version"
    if output != f"bazel {version}":
        return "Bazel version mismatch"
    actual.update(bazel=version, bazel_status="ready")
    return None


def install_bazel(data):
    """Only publish an executable after verifying the temporary file and version."""
    path = bazel_path(data)
    if path.exists():
        issue = check_bazel(path, data, {})
        require(not issue, issue)
        return
    version, sha = data["versions"]["bazel"].split(":")
    url = f"https://github.com/bazelbuild/bazel/releases/download/{version}/{path.name}"
    with tempfile.TemporaryDirectory(dir=workspace.WORK) as tmp:
        staged = Path(tmp) / path.name
        workspace.command(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                           "--proto-redir", "=https", "--output", str(staged), url], env=installer_env())
        require(config.digest(staged) == sha, "Bazel download digest mismatch")
        staged.chmod(0o700)
        issue = check_bazel(staged, data, {})
        require(not issue, issue)
        # Atomic, no replacement even if another process created the destination.
        os.link(staged, path)


def discover(data, *, xcode_path=None, allow=False):
    check_override(allow)
    versions = data["versions"]
    path = bazel_path(data)
    actual = {"architecture": platform.machine(), "macos": platform.mac_ver()[0],
              "python": platform.python_version(), "free_gib": round(shutil.disk_usage(workspace.ROOT).free / 2**30, 1),
              "bazel": None, "bazel_checksum_verified": False, "xcode": None, "experimental": False,
              "brew": bool(shutil.which("brew")), "xcodes": bool(shutil.which("xcodes"))}
    issues = []
    if sys.version_info < (3, 9):
        issues.append("Install Python 3.9 or newer from python.org or an approved package source")
    if platform.system() != "Darwin" or actual["architecture"] != "arm64":
        issues.append("Unsupported environment. Use Apple Silicon macOS.")
        return path, actual, issues
    if actual["macos"].split(".")[0] != versions["macos"]:
        issues.append(f"macOS {versions['macos']} required")
    missing = [name for name in UTILITIES if not shutil.which(name)]
    actual["missing_tools"] = missing
    if missing:
        issues.append("Missing tools: " + ", ".join(missing) + ". Check Xcode and xcode-select --install.")
    try:
        receipt = workspace.command(["pkgutil", "--pkg-info", "com.apple.pkg.CLTools_Executables"],
                                    env=installer_env())
        actual["command_line_tools"] = next((row.split(": ", 1)[1] for row in receipt.splitlines()
                                             if row.startswith("version: ")), None)
    except (Error, OSError):
        actual["command_line_tools"] = None
    try:
        actual["git"] = workspace.command(["git", "--version"], env=installer_env())
    except (Error, OSError):
        issues.append("Git unavailable. Run xcode-select --install and finish Apple's setup.")
    try:
        actual["memory_gib"] = round(int(workspace.command(["sysctl", "-n", "hw.memsize"],
                                                           env=installer_env())) / 2**30, 1)
    except (Error, OSError, ValueError):
        actual["memory_gib"] = None
    select_xcode(versions["xcode"], actual, issues, xcode_path, allow)
    issue = check_bazel(path, data, actual)
    if issue:
        issues.append(issue)
    return path, actual, issues


def inventory(data, *, xcode_path=None, allow=False):
    path, actual, issues = workspace.toolchain(data, xcode_path=xcode_path, allow=allow)
    source_issues = []
    try:
        state, count = workspace.source_state(data)
        actual.update(source_status=state, submodules=count)
        if state != "ready":
            source_issues.append(f"Upstream {state}. Use setup to initialize the pinned source.")
    except (Error, OSError, KeyError) as exc:
        actual["source_status"] = "incompatible"
        source_issues.append(str(exc) if isinstance(exc, Error) else "Cannot inspect Git or upstream")
    return {"required": {**data["versions"], "architecture": "arm64", "python": "3.9+",
                         "layer": data["layer"], "upstream": data["upstream"]},
            "actual": actual, "toolchain_issues": issues, "source_issues": source_issues,
            "resources": "Peak disk and memory needs unverified",
            "locations": {"bazel": str(path.relative_to(workspace.ROOT)), "source": "Telegram-iOS/",
                          "xcode": "~/Applications/"},
            "manual_xcode": APPLE_DOWNLOADS}


def native(args, *, cwd=None):
    """Leave authentication entirely on the native tool's terminal."""
    require(sys.stdin.isatty() and sys.stdout.isatty(), "A local interactive terminal is required")
    try:
        result = subprocess.run(args, cwd=cwd, env=installer_env())
    except (OSError, subprocess.SubprocessError) as exc:
        raise Error("Cannot start installation. Check tool availability and permissions.") from exc
    require(result.returncode == 0, "Installation failed or was cancelled. Check native authentication, "
            "permissions, disk space and archive integrity. Retry setup after resolving the error.")


def install_xcode(version, archive=None):
    """Use a new staging directory; xcodes can move the archive it consumes to Trash."""
    xcodes = shutil.which("xcodes")
    if archive:
        archive = Path(archive).expanduser().resolve()
        require(archive.is_file() and archive.suffix.lower() in (".xip", ".aea"),
                "Provide an existing official Apple .xip or .aea archive")
    require(xcodes or (archive and archive.suffix.lower() == ".xip"),
            f"Install xcodes or use an official .xip from {APPLE_DOWNLOADS}")
    applications = Path.home() / "Applications"
    destination = applications / f"Xcode-{version}.app"
    require(not os.path.lexists(destination), "Destination occupied. Preserve the existing app and use --xcode-path.")
    applications.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=applications) as temp:
        stage = Path(temp)
        if xcodes:
            help_text = workspace.command([xcodes, "install", "--help"], env=installer_env())
            require("--no-superuser" in help_text, "Update xcodes for safe non-privileged installation")
            args = [xcodes, "install", version, "--directory", str(stage), "--no-superuser",
                    "--data-source", "apple"]
            if archive:
                copy = stage / ("archive" + archive.suffix.lower())
                shutil.copyfile(archive, copy)
                args += ["--path", str(copy)]
            native(args)
        else:
            native(["/usr/bin/xip", "--expand", str(archive)], cwd=stage)
        apps = list(stage.glob("*.app"))
        require(len(apps) == 1 and not apps[0].is_symlink()
                and xcode_version(developer_dir(apps[0])) == version,
                "The extracted application is not the exact requested Xcode")
        workspace.command(["/usr/bin/codesign", "--verify", "--deep", "--strict",
                           "-R", "anchor apple", str(apps[0])], env=installer_env())
        require(not os.path.lexists(destination), "Xcode destination already exists")
        apps[0].rename(destination)
    return destination


def confirm(message):
    return input(message + " [y/N] ").strip().lower() == "y"


def choose_xcode(required, actual, archive):
    if archive:
        choice = "2"
    else:
        print("1. Install exact Xcode with xcodes (Apple download)")
        print("2. Use an official local Xcode archive")
        print("3. Select an existing Xcode installation")
        print("4. Use the detected Xcode experimentally for this check")
        print("5. Skip")
        choice = input("Xcode action [5] ").strip() or "5"
    if choice == "3":
        path = input("Path to Xcode.app or Contents/Developer ").strip()
        require(path, "Missing Xcode installation path")
        return Path(path), False
    if choice == "4":
        check_override(True)
        path = None
        if not actual.get("xcode"):
            installed = actual.get("installed_xcode", [])
            require(installed, "No usable Xcode detected")
            for index, item in enumerate(installed, 1):
                print(f"{index}. Xcode {item['version']} at {item['app']}")
            choice = input("Select an installation for this experimental check ").strip()
            require(choice in [str(i) for i in range(1, len(installed) + 1)], "Invalid Xcode selection")
            path = Path(installed[int(choice) - 1]["app"])
        print("Experimental check only. Repeat --allow-xcode-version-mismatch on each local invocation.")
        return path, True
    if choice == "5":
        return None, False
    require(choice in ("1", "2"), "Unknown Xcode action")
    if choice == "2" and not archive:
        path = input("Path to the official Apple archive ").strip()
        require(path, "Missing Xcode archive")
        archive = Path(path)
    if not actual["xcodes"] and (not archive or archive.suffix.lower() == ".aea"):
        brew = shutil.which("brew")
        require(brew, f"xcodes and Homebrew unavailable. Download Xcode from {APPLE_DOWNLOADS}")
        require(confirm("Install xcodes using brew install xcodesorg/made/xcodes?"), "Skipped xcodes installation")
        native([brew, "install", "xcodesorg/made/xcodes"])
        require(shutil.which("xcodes"), "xcodes not found after Homebrew installation. Check PATH.")
    action = "Extract the archive" if archive else "Download from Apple"
    require(confirm(f"{action} and install Xcode {required} in ~/Applications?"), "Skipped Xcode installation")
    print("Installing Xcode. Complete native authentication if prompted.", flush=True)
    destination = install_xcode(required, archive)
    print(f"Installed {destination}. Open it for any first-launch setup. Rechecking tools.")
    return destination, False


def setup(data, args):
    require(not args.xcode_archive or not args.xcode_path, "Choose an archive or an installed Xcode path")
    options = {"xcode_path": args.xcode_path, "allow": args.allow_xcode_version_mismatch}
    report = inventory(data, **options)
    actual = report["actual"]
    actions = []
    if actual.get("source_status", "").startswith("missing"):
        actions.append("Initialize pinned source and recursive dependencies")
    if actual.get("bazel_status") == "missing":
        actions.append("Download and verify the pinned Bazel binary")
    if actual.get("xcode_status") in ("missing", "incompatible"):
        actions.append("Select an exact Xcode, install via xcodes or archive, or opt into an experimental check")
    if actual.get("xcode_status") == "requires interaction":
        actions.append("Finish Xcode first launch or install the iOS device SDK manually")
    print(f"Cat iOS setup | Layer {data['layer']} | Telegram iOS {data['versions']['app']}")
    print("Dry run" if args.dry_run else "Environment inventory")
    print(f"Required Xcode {data['versions']['xcode']}, macOS {data['versions']['macos']}, "
          f"Bazel {data['versions']['bazel'].split(':')[0]}, arm64, Python 3.9+")
    print(f"Detected macOS {actual['macos']}, {actual['architecture']}, Python {actual['python']}, "
          f"{actual.get('git', 'Git unavailable')}, {actual.get('memory_gib', 'unknown')} GiB memory, "
          f"{actual['free_gib']} GiB free")
    for item in actual.get("installed_xcode", []):
        print(f"Xcode {item['version']} at {item['app']}")
    print(f"Xcode: {actual.get('xcode_status', 'unavailable')} | SDKs: {actual.get('ios_sdks', [])} | "
          f"First launch: {actual.get('first_launch', 'unknown')}")
    print(f"Selected: {actual.get('developer_dir', 'none')} | CLT receipt: {actual.get('command_line_tools') or 'none'}")
    print(f"Bazel: {actual.get('bazel_status', 'unavailable')} | SHA-256 verified: "
          f"{actual['bazel_checksum_verified']} | {report['locations']['bazel']}")
    print(f"Telegram-iOS: {actual['source_status']} | {actual.get('submodules', 0)} dependencies")
    print(f"xcodes: {actual['xcodes']} | Homebrew: {actual['brew']} | Missing tools: {actual.get('missing_tools', [])}")
    for issue in report["toolchain_issues"] + report["source_issues"]:
        print(" -", issue)
    for action in actions:
        print("Planned:", action)
    if actions:
        print("Approval required for downloads and installation. Xcode destination: ~/Applications/")
        print(f"Manual Xcode download: {APPLE_DOWNLOADS}")
    if args.dry_run:
        return
    if not report["toolchain_issues"] and not report["source_issues"]:
        print("Ready. Reused installed dependencies.")
        return
    interactive = not args.non_interactive and not in_ci() and sys.stdin.isatty() and sys.stdout.isatty()
    require(interactive or not args.xcode_archive, "Xcode installation requires a local interactive session")
    require(actual["architecture"] == "arm64" and actual["macos"].split(".")[0] == data["versions"]["macos"]
            and sys.version_info >= (3, 9), "Unsupported environment. See the reported requirements.")
    require(actual["source_status"] != "incompatible" and actual.get("bazel_status") != "incompatible",
            "Resolve incompatible or modified dependencies before setup")
    downloads = actual["source_status"] != "ready" or actual.get("bazel_status") == "missing"
    install = actual.get("xcode_status") in ("missing", "incompatible")
    if downloads:
        require(args.allow_downloads or (interactive and confirm("Prepare missing public dependencies?")),
                "Downloads need approval. Use --allow-downloads for pinned Git and Bazel dependencies.")
    if downloads or (install and interactive):
        with workspace.locked(build=True), workspace.locked():
            if downloads:
                if actual["source_status"] != "ready":
                    print("Preparing the pinned Telegram-iOS checkout and dependencies.")
                    workspace.setup_source(data)
                if actual.get("bazel_status") == "missing":
                    print("Preparing pinned Bazel.")
                    install_bazel(data)
            if install and interactive:
                path, allow = choose_xcode(data["versions"]["xcode"], actual, args.xcode_archive)
                if path:
                    options["xcode_path"] = path
                options["allow"] = allow
    report = inventory(data, **options)
    problems = report["toolchain_issues"] + report["source_issues"]
    require(not problems, "; ".join(problems).rstrip(".") + f". See setup guidance and {APPLE_DOWNLOADS}")
    actual = report["actual"]
    print(f"Ready: Xcode {actual['xcode']} ({actual['xcode_status']}) at {actual['developer_dir']}, "
          f"Bazel {actual['bazel']} verified, {actual['submodules']} dependencies.")
    if options["xcode_path"]:
        print("Use the same --xcode-path on future commands when outside standard directories or overriding DEVELOPER_DIR.")
