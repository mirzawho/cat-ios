"""One physical Cat endpoint with the five logical DCs used by the Android client."""

import json

from cli.config import validate_key
from cli.manifest import require

CORE = "submodules/TelegramCore/Sources/"
MT = "submodules/MtProtoKit/Sources/"
AUTH_UI = "submodules/AuthorizationUI/Sources/"
APP = "submodules/TelegramUI/Sources/AppDelegate.swift"


def apply(edits, config, assets):
    server = config["server"]
    dc, ip, port = server["dc_id"], server["host"], server["port"]
    require(1 <= dc <= 5, "CAT_SERVER_DC_ID must be in 1...5 for layer 233")
    pem = validate_key(assets["rsa_public_key_file"], server["rsa_sha256"])
    account = CORE + "Account/Account.swift"
    edits.section(account, "            var datacenterIds: [Int] = [1, 2]",
                  "            for id in datacenterIds {", "            let datacenterIds = [network.datacenterId]\n")
    edits.section(account, "        self.network.didReceiveSoftAuthResetError =",
                  "        let networkStateQueue = Queue()", "")
    edits.section(account, "    private func postSmallLogIfNeeded() {", "    public func resetStateManagement()", "")
    edits.replace(account, """        if !supplementary {
            self.managedOperationsDisposable.add(managedNetworkTelemetryReports(postbox: postbox, network: network).start())
        }""", "")
    edits.replace(account, "            network.context.beginExplicitBackupAddressDiscovery()\n", "")
    edits.section(account, "                        #if DEBUG\n                        let initialDatacenterId: Int = 1",
                  "                        return initializedNetwork(accountId: id, arguments: networkArguments, supplementary: supplementary, datacenterId: initialDatacenterId,",
                  f"                        let initialDatacenterId: Int = {dc}\n")

    network = CORE + "Network/Network.swift"
    edits.section(network, "            if let effectiveActiveServer = proxySettings?.effectiveActiveServer {",
                  "            apiEnvironment = apiEnvironment.withUpdatedNetworkSettings", "")
    edits.replace(network, "            apiEnvironment.accessHostOverride = networkSettings?.backupHostOverride\n", "")
    edits.section(network, "            let initialActiveServer = proxySettings?.effectiveActiveServer",
                  "            context.keychain = keychain",
                  f'''            // MtProtoKit selects a separate temporary key for media-only schemes.
            let seeds = [false, true].map {{ media in
                MTDatacenterAddress(ip: "{ip}", port: {port}, preferForMedia: media, restrictToTcp: false, cdn: false, preferForProxy: false, secret: nil)
            }}
            let addresses = MTDatacenterAddressSet(addressList: seeds)
            for logicalId in 1...5 {{
                context.setSeedAddressSetForDatacenterWithId(logicalId, seedAddressSet: addresses)
            }}
''')
    # Keep the signed APNs callback only for signed builds. No cloud discovery or CAPTCHA provider.
    start = "            var wrappedAdditionalSource: MTSignal?"
    if edits.mode != "unsigned":
        apns = "                let externalRequestVerificationStream = arguments.externalRequestVerificationStream"
        edits.section(network, start, apns, "            if !supplementary {\n")
        start = "                let externalRecaptchaRequestVerification ="
    edits.section(network, start,
                  "            resolvedEngine.activate()",
                  ("" if edits.mode == "unsigned" else "            }\n") +
                  "            let resolvedEngine = MtProtoKitEngine(context: context)\n")
    edits.section(network, "        let networkHelper = NetworkHelper(requestPublicKeys:",
                  "        }, isContextNetworkAccessAllowed:",
                  "        let networkHelper = NetworkHelper(requestPublicKeys: { _ in\n            return .single(NSArray())\n")
    edits.section(network, "            let rustEngineDisabled = rustDisabledReason != nil",
                  "            let engine: NetworkEngine = telemetry.flatMap",
                  '''            let rustEngineDisabled = true
            let rustEngineWaitsForWebProxy = false
            let switchingEngine: SwitchingNetworkEngine? = nil
            let telemetry: NetworkTelemetry? = nil
''')
    edits.replace(network, "engineFactory: arguments.networkEngineFactory,", "engineFactory: nil,")
    edits.replace(network, "initialWebProxyActive: initialActiveServer?.isWebProxy == true",
                  "initialWebProxyActive: false")
    edits.section(network, "    func updateProxySettings(_ activeServer: ProxyServerSettings?) {",
                  "    deinit {\n        self.livenessMonitor?.stop()",
                  "    func updateProxySettings(_ activeServer: ProxyServerSettings?) {\n        // Cat accepts direct connections only.\n    }\n\n")
    edits.section(network, "    public func mergeBackupDatacenterAddress(datacenterId: Int32, host: String, port: Int32, secret: Data?) {",
                  "    public func getAuthKeyId()",
                  """    public func mergeBackupDatacenterAddress(datacenterId: Int32, host: String, port: Int32, secret: Data?) {
        // Ignore externally supplied backup routes.
    }

""")
    require("MTBackupAddressSignals.fetchBackupIps" not in edits.read(network), "Backup discovery remains")

    auth_ui = AUTH_UI + "AuthorizationSequenceController.swift"
    edits.section(auth_ui, "    static func presentEmailComposeController(",
                  "    private func animateIn() {",
                  '''    static func presentEmailComposeController(sharedContext: SharedAccountContext, address: String, subject: String, body: String, from controller: ViewController, presentationData: PresentationData) {
        // No approved Cat support mailbox. Never hand phone numbers to an external mail client.
        controller.present(textAlertController(sharedContext: sharedContext, title: nil, text: presentationData.strings.Login_UnknownError, actions: [TextAlertAction(type: .defaultAction, title: presentationData.strings.Common_OK, action: {})]), in: .window(.root))
    }

''')
    for address, count in (("recover@telegram.org", 3), ("sms@telegram.org", 1)):
        edits.replace(auth_ui, f'address: "{address}"', 'address: ""', count)
    edits.replace(auth_ui, "let updateUrl = strongSelf.presentationData.strings.InviteText_URL", "", 2)
    edits.replace(auth_ui, "let sharedContext = strongSelf.sharedContext\n                                        actions.append(TextAlertAction(type: .defaultAction, title: strongSelf.presentationData.strings.Common_OK, action: {\n                                            sharedContext.applicationBindings.openUrl(updateUrl)\n                                        }))",
                  "actions.append(TextAlertAction(type: .defaultAction, title: strongSelf.presentationData.strings.Common_OK, action: {}))")
    edits.replace(auth_ui, "let sharedContext = strongSelf.sharedContext\n                                    actions = [TextAlertAction(type: .defaultAction, title: strongSelf.presentationData.strings.Common_OK, action: {\n                                        sharedContext.applicationBindings.openUrl(updateUrl)\n                                    })]",
                  "actions = [TextAlertAction(type: .defaultAction, title: strongSelf.presentationData.strings.Common_OK, action: {})]")
    edits.section(auth_ui, "        controller.openFragment = { [weak self] url in",
                  "        controller.updateData(number: formatPhoneNumber(number), email: email,",
                  "        controller.openFragment = { _ in }\n")

    login(edits, auth_ui)
    isolate_app(edits)
    routes(edits, ip, port, pem)


def login(edits, auth_ui):
    auth = CORE + "Authorization.swift"
    # Keep local future tokens and the existing opt-out. Never merge iCloud tokens.
    edits.section(auth, "        var cloudValue: [Data] = []", "        tokens.insert(token, at: 0)", "")
    edits.section(auth, "        NSUbiquitousKeyValueStore.default.set(", "        transaction.setStoredLoginTokens(tokens)", "")
    edits.section(auth, "    var cloudValue: [Data] = []", "    return accountManager.transaction { transaction -> [Data] in", "")
    edits.section(auth, "        for data in cloudValue {", "        if disableAuthTokens {", "")
    edits.section(auth, '                    let range = error.errorDescription.range(of: "MIGRATE_")!',
                  "                    let updatedAccount = account.changedMasterDatacenterId(",
                  '''                    guard let range = error.errorDescription.range(of: "MIGRATE_"),
                          let updatedMasterDatacenterId = Int32(error.errorDescription[range.upperBound...]),
                          (1...5).contains(updatedMasterDatacenterId) else {
                        return .fail(error)
                    }
''')
    edits.replace(auth_ui, "        self.openUrl = openUrl", "        self.openUrl = { _ in }")
    edits.section(auth_ui, "                                        actions.append(TextAlertAction(type: .genericAction, title: strongSelf.presentationData.strings.ChatSettings_ConnectionType_UseProxy",
                  "                                }\n                                (controller.navigationController as? NavigationController)?.presentOverlay(controller: textAlertController(sharedContext: strongSelf.sharedContext, title: nil, text: text, actions: actions)", "")
    # The phone number must never become an Apple ID request's user hint.
    for setup, end in (("false", "        controller.openFragment ="), ("true", "        controller.updateData(appleSignInAllowed:")):
        start = ("        controller.signInWithApple = { [weak self] in\n"
                 "            guard let strongSelf = self else {\n                return\n            }\n"
                 "            \n            strongSelf.signInWithAppleSetup = ")
        edits.section(auth_ui, start + setup, end, "        controller.signInWithApple = nil\n")
    edits.replace(auth_ui, "controller.updateData(appleSignInAllowed: appleSignInAllowed)",
                  "controller.updateData(appleSignInAllowed: false)")
    if edits.mode != "unsigned":
        return
    edits.section(auth, "enum SendFirebaseAuthorizationCodeError {", "public func sendAuthorizationCode(", "")
    edits.section(auth, "        var flags: Int32 = 0\n        flags |= 1 << 5 //allowMissedCall",
                  "        let sendCode = Api.functions.auth.sendCode(",
                  """        // Android advertises only the local logout-token vector, when present.
        let flags: Int32 = authTokens.isEmpty ? 0 : (1 << 6)
        let logoutTokens = authTokens.isEmpty ? nil : authTokens.map { Buffer(data: $0) }
""")
    edits.replace(auth, "logoutTokens: authTokens.map { Buffer(data: $0) }, token: token, appSandbox: appSandbox",
                  "logoutTokens: logoutTokens, token: nil, appSandbox: nil")
    edits.section(auth, "enum ResendAuthorizationCodeReason:", "public func resendAuthorizationCode(", "")
    # No Firebase SMS or timeout-triggered resend. Keep user-initiated resend intact.
    for indent, variable, end in ((24, "type", "var previousCodeEntry: UnauthorizedAccountStateContents?"),
                                  (36, "newType", "transaction.setState(UnauthorizedAccountState(isTestingEnvironment: account.testingEnvironment, masterDatacenterId: account.masterDatacenterId, contents: .confirmationCodeEntry(number: number, type: parsedType,")):
        pad = "\n" + " " * indent
        edits.section(auth, pad + "if case let .sentCodeTypeFirebaseSms(", pad + end,
                      f"{pad}if case .sentCodeTypeFirebaseSms = {variable} {{{pad}    return .fail(.generic(info: nil)){pad}}}")
    phone = AUTH_UI + "AuthorizationSequencePhoneEntryController.swift"
    edits.section(phone, "        self.controllerNode.retryPasskey = {", "        if let (code, name, number) = self.currentData", "")
    edits.replace(phone, "        self.loadAndPresentPasskey(force: false)\n", "")
    # The hidden QR login gesture otherwise exports a token and imports it after a DC migration.
    transfer = CORE + "TelegramEngine/Auth/AuthTransfer.swift"
    edits.section(transfer, "    return account.network.request(Api.functions.auth.exportLoginToken(",
                  "public enum ApproveAuthTransferTokenError", "    return .fail(.generic)\n}\n\n")


def isolate_app(edits):
    request = MT + "MTRequestMessageService.m"
    # Propagate the original RPC error. Do not fetch a token or retry with a timeout placeholder.
    challenge = "APNS_VERIFY_CHECK_" if edits.mode == "unsigned" else "RECAPTCHA_CHECK_"
    edits.section(request, '                        } else if (rpcError.errorCode == 403 && [rpcError.errorDescription rangeOfString:@"' + challenge,
                  "                        } else if (rpcError.errorCode == 406) {", "")
    edits.section(APP, "            externalRecaptchaRequestVerification: { method, siteKey in",
                  "            autolockDeadine: autolockDeadine,",
                  "            externalRecaptchaRequestVerification: { _, _ in .single(nil) },\n")
    edits.replace(APP, "        CrashReportCollector.shared.start()\n", "")
    edits.section(APP, "                    self.crashReportPromptDisposable.set(setupCrashReportPrompt(",
                  "                }))\n            } else {\n                self.mainWindow.viewController = nil", "")
    edits.replace(APP, "        self.maybeCheckForUpdates()\n", "", 2)
    edits.section(APP, "        if isUITest,\n           let deleteIdx =", "        let pushRegistry = PKPushRegistry(", "")
    # Internal builds otherwise start a direct reflector benchmark after login.
    edits.section(APP, "        let reflectorBenchmarkDisposable = MetaDisposable()",
                  "        return true\n    }\n    \n    func application(_ application: UIApplication, configurationForConnecting", "")
    edits.section(APP, "            } else if let authContext = authContext {\n                if let proxyData =",
                  "            }\n        })\n    }\n    \n    @discardableResult func handleUserActivity", "")
    edits.section(APP, "    func uploadInBackround(postbox: Postbox, resource: MediaResource)",
                  "    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError",
                  """    func uploadInBackround(postbox: Postbox, resource: MediaResource) -> Signal<String?, NoError> {
        return .single(nil)
    }

""")
    http = CORE + "Network/FetchHttpResource.swift"
    edits.section(http, "    var urlString: String? = url", "\n}\n", "    return .fail(.generic)")
    links = "submodules/UrlHandling/Sources/UrlHandling.swift"
    edits.section(links, "            if let urlValue = URL(string: url), let host = urlValue.host?.lowercased() {\n                if urlHandlingConfiguration.domains.contains(host)",
                  "            if isTelegramWebShortLink(url) {", "")
    edits.section(links, "        |> mapToSignal { appConfiguration, linksConfiguration -> Signal<ResolveUrlResult, NoError> in",
                  '            var url = url\n            if !url.contains("://")', "        |> mapToSignal { _, _ -> Signal<ResolveUrlResult, NoError> in\n")
    resolved = "submodules/TelegramUI/Sources/OpenResolvedUrl.swift"
    edits.section(resolved, "        case let .oauth(url):", "        case let .createBot(parentBotId, username, title):",
                  "        case .oauth:\n            return\n")
    edits.replace(resolved, "        case let .urlAuth(url):\n            requestMessageActionUrlAuth?(.url(url: url, inAppOrigin: nil))",
                  "        case .urlAuth:")
    # Short logs bypass the regular logging preferences. Disable the sinks before account startup.
    log = CORE + "Utils/Log.swift"
    edits.section(log, "    public var logToFile: Bool = true", "    public var redactSensitiveData:",
                  """    public var logToFile: Bool { get { false } set {} }
    public var logToConsole: Bool { get { false } set {} }
""")
    short = "    public func shortLog(_ tag: String, _ what: @autoclosure () -> String) {"
    edits.replace(log, short, short + "\n        guard self.logToFile else { return }")
    edits.section(CORE + "Network/Network.swift", "private var registeredLoggingFunctions: Void = {",
                  "private enum UsageCalculationConnection:", "")
    edits.replace(CORE + "Network/Network.swift", "            let _ = registeredLoggingFunctions\n", "")


def routes(edits, ip, port, pem):
    settings = CORE + "State/ManagedConfigurationUpdates.swift"
    # The backend may supply limits and a logical webfile DC, never physical routes.
    edits.section(settings, "                    var addressList: [Int: [MTDatacenterAddress]]",
                  "                    let blockedMode =", "")
    edits.replace(settings, "settings.applicationUpdateUrlPrefix = autoupdateUrlPrefix",
                  "settings.applicationUpdateUrlPrefix = nil")
    edits.replace(settings, "LinksConfiguration(autologinToken: autologinToken)",
                  "LinksConfiguration(autologinToken: nil)")
    edits.replace(settings, "                    updateRemoteStorageConfiguration(transaction: transaction, configuration: RemoteStorageConfiguration(webDocumentsHostDatacenterId: webfileDcId))",
                  """                    if (1...5).contains(webfileDcId) {
                        updateRemoteStorageConfiguration(transaction: transaction, configuration: RemoteStorageConfiguration(webDocumentsHostDatacenterId: webfileDcId))
                    }""")
    serialization = CORE + "State/Serialization.swift"
    edits.section(serialization, "                    case let .config(configData):\n                        let dcOptions =",
                  "                        return MTDatacenterAddressListData(addressList: addressDict)",
                  """                    case .config:
                        let addressDict: [NSNumber: [Any]] = [:]
""")
    context = MT + "MTContext.m"
    edits.section(context, "        MTDatacenterAddressSet *addressSet = _datacenterAddressSetById[@(datacenterId)];",
                  "    } synchronous:true];\n    \n    return result;\n}\n\n- (MTTransportScheme * _Nullable)choose",
                  "        result = _datacenterSeedAddressSetById[@(datacenterId)];\n")
    edits.section(context, "        MTDatacenterAddress *overrideAddress = _apiEnvironment.datacenterAddressOverrides[@(datacenterId)];",
                  "    } synchronous:true];\n    \n    for (int i = (int)(results.count - 1);",
                  "        [results addObjectsFromArray:[self _allTransportSchemesForDatacenterWithId:datacenterId]];\n")
    edits.section(context, "    if (addressSet == nil) {\n        [self addressSetForDatacenterWithIdRequired:datacenterId];",
                  "        for (MTDatacenterAddress *address in addressSet.addressList) {",
                  "    if (addressSet != nil) {\n")
    proto = MT + "MTProto.m"
    edits.replace(proto, "        if (_tempConnectionForReuse != nil) {",
                  """        if (_cdn || _datacenterId < 1 || _datacenterId > 5) {
            return;
        }
        if (_tempConnectionForReuse != nil) {""")
    edits.replace(MT + "MTDiscoverConnectionSignals.m", "    return @[@80, @5222];", "    return @[];")
    tcp = MT + "MTTcpConnection.m"
    edits.replace(tcp, "    int32_t _datacenterTag;", "    int32_t _datacenterTag;\n    bool _catRouteAllowed;")
    edits.replace(tcp, "        _scheme = scheme;", f'''        _scheme = scheme;
        _catRouteAllowed = datacenterId >= 1 && datacenterId <= 5 && [scheme.address.ip isEqualToString:@"{ip}"]
            && scheme.address.port == {port} && scheme.address.secret == nil && !scheme.address.cdn
            && !scheme.address.preferForProxy && context.apiEnvironment.socksProxySettings == nil
            && context.apiEnvironment.datacenterAddressOverrides[@(datacenterId)] == nil;''')
    edits.replace(tcp, "            // The injected interface must be paired with", '''            if (!_catRouteAllowed) {
                [self closeAndNotifyWithError:true];
                return;
            }
            // The injected interface must be paired with''')
    auth = MT + "MTDatacenterAuthMessageService.m"
    edits.section(auth, "static NSArray<MTDatacenterAuthPublicKey *> *defaultPublicKeys(",
                  "NSArray<NSString *> *MTDatacenterAuthDefaultPublicKeys(",
                  f'''static NSArray<MTDatacenterAuthPublicKey *> *defaultPublicKeys(bool isProduction) {{
    (void)isProduction;
    return @[[[MTDatacenterAuthPublicKey alloc] initWithPublicKey:@{json.dumps(pem)}]];
}}

''')
    require("selectPublicKey(_encryptionProvider, resPqMessage.serverPublicKeyFingerprints, _publicKeys)" in
            edits.read(auth), "Missing upstream RSA selection")
