"""Use upstream build variables and register only the configured URL scheme."""

import hashlib

from cli.manifest import require

RULES_APPLE = "build-system/bazel-rules/rules_apple"
IOS_RULES = RULES_APPLE + "/apple/internal/ios_rules.bzl"


def apply(edits, config, assets):
    scheme = config["app"]["url_scheme"]
    path = "Telegram/BUILD"
    # Only Share has an explicit App Group entitlement upstream.
    for target in ("NotificationContentExtension", "WidgetExtension", "IntentsExtension",
                   "BroadcastUploadExtension", "NotificationServiceExtension"):
        anchor = f'    name = "{target}"'
        if target == "NotificationServiceExtension":
            anchor += " + notificationServiceExtensionVersion"
        edits.replace(path, anchor + ",", anchor + ',\n    entitlements = ":ShareExtensionEntitlements.entitlements",')
    edits.section(path, "                <string>telegram</string>\n            </array>\n        </dict>\n        <dict>",
                  "official_apple_pay_merchants = [",
                  f'''                <string>{scheme}</string>
            </array>
        </dict>
    </array>
    """.format(
        telegram_bundle_id = telegram_bundle_id,
    )
)

''')
    if edits.mode == "unsigned":
        unsigned_device(edits)


def unsigned_device(edits):
    """Prepare the main app for external signing in this isolated checkout only."""
    make = "build-system/Make/Make.py"
    # The managed configuration source supplies empty APS data and copies no profiles.
    # The device build does not forward generateProject's profile or extension flags.
    edits.replace(make, "    bazel_command_line.set_custom_target(arguments.target)", '''    if not arguments.xcodeManagedCodesigning:
        raise ValueError("Unsigned checkout requires the no-profile configuration source")
    bazel_command_line.set_disable_provisioning_profiles()
    bazel_command_line.common_build_args.extend([
        "--//Telegram:disableExtensions",
        "--features=disable_legacy_signing",
        "--define=apple.add_debugger_entitlement=false",
    ])
    bazel_command_line.set_custom_target(arguments.target)''')
    # rules_apple schedules the embedded profile partial even when bundle signing is off.
    # Restrict the exception to ios_application with an explicit unsigned feature and no profile.
    rules = edits.read(IOS_RULES)
    payload = rules.encode()
    blob = b"blob " + str(len(payload)).encode() + b"\0" + payload
    require(hashlib.sha1(blob).hexdigest() == "7d2f703c21b099a9399abb387a234e0cf213c2ee",
            "Unexpected pinned rules_apple ios_rules.bzl")
    start = rules.index("def _ios_application_impl(ctx):")
    app_rule = rules[start:rules.index("def _ios_app_clip_impl(ctx):", start)]
    guard = """    if platform_prerequisites.platform.is_device:
        processor_partials.append(
            partials.provisioning_profile_partial("""
    require(app_rule.count(guard) == 1, "Unexpected application profile partial")
    edits.replace(IOS_RULES, app_rule, app_rule.replace(guard, """    if (platform_prerequisites.platform.is_device and
        (provisioning_profile or "disable_legacy_signing" not in features)):
        processor_partials.append(
            partials.provisioning_profile_partial("""))

    build = "Telegram/BUILD"
    edits.section(build, 'ios_application(\n    name = "Telegram",', "    app_icons =",
                  '''ios_application(
    name = "Telegram",
    bundle_id = telegram_bundle_id,
    families = ["iphone", "ipad"],
    minimum_os_version = minimum_os_version,
    infoplists = [
        ":TelegramInfoPlist",
        ":BuildNumberInfoPlist",
        ":VersionInfoPlist",
        ":RequiredDeviceCapabilitiesPlist",
        ":UrlTypesInfoPlist",
    ],
''')
    edits.replace(build, '        <string>remote-notification</string>\n        <string>voip</string>\n', "")

    delegate = "submodules/TelegramUI/Sources/AppDelegate.swift"
    # The upstream upgrade routine prunes unknown directories. Confine it to Cat's own subtree.
    edits.replace(delegate, r'''        let baseAppBundleId = Bundle.main.bundleIdentifier!
        let appGroupName = "group.\(baseAppBundleId)"

        let configuration = URLSessionConfiguration.background(withIdentifier: identifier)
        configuration.sharedContainerIdentifier = appGroupName''',
                  '        let configuration = URLSessionConfiguration.background(withIdentifier: identifier)')
    edits.replace(delegate, "        let maybeAppGroupUrl = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: appGroupName)",
                  '''        let maybeAppGroupUrl: URL? = {
            let files = FileManager.default
            do {
                let support = try files.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                            appropriateFor: nil, create: true)
                let container = support.appendingPathComponent("Cat", isDirectory: true)
                try files.createDirectory(at: container, withIntermediateDirectories: true)
                return container
            } catch {
                return nil
            }
        }()''')
    edits.replace(delegate, '''        let pushRegistry = PKPushRegistry(queue: .main)
        if #available(iOS 9.0, *) {
            pushRegistry.desiredPushTypes = Set([.voIP])
        }
        self.pushRegistry = pushRegistry
        pushRegistry.delegate = self''', "")
    edits.replace(delegate, '''        if #available(iOS 12.0, *) {
            UIApplication.shared.registerForRemoteNotifications()
        }''', "")
    edits.section(delegate, "    func requestNotificationTokenInvalidation() {",
                  "    private func registerForNotifications(context:",
                  "    func requestNotificationTokenInvalidation() {}\n\n")
    edits.replace(delegate, r'''                                Logger.shared.log("App \(self.episodeId)", "register for notifications: invoke registerForRemoteNotifications")
                                UIApplication.shared.registerForRemoteNotifications()''', "")

    # Reuse the validated runtime access group for both passcode and biometric items.
    # privateAccessGroup resolves the re-signed app's seed and bundle ID, and checks the main role.
    edits.section("submodules/PasscodeCore/Sources/Passcode.swift",
                  "    public func sharedAccessGroup() throws -> String {",
                  "    func biometricKeychainService() throws -> String {",
                  '''    public func sharedAccessGroup() throws -> String {
        return try self.privateAccessGroup()
    }

''')
