# Layer 233 offline compatibility review

[Layer notes](../patchs/233/README.md) · [Issue #1](https://github.com/mirzawho/cat-ios/issues/1) · [Staging checklist](acceptance.md#cat-contract-and-isolation)

**Status: unverified.** The review used the pinned [iOS schema](https://github.com/TelegramMessenger/Telegram-iOS/blob/24638bc69bd083981b178dd1e7f921eebbf7fc46/submodules/TelegramApi/swift_scheme.tl) and the [Android reference](https://github.com/mrfelfel/the-cat-android/tree/d632f41bf164e4379a4083e03058d4bea4a7ea99). No authoritative Cat server schema or handlers were available in the local project. Android establishes client behavior. Server acceptance needs separate evidence.

## Wire contract

The [initial review](https://github.com/mirzawho/cat-ios/issues/1#issuecomment-8129480584) found 45 matches out of 47 IDs. This follow-up compared a separate set of 46 application declarations and 11 native transport constructors. The 44 application matches and all 11 transport matches are static evidence. The two differences below remain unresolved.

| Request | Android | Pinned iOS |
| --- | --- | --- |
| `auth.signUp` | `0x80eee427` followed by phone, hash, first and last names | `0xaac7b717` followed by flags and the same strings. Bit 0 suppresses join notifications. |
| `updates.getDifference` | `0x25939651` with flags, pts, optional total limit, date and qts | `0x19c2f763` adds optional pts limit before the total and optional qts limit at the end. |

Both clients expect `auth.Authorization` and `updates.Difference` respectively. The [iOS difference policy](https://github.com/TelegramMessenger/Telegram-iOS/blob/24638bc69bd083981b178dd1e7f921eebbf7fc46/submodules/TelegramCore/Sources/State/Sync/DifferencePolicy.swift#L51-L57) leaves bits 1 and 2 clear. Bit 0 controls `pts_total_limit`. Even with the same body, the four-byte method identifier differs. A zero signup flags word also occupies four bytes.

The [Android serializers](https://github.com/mrfelfel/the-cat-android/blob/d632f41bf164e4379a4083e03058d4bea4a7ea99/TMessagesProj/src/main/java/org/telegram/tgnet/TLRPC.java#L50509-L50527) and [difference encoder](https://github.com/mrfelfel/the-cat-android/blob/d632f41bf164e4379a4083e03058d4bea4a7ea99/TMessagesProj/src/main/java/org/telegram/tgnet/TLRPC.java#L52195-L52218) establish the Android formats. The iOS Bazel target generates its API from `swift_scheme.tl` with SwiftTL. The generator stores fields in the resolved function layout and calls `tlFunction`. The checkout has no prebuilt generated API to exercise. Keep the pinned schema, layer and both iOS requests intact until Cat confirms its handlers. No alternate request or automatic fallback was added.

**Impact.** An existing account can avoid signup. Normal synchronization still needs `updates.getDifference`. The upstream policy retries most errors, so a rejected constructor may present as a stalled sync. Confirm both IDs and field formats before interpreting a successful login as usable messaging.

## What was compared

| Path | Observed contract |
| --- | --- |
| Handshake | `req_pq_multi`, `resPQ`, `req_DH_params`, `server_DH_params_ok`, `set_client_DH_params` and `dh_gen_ok` match. Both inner payloads carry the logical DC. Temporary keys add expiry. `auth.bindTempAuthKey` carries permanent key ID, nonce, expiry and encrypted message. |
| Initialization | `invokeWithLayer` wraps `initConnection` with layer 233. Both use flags, API ID, device, system, app, language fields, optional proxy and JSON parameters, then the query. Actual client metadata differs. |
| Configuration | `help.getConfig` returns `Config` with `dcOption` entries. `help.getNearestDc` returns `NearestDc` with country, current and nearest DC. No iOS startup call to the latter was found. |
| Login | `auth.sendCode` sends phone, API ID, API hash and `CodeSettings`. Both expect `auth.SentCode`. `auth.signIn` accepts the phone and hash with optional code or email verification. `account.getPassword` supplies `account.Password` for the existing SRP flow. `auth.checkPassword` returns `auth.Authorization`. |
| Account | `auth.authorization` includes optional relogin days, temporary sessions and future token, then the user. `auth.authorizationSignUpRequired` can carry terms. `auth.exportAuthorization` and `auth.importAuthorization` support cross-DC sessions. |
| Sync | `updates.getState` returns pts, qts, date, seq and unread count. Difference replies include empty, full, slice and too-long variants. Full replies contain message, encrypted message, update, chat and user vectors plus state. |
| Dialogs | `messages.getDialogs` carries flags, optional folder, offsets, peer, limit and hash. Dialogs, slice and not-modified replies match. `messages.getHistory` returns `messages.Messages` variants including messages, topics, chats and users. |
| Messaging | `messages.sendMessage` carries flags, peer, optional reply, text, random ID and optional fields. It expects `Updates`. Short sent, combined and ordinary updates and new message/channel update IDs match. |

The application set covers the requests and replies above, `auth.resendCode`, SMS, app and Firebase code types, `inputCheckPasswordSRP`, `user` and `message`. The native set includes the six handshake messages, both DC inner payloads, key binding and the two initialization wrappers. This comparison does not certify every nested constructor or server response.

## Routing and login policy

The [Android route table](https://github.com/mrfelfel/the-cat-android/blob/d632f41bf164e4379a4083e03058d4bea4a7ea99/TMessagesProj/jni/tgnet/ConnectionsManager.cpp#L1870-L1957) maps DCs 1–5 to a single host and port, including download and temporary buckets. The iOS patch follows that bounded reference. The configured initial DC remains the default. Restored accounts retain their stored logical DC. A valid phone, user or network migration can select a different logical DC. Malformed or out-of-range login migrations fail before switching accounts.

`Network.swift` seeds normal and media entries on the same endpoint. MtProtoKit needs media-only schemes for ephemeral media keys. The original signed DC tags, temporary key binding, fingerprint selection and DH checks remain intact. The normal webfile default is DC 4, with DC 2 in testing. Only webfile IDs in the allowed range can update the preference. Verify actual media, migration and webfile support with Cat.

`MTContext` reads the pinned seeds and ignores cached, manual and override routes. The two configuration consumers discard server addresses. `MTProto` rejects CDN and out-of-range sessions. `MTTcpConnection` checks the logical ID, host, port, secret, CDN, proxy and override state before creating an interface. The direct proxy probe also uses this connection class. Rust factory selection, backup discovery and alternate port probes are disabled.

The [Android phone flow](https://github.com/mrfelfel/the-cat-android/blob/d632f41bf164e4379a4083e03058d4bea4a7ea99/TMessagesProj/src/main/java/org/telegram/ui/LoginActivity.java#L3332-L3376) disables missed calls, flash calls, Firebase and app-hash delivery. Unsigned iOS sends zero flags or bit 6 for eligible local logout tokens. It preserves the debug clearing behavior, opt-out and local 20-token limit. There is no iCloud token read, merge, write or synchronization. No push token or sandbox field is sent in unsigned mode. An unexpected Firebase response fails without an automatic resend. The optional Android email adapter encodes an email as a phone parameter. It is outside this scope.

## Endpoint review

| Path | Result in the isolated checkout |
| --- | --- |
| Startup | The internal-build reflector benchmark, update checks, test account deletion hook, crash collector and crash prompt are removed from startup. |
| Challenges | The reCAPTCHA provider and its automatic retry are removed. Unsigned APNs verification also propagates the original error. A required external challenge blocks login. Normal code and password checks remain. |
| Authentication UI | Support mail, update and Fragment links, Apple sign-in, external URL authorization and proxy entry points are blocked. Unsigned startup skips automatic passkey requests and QR token transfer. |
| HTTP | `FetchHttpResource` returns a generic failure. The background upload callback returns no result. The debug example download was already commented out. The background session object alone does not start a request. |
| Local state | Cat storage and local account backup restoration remain. A missing postbox can restore keys from local account metadata. Use a fresh Cat identity and never import another client's data. |
| Diagnostics | Network logging registration, regular and short logger sinks, telemetry reporting and automatic short-log upload are disabled. This does not cover every independent OS or third-party logging path. |

This is a scoped review of startup and login. User-driven links, web views, maps, call relays, other post-login features and signed extensions still need separate egress review. An unsigned package excludes extensions. No full-device isolation claim follows from source checks.

## Before staging

- [ ] Obtain the Cat handler or schema for both differing methods, including accepted flags and replies.
- [ ] Independently authenticate the server fingerprint and confirm the intended environment, port, API credentials and logical DC policy.
- [ ] Confirm supported code delivery, password challenges, temporary key binding, media routes and webfile behavior. Stop if an unapproved provider is required.
- [ ] Verify a reviewed build on a fresh authorized test device with outbound traffic restricted to Cat. Observe startup, outage, invalid key, blocked routes, migrations, session restore and reconnect.
- [ ] Use a staging account to check dialogs, incoming updates, sending, media and persistence. Record results separately from package verification.

Run `python3 -m tests.upstream_check Telegram-iOS` for the pinned files, static wire declarations and all three patch plans. Run `python3 -m unittest discover -s tests` for the synthetic fixtures. Neither command establishes server compatibility.
