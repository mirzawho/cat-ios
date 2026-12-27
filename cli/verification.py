import hashlib
import json
import plistlib
import re
import stat
import struct
import subprocess
import tempfile
import zipfile
from pathlib import Path

from .config import child_env, digest
from . import manifest
from .manifest import matches, read_json, require, safe_path
from .workspace import command

EXTENSIONS = ("Share", "NotificationContent", "NotificationService", "Widget", "SiriIntents", "BroadcastUpload")
ARTIFACTS = ("Cat.ipa", "Cat.DSYMs.zip", "build.log", "patch-report.json")


def profile(path):
    result = subprocess.run(["security", "cms", "-D", "-i", str(path)], capture_output=True, env=child_env())
    require(result.returncode == 0, "Invalid provisioning profile")
    return plistlib.loads(result.stdout)


def check_profile(data, bundle, team, mode):
    from datetime import datetime, timezone

    entitlements = data["Entitlements"]
    require(entitlements["application-identifier"] == f"{team}.{bundle}" and
            entitlements["com.apple.developer.team-identifier"] == team,
            "Profile identity mismatch")
    require(data["ExpirationDate"] > datetime.now(timezone.utc).replace(tzinfo=None) and data.get("ProvisionedDevices"),
            "Expected an unexpired registered-device profile")
    require(entitlements.get("get-task-allow", False) == (mode == "development"),
            "Profile type mismatch")
    return entitlements


def signing_identities():
    output = command(["security", "find-identity", "-v", "-p", "codesigning"])
    return set(re.findall(r"(?m)^\s*\d+\) ([A-Fa-f0-9]{40})\s", output.upper()))


def check_profiles(signing, app, mode):
    require(mode in manifest.SIGNED_MODES, "Expected a signed mode")
    require((signing / "profiles").is_dir(), "Missing signing profiles directory")
    identities = set(signing_identities())
    require(identities, "No valid code-signing identities in the active keychains")
    devices = None
    profiles = {}
    for path in (signing / "profiles").glob("*.mobileprovision"):
        data = profile(path)
        identity = data["Entitlements"]["application-identifier"]
        require(identity not in profiles, "Duplicate provisioning profiles")
        profiles[identity] = data
    bundle, team = app["bundle_id"], app["team_id"]
    for suffix in ("", *("." + name for name in EXTENSIONS)):
        identifier = bundle + suffix
        key = f"{team}.{identifier}"
        require(key in profiles, f"Missing provisioning profile for {suffix or 'main app'}")
        entitlements = check_profile(profiles[key], identifier, team, mode)
        certificates = {hashlib.sha1(cert).hexdigest().upper() for cert in profiles[key]["DeveloperCertificates"]}
        identities &= certificates
        require(identities, "No common signing identity across provisioning profiles")
        registered = set(profiles[key]["ProvisionedDevices"])
        devices = registered if devices is None else devices & registered
        require(devices, "No common registered device across provisioning profiles")
        require(f"group.{bundle}" in entitlements.get("com.apple.security.application-groups", []),
                f"Missing App Group in {suffix or 'main app'}")
        if not suffix:
            require(entitlements.get("aps-environment") == ("development" if mode == "development" else "production"),
                    "Missing or incompatible APNs entitlement")


def check_executable(archive, directory, plist):
    name = plist.get("CFBundleExecutable")
    require(matches(name, r"[A-Za-z0-9_.-]+") and name not in (".", ".."), "Invalid executable name")
    require(plist.get("CFBundleSupportedPlatforms") == ["iPhoneOS"], "Expected an iOS device bundle")
    entry = directory + name
    require(entry in archive.namelist(), "Missing bundle executable")
    with archive.open(entry) as stream:
        header = stream.read(16)
    # The pinned debug_arm64 and release_arm64 targets emit thin 64-bit Mach-O executables.
    require(len(header) == 16, "Truncated bundle executable")
    magic, cpu, _, kind = struct.unpack("<IIII", header)
    require((magic, cpu, kind) == (0xfeedfacf, 0x0100000c, 2), "Expected an ARM64 Mach-O executable")


def inspect_ipa(path, info, app):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for item in archive.infolist():
            require(not item.filename.startswith("/") and "\\" not in item.filename and
                    ".." not in item.filename.split("/") and
                    not stat.S_ISLNK(item.external_attr >> 16), "Unsafe IPA entry")
        if info["mode"] == "unsigned":
            # A linker may emit an ad-hoc Mach-O seal. Reject provisioned or signed bundles.
            require(not any(part in ("PlugIns", "Watch", "_CodeSignature", "CodeResources") or
                            part.endswith((".appex", ".mobileprovision", ".provisionprofile"))
                            for name in names for part in name.split("/")),
                    "Unsigned package must contain only the app and no provisioning or bundle signature")
        require(len(names) == len(set(names)) and archive.testzip() is None, "Invalid IPA archive")
        roots = [name for name in names if re.fullmatch(r"Payload/[^/]+\.app/Info.plist", name)]
        require(len(roots) == 1, "Expected one application")
        root = roots[0].removesuffix("Info.plist")
        plist = plistlib.loads(archive.read(roots[0]))
        check_executable(archive, root, plist)
        require(plist["CFBundleIdentifier"] == app["bundle_id"] and
                plist["CFBundleDisplayName"] == app["name"] and plist["CFBundleName"] == app["name"],
                "Application identity mismatch")
        require(plist["CFBundleShortVersionString"] == info["versions"]["app"] and
                plist["CFBundleVersion"] == str(info["build_number"]), "Application version mismatch")
        schemes = [s for item in plist["CFBundleURLTypes"] for s in item["CFBundleURLSchemes"]]
        require(schemes == [app["url_scheme"]], "Unexpected URL schemes")
        icons = plist["CFBundleIcons"]
        require(icons.get("CFBundlePrimaryIcon", {}).get("CFBundleIconName") == "Telegram"
                and not icons.get("CFBundleAlternateIcons") and root + "Assets.car" in names
                and archive.getinfo(root + "Assets.car").file_size > 0,
                "Primary icon missing or unexpected alternate icons")
        if "localization" in info["patches"]:
            require(root + "fa.lproj/Localizable.strings" in names and
                    archive.getinfo(root + "fa.lproj/Localizable.strings").file_size > 0,
                    "Persian catalog missing")
        for name in names:
            if re.fullmatch(re.escape(root) + r"[^/]+\.lproj/InfoPlist.strings", name):
                localized = plistlib.loads(archive.read(name))
                require(all(localized.get(k, app["name"]) == app["name"]
                            for k in ("CFBundleDisplayName", "CFBundleName")),
                        "Unexpected localized name")
        extensions = [name for name in names if re.fullmatch(re.escape(root) + r"PlugIns/[^/]+\.appex/Info.plist", name)]
        identifiers = []
        for name in extensions:
            extension = plistlib.loads(archive.read(name))
            check_executable(archive, name.removesuffix("Info.plist"), extension)
            identifiers.append(extension["CFBundleIdentifier"])
        expected = [] if info["mode"] == "unsigned" else [app["bundle_id"] + "." + s for s in EXTENSIONS]
        require(sorted(identifiers) == sorted(expected),
                "Unexpected extension identifiers")
    return root


def signature(path, root, info, app):
    require(info["mode"] in manifest.SIGNED_MODES, "Expected a signed mode")
    with tempfile.TemporaryDirectory() as directory:
        command(["ditto", "-x", "-k", str(path), directory])
        bundle = Path(directory) / root
        command(["codesign", "--verify", "--deep", "--strict", str(bundle)])
        team = app["team_id"]
        for target in [bundle, *sorted((bundle / "PlugIns").glob("*.appex"))]:
            identifier = plistlib.loads((target / "Info.plist").read_bytes())["CFBundleIdentifier"]
            result = subprocess.run(["codesign", "-d", "--entitlements", "-", str(target)],
                                    capture_output=True, env=child_env())
            require(result.returncode == 0, "Cannot read signing entitlements")
            signed = plistlib.loads(result.stdout)
            current = signed["com.apple.developer.team-identifier"]
            require(current == team and signed["application-identifier"] == f"{team}.{identifier}",
                    "Signed team or application identifier mismatch")
            allowed = check_profile(profile(target / "embedded.mobileprovision"), identifier, team, info["mode"])
            group = "group." + app["bundle_id"]
            require(signed.get("com.apple.security.application-groups") == [group] and
                    group in allowed.get("com.apple.security.application-groups", []), "Unexpected App Groups")
            require(signed.get("aps-environment") == allowed.get("aps-environment"), "APNs entitlement mismatch")
            require(signed.get("get-task-allow", False) == (info["mode"] == "development"),
                    "Signature mode mismatch")


def checksums(folder, info):
    files = [name for name in ARTIFACTS if (folder / name).is_file()]
    require(set(files) >= {"Cat.ipa", "build.log", "patch-report.json"}, "Missing artifact")
    info["checksums"] = {name: digest(folder / name) for name in files}
    (folder / "build-info.json").write_text(json.dumps(info, indent=2) + "\n")
    hashes = {**info["checksums"], "build-info.json": digest(folder / "build-info.json")}
    (folder / "checksums.sha256").write_text("".join(f"{h}  {n}\n" for n, h in hashes.items()))


def verify(folder, data, run_id, app, *, expected_mode=None):
    info = read_json(safe_path(folder, "build-info.json"))
    require(isinstance(info, dict) and {"run_id", "layer", "upstream", "versions", "status",
            "signature_verified", "stage", "exit_code", "source_prepared", "patches_applied", "compiled",
            "ipa_generated", "infrastructure_commit", "build_number", "patches", "mode", "input_hashes",
            "checksums"} <= info.keys(), "Incomplete build metadata")
    require(info["run_id"] == run_id and info["layer"] == data["layer"] and
            info["upstream"] == data["upstream"] and info["versions"] == data["versions"],
            "Run metadata mismatch")
    require(expected_mode is None or info["mode"] == expected_mode, "Build mode mismatch")
    unsigned = expected_mode == "unsigned"
    if unsigned:
        require(info["status"] == "package-verified" and info.get("package_verified") is True
                and info["signature_verified"] is False
                and all(info.get(k) is False for k in ("installation_verified", "connectivity_verified",
                                                       "smoke_tests_verified")),
                "Expected an unsigned package for external signing")
    else:
        require(info["mode"] in manifest.SIGNED_MODES and info["status"] == "verified"
                and info["signature_verified"] is True, "Expected a verified signed build")
    require(info["stage"] == "complete" and type(info["exit_code"]) is int and info["exit_code"] == 0,
            "Build did not pass verification")
    require(all(info[k] is True for k in ("source_prepared", "patches_applied", "compiled", "ipa_generated")),
            "Incomplete build milestones")
    require(type(info["layer"]) is int and matches(info["infrastructure_commit"], r"[0-9a-f]{40}")
            and type(info["build_number"]) is int and 1 <= info["build_number"] <= 9999
            and isinstance(info["patches"], list),
            "Invalid build metadata")
    steps = manifest.device_plan(data, info["patches"], info["mode"])
    require(info["input_hashes"] == {"manifest": digest(manifest.LAYERS / str(data["layer"]) / "cli.json")},
            "Manifest hash mismatch")
    hashes = info["checksums"]
    require(isinstance(hashes, dict) and set(hashes) <= set(ARTIFACTS)
            and set(hashes) >= {"Cat.ipa", "build.log", "patch-report.json"}
            and (info["mode"] != "release" or "Cat.DSYMs.zip" in hashes),
            "Incomplete artifact hashes")
    hashes = {**hashes, "build-info.json": digest(folder / "build-info.json")}
    expected = "".join(f"{h}  {n}\n" for n, h in hashes.items())
    require(safe_path(folder, "checksums.sha256").read_text() == expected, "Checksum manifest mismatch")
    for name, expected_hash in hashes.items():
        require(digest(safe_path(folder, name)) == expected_hash, f"Checksum mismatch: {name}")
    report = read_json(folder / "patch-report.json")
    require(isinstance(report, list) and len(report) == len(steps) and
            all(isinstance(entry, dict) and entry.get("id") == step["id"]
                and entry.get("status") == "applied" and isinstance(entry.get("files"), dict)
                and entry["files"] and all(matches(value, r"[0-9a-f]{64}") for value in entry["files"].values())
                and entry.get("script_sha256") == digest(manifest.LAYERS / str(data["layer"]) / step["script"])
                for entry, step in zip(report, steps)),
            "Incomplete patch report")
    path = folder / "Cat.ipa"
    root = inspect_ipa(path, info, app)
    if not unsigned:
        signature(path, root, info, app)
    return info
