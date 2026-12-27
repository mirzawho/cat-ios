import fcntl
import os
import platform
import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .config import child_env, digest
from .manifest import Error, REPOSITORY, ROOT, SERIALIZATION, load, read_json, require, safe_path

WORK = ROOT / ".work"
DEFAULT_LAYER = 233


def command(args, cwd=ROOT):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                            env={**child_env(), "GIT_TERMINAL_PROMPT": "0"})
    if result.returncode:
        reason = "DNS resolution failed" if "Could not resolve host" in result.stderr else "check access and inputs"
        operation = args[5] if args[0] == "git" and args[1] == "-c" else args[1]
        raise Error(f"{args[0]} {operation} failed ({result.returncode}): {reason}")
    return result.stdout.strip()


def git(path, *args):
    return command(["git", "-c", "protocol.file.allow=never", "-c", "protocol.ext.allow=never",
                    *args], path)


@contextmanager
def locked(build=False):
    directory = safe_path(Path.home(), ".cache/cat-ios") if build else safe_path(ROOT, ".work")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with safe_path(directory, "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Error("Another Cat operation holds the build or workspace lock") from exc
        yield


def check_source(source, data):
    ref = data["upstream"]
    require(git(source, "rev-parse", "HEAD") == ref["commit"], "Wrong upstream commit")
    require(git(source, "rev-parse", f"refs/tags/{ref['tag']}^{{commit}}") == ref["commit"],
            "Tag and pinned commit disagree")
    require(read_json(source / "versions.json") == data["versions"], "versions.json drift")
    for path, sha in data["blobs"].items():
        require(git(source, "hash-object", "--no-filters", str(safe_path(source, path))) == sha,
                f"Upstream blob changed: {path}")
    verify_layer(source, data["layer"])


def verify_layer(source, layer):
    contents = (source / SERIALIZATION).read_text()
    found = re.findall(r"public func currentLayer\(\) -> UInt\s*\{\s*return (\d+)\s*\}", contents)
    require(found == [str(layer)], f"Expected currentLayer() = {layer}, got {found}")


def canonical_submodule():
    """Validate the parent pin even when the submodule has not been initialized."""
    path = safe_path(ROOT, "Telegram-iOS")
    pin = load(DEFAULT_LAYER)["upstream"]["commit"]
    expected = f"160000 {pin} 0\tTelegram-iOS"
    require(git(ROOT, "ls-files", "--stage", "--", "Telegram-iOS") == expected,
            "Telegram-iOS gitlink must match the default layer manifest")
    modules = git(ROOT, "config", "--file", ".gitmodules", "--list").splitlines()
    require(sorted(modules) == ["submodule.Telegram-iOS.path=Telegram-iOS",
                                f"submodule.Telegram-iOS.url={REPOSITORY}"],
            "Unexpected .gitmodules configuration")
    if not (path / ".git").exists():
        require(not path.exists() or not any(path.iterdir()), "Telegram-iOS contains an unregistered tree")
        return None
    require(git(path, "remote", "get-url", "origin") == REPOSITORY, "Untrusted submodule origin")
    require(git(path, "rev-parse", "HEAD") == pin, "Telegram-iOS HEAD differs from the gitlink")
    return path


def checkout(data, source, submodules=True):
    ref = data["upstream"]
    require(not source.exists(), "Source directory already exists")
    reference = canonical_submodule()
    tag = f"refs/tags/{ref['tag']}"
    if reference is None or (data["layer"] != DEFAULT_LAYER and not git(reference, "tag", "-l", ref["tag"])):
        reference = safe_path(WORK, "upstream.git")
        if not reference.exists():
            git(ROOT, "clone", "--bare", "--depth=1", "--branch", ref["tag"],
                ref["repository"], str(reference))
        require(git(reference, "remote", "get-url", "origin") == ref["repository"],
                "Untrusted reference origin")
        if not git(reference, "tag", "-l", ref["tag"]):
            git(reference, "fetch", "--no-tags", "--depth=1", "origin", f"{tag}:{tag}")
    command(["git", "clone", "--no-checkout", "--no-hardlinks", "--local", str(reference), str(source)])
    git(source, "remote", "set-url", "origin", ref["repository"])
    if not git(source, "tag", "-l", ref["tag"]):
        git(source, "fetch", "--no-tags", "--depth=1", "origin", f"{tag}:{tag}")
    require(git(source, "rev-parse", f"{tag}^{{commit}}") == ref["commit"], "Upstream tag moved")
    git(source, "checkout", "--detach", ref["commit"])
    check_source(source, data)
    if submodules:
        git(source, "submodule", "update", "--init", "--recursive", "--jobs", "2")
        modules = git(source, "submodule", "status", "--recursive")
        require(not re.search(r"^[-+U]", modules, re.M), "Uninitialized or mismatched submodule")
    require(not git(source, "status", "--porcelain", "--untracked-files=all"), "Unclean checkout")


def new_workspace(data):
    return Path(tempfile.mkdtemp(prefix=f"layer-{data['layer']}-", dir=WORK))


def toolchain(data, download=False):
    versions = data["versions"]
    bazel, sha = versions["bazel"].split(":")
    name = f"bazel-{bazel}-darwin-arm64"
    path = safe_path(WORK, name)
    issues = []
    actual = {"xcode": None, "bazel": None, "macos": platform.mac_ver()[0]}
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        issues.append("Apple Silicon macOS required")
    else:
        actual["xcode"] = command(["xcodebuild", "-version"]).splitlines()[0].removeprefix("Xcode ")
        if actual["xcode"] != versions["xcode"]:
            issues.append(f"Xcode {versions['xcode']} required, found {actual['xcode']}")
        if actual["macos"].split(".")[0] != versions["macos"]:
            issues.append(f"macOS {versions['macos']} required")
    if not path.exists() and download and not issues:
        with tempfile.NamedTemporaryFile(dir=WORK) as tmp:
            command(["curl", "--fail", "--silent", "--show-error", "--location", "--proto", "=https",
                     "--output", tmp.name, f"https://github.com/bazelbuild/bazel/releases/download/{bazel}/{name}"])
            require(digest(Path(tmp.name)) == sha, "Bazel download digest mismatch")
            with path.open("xb") as out:
                out.write(Path(tmp.name).read_bytes())
            path.chmod(0o700)
    if not path.is_file():
        issues.append(f"Missing pinned {name}")
    elif digest(path) != sha:
        issues.append("Bazel SHA-256 mismatch")
    else:
        actual["bazel"] = command([str(path), "--version"]).removeprefix("bazel ")
        if actual["bazel"] != bazel:
            issues.append("Bazel version mismatch")
    return path, actual, issues
