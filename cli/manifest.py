import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAYERS = ROOT / "patchs"
REPOSITORY = "https://github.com/TelegramMessenger/Telegram-iOS.git"
SERIALIZATION = "submodules/TelegramCore/Sources/State/Serialization.swift"
STATUSES = ("unverified", "build-verified", "runtime-verified")
SIGNED_MODES = ("development", "release")
MODES = (*SIGNED_MODES, "unsigned")


class Error(Exception):
    pass


def require(valid, message):
    if not valid:
        raise Error(message)


def read_json(path):
    def unique(items):
        result = {}
        for key, value in items:
            require(key not in result, f"{path.name}: duplicate key {key}")
            result[key] = value
        return result

    try:
        return json.loads(path.read_text(), object_pairs_hook=unique)
    except (OSError, ValueError) as exc:
        raise Error(f"Cannot read {path.name}: {type(exc).__name__}") from exc


def fields(value, expected, label):
    require(isinstance(value, dict) and set(value) == set(expected),
            f"{label}: expected fields {', '.join(expected)}")


def matches(value, pattern):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def safe_path(root, relative):
    require(matches(relative, r"[A-Za-z0-9_./-]+") and
            not any(part in ("", ".", "..", ".git") for part in relative.split("/")),
            f"Unsafe relative path in {root.name}")
    path = root / relative
    require(path.resolve() == path.absolute(), f"Symlink in {relative}")
    return path


def load(layer):
    require(matches(str(layer), r"[1-9][0-9]{0,5}"), "Invalid layer number")
    directory = safe_path(LAYERS, str(layer))
    data = read_json(safe_path(directory, "cli.json"))
    fields(data, ("schema_version", "layer", "status", "upstream", "versions",
                  "blobs", "modes", "device_required", "steps"), "manifest")
    require(type(data["schema_version"]) is int and data["schema_version"] == 1
            and type(data["layer"]) is int and data["layer"] == int(layer), "Layer/schema mismatch")
    require(data["status"] in STATUSES, "Invalid support status")
    ref = data["upstream"]
    fields(ref, ("repository", "tag", "commit"), "upstream")
    require(ref["repository"] == REPOSITORY and matches(ref["tag"], r"release-[0-9]+(\.[0-9]+){1,3}")
            and matches(ref["commit"], r"[a-f0-9]{40}"), "Invalid upstream pin")
    versions = data["versions"]
    fields(versions, ("app", "xcode", "deploy_xcode", "bazel", "macos"), "versions")
    for key, value in versions.items():
        pattern = r"\d+\.\d+\.\d+:[a-f0-9]{64}" if key == "bazel" else r"\d+(\.\d+){0,2}"
        require(matches(value, pattern), f"Invalid {key} version")
    blobs = data["blobs"]
    require(isinstance(blobs, dict) and SERIALIZATION in blobs and
            "submodules/TelegramApi/BUILD" in blobs and
            any(p.startswith("submodules/TelegramApi/") and p.endswith((".tl", ".swift"))
                for p in blobs), "Missing API pins")
    for path, digest in blobs.items():
        safe_path(directory, path)
        require(matches(digest, r"[a-f0-9]{40}"), f"Invalid blob pin: {path}")
    steps = data["steps"]
    require(isinstance(steps, list) and isinstance(data["modes"], list), "Invalid steps or modes")
    require(data["modes"] in (["development"], list(SIGNED_MODES), list(MODES)), "Invalid build modes")
    seen = set()
    for step in steps:
        fields(step, ("id", "title", "required", "default", "requires", "inputs", "script"), "step")
        name = step["id"]
        require(matches(name, r"[a-z][a-z0-9_]*") and name not in seen, "Invalid or duplicate step")
        require(isinstance(step["title"], str) and step["title"].strip(), f"{name}: missing title")
        require(type(step["required"]) is bool and type(step["default"]) is bool and
                (step["default"] or not step["required"]), f"{name}: invalid flags")
        for key in ("requires", "inputs"):
            values = step[key]
            require(isinstance(values, list) and all(isinstance(x, str) for x in values)
                    and len(set(values)) == len(values), f"{name}: invalid {key}")
        require(set(step["requires"]) <= seen, f"{name}: unknown or out-of-order dependency")
        require(all(matches(item, r"[a-z_]+\.[a-z0-9_]+") for item in step["inputs"]),
                f"{name}: invalid configuration input")
        require(step["script"] == f"steps/{name}.py" and
                safe_path(directory, step["script"]).is_file(), f"{name}: invalid or missing script")
        seen.add(name)
    require({"server", "identity"} <= {s["id"] for s in steps if s["required"]},
            "Server and identity are mandatory")
    required = data["device_required"]
    require(isinstance(required, list) and all(isinstance(x, str) for x in required)
            and len(required) == len(set(required)) and set(required) <= seen
            and {"server", "identity", "name", "logo"} <= set(required), "Invalid device requirements")
    device_plan(data)
    return data


def discover():
    return [load(path.name) for path in sorted(LAYERS.iterdir())
            if path.is_dir() and path.name.isdecimal()]


def select(data, selection=None, mode="development"):
    require(mode in data["modes"], "Unsupported build mode")
    require(selection is None or isinstance(selection, str), "Invalid selection")
    steps = data["steps"]
    ids = {s["id"] for s in steps}
    selected = selection.split(",") if selection is not None else [s["id"] for s in steps if s["default"]]
    require(len(selected) == len(set(selected)) and set(selected) <= ids, "Unknown or duplicate selection")
    for step in steps:
        name = step["id"]
        require(name in selected or not step["required"], f"Required step: {name}")
        if name in selected:
            require(set(step["requires"]) <= set(selected), f"{name} requires {step['requires']}")
    if mode == "release":
        require(set(selected) == ids and data["status"] == "runtime-verified",
                "Release requires all patches and a runtime-verified layer")
    return [s for s in steps if s["id"] in selected]


def device_plan(data, selection=None, mode="development"):
    """CLI strings may be reordered. Recorded IDs must already be in execution order."""
    recorded = isinstance(selection, list)
    if recorded:
        require(all(matches(item, r"[a-z][a-z0-9_]*") for item in selection), "Invalid patch IDs")
        requested = ",".join(selection)
    else:
        requested = selection
    steps = select(data, requested, mode)
    ids = [step["id"] for step in steps]
    require(not recorded or ids == selection, "Unexpected patch order")
    missing = [name for name in data["device_required"] if name not in ids]
    require(not missing, "Missing device patches: " + ", ".join(missing))
    return steps


def check_device_steps(data, steps, mode):
    require(steps == device_plan(data, [step["id"] for step in steps], mode),
            "Device steps differ from manifest")
