"""Keep upstream text local. Only controlled stages and exit codes go into build.log."""

import os
import re
import subprocess

from . import config

PHASES = (
    ("icon", r"\bicon composer\b|\.icon\b|appicon|icon\.json"),
    ("resources", r"\bactool\b|compileassetcatalog|ibtool|compile.*resources"),
    ("signing", r"codesign|code sign|provisioning profile|signing identity"),
    ("packaging", r"\.ipa\b|packaging|bundling|\.dSYM\b"),
    ("linking", r"linking|undefined symbols|linker command|\bld:"),
    ("swift", r"swiftcompile|swiftc\b|\.swift:\d+"),
    ("objective-c", r"objccompile|\.mm?:\d+|compiling .*\.mm?\b"),
    ("dependencies", r"fetching|download|repository rule|external repository"),
    ("analysis", r"analy[sz]|loading package|target pattern|no such target|\.bzl:"),
)
DIAGNOSTIC = re.compile(r"(?:\berror\b|\bwarning\b|\bfailed\b|undefined symbols|^ld:)", re.I)
PRIVATE = re.compile(r"(?i)-----|[a-z0-9_]*(?:password|secret|token|api[_-]?(?:id|hash)|"
                     r"private[_ -]?key|public[_ -]?key|authorization|credential|CAT_|"
                     r"keychain|provision|variables\.bzl|config\.json|signing identity)|"
                     r"[a-z0-9+/=_-]{40,}|\d+\.\d+\.\d+\.\d+|[/\\~]")
LOCATION = re.compile(r"^([A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)*):\d+(?::\d+)?:\s*")


def redact(line, source, secrets):
    # Only a repository-relative compiler location may contain path separators.
    line = line.removeprefix(str(source) + "/")
    location = LOCATION.match(line)
    prefix = location.group(0) if location else ""
    message = line[len(prefix):]
    if location and ".." in location.group(1).split("/"):
        prefix = ""
    for value in secrets:
        message = re.sub(re.escape(value), "[redacted]", message, flags=re.I)
        if not value.isdecimal() and value.lower() in prefix.lower():
            prefix = ""
    if PRIVATE.search(message) or not message.isprintable() or len(line) > 2048:
        return None
    return prefix + message


def run(args, source, folder, product, info, *, developer_dir=None):
    """Drain both streams without retaining raw commands, source excerpts or PEM blocks."""
    local = os.environ.get("GITHUB_ACTIONS") != "true"
    secrets = {str(value) for group in product.values() for value in group.values() if value}
    secrets.update(value for name, value in os.environ.items() if name.startswith("CAT_") and value)
    secrets = sorted(secrets, key=len, reverse=True)
    log = folder / "diagnostics.log"
    if local:
        config.private_file(log, b"")
    info["stage"] = "make"
    env = config.child_env()
    if developer_dir:
        env["DEVELOPER_DIR"] = developer_dir
    with subprocess.Popen(args, cwd=source, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as process:
        in_pem = False
        for raw in process.stdout:
            line = raw.decode("utf-8", "replace").strip()
            if "-----BEGIN " in line:
                in_pem = True
            if in_pem:
                in_pem = "-----END " not in line
                continue
            for stage, pattern in PHASES:
                if re.search(pattern, line, re.I):
                    info["stage"] = stage
                    break
            if not local or not DIAGNOSTIC.search(line):
                continue
            line = redact(line, source, secrets)
            if not line:
                continue
            with log.open("a") as stream:
                print(line, file=stream)
    info["exit_code"] = process.returncode
    return process.returncode
