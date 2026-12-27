"""One product contract for local dotenv files and protected job environments."""

import base64
import hashlib
import ipaddress
import json
import os
import re
import stat
import subprocess
import tempfile
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .manifest import ROOT, Error, matches, require, safe_path

EXAMPLE = ROOT / ".env.example"
KEY_FILE = "CAT_SERVER_RSA_PUBLIC_KEY_FILE"
KEY_B64 = "CAT_SERVER_RSA_PUBLIC_KEY_B64"
DEFAULT_PEM = "config/server_rsa_public_key.pem"
VARIABLES = {
    "server.host": "CAT_SERVER_HOST",
    "server.port": "CAT_SERVER_PORT",
    "server.dc_id": "CAT_SERVER_DC_ID",
    "server.rsa_public_key_file": KEY_FILE,
    "server.rsa_sha256": "CAT_SERVER_RSA_SHA256",
    "app.name": "CAT_APP_NAME",
    "app.bundle_id": "CAT_APP_BUNDLE_ID",
    "app.team_id": "CAT_APP_TEAM_ID",
    "app.api_id": "CAT_APP_API_ID",
    "app.api_hash": "CAT_APP_API_HASH",
    "app.url_scheme": "CAT_APP_URL_SCHEME",
    "app.appstore_id": "CAT_APP_APPSTORE_ID",
    "app.logo_file": "CAT_APP_LOGO_FILE",
    "localization.default_language": "CAT_DEFAULT_LANGUAGE",
    "localization.default_direction": "CAT_DEFAULT_DIRECTION",
    "localization.strings_file": "CAT_LOCALIZATION_STRINGS_FILE",
}
DEFAULTS = {
    "CAT_APP_NAME": "Cat",
    "CAT_DEFAULT_LANGUAGE": "fa",
    "CAT_DEFAULT_DIRECTION": "rtl",
    "CAT_APP_LOGO_FILE": "config/logo.png",
    "CAT_LOCALIZATION_STRINGS_FILE": "config/fa.strings",
}
IDENTITY = ("app.name", "app.bundle_id", "app.url_scheme", "app.team_id")
FILE_SUFFIX = {KEY_FILE: ".pem", "CAT_APP_LOGO_FILE": ".png", "CAT_LOCALIZATION_STRINGS_FILE": ".strings"}
NUMBERS = {"CAT_SERVER_PORT": 65535, "CAT_SERVER_DC_ID": 9999, "CAT_APP_API_ID": 2147483647}
PATTERNS = {
    "CAT_SERVER_RSA_SHA256": r"[a-f0-9]{64}",
    "CAT_APP_NAME": r"[A-Za-z0-9][A-Za-z0-9 -]{0,31}",
    "CAT_APP_BUNDLE_ID": r"[A-Za-z][a-zA-Z0-9-]*(\.[a-zA-Z0-9-]+)+",
    "CAT_APP_TEAM_ID": r"[A-Z0-9]{10}",
    "CAT_APP_URL_SCHEME": r"[a-z][a-z0-9+.-]{1,40}",
    "CAT_APP_API_HASH": r"[a-fA-F0-9]{32}",
    "CAT_APP_APPSTORE_ID": r"[1-9][0-9]*",
    "CAT_DEFAULT_LANGUAGE": "fa",
    "CAT_DEFAULT_DIRECTION": "rtl",
}


def child_env():
    """Only the loader and signing wrapper consume CAT_* variables."""
    return {k: v for k, v in os.environ.items() if not k.startswith("CAT_")}


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def dotenv(path, *, example=False):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            require(stat.S_ISREG(info.st_mode) and info.st_size <= 65536,
                    "Expected a regular dotenv file up to 64 KiB")
            if not example:
                require(not info.st_mode & 0o077,
                        "Private dotenv permissions are too broad. Run chmod 600 on the file and retry.")
                resolved = path.resolve()
                if resolved.is_relative_to(ROOT):
                    check = subprocess.run(["git", "check-ignore", "-q", "--", str(resolved.relative_to(ROOT))],
                                           cwd=ROOT, env=child_env(), capture_output=True)
                    require(check.returncode == 0,
                            "Private dotenv must be untracked and ignored. Use .env, config/ or a path outside the repository.")
            lines = stream.read(65537)
            require(len(lines) <= 65536, "Dotenv file exceeds 64 KiB")
            lines = lines.decode("utf-8-sig").splitlines()
    except (OSError, UnicodeError):
        raise Error("Cannot read UTF-8 dotenv file") from None
    result = {}
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key = key.strip()
        require(sep and key in (*VARIABLES.values(), KEY_B64) and key not in result,
                f"Unknown, duplicate or malformed dotenv entry at line {number}")
        value = value.strip()
        if value.startswith(("'", '"')):
            match = re.fullmatch(r"""(['"])((?:\\.|(?!\1)[^\\])*)\1(?:\s+#.*)?""", value)
            require(match, f"Malformed {key} at line {number}")
            value = re.sub(r"\\([\\'\"])", r"\1", match[2])
        else:
            value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
            require(not any(c in value for c in "'\""), f"Malformed {key} at line {number}")
        require("\0" not in value, f"Malformed {key} at line {number}")
        result[key] = value
    return result


def validate_example():
    example = dotenv(EXAMPLE, example=True)
    expected = dict.fromkeys((*VARIABLES.values(), KEY_B64), "")
    expected.update(DEFAULTS)
    expected[KEY_FILE] = DEFAULT_PEM
    require(example == expected, "Unsafe or incomplete .env.example")
    return example


def typed(name, value):
    if not value:
        return None
    message = f"Invalid {name}"
    if name in NUMBERS:
        require(matches(value, r"[0-9]{1,10}") and 0 < int(value) <= NUMBERS[name], message)
        return int(value)
    if name == "CAT_SERVER_HOST":
        try:
            address = ipaddress.IPv4Address(value)
        except ValueError:
            raise Error(message) from None
        require(str(address) == value and not address.is_multicast and not address.is_unspecified, message)
    if name in PATTERNS:
        require(matches(value, PATTERNS[name]), message)
    if name in ("CAT_APP_NAME", "CAT_APP_BUNDLE_ID"):
        require(not any(part in value.lower() for part in ("telegram", "telegra", "telegraph")), message)
    if name == "CAT_APP_URL_SCHEME":
        require(value not in ("tg", "telegram", "ton", "tc", "tonsite", "http", "https"), message)
    return value


def validate_key(path, expected):
    with path.open("rb") as stream:
        raw = stream.read(8192)
    require(len(raw) < 8192 and matches(raw.decode("ascii", errors="replace"),
            r"-----BEGIN (RSA PUBLIC KEY|PUBLIC KEY)-----\r?\n[A-Za-z0-9+/=\r\n]+-----END \1-----\s*"),
            "Expected a single RSA public PEM")

    def openssl(*args):
        result = subprocess.run(["openssl", "rsa", "-pubin", *args], input=raw,
                                capture_output=True, env=child_env())
        require(result.returncode == 0, "Invalid RSA public key")
        return result.stdout

    der = openssl("-outform", "DER")
    require(hashlib.sha256(der).hexdigest() == expected, "RSA SPKI SHA-256 mismatch")
    require(b"2048 bit" in openssl("-text", "-noout"), "Expected a 2048-bit RSA key")
    return openssl("-RSAPublicKey_out").decode("ascii")


def private_file(path, payload):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(payload)


@contextmanager
def inputs(steps, env_file=None, *, strict=True, environ=None, asset_root=ROOT, mode="development"):
    """Resolve only requested fields and keep a staged PEM alive through patch application."""
    process = os.environ if environ is None else environ
    values = DEFAULTS.copy()
    if env_file is not None:
        values.update(validate_example() if env_file.absolute() == EXAMPLE else dotenv(env_file))
    elif process.get("GITHUB_ACTIONS") != "true" and ((ROOT / ".env").exists() or (ROOT / ".env").is_symlink()):
        values.update(dotenv(ROOT / ".env"))
    values.update({key: process[key] for key in (*VARIABLES.values(), KEY_B64) if key in process})
    fields = dict.fromkeys(item for step in steps for item in step["inputs"])
    if mode == "unsigned":
        fields.pop("app.team_id", None)
    if "app.api_id" in fields:
        fields["app.appstore_id"] = None
    product = {"server": {}, "app": {}, "localization": {}}
    assets, missing = {}, []
    with ExitStack() as stack:
        encoded = None
        for field in fields:
            require(field in VARIABLES, "Unknown manifest configuration input")
            group, key = field.split(".")
            name = VARIABLES[field]
            value = values.get(name)
            if name == KEY_FILE:
                encoded = values.get(KEY_B64)
                require(not (value and encoded), f"Choose either {KEY_FILE} or {KEY_B64}")
                if encoded:
                    require(len(encoded) <= 11000, f"Invalid {KEY_B64}")
                    try:
                        payload = base64.b64decode(encoded, validate=True)
                    except (ValueError, UnicodeError):
                        raise Error(f"Invalid {KEY_B64}") from None
                    if strict:
                        tmp = stack.enter_context(tempfile.TemporaryDirectory())
                        path = Path(tmp) / "public.pem"
                        private_file(path, payload)
                        assets[key] = path
                    product[group][key] = None
                    continue
                if name not in values:
                    value = DEFAULT_PEM
            product[group][key] = typed(name, value)
            if not value and field != "app.appstore_id":
                missing.append(name)
            elif value and name in FILE_SUFFIX:
                try:
                    path = safe_path(asset_root, value)
                    require(path.suffix == FILE_SUFFIX[name], "Invalid file type")
                except (Error, OSError, ValueError):
                    raise Error(f"Invalid {name}") from None
                if path.is_file():
                    assets[key] = path
                else:
                    missing.append(name)
        if strict:
            require(not missing, "Missing inputs: " + ", ".join(missing))
            if "rsa_public_key_file" in assets:
                try:
                    validate_key(assets["rsa_public_key_file"], product["server"]["rsa_sha256"])
                except (Error, OSError, subprocess.SubprocessError) as exc:
                    reason = str(exc) if isinstance(exc, Error) else "Cannot validate public key"
                    raise Error(f"{KEY_B64 if encoded else KEY_FILE} / CAT_SERVER_RSA_SHA256: {reason}") from None
        yield product, assets, missing


def identity(env_file=None, mode="development"):
    with inputs([{"inputs": IDENTITY}], env_file, mode=mode) as (product, _, _):
        return product["app"]


def public(data):
    # Only fixed, validated locale values are reportable.
    return {"localization": {key: value for key, value in (("default_language", "fa"),
                                                          ("default_direction", "rtl"))
                             if data["localization"].get(key) == value}}


def write_build_config(data, path, mode):
    app = data["app"]
    values = {key: app[key] for key in ("bundle_id", "api_id", "api_hash")}
    # Make.py requires a team_id field even when the app has no signing identity.
    values["team_id"] = "" if mode == "unsigned" else app["team_id"]
    values.update(app_specific_url_scheme=app["url_scheme"], is_internal_build=str(mode != "release").lower(),
                  is_appstore_build="false", appstore_id=app["appstore_id"] or "0",
                  premium_iap_product_id="", enable_siri=False, enable_icloud=False)
    private_file(path, json.dumps(values).encode())
