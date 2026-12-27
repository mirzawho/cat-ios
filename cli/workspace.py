import fcntl
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urljoin

from .config import child_env
from .manifest import Error, REPOSITORY, ROOT, SERIALIZATION, load, read_json, require, safe_path

WORK = ROOT / ".work"
DEFAULT_LAYER = 233


def public_env():
    keys = ("HOME", "PATH", "USER", "LOGNAME", "TERM", "LANG", "LC_ALL", "TMPDIR")
    return {k: os.environ[k] for k in keys if k in os.environ}


def command(args, cwd=ROOT, *, env=None):
    if env is None:
        env = public_env() if args[0] == "git" else child_env()
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                            env={**env, "GIT_TERMINAL_PROMPT": "0",
                                 "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_LAZY_FETCH": "1"})
    if result.returncode:
        reason = "DNS resolution failed" if "Could not resolve host" in result.stderr else "check access and inputs"
        operation = args[5] if args[0] == "git" and args[1] == "-c" else args[1].split("=", 1)[0]
        error = Error(f"{Path(args[0]).name} {operation} failed ({result.returncode}): {reason}")
        error.returncode = result.returncode
        raise error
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


def configured_urls(path):
    try:
        entries = git(path, "config", "--local", "--get-regexp", r"^submodule\..*\.url$").splitlines()
    except Error as exc:
        if getattr(exc, "returncode", None) != 1:
            raise
        return {}
    return dict(line.split(" ", 1) for line in entries)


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
    configured = configured_urls(ROOT).get("submodule.Telegram-iOS.url")
    require(configured in (None, REPOSITORY), "Untrusted configured Telegram-iOS URL")
    if not (path / ".git").exists():
        require(not path.exists() or not any(path.iterdir()), "Telegram-iOS contains an unregistered tree")
        return None
    require(git(path, "remote", "get-url", "origin") == REPOSITORY, "Untrusted submodule origin")
    require(git(path, "rev-parse", "HEAD") == pin, "Telegram-iOS HEAD differs from the gitlink")
    return path


def reuse_submodules(source, reference):
    """Seed independent object stores only for matching, initialized public dependencies."""
    if not (source / ".gitmodules").is_file():
        return
    git(source, "submodule", "init")
    for entry in git(source, "config", "--file", ".gitmodules", "--list").splitlines():
        key, _, relative = entry.partition("=")
        if not key.startswith("submodule.") or not key.endswith(".path"):
            continue
        local = safe_path(reference, relative)
        if not (local / ".git").exists():
            continue
        url = git(source, "config", "--get", key.removesuffix(".path") + ".url")
        if git(local, "remote", "get-url", "origin") != url:
            continue
        pin = git(source, "rev-parse", "HEAD:" + relative)
        if git(local, "rev-parse", "HEAD") != pin:
            continue
        target = safe_path(source, relative)
        command(["git", "clone", "--local", "--no-hardlinks", "--no-checkout", str(local), str(target)])
        git(target, "remote", "set-url", "origin", url)
        git(target, "checkout", "--detach", pin)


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
        if reference == ROOT / "Telegram-iOS":
            reuse_submodules(source, reference)
        git(source, "submodule", "update", "--init", "--recursive", "--jobs", "2")
        modules = git(source, "submodule", "status", "--recursive")
        require(not re.search(r"^[-+U]", modules, re.M), "Uninitialized or mismatched submodule")
    require(not git(source, "status", "--porcelain", "--untracked-files=all"), "Unclean checkout")


def new_workspace(data):
    return Path(tempfile.mkdtemp(prefix=f"layer-{data['layer']}-", dir=WORK))


def inspect_dependencies(source, origin):
    """Inspect initialized children before allowing Git to populate missing ones."""
    require(not git(source, "status", "--porcelain", "--ignore-submodules=none", "--untracked-files=all"),
            "Upstream checkout has local changes. Preserve them before setup.")
    if not (source / ".gitmodules").is_file():
        return 0, False
    entries = dict(line.split("=", 1) for line in git(source, "config", "--file", ".gitmodules", "--list").splitlines())
    configured = configured_urls(source)
    count, missing = 0, False
    for key, relative in entries.items():
        if not key.startswith("submodule.") or not key.endswith(".path"):
            continue
        child = safe_path(source, relative)
        url_key = key.removesuffix(".path") + ".url"
        url = entries[url_key]
        if url.startswith(("./", "../")):
            url = urljoin(origin + "/", url)
        require(url.startswith("https://github.com/") and configured.get(url_key, url) == url,
                "Untrusted dependency URL")
        count += 1
        if not (child / ".git").exists():
            require(not child.exists() or not any(child.iterdir()), "Unregistered dependency directory is not empty")
            missing = True
            continue
        require(git(child, "remote", "get-url", "origin") == url, "Untrusted dependency origin")
        require(git(child, "rev-parse", "HEAD") == git(source, "rev-parse", "HEAD:" + relative),
                "Dependency HEAD does not match the pinned Gitlink")
        nested_count, nested_missing = inspect_dependencies(child, url)
        count += nested_count
        missing |= nested_missing
    return count, missing


def source_state(data):
    source = canonical_submodule()
    if source is None:
        return "missing", 0
    ref = data["upstream"]
    require(git(source, "rev-parse", "HEAD") == ref["commit"],
            "Selected layer differs from the canonical Gitlink. Preserve the current checkout.")
    require(git(source, "hash-object", "--no-filters", ".gitmodules") == data["blobs"][".gitmodules"],
            "Upstream dependency declarations differ from the pinned manifest")
    count, missing = inspect_dependencies(source, ref["repository"])
    if not git(source, "tag", "-l", ref["tag"]):
        return "missing-release-tag", count
    check_source(source, data)
    return ("missing-dependencies" if missing else "ready"), count


def setup_source(data):
    """Called under the workspace lock after explicit authorization for Git downloads."""
    state, _ = source_state(data)
    if state == "ready":
        return
    if state == "missing":
        require(data["upstream"]["commit"] == load(DEFAULT_LAYER)["upstream"]["commit"],
                "Cannot switch the canonical submodule to another layer")
        git(ROOT, "submodule", "update", "--init", "--checkout", "--", "Telegram-iOS")
        state, _ = source_state(data)
    source = canonical_submodule()
    if state == "missing-release-tag":
        tag = "refs/tags/" + data["upstream"]["tag"]
        git(source, "fetch", "--no-tags", "--depth=1", "origin", f"{tag}:{tag}")
        state, _ = source_state(data)
    if state == "missing-dependencies":
        git(source, "submodule", "update", "--init", "--recursive", "--checkout", "--jobs", "2")
    require(source_state(data)[0] == "ready", "Incomplete upstream setup")


def toolchain(data, **options):
    from .toolchain import discover
    return discover(data, **options)
