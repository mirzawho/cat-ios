import hashlib
import ipaddress
import json
import os
import subprocess

from .manifest import Error, ROOT, fields, matches, read_json, require, safe_path

CONFIG = ROOT / "config"
EXAMPLE = CONFIG / "config.example.json"
SCHEMA = {
    "server": ("host", "port", "dc_id", "rsa_public_key_file", "rsa_sha256"),
    "app": ("name", "bundle_id", "team_id", "api_id", "api_hash", "url_scheme",
            "appstore_id", "logo_file"),
    "localization": ("default_language", "default_direction", "strings_file"),
}


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def read(path):
    data = read_json(path)
    fields(data, SCHEMA, "config")
    for key, keys in SCHEMA.items():
        fields(data[key], keys, key)
    server, app, locale = (data[k] for k in SCHEMA)
    if server["host"] is not None:
        try:
            address = ipaddress.IPv4Address(server["host"])
        except ValueError as exc:
            raise Error("server.host must be a literal IPv4 address") from exc
        require(str(address) == server["host"] and not address.is_multicast and
                not address.is_unspecified, "Invalid server.host")
    for key, maximum in (("port", 65535), ("dc_id", 9999)):
        require(type(server[key]) is int and 0 < server[key] <= maximum, f"Invalid server.{key}")
    require(locale["default_language"] == "fa" and locale["default_direction"] == "rtl",
            "Expected fa and rtl")
    require(matches(app["name"], r"[A-Za-z0-9][A-Za-z0-9 -]{0,31}") and
            "telegram" not in app["name"].lower(), "Invalid Cat display name")
    checks = [
        (server, "rsa_sha256", r"[a-f0-9]{64}"),
        (app, "bundle_id", r"[A-Za-z][a-zA-Z0-9-]*(\.[a-zA-Z0-9-]+)+"),
        (app, "team_id", r"[A-Z0-9]{10}"),
        (app, "url_scheme", r"[a-z][a-z0-9+.-]{1,40}"),
        (app, "api_hash", r"[a-fA-F0-9]{32}"),
        (app, "appstore_id", r"[1-9][0-9]*"),
    ]
    for group, key, pattern in checks:
        require(group[key] is None or matches(group[key], pattern), f"Invalid {key}")
    require(app["api_id"] is None or (type(app["api_id"]) is int and
            0 < app["api_id"] <= 2147483647), "Invalid app.api_id")
    require(not any(x in (app["bundle_id"] or "").lower() for x in ("telegram", "telegra", "telegraph"))
            and app["url_scheme"] not in ("tg", "telegram", "ton", "tc", "tonsite", "http", "https"),
            "Reserved identity")
    for group, key, suffix in ((server, "rsa_public_key_file", ".pem"),
                               (app, "logo_file", ".png"), (locale, "strings_file", ".strings")):
        require(safe_path(path.parent, group[key]).suffix == suffix, f"Invalid {key}")
    return data


def public(data):
    return {key: {k: v for k, v in group.items() if k not in ("api_hash", "api_id", "team_id")}
            for key, group in data.items()}


def validate_key(path, expected):
    raw = path.read_bytes()
    require(len(raw) < 8192 and matches(raw.decode("ascii"),
            r"-----BEGIN (RSA PUBLIC KEY|PUBLIC KEY)-----\r?\n[A-Za-z0-9+/=\r\n]+-----END \1-----\s*"),
            "Expected a single RSA public PEM")
    result = subprocess.run(["openssl", "rsa", "-pubin", "-outform", "DER"],
                            input=raw, capture_output=True)
    require(result.returncode == 0, "Invalid RSA public key")
    der = result.stdout
    require(hashlib.sha256(der).hexdigest() == expected, "RSA SPKI SHA-256 mismatch")
    info = subprocess.run(["openssl", "rsa", "-pubin", "-text", "-noout"], input=raw, capture_output=True)
    require(info.returncode == 0 and b"2048 bit" in info.stdout, "Expected a 2048-bit RSA key")
    return subprocess.run(["openssl", "rsa", "-pubin", "-RSAPublicKey_out"],
                          input=raw, capture_output=True, check=True).stdout.decode("ascii")


def inputs(path, steps, strict=True):
    exists = path.is_file()
    data = read(path if exists else EXAMPLE)
    missing = [] if exists else ["config.json"]
    assets = {}
    for step in steps:
        for item in step["inputs"]:
            require(matches(item, r"[a-z_]+\.[a-z0-9_]+"), f"Invalid input for {step['id']}")
            group, key = item.split(".")
            require(key in SCHEMA.get(group, ()), f"Unknown config input {item}")
            value = data[group][key]
            if value is None:
                missing.append(item)
            elif key.endswith("_file"):
                asset = safe_path(path.parent, value)
                if not asset.is_file():
                    missing.append(value)
                else:
                    assets[key] = asset
    if strict:
        require(not missing, "Missing inputs: " + ", ".join(missing))
        validate_key(assets["rsa_public_key_file"], data["server"]["rsa_sha256"])
    return data, assets, missing


def write_build_config(data, path, mode):
    app = data["app"]
    values = {key: app[key] for key in ("bundle_id", "team_id", "api_id", "api_hash")}
    values.update(app_specific_url_scheme=app["url_scheme"], is_internal_build=str(mode == "development").lower(),
                  is_appstore_build="false", appstore_id=app["appstore_id"] or "0",
                  premium_iap_product_id="", enable_siri=False, enable_icloud=False)
    with path.open("x") as stream:
        os.chmod(path, 0o600)
        json.dump(values, stream)
