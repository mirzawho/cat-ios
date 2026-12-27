import json
import re
import tempfile
from pathlib import Path

from . import config, manifest, workspace, verification
from .manifest import ROOT, matches, require, safe_path

WORKFLOW = "ipa.yml"


def gh(*args):
    return workspace.command(["gh", *args])


def repo():
    slug = gh("repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner")
    require(matches(slug, r"[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+"), "Invalid GitHub repository")
    return slug


def download(data, slug, run_id, head=None, selection=None, number=None, mode=None, env_file=None):
    require(matches(run_id, "[1-9][0-9]*"), "Expected numeric GitHub run ID")
    run = json.loads(gh("api", f"repos/{slug}/actions/runs/{run_id}"))
    require(str(run["id"]) == run_id and run["event"] == "workflow_dispatch" and
            run["path"].split("@")[0] == ".github/workflows/" + WORKFLOW and
            run["conclusion"] == "success", "Expected successful IPA workflow dispatch")
    require(head is None or run["head_sha"] == head, "Run checked out the wrong infrastructure revision")
    identity = config.identity(env_file)
    folder = safe_path(ROOT, f"build/{data['layer']}/{run_id}")
    require(not folder.exists(), "Run already exists locally")
    folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        stage = Path(tmp)
        gh("run", "download", run_id, "--repo", slug, "--name",
           f"cat-{data['layer']}-{run_id}", "--dir", str(stage))
        info = verification.verify(stage, data, run_id, identity)
        require(info["infrastructure_commit"] == run["head_sha"] and
                (selection is None or info["patches"] == selection) and
                (number is None or info["build_number"] == number) and
                (mode is None or info["mode"] == mode), "Downloaded run does not match request")
        stage.rename(folder)
    return folder


def dispatch(data, steps, number, mode, runner, env_file=None):
    require(mode in manifest.SIGNED_MODES, "Unsigned builds are local only")
    manifest.check_device_steps(data, steps, mode)
    slug = repo()
    metadata = json.loads(gh("api", f"repos/{slug}"))
    require(metadata["private"], "Signed IPA artifacts require a private repository")
    config.identity(env_file)
    branch = metadata["default_branch"]
    head = workspace.git(ROOT, "rev-parse", "HEAD")
    require(not workspace.git(ROOT, "status", "--porcelain"), "Commit changes before dispatch")
    remote = gh("api", f"repos/{slug}/commits/{branch}", "--jq", ".sha")
    require(head == remote, "Local HEAD must match the reviewed default branch")
    selection = [s["id"] for s in steps]
    args = ["api", "--method", "POST", f"repos/{slug}/actions/workflows/{WORKFLOW}/dispatches",
            "-f", f"ref={branch}"]
    for key, value in (("layer", data["layer"]), ("patches", ",".join(selection)),
                       ("mode", mode), ("build_number", number), ("runner", runner),
                       ("revision", head)):
        args += ["-f", f"inputs[{key}]={value}"]
    response = gh(*args)
    require(response, "No run ID returned. Inspect Actions before retrying.")
    run_id = str(json.loads(response)["workflow_run_id"])
    require(re.fullmatch(r"[1-9][0-9]*", run_id), "Invalid workflow run ID")
    print(f"https://github.com/{slug}/actions/runs/{run_id}", flush=True)
    gh("run", "watch", run_id, "--repo", slug, "--exit-status", "--interval", "30")
    return download(data, slug, run_id, head, selection, number, mode, env_file)
