"""Check public Git blobs and in-memory edits without credentials or a build."""

import hashlib
import runpy
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock, patch

from cli import config, manifest, patches, strings, workspace


def check_blobs(source, data):
    for file, digest in data["blobs"].items():
        payload = (source / file).read_bytes()
        blob = b"blob " + str(len(payload)).encode() + b"\0" + payload
        manifest.require(hashlib.sha1(blob).hexdigest() == digest, f"{file}: unexpected upstream blob")
    workspace.verify_layer(source, data["layer"])
    manifest.require(manifest.read_json(source / "versions.json") == data["versions"], "Version drift")


def check_edits(source, data, steps, mode="development"):
    env = {"CAT_SERVER_HOST": "192.0.2.1", "CAT_SERVER_PORT": "30001",
           "CAT_SERVER_DC_ID": "2", "CAT_APP_URL_SCHEME": "cat-test"}
    with config.inputs(steps, config.EXAMPLE, strict=False, environ=env, mode=mode) as (product, _, _):
        pass
    catalog = source / strings.ENGLISH
    english = strings.parse(catalog, upstream=True)
    manifest.require(strings.ONBOARDING <= english.keys(), "Onboarding keys changed")
    edits = patches.Edits(source, mode)
    # Only test edit anchors. No product credentials, synthesized resources or source writes.
    with patch("cli.config.validate_key", return_value="TEST"), patch("cli.strings.validate"), \
            patch("cli.strings.parse", return_value={"Tour.Title1": "Cat"}), \
            patch("subprocess.run", return_value=Mock(returncode=0, stdout="format: png\npixelWidth: 1024\npixelHeight: 1024\nhasAlpha: no")):
        for step in steps:
            script = manifest.LAYERS / str(data["layer"]) / step["script"]
            runpy.run_path(str(script))["apply"](edits, product,
                                                 {"strings_file": catalog, "logo_file": Mock(read_bytes=lambda: b""),
                                                  "rsa_public_key_file": None})
    build = edits.read("Telegram/BUILD")
    ids = [step["id"] for step in steps]
    manifest.require("cat-test" in build and "alternate_icons = []" in build and
                     build.count('entitlements = ":ShareExtensionEntitlements.entitlements"') == 6,
                     "Identity or icon edits incomplete")
    manifest.require(("Telegram-iOS/fa.lproj/Localizable.strings" in build) == ("localization" in ids),
                     "Unexpected catalog selection")
    for name in ("DefaultPresentationStrings.swift", "AuthorizationSequenceSplashController.swift",
                 "AuthorizationSequencePhoneEntryControllerNode.swift", "ChatTextInputPanelNode.swift"):
        expected = "rtl" if name in ("AuthorizationSequencePhoneEntryControllerNode.swift",
                                     "ChatTextInputPanelNode.swift") else "localization"
        manifest.require(any(path.endswith(name) for path in edits.files) == (expected in ids),
                         f"Unexpected edit to {name}")
    network = edits.read("submodules/TelegramCore/Sources/Network/Network.swift")
    manifest.require('ip: "192.0.2.1", port: 30001' in network and "MtProtoKitEngine(context: context)" in network
                     and "MTBackupAddressSignals.fetchBackupIps" not in network, "Unexpected network setup")
    auth = edits.read("submodules/MtProtoKit/Sources/MTDatacenterAuthMessageService.m")
    manifest.require('initWithPublicKey:@"TEST"' in auth and "serverPublicKeyFingerprints" in auth,
                     "Unexpected RSA selection")
    manifest.require("_catRouteAllowed" in edits.read("submodules/MtProtoKit/Sources/MTTcpConnection.m"),
                     "Missing route guard")
    manifest.require('"image-name": "Cat.png"' in edits.read("Telegram/Telegram-iOS/Telegram.icon/icon.json"),
                     "Unexpected Icon Composer artwork")
    manifest.require("return 233" in edits.read(manifest.SERIALIZATION), "Unexpected layer declaration")
    if mode == "unsigned":
        make = edits.read("build-system/Make/Make.py")
        compile(make, "Make.py", "exec")
        manifest.require(all(flag in make for flag in ("--//Telegram:disableExtensions",
                         "--features=disable_legacy_signing", "set_disable_provisioning_profiles()")),
                         "Missing unsigned device arguments")
        rules = edits.read("build-system/bazel-rules/rules_apple/apple/internal/ios_rules.bzl")
        manifest.require(rules.count('provisioning_profile or "disable_legacy_signing" not in features') == 1,
                         "Expected a single unsigned application profile exception")
        manifest.require(build.count('entitlements = ":TelegramEntitlements.entitlements"') == 2
                         and "<string>remote-notification</string>" not in build, "Unexpected app capabilities")
        delegate = edits.read("submodules/TelegramUI/Sources/AppDelegate.swift")
        manifest.require("forSecurityApplicationGroupIdentifier:" not in delegate
                         and "sharedContainerIdentifier =" not in delegate
                         and "registerForRemoteNotifications()" not in delegate
                         and 'support.appendingPathComponent("Cat", isDirectory: true)' in delegate,
                         "Unexpected unsigned app storage or push configuration")
        passcode = edits.read("submodules/PasscodeCore/Sources/Passcode.swift")
        manifest.require("return try self.privateAccessGroup()" in passcode and
                         'group.hasSuffix("." + configuration.appGroupIdentifier' in passcode,
                         "Expected validated app-private Keychain scope")
    else:
        manifest.require("build-system/Make/Make.py" not in edits.files and
                         "submodules/PasscodeCore/Sources/Passcode.swift" not in edits.files and
                         "submodules/TelegramUI/Sources/AppDelegate.swift" not in edits.files,
                         "Signed plan contains unsigned-only edits")
    print(f"Layer {data['layer']}: {len(data['blobs'])} pins, {mode} checked {','.join(ids)}")
    return edits


def check_plans(source, data):
    check_blobs(source, data)
    check_edits(source, data, manifest.device_plan(data))
    full = ",".join(step["id"] for step in data["steps"])
    check_edits(source, data, manifest.device_plan(data, full))
    if "unsigned" in data["modes"]:
        check_edits(source, data, manifest.device_plan(data, mode="unsigned"), "unsigned")


def fetch_blob(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=20) as result:
                return result.read(4_000_000)
        except urllib.error.HTTPError as exc:
            if exc.code != 503 or attempt == 2:
                raise
            time.sleep(2 ** attempt)


def main():
    if len(sys.argv) == 2:
        source = Path(sys.argv[1]).resolve()
        data = manifest.load(233)
        check_plans(source, data)
        return
    for data in manifest.discover():
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder).resolve()
            base = f"https://raw.githubusercontent.com/TelegramMessenger/Telegram-iOS/{data['upstream']['commit']}/"
            files = {file: base + file for file in data["blobs"]}
            if "unsigned" in data["modes"]:
                # The parent Gitlink pins this nested repository. Its files have their own raw URLs.
                relative = "apple/internal/ios_rules.bzl"
                files["build-system/bazel-rules/rules_apple/" + relative] = (
                    "https://raw.githubusercontent.com/ali-fareed/rules_apple/"
                    "485016eb5b0948cc17307064e7977a6d68e94046/" + relative)
            for file, url in files.items():
                path = manifest.safe_path(source, file)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(fetch_blob(url))
            check_plans(source, data)


if __name__ == "__main__":
    main()
