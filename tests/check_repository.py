"""Small tracked-file guards. Never print matched content."""

import re
import subprocess
from pathlib import Path

BLOCKED = re.compile(r"(^|/)(Telegram-iOS|\.work|build|build-input|__pycache__|\.env[^/]*)/|"
                     r"\.(ipa|p8|p12|pem|key|mobileprovision|log|pyc|dSYM|xcarchive|zip)$", re.I)
SECRET = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{30,}|"
                    rb"github_pat_[A-Za-z0-9_]{40,}|AKIA[A-Z0-9]{16}")


def main():
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"]).decode().split("\0")
    for entry in filter(None, entries):
        metadata, name = entry.split("\t", 1)
        if name == "Telegram-iOS" and metadata.startswith("160000 "):
            # The parent tracks a commit, not the files inside this directory.
            continue
        path = Path(name)
        if (BLOCKED.search(name) or path.is_symlink() or name.startswith("config/") or
                (name != ".env.example" and re.search(r"(^|/)(\.env[^/]*|config\.json)$|\.env(\.|$)", name)) or
                path.suffix.lower() in (".cer", ".crt", ".pfx", ".der", ".session", ".jks", ".keystore") or
                SECRET.search(path.read_bytes())):
            raise SystemExit(f"Forbidden tracked material: {name}")
    for directory in Path("patchs").iterdir():
        if directory.is_dir() and not all((directory / file).is_file() for file in ("README.md", "cli.json")):
            raise SystemExit(f"Incomplete layer documentation: {directory}")
    for role in Path(".agents/agents").glob("*.md"):
        if not (Path(".codex/agents") / (role.stem + ".toml")).is_file():
            raise SystemExit(f"Missing Codex adapter: {role}")


if __name__ == "__main__":
    main()
