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


def check_backend(edits, mode):
    """Source assertions on the actual staged edits. No sockets or RPCs."""
    core = "submodules/TelegramCore/Sources/"
    mt = "submodules/MtProtoKit/Sources/"
    network = edits.read(core + "Network/Network.swift")
    manifest.require(all(s in network for s in (
        "let seeds = [false, true].map { media in", 'ip: "192.0.2.1", port: 30001, preferForMedia: media',
        "for logicalId in 1...5", "setSeedAddressSetForDatacenterWithId(logicalId, seedAddressSet: addresses)",
        "useTempAuthKeys: Bool = true", "MtProtoKitEngine(context: context)", "engineFactory: nil"))
        and not any(s in network for s in ("MTBackupAddressSignals.fetchBackupIps", "getCdnConfig()",
                                          "setExternalRecaptchaRequestVerification", "cloudDataContext.get(",
                                          "NetworkRegisterLoggingFunction()", "initialActiveServer")),
        "Unexpected network setup")
    account = edits.read(core + "Account/Account.swift")
    manifest.require("let initialDatacenterId: Int = 2" in account and
                     "let datacenterIds = [network.datacenterId]" in account and
                     "managedNetworkTelemetryReports(" not in account and "help.saveAppLog(" not in account,
                     "Unexpected account routing or logging")
    tcp = edits.read(mt + "MTTcpConnection.m")
    guard = '''_catRouteAllowed = datacenterId >= 1 && datacenterId <= 5 && [scheme.address.ip isEqualToString:@"192.0.2.1"]
            && scheme.address.port == 30001 && scheme.address.secret == nil && !scheme.address.cdn
            && !scheme.address.preferForProxy && context.apiEnvironment.socksProxySettings == nil
            && context.apiEnvironment.datacenterAddressOverrides[@(datacenterId)] == nil;'''
    manifest.require(guard in tcp and tcp.index("if (!_catRouteAllowed)") < tcp.index("injected = _makeTcpConnectionInterface")
                     and "[self closeAndNotifyWithError:true];\n                return;" in
                     tcp.split("if (!_catRouteAllowed)")[1].split("injected = _makeTcpConnectionInterface")[0],
                     "Missing pre-socket route guard")
    context = edits.read(mt + "MTContext.m")
    resolver = context.split("- (MTDatacenterAddressSet *)addressSetForDatacenterWithId:")[1].split(
        "- (MTTransportScheme * _Nullable)choose")[0]
    manifest.require("result = _datacenterSeedAddressSetById[@(datacenterId)]" in resolver and
                     "_datacenterAddressSetById" not in resolver and
                     "overrideAddress = _apiEnvironment.datacenterAddressOverrides" not in context and
                     "if (_cdn || _datacenterId < 1 || _datacenterId > 5)" in edits.read(mt + "MTProto.m") and
                     "return @[@80, @5222]" not in edits.read(mt + "MTDiscoverConnectionSignals.m"),
                     "Cached, overridden, CDN or alternate routes remain")
    settings = edits.read(core + "State/ManagedConfigurationUpdates.swift")
    serialization = edits.read(manifest.SERIALIZATION)
    manifest.require("updateAddressSetForDatacenter" not in settings and "dcOptionData" not in serialization
                     and "LinksConfiguration(autologinToken: nil)" in settings
                     and "(1...5).contains(webfileDcId)" in settings, "Untrusted server configuration")
    auth = edits.read(mt + "MTDatacenterAuthMessageService.m")
    manifest.require('initWithPublicKey:@"TEST"' in auth and
                     "selectPublicKey(_encryptionProvider, resPqMessage.serverPublicKeyFingerprints, _publicKeys)" in auth
                     and "if ([nFingerprint unsignedLongLongValue] == [keyFingerprints[i] unsignedLongLongValue])" in auth,
                     "Unexpected RSA selection")
    login = edits.read(core + "Authorization.swift")
    manifest.require("NSUbiquitousKeyValueStore" not in login and "T_SLTokens" not in login and
                     all(s in login for s in ("transaction.getStoredLoginTokens()", "transaction.setStoredLoginTokens(tokens)",
                                               "(1...5).contains(updatedMasterDatacenterId)", "auth.signIn(",
                                               "auth.signUp(", "account.getPassword()")) and
                     "auth.checkPassword(" in account, "Login or local token handling changed")
    delegate = edits.read("submodules/TelegramUI/Sources/AppDelegate.swift")
    request = edits.read(mt + "MTRequestMessageService.m")
    manifest.require("RECAPTCHA_CHECK_" not in request and
                     not any(s in delegate for s in ("Recaptcha.fetchClient(", "ReflectorBenchmark(",
                                                      "self.maybeCheckForUpdates()", "self.addBackgroundUploadTask(",
                                                      "setupCrashReportPrompt(", "CrashReportCollector.shared.start()",
                                                      "test_loginAndDeleteAccount(", "parseProxyUrl(")) and
                     "MTHttpRequestOperation" not in edits.read(core + "Network/FetchHttpResource.swift") and
                     "autologin_token" not in edits.read("submodules/UrlHandling/Sources/UrlHandling.swift") and
                     "authorizationController.performRequests()" not in
                     edits.read("submodules/AuthorizationUI/Sources/AuthorizationSequenceController.swift"),
                     "External authentication or direct network path remains")
    log = edits.read(core + "Utils/Log.swift")
    resolved = edits.read("submodules/TelegramUI/Sources/OpenResolvedUrl.swift")
    manifest.require("logToConsole: Bool { get { false }" in log and "logToFile: Bool { get { false }" in log
                     and "guard self.logToFile else { return }" in log
                     and "requestMessageActionUrlAuth?(" not in resolved
                     and "case .oauth:\n            return" in resolved, "Unexpected logging or external URL authorization")
    if mode == "unsigned":
        manifest.require("authTokens.isEmpty ? 0 : (1 << 6)" in login and
                         "logoutTokens: logoutTokens, token: nil, appSandbox: nil" in login and
                         "auth.requestFirebaseSms(" not in login and "allowMissedCall" not in login and
                         "APNS_VERIFY_CHECK_" not in request and "setExternalRequestVerification(" not in network and
                         "auth.importLoginToken(" not in edits.read(core + "TelegramEngine/Auth/AuthTransfer.swift") and
                         "self.loadAndPresentPasskey(" not in
                         edits.read("submodules/AuthorizationUI/Sources/AuthorizationSequencePhoneEntryController.swift"),
                         "Unsigned login advertises unsupported capabilities")
    else:
        manifest.require("APNS_VERIFY_CHECK_" in request and "setExternalRequestVerification(" in network,
                         "Signed APNs path changed")


def check_protocol(source):
    # Pin the complete wire declarations, including the fields that differ on Android.
    schema = (source / "submodules/TelegramApi/swift_scheme.tl").read_text().splitlines()
    for declaration in (
        "auth.signUp#aac7b717 flags:# no_joined_notifications:flags.0?true phone_number:string phone_code_hash:string first_name:string last_name:string = auth.Authorization;",
        "updates.getDifference#19c2f763 flags:# pts:int pts_limit:flags.1?int pts_total_limit:flags.0?int date:int qts:int qts_limit:flags.2?int = updates.Difference;",
        "auth.sendCode#a677244f phone_number:string api_id:int api_hash:string settings:CodeSettings = auth.SentCode;",
        "auth.signIn#8d52a951 flags:# phone_number:string phone_code_hash:string phone_code:flags.0?string email_verification:flags.1?EmailVerification = auth.Authorization;",
        "auth.checkPassword#d18b4d16 password:InputCheckPasswordSRP = auth.Authorization;",
        "auth.sentCode#5e002502 flags:# type:auth.SentCodeType phone_code_hash:string next_type:flags.1?auth.CodeType timeout:flags.2?int = auth.SentCode;",
    ):
        manifest.require(declaration in schema, "Wire declaration changed for " + declaration.split("#")[0])
    policy = (source / "submodules/TelegramCore/Sources/State/Sync/DifferencePolicy.swift").read_text()
    manifest.require("ptsTotalLimit != nil ? (1 << 0) : 0" in policy and
                     "ptsLimit: nil, ptsTotalLimit: ptsTotalLimit" in policy and "qtsLimit: nil" in policy,
                     "Difference request fields changed")
    mt = source / "submodules/MtProtoKit/Sources"
    for path, ids in (
        ("MTDatacenterAuthMessageService.m", ("be7e8ef1", "d712e4be", "f5045f1f", "a9f55f95", "56fddf88")),
        ("MTInternalMessageParser.m", ("05162463", "d0e8075c", "3bcbf734")),
        ("MTBindKeyMessageService.m", ("cdd42a05",)),
        ("MTRequestMessageService.m", ("da9b0d0d", "c1cd5ea9")),
    ):
        wire = (mt / path).read_text()
        manifest.require(all("0x" + value in wire for value in ids), f"{path}: transport constructor changed")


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
    check_backend(edits, mode)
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
                         "registerForRemoteNotifications()" in edits.read("submodules/TelegramUI/Sources/AppDelegate.swift")
                         and "forSecurityApplicationGroupIdentifier:" in edits.read("submodules/TelegramUI/Sources/AppDelegate.swift"),
                         "Signed plan contains unsigned-only edits")
    print(f"Layer {data['layer']}: {len(data['blobs'])} pins, {mode} checked {','.join(ids)}")
    return edits


def check_plans(source, data):
    check_blobs(source, data)
    check_protocol(source)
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
