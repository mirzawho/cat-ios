import json
import plistlib
import re
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path

from .config import digest
from .manifest import read_json, require, safe_path
from .workspace import command

EXTENSIONS = ("Share", "NotificationContent", "NotificationService", "Widget", "SiriIntents", "BroadcastUpload")
ARTIFACTS = ("Cat.ipa", "Cat.DSYMs.zip", "build.log", "patch-report.json")


def profile(path):
    result = subprocess.run(["security", "cms", "-D", "-i", str(path)], capture_output=True)
    require(result.returncode == 0, "Invalid provisioning profile")
    return plistlib.loads(result.stdout)


def check_profile(data, bundle, team, mode):
    from datetime import datetime

    entitlements = data["Entitlements"]
    require(entitlements["application-identifier"] == f"{team}.{bundle}" and
            entitlements["com.apple.developer.team-identifier"] == team,
            f"Profile identity mismatch: {bundle}")
    require(data["ExpirationDate"] > datetime.utcnow() and data.get("ProvisionedDevices"),
            f"Expected an unexpired registered-device profile: {bundle}")
    require(entitlements.get("get-task-allow", False) == (mode == "development"),
            f"Profile type mismatch: {bundle}")
    return entitlements


def check_profiles(signing, app, mode):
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
        require(key in profiles, f"Missing provisioning profile: {identifier}")
        entitlements = check_profile(profiles[key], identifier, team, mode)
        require(f"group.{bundle}" in entitlements.get("com.apple.security.application-groups", []),
                f"Missing App Group in {identifier}")
        if not suffix:
            require(entitlements.get("aps-environment") == ("development" if mode == "development" else "production"),
                    "Missing or incompatible APNs entitlement")


def inspect_ipa(path, info):
    app = info["configuration"]["app"]
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        for item in archive.infolist():
            require(not item.filename.startswith("/") and "\\" not in item.filename and
                    ".." not in item.filename.split("/") and
                    not stat.S_ISLNK(item.external_attr >> 16), "Unsafe IPA entry")
        require(len(names) == len(set(names)) and archive.testzip() is None, "Invalid IPA archive")
        roots = [name for name in names if re.fullmatch(r"Payload/[^/]+\.app/Info.plist", name)]
        require(len(roots) == 1, "Expected one application")
        root = roots[0].removesuffix("Info.plist")
        plist = plistlib.loads(archive.read(roots[0]))
        require(plist["CFBundleIdentifier"] == app["bundle_id"] and
                plist["CFBundleDisplayName"] == app["name"] and plist["CFBundleName"] == app["name"],
                "Application identity mismatch")
        require(plist["CFBundleShortVersionString"] == info["versions"]["app"] and
                plist["CFBundleVersion"] == str(info["build_number"]), "Application version mismatch")
        schemes = [s for item in plist["CFBundleURLTypes"] for s in item["CFBundleURLSchemes"]]
        require(schemes == [app["url_scheme"]], "Unexpected URL schemes")
        icons = plist["CFBundleIcons"]
        require(icons.get("CFBundlePrimaryIcon") and not icons.get("CFBundleAlternateIcons") and
                root + "Assets.car" in names, "Primary icon missing or unexpected alternate icons")
        if "localization" in info["patches"]:
            require(root + "fa.lproj/Localizable.strings" in names and
                    archive.getinfo(root + "fa.lproj/Localizable.strings").file_size > 0,
                    "Persian catalog missing")
        for name in names:
            if re.fullmatch(re.escape(root) + r"[^/]+\.lproj/InfoPlist.strings", name):
                localized = plistlib.loads(archive.read(name))
                require(all(localized.get(k, app["name"]) == app["name"]
                            for k in ("CFBundleDisplayName", "CFBundleName")),
                        f"Unexpected localized name: {name}")
        extensions = [name for name in names if re.fullmatch(re.escape(root) + r"PlugIns/[^/]+\.appex/Info.plist", name)]
        identifiers = [plistlib.loads(archive.read(n))["CFBundleIdentifier"] for n in extensions]
        require(sorted(identifiers) == sorted(app["bundle_id"] + "." + s for s in EXTENSIONS),
                "Unexpected extension identifiers")
    return root


def signature(path, root, info, expected_team=None):
    with tempfile.TemporaryDirectory() as directory:
        command(["ditto", "-x", "-k", str(path), directory])
        app = Path(directory) / root
        command(["codesign", "--verify", "--deep", "--strict", str(app)])
        team = expected_team
        for target in [app, *sorted((app / "PlugIns").glob("*.appex"))]:
            identifier = plistlib.loads((target / "Info.plist").read_bytes())["CFBundleIdentifier"]
            result = subprocess.run(["codesign", "-d", "--entitlements", "-", str(target)], capture_output=True)
            require(result.returncode == 0, "Cannot read signing entitlements")
            signed = plistlib.loads(result.stdout)
            current = signed["com.apple.developer.team-identifier"]
            if team is None:
                team = current
            require(current == team and signed["application-identifier"] == f"{team}.{identifier}",
                    "Signed team or application identifier mismatch")
            allowed = check_profile(profile(target / "embedded.mobileprovision"), identifier, team, info["mode"])
            group = "group." + info["configuration"]["app"]["bundle_id"]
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


def verify(folder, data, run_id):
    info = read_json(safe_path(folder, "build-info.json"))
    require(info["run_id"] == run_id and info["layer"] == data["layer"] and
            info["upstream"] == data["upstream"] and info["versions"] == data["versions"],
            "Run metadata mismatch")
    require(info["status"] == "verified" and info["signature_verified"], "Build did not pass verification")
    require(all(info[k] is True for k in ("source_prepared", "patches_applied", "compiled", "ipa_generated")),
            "Incomplete build milestones")
    require(info["patches"] == [s["id"] for s in data["steps"]] and
            info["mode"] in data["modes"], "Unexpected patch set or build mode")
    hashes = info["checksums"]
    require(set(hashes) <= set(ARTIFACTS) and set(hashes) >= {"Cat.ipa", "build.log", "patch-report.json"},
            "Incomplete artifact hashes")
    hashes = {**hashes, "build-info.json": digest(folder / "build-info.json")}
    expected = "".join(f"{h}  {n}\n" for n, h in hashes.items())
    require(safe_path(folder, "checksums.sha256").read_text() == expected, "Checksum manifest mismatch")
    for name, expected_hash in hashes.items():
        require(digest(safe_path(folder, name)) == expected_hash, f"Checksum mismatch: {name}")
    report = read_json(folder / "patch-report.json")
    require([entry["id"] for entry in report] == info["patches"] and
            all(entry["status"] == "applied" and entry["files"] for entry in report),
            "Incomplete patch report")
    path = folder / "Cat.ipa"
    root = inspect_ipa(path, info)
    signature(path, root, info)
    return info
