# Sideloadly handoff

[CLI handbook](README.md) · [Unsigned build](build.md#a-standard-local-unsigned-build) · [Troubleshooting](troubleshooting.md)

This route prepares a private ARM64 IPA for external signing. You can create the package without an Apple Team ID, certificate or profiles. Sideloadly needs a signing account for installation.

> [!IMPORTANT]
> Sideloadly compatibility for Cat iOS is unverified. A package check cannot establish that a signer will accept the IPA or that the app will launch.

```mermaid
flowchart LR
    A[Cat CLI] --> B[Unsigned IPA]
    B --> C[Package verification]
    C -->|Private copy| D[Sideloadly]
    D -->|Sign and install| E[iPhone]
```

## 1. Prepare the package

Follow [Setup](setup.md) and [Configuration](configuration.md). Use a fresh test bundle ID and the approved Cat endpoint, public key, API credentials, app name, scheme and logo. Leave `CAT_APP_TEAM_ID` empty if unavailable.

Run the [standard unsigned sequence](build.md#a-standard-local-unsigned-build). Check `missing` in the plan and resolve doctor findings before an authorized build. The build prints the run ID.

## 2. Verify and preserve the original

Substitute your run ID before copying these commands. Stop if verification fails.

```bash
python3 -m cli verify --layer 233 --mode unsigned --run-id RUN_ID
```

The original IPA is at `build/233/RUN_ID/Cat.ipa`. Keep that directory intact, including `build-info.json` and `checksums.sha256`. External signing changes the archive bytes. The original checksums apply only to the original files.

## 3. Sign and install a private copy

1. Copy `Cat.ipa` to a private location outside the run directory. Use a separate test installation and an authorized iPhone.
2. Open [Sideloadly](https://sideloadly.io/), select the device and drag in the copy. Use its Apple ID sideload option and complete authentication in the tool. Keep account credentials out of Cat configuration.
3. Prefer the configured bundle ID where possible. The signer may change the bundle ID and supplies the actual team and provisioning. Keep the final identity consistent across refreshes to preserve access to storage and Keychain items.
4. Start installation only with device approval. Follow the tool's prompts and review its installation log if it fails. See the [official FAQ](https://sideloadly.io/#faq) and [changelog](https://sideloadly.io/changelog.html) for account and refresh limitations.

The original run stays unsigned. Cat's signed verifier expects the project's own signed build layout. Check the externally signed identity and entitlements separately. With a free Apple ID, Sideloadly reports a seven-day validity period. Plan for a refresh before expiry.

## 4. Know what this variant omits

| Capability | Unsigned variant |
| --- | --- |
| Apple signing | No embedded provisioning profile or bundle signature. The linker may emit a Mach-O seal. |
| Extensions | Main app only. No share, widget or other extension targets. |
| Notifications | No push or VoIP push registration |
| Storage | Private `Application Support/Cat` in the app sandbox. No shared App Group or migration from it. |
| Keychain | Private access group tied to the runtime app identity and signing seed |

Do not request custom entitlements, App Groups or push capabilities for this variant. Read the [storage and signing notes](../build.md#storage-and-capabilities) before testing.

## 5. Check the device separately

- [ ] Confirm the installed name, icon and final identity on a fresh test device.
- [ ] Check launch, relaunch, local storage and passcode behavior.
- [ ] Check persistence after a refresh with the same signing identity.
- [ ] Record installation and runtime results separately from the original package check.

Use only approved test accounts and environments for any later connectivity tests. Keep production credentials out of the trial until [endpoint isolation and the Cat contract](../acceptance.md#cat-contract-and-isolation) have been verified.
