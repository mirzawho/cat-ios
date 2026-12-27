# Acceptance evidence

Use a reviewed build, fresh Cat storage and authorized staging accounts only. Record the exact infrastructure SHA, upstream SHA, build number, run ID, device and OS, redacted observations and failures. Never attach tokens, keys, personal messages, phone numbers or device identifiers to public issues.

## Build and install

1. Check the clean upstream and recursive submodule status. Review patch-report.json and run verify.
2. Check the actual icon, display name, scheme, app identifier, extensions and entitlements. Install on an approved registered device. Launch and relaunch. Record installation independently.
3. Mark build-verified only after package and signing checks. Keep the runtime gate closed until the following checks pass.

## Cat contract and isolation

- Compare the Cat schema with swift_scheme.tl, generated code and currentLayer(). Confirm API credentials, handshake, temporary auth keys, login, media flags, webfile DC and server-provided configuration.
- Use a controlled network with external egress denied. Inspect main app and extension traffic during first launch, login, background, relaunch and reconnect. Check explicit proxy settings, cached routes, unknown DCs, CDN, backup discovery, support links and offline launch. Reject unexpected destinations. Verify wrong-key rejection in staging. Preserve authentication and DH checks.
- With approved test accounts, sync the chat list and send and receive messages. Upload and download media. Interrupt and restore the connection. Verify session persistence and two-account separation. Confirm only the approved endpoint receives account data.
- Review deferred external paths including browser, web views, deep links, crash reports, calls, maps, notifications and transport diagnostics. Do not authorize production data on unresolved paths.

## Language and layout

For the minimal development build, check the upstream language defaults. Run Persian tests only with localization selected and layout tests with RTL selected. Use an English OS and a fresh installation with networking disabled. Confirm Persian welcome, authentication and accessibility strings. Enable staging access, switch languages explicitly and relaunch. Test a server language update against the bundled Cat terms. Check missing translations and numeric plural forms.

Record visual evidence for welcome, onboarding, login, chat list, chat, composer, navigation, settings, menus and dialogs. Include mixed Persian and English, URLs, numbers, phone numbers and usernames. Check selection, cursor movement, media, icons, gestures, layout and dynamic text size. Review static frames and animations. Track defects by screen.

## Independent milestones

APNs requires an approved Cat push contract, matching entitlements, successful token registration, background and foreground delivery, extension reads and revocation on logout. Calls require a separate approved transport and relay policy, audio/video and reconnection tests. Keep unsupported features disabled or out of scope. Report each result separately. Record runtime-verified only for a reviewed layer with successful core acceptance, resolved security blockers and an explicit feature scope.
