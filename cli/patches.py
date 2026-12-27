import json
import runpy

from .config import digest
from .manifest import LAYERS, Error, require, safe_path


class Edits:
    def __init__(self, root, mode="development"):
        self.root = root
        self.mode = mode
        self.files = {}

    def read(self, path):
        if path in self.files:
            return self.files[path].decode("utf-8")
        return safe_path(self.root, path).read_text(encoding="utf-8")

    def replace(self, path, before, after, count=1):
        content = self.read(path)
        actual = content.count(before)
        require(actual == count and before != after, f"{path}: expected {count} matches, found {actual}")
        self.files[path] = content.replace(before, after).encode()

    def section(self, path, start, end, replacement):
        content = self.read(path)
        require(content.count(start) == 1 and content.count(end) == 1,
                f"{path}: missing or ambiguous section boundary")
        first, last = content.index(start), content.index(end)
        require(first < last, f"{path}: reversed section")
        self.replace(path, content[first:last], replacement)

    def write(self, path, content, new=False):
        target = safe_path(self.root, path)
        require(target.exists() != new, f"{path}: unexpected resource state")
        self.files[path] = content

    def commit(self):
        require(self.files, "No edits produced")
        for path, content in self.files.items():
            file = safe_path(self.root, path)
            require(not file.exists() or file.read_bytes() != content, f"{path}: no change")
        for path, content in self.files.items():
            file = safe_path(self.root, path)
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(content)
            require(file.read_bytes() == content, f"{path}: postcondition failed")
        return {path: digest(self.root / path) for path in sorted(self.files)}


def apply(source, data, steps, config, assets, report, mode="development"):
    results = []
    directory = LAYERS / str(data["layer"])
    for step in steps:
        entry = {"id": step["id"], "status": "failed"}
        results.append(entry)
        try:
            edits = Edits(source, mode)
            script = safe_path(directory, step["script"])
            entry["script_sha256"] = digest(script)
            runpy.run_path(str(script))["apply"](edits, config, assets)
            entry["files"] = edits.commit()
            entry["status"] = "applied"
        except Exception as exc:
            raise Error(f"{step['id']}: {exc if isinstance(exc, Error) else type(exc).__name__}") from exc
        finally:
            report.write_text(json.dumps(results, indent=2) + "\n")
    return results
