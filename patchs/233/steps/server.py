"""Single IPv4 DC. Keep MTProto authentication and reject unapproved dials."""

import json

from cli.config import validate_key
from cli.manifest import require

CORE = "submodules/TelegramCore/Sources/"
MT = "submodules/MtProtoKit/Sources/"


def apply(edits, config, assets):
    server = config["server"]
    dc, ip, port = server["dc_id"], server["host"], server["port"]
    pem = validate_key(assets["rsa_public_key_file"], server["rsa_sha256"])
    account = CORE + "Account/Account.swift"
    edits.section(account, "            var datacenterIds: [Int] = [1, 2]",
                  "            for id in datacenterIds {", f"            let datacenterIds: [Int] = [{dc}]\n")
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
                  f'''            let seed = MTDatacenterAddress(ip: "{ip}", port: {port}, preferForMedia: false, restrictToTcp: false, cdn: false, preferForProxy: false, secret: nil)
            context.setSeedAddressSetForDatacenterWithId({dc}, seedAddressSet: MTDatacenterAddressSet(addressList: [seed]))
''')
    edits.section(network, "            var wrappedAdditionalSource: MTSignal?",
                  "                let externalRequestVerificationStream = arguments.externalRequestVerificationStream",
                  "            if !supplementary {\n")
    edits.section(network, "            /*#if DEBUG\n            context.beginExplicitBackupAddressDiscovery()",
                  "            resolvedEngine.activate()",
                  "            let resolvedEngine = MtProtoKitEngine(context: context)\n")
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

    auth_ui = "submodules/AuthorizationUI/Sources/AuthorizationSequenceController.swift"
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

    for file, indent in (("ManagedConfigurationUpdates.swift", 32), ("Serialization.swift", 36)):
        path = CORE + "State/" + file
        pad = " " * indent
        anchor = pad + "let (flags, id, ipAddress, port, secret) = (dcOptionData.flags, dcOptionData.id, dcOptionData.ipAddress, dcOptionData.port, dcOptionData.secret)"
        edits.replace(path, anchor, anchor + f'''
{pad}guard id == {dc}, ipAddress == "{ip}", port == {port}, secret == nil,
{pad}      (flags & 0x19) == 0 else {{ continue }}''')

    context = MT + "MTContext.m"
    edits.section(context, "        MTDatacenterAddressSet *addressSet = _datacenterAddressSetById[@(datacenterId)];",
                  "    } synchronous:true];\n    \n    return result;\n}\n\n- (MTTransportScheme * _Nullable)choose",
                  "        result = _datacenterSeedAddressSetById[@(datacenterId)];\n")
    edits.replace(MT + "MTDiscoverConnectionSignals.m", "    return @[@80, @5222];", "    return @[];")
    tcp = MT + "MTTcpConnection.m"
    edits.replace(tcp, "    int32_t _datacenterTag;", "    int32_t _datacenterTag;\n    bool _catRouteAllowed;")
    edits.replace(tcp, "        _scheme = scheme;", f'''        _scheme = scheme;
        _catRouteAllowed = datacenterId == {dc} && [scheme.address.ip isEqualToString:@"{ip}"]
            && scheme.address.port == {port} && scheme.address.secret == nil && !scheme.address.cdn
            && context.apiEnvironment.socksProxySettings == nil;''')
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
