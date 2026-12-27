# Build workflows

[CLI handbook](README.md) · [Configuration](configuration.md) · [Sideloadly](sideloadly.md) · [Troubleshooting](troubleshooting.md)

Choose a mode based on who will sign the app. All three target ARM64 iPhones. Start from a clean, committed checkout and get approval before compiling or signing.

| Mode | Purpose | Signing | Runner |
| --- | --- | --- | --- |
| `unsigned` | Package for external signing | Later, outside Cat CLI | Local only |
| `development` | Test on registered devices | Apple Development | Local or protected GitHub |
| `release` | Registered-device Ad Hoc build | Apple distribution | Local or protected GitHub, gated |

> [!IMPORTANT]
> Layer 233 is **unverified**. Release is blocked. The public Cat repository cannot run signed IPA jobs. Use a local workflow or an approved private repository with the required protections.

All device builds require `server,identity,name,logo`. Persian localization and RTL are opt-in for development and unsigned builds. Use the same `--patches` selection for plan, doctor, prepare and build. For a smaller diagnostic selection, use `plan` or `prepare`.

## A. Standard local unsigned build

Use the [pinned toolchain](setup.md) and [private configuration](configuration.md). The team ID can be empty. Omit `--signing`.

Run these commands one at a time. Stop if `plan` lists missing inputs or `doctor` fails.

```bash
python3 -m cli setup --layer 233
python3 -m cli plan --layer 233 --mode unsigned
python3 -m cli doctor --layer 233 --mode unsigned
python3 -m cli prepare --layer 233 --mode unsigned
```

`prepare` is optional. It leaves a patched tree under `.work/` for inspection. The build creates a new private workspace and cleans up its temporary inputs on exit.

```bash
python3 -m cli build \
  --layer 233 \
  --runner local \
  --mode unsigned \
  --build-number 1
```

Save the printed **run ID**. [Verify the original package](#verify-a-run) before giving a private copy to [Sideloadly](sideloadly.md).

## B. Experimental Xcode

Use this only for an authorized local experiment with a different installed Xcode. If the CLI finds an exact match, it uses it. To select a particular installation, repeat `--xcode-path` on setup, doctor and build.

```bash
python3 -m cli setup \
  --layer 233 \
  --allow-xcode-version-mismatch

python3 -m cli doctor \
  --layer 233 \
  --mode unsigned \
  --allow-xcode-version-mismatch
```

After the readiness check and build approval, repeat the flag for the build.

```bash
python3 -m cli build \
  --layer 233 \
  --runner local \
  --mode unsigned \
  --build-number 1 \
  --allow-xcode-version-mismatch
```

For a local signed development experiment, use `development` and the signing inputs below. The flag is unavailable for `prepare` and prohibited for release and CI. When versions differ, the CLI passes `--overrideXcodeVersion` to the upstream build and records both versions in `build-info.json`. It still checks the platform, SDK, first launch and Bazel checksum.

> [!WARNING]
> A passing experimental doctor check only confirms the prerequisites it inspected. It cannot establish compiler compatibility or change the layer's status.

## C. Apple development signing

Prepare these resources before choosing `development`.

- [ ] Set `CAT_APP_TEAM_ID` and use a registered bundle ID for the main app.
- [ ] Make a valid Apple Development certificate and its private key available in the active keychains.
- [ ] Put seven unexpired development `.mobileprovision` files directly in `config/signing/profiles/`. Pass the **parent** directory to `--signing`.
- [ ] Match the main bundle and six extensions. Append `.Share`, `.NotificationContent`, `.NotificationService`, `.Widget`, `.SiriIntents` and `.BroadcastUpload` to the main bundle ID.
- [ ] Use the same team, a common signing certificate, at least one common registered device and the App Group `group.<bundle_id>` across all seven profiles. The main profile must have development APNs entitlement.

See [Apple's provisioning guide](https://developer.apple.com/help/account/provisioning-profiles/create-a-development-provisioning-profile/) and the [signed device requirements](../build.md#signed-device-builds). The entitlement alone cannot establish push support.

```bash
python3 -m cli setup --layer 233
python3 -m cli plan --layer 233 --mode development
python3 -m cli doctor --layer 233 --mode development --signing config/signing
```

After approval and a successful check, build the IPA. Use the printed run ID to [verify the signed package](#verify-a-run).

```bash
python3 -m cli build \
  --layer 233 \
  --runner local \
  --mode development \
  --build-number 1 \
  --signing config/signing
```

## D. Protected GitHub Actions

Use the [manual IPA workflow](../../.github/workflows/ipa.yml) only from an approved **private** repository. Keep validation on the public repository separate. The workflow requires the default branch, a protected `cat-development` or `cat-release` environment, independent review and [environment secrets](configuration.md#protected-github-environments).

For CLI dispatch, authenticate `gh` for the private repository. Use a clean checkout whose HEAD matches the reviewed remote default branch. Configure the expected name, bundle ID, team and URL scheme locally for verification. The runner receives the product and signing inputs from its protected environment.

```bash
python3 -m cli build \
  --layer 233 \
  --runner github \
  --github-runner hosted \
  --mode development \
  --build-number 1
```

The CLI sends the exact revision and selection, prints the run URL, watches that run and downloads and verifies its artifacts on success. Use `--github-runner self-hosted` only for an approved, restricted runner with the required label. The default is `hosted`. Neither runner supports unsigned packages or Xcode overrides. See [runner requirements](../build.md#toolchain).

To dispatch in the browser, open **Actions → Cat IPA → Run workflow** on the protected default branch. Select the layer, signed mode, runner and build number. Leave patches blank for the defaults or enter the complete selection. If supplying a revision, use the exact default-branch SHA. Wait for environment approval.

If the connection drops, inspect Actions before retrying. For a successful browser dispatch or a missed download, use its exact numeric run ID on macOS. Skip download if the folder already exists.

```bash
python3 -m cli download --layer 233 --run-id RUN_ID
```

The CLI checks the workflow, commit, artifact name and signed package before keeping the folder. Successful artifacts have seven-day retention. Failed runs can retain limited evidence for three days.

## Release gate

The CLI rejects release until the manifest has `runtime-verified` status and all six patches are selected. The required set is `server,identity,name,logo,localization,rtl`. Release needs the exact toolchain, registered-device Ad Hoc profiles, production APNs entitlement on the main profile and a dSYM archive. Doctor and prepare have no release mode. Review the [acceptance criteria](../acceptance.md) and [distribution obligations](../licensing.md) before any release decision.

## Verify a run

Replace `RUN_ID` with the identifier printed by the build or shown in the Actions URL. Use the same manifest and expected app identity as the original run.

```bash
# Unsigned package
python3 -m cli verify --layer 233 --mode unsigned --run-id RUN_ID

# Signed development or release package
python3 -m cli verify --layer 233 --run-id RUN_ID
```

**Illustrative output format** for an unsigned package that passes verification. This is the CLI message template, with a placeholder run ID.

```text
Package verified for external signing. Signature and installation unverified: /path/to/cat-ios/build/233/RUN_ID
```

The verifier checks the recorded patch plan, manifest hash, checksums, device executable, app identity, version, build number, URL scheme and primary icon metadata. It requires a nonempty Persian catalog only with localization. Signed runs also undergo profile, extension, signature and entitlement checks.

## Run files

```text
build/
└── 233/
    └── RUN_ID/
        ├── Cat.ipa
        ├── Cat.DSYMs.zip
        ├── build-info.json
        ├── build.log
        ├── diagnostics.log
        ├── patch-report.json
        └── checksums.sha256
```

| File | Use |
| --- | --- |
| `Cat.ipa` | Original device package. Keep private. |
| `Cat.DSYMs.zip` | Debug symbols when available. Required for release. Keep private. |
| `build-info.json` | Run identity, versions, patches, milestones, stage and exit code |
| `build.log` | Controlled progress and failure summary |
| `diagnostics.log` | Filtered compiler messages from local builds only. Keep private. |
| `patch-report.json` | Applied steps and file hashes |
| `checksums.sha256` | Integrity checks for the run's recorded artifacts and metadata |

Keep the complete folder private. Share only reviewed, redacted evidence such as the stage, exit code and relevant check results. A failed run may contain only early metadata and logs. The checksum file excludes local diagnostics.

| Milestone | Evidence |
| --- | --- |
| Source prepared | Pinned checkout and patch report |
| Compiled | Upstream build returned successfully |
| IPA generated | Exported archive found |
| Package verified | Package checks passed. Unsigned status is `package-verified`. |
| Signature verified | Signed status is `verified`. Unsigned runs retain `signature_verified: false`. |
| Installed | Separate authorized device test |
| Runtime verified | Separate launch, isolation, connectivity and smoke-test evidence |

See [output details](../build.md#output) and the [device checklist](../acceptance.md#build-and-install).
