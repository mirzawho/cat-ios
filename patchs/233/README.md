# Layer 233

Unverified. release-13.2 resolves to 24638bc69bd083981b178dd1e7f921eebbf7fc46. Serialization.currentLayer() returns 233. TelegramApi/BUILD invokes SwiftTL on swift_scheme.tl to generate 44 Swift files, Objective-C schema data and test fixtures. The schema includes dcOption#18b7a10d and config#cc1a241e. The manifest pins the schema, generator target, serialization and reviewed files. The Cat schema and generated wire behavior still require comparison.

## Step contracts

The ordered steps, input fields, defaults and dependencies live in cli.json. The development IPA uses server,identity,name,logo by default. Prepare may use server,identity for diagnosis. Localization requires name and a complete catalog. RTL requires localization. Release remains gated on all six steps and runtime verification. Each step runs once on a clean source. Missing or ambiguous anchors, no-op changes and unexpected resource states fail. File hashes in patch-report.json record each step's output before later steps edit the same file.

| Step | Scope and precondition | Expected result |
|---|---|---|
| server | Account.swift, Network.swift, ManagedConfigurationUpdates.swift, Serialization.swift, MTContext.m, MTDiscoverConnectionSignals.m, MTTcpConnection.m, MTDatacenterAuthMessageService.m and AuthorizationSequenceController.swift. Require one approved IPv4 endpoint and a matching RSA digest. | One seed and initial DC, direct MtProtoKit, pinned keys, restricted TCP routes, no external login mail or update links. |
| identity | Telegram/BUILD URL fragment and extension targets, upstream configuration variables. Require owner identity and API credentials. | Cat scheme only. Signed builds use group.<bundle_id> for the app and six extensions. Unsigned uses app-private storage and Keychain, without extensions or push registration. |
| name | Telegram/BUILD and localized InfoPlist.strings. Require expected bundle name counts. | Cat display and bundle names, including Arabic and Korean overrides. |
| logo | Telegram.icon/icon.json with Plane and Oval layers, opaque PNG, alternate icon target. | One Cat.png layer and no registered alternate icons. Validate with actool and a device before approval. |
| localization | AppStringResources, DefaultPresentationStrings, RMIntro, AuthorizationSequenceSplashController, Network, Localizations and ManagedLocalizationUpdatesOperations. Require complete catalog and matching Tour.Title1. | Persian bundle and launch UI, fa API default, explicit selection kept, fa sync ignored. |
| rtl | AuthorizationSequencePhoneEntryControllerNode and ChatTextInputPanelNode. Require Persian localization. | Scoped direction for country control, phone fields and composer placeholder. |

## Preparation evidence

Run `python3 -m tests.upstream_check Telegram-iOS` to check pinned blobs, both signed selections and the unsigned plan without private inputs. A successful prepare produces a private patched checkout and per-step report. Check the four applied IDs, English defaults, unchanged RTL controls, configured scheme and Cat.png layer. Upstream generates empty language placeholders including fa. Only the optional localization patch replaces that placeholder with a real catalog.

The unsigned identity variant applies only to the isolated checkout. It updates Make.py, Telegram/BUILD, the pinned rules_apple ios_application profile partial, AppDelegate.swift and Passcode.swift. Check the device flags, the dedicated Application Support/Cat subtree, and use of the private access group. Do not transfer these changes to signed builds. See [external signing](../../docs/build.md#local-unsigned-device-package-for-sideloadly).

## Network boundary

Allow one configured Cat IPv4 address, TCP port and DC. The production and testing seed lists are replaced. The iOS Rust factory declines nonempty address overrides. The shared initializer explicitly selects MtProtoKit, including supplementary networks. Account prefetch uses only the configured DC. MTContext resolves seeds instead of stored address sets. Both help.getConfig paths filter routes. Discovery no longer probes 80 or 5222. The TCP guard rejects other DCs, addresses, ports, proxy settings, secrets and CDN routes before creating a socket. Backup discovery, proxy changes and network telemetry are disabled in this initializer. Direct support mail, Fragment and outdated-app links in authorization are blocked.

Upstream fingerprint matching, DH validation, persistent and temporary auth keys stay in place. Cat must support the corresponding handshake, key binding, requested media DC and reconnection semantics. The backend may return unsupported migrations or webfile DCs. No alternate route is approved. Do not import Telegram accounts. Use fresh Cat bundle and storage identifiers.

This is a scoped MTProto policy. Audit non-MTProto egress before using real accounts. No external account-data destination is approved. Review web views, external links, crashes, analytics, maps, calls, notifications, push registration, proxies and all extension paths. Apple signing services are build-time only. APNs requires separate approval. See [acceptance](../../docs/acceptance.md).

## Language policy

The upstream build creates an empty fa resource. The patch replaces it with the catalog and keeps English for code generation and fallbacks. The upstream English catalog contains 13,618 entries and 13,478 distinct keys. The validator uses the last occurrence for upstream duplicates and rejects duplicate product keys. Review conflicting push entries, product terminology, claims, permissions and external links. Use translations --previous OLD_ENGLISH_FILE for added, removed and changed keys. The validator checks the generator's object and integer placeholders, positional indices and plural suffixes. It cannot certify translation quality.

The default presentation component reads the Persian bundle directly. RMIntro and its start button also use bundled content. Existing explicit language settings remain in effect. Selecting fa clears a downloaded override and restores the bundled default. Incoming fa pack updates are skipped. Other explicitly selected languages retain upstream behavior through Cat. Verify language changes and relaunch on a device. Layout changes are limited to specific controls. The remaining screens need visual review.
