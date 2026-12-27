# Build and signing

For step-by-step instructions, see the [CLI handbook](cli/README.md) and [build workflows](cli/build.md). This page describes the underlying build and signing requirements.

The manual workflow runs only on a reviewed default branch in a private repository. The current public repository may run validation. Do not put signing resources or private artifacts there. A private build repository or a visibility change requires owner approval. Check branch protection, independent review, protected environments and artifact access before enabling signing.

## Toolchain

The layer manifest supplies the required macOS major version, Xcode version, Bazel version and SHA-256. Setup and doctor inspect Python, Git, the host, available resources, installed tools, the iOS device SDK and upstream dependencies. A standalone Command Line Tools receipt is optional with full Xcode. The iOS SDK must be available in the selected installation. Peak resource needs are unknown.

### Xcode selection

The CLI reads the application Info.plist and checks the selected directory with xcode-select, xcodebuild -version, -showsdks and -checkFirstLaunchStatus. It honors --xcode-path first, then DEVELOPER_DIR. Otherwise it prefers the active exact version and searches /Applications and ~/Applications for another exact match. All commands rediscover the selection independently. Use the same explicit path for setup, doctor, prepare and build when outside these directories or overriding DEVELOPER_DIR. The CLI sets DEVELOPER_DIR for child processes. It leaves the global developer directory alone.

```sh
python3 -m cli setup --layer 233 --xcode-path /path/to/Xcode.app --dry-run
python3 -m cli doctor --layer 233 --mode unsigned --xcode-path /path/to/Xcode.app
```

Source-only prepare can run without a compatible Xcode. It passes the selected developer directory to patch tools when available. Doctor and build enforce toolchain readiness.

The pinned Make.py supports --overrideXcodeVersion. For a local development or unsigned experiment, opt in on each setup, doctor or build invocation. The CLI records the expected and actual versions and the experimental flag in build-info.json and marks the build log. The override cannot satisfy release or CI checks. It does not bypass SDK, first-launch, platform or Bazel checks. No compatibility claim follows from a successful doctor check.

```sh
python3 -m cli doctor --layer 233 --mode unsigned --allow-xcode-version-mismatch
```

The [xcode-27 image](https://github.com/actions/runner-images/blob/main/images/macos/xcode-27-arm64-Readme.md) lists Xcode 27.1. The [hosted runner specification](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) lists 3 cores, 7 GB RAM and 14 GB SSD for standard ARM64. Full source, submodules, Bazel outputs and symbols may exceed that capacity. Record df -h and actual peak disk, memory and duration on the first authorized run. A successful build on this image is unverified.

If necessary, use a dedicated owner-approved, disposable Apple Silicon runner with adequate disk and Xcode 27.1. Restrict its group to the private repository and reviewed ipa.yml on the protected default branch. Require the cat-ios-approved label. Never run PR code on it. Use one runner per machine, isolate signing identities and destroy the temporary VM after execution. See [runner access controls](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/manage-access).

## Local development

Follow the [setup guide](cli/setup.md) for bootstrap, tool selection, approved installations and recovery. Use the [configuration guide](cli/configuration.md) for private inputs.

The development plan selects server,identity,name,logo. Prepare checks the source and inputs in a fresh private directory. It can run before the signing and compiler prerequisites are ready. It leaves a patched source tree for inspection. A build starts from a separate checkout and requires committed infrastructure. Use the [local build command](cli/build.md#c-apple-development-signing) only with explicit approval.

## Local unsigned device package for Sideloadly

Use the [unsigned commands](cli/build.md#a-standard-local-unsigned-build) on a clean local branch. This mode requires the same pinned tools and product inputs as development, with the Apple Team ID omitted. It uses debug_arm64 and an empty internal team_id in the temporary Make.py JSON. It accepts no --signing directory and has no GitHub runner path. The temporary checkout and generated configuration follow the same cleanup rules as signed builds.

The pinned Make.py build parser requires a configuration source. Its --xcodeManagedCodesigning path returns an empty APS environment and copies no profiles. The unsigned identity patch uses that source and adds the existing Bazel disableProvisioningProfiles and disableExtensions settings to the device build. The pinned rules_apple uses disable_legacy_signing to skip bundle signing before provisioning validation. The patch also disables automatic debugger entitlements and omits the main target's entitlement file. This is a device build. The flags exposed only by generateProject are unnecessary.

The pinned rules_apple also schedules an embedded profile partial independently of signing. The unsigned patch skips that partial only for ios_application with disable_legacy_signing and no profile. It edits the nested checkout under the disposable source tree. The intended intermediate is a bundle without a provisioning profile or bundle signature. No separate ad-hoc signing step is needed. The linker may still include an ad-hoc Mach-O seal. The verifier checks the app and rejects provisioning, bundle signatures and extensions. It does not certify the absence of every Mach-O signature or that Sideloadly will accept the package. Actual compatibility needs a separately approved build and device trial.

### Storage and capabilities

The signed client expects a shared container and six extensions. Without the container, AppDelegate returns before account setup. The unsigned patch confines the account root and upstream directory cleanup to Application Support/Cat inside the app sandbox. It preserves the database key and passcode mechanisms. Passcode queries use the validated private Keychain access group derived from the runtime app identifier and signing seed. Background URL sessions use the main app container. Push registration, VoIP push setup, shared storage and all six extensions are absent from this variant.

Use a fresh, distinct test bundle identity. Never replace an existing installation. A new account root can trigger the upstream fresh-installation reset of local secrets. There is no migration from a shared App Group. Verify account persistence and passcode behavior before relying on this variant.

### External signing handoff

Follow the [Sideloadly guide](cli/sideloadly.md) for the private copy, external signing and separate device checks. The original run remains package-only. The [Sideloadly changelog](https://sideloadly.io/changelog.html) describes team selection and custom entitlement limits.

## Signed device builds

Development uses debug_arm64 with development profiles. Release uses release_arm64 with registered-device Ad Hoc profiles and requires a runtime-verified layer. Both use the upstream Make.py build, --configurationPath, --codesigningInformationPath, --buildNumber and --outputBuildArtifactsPath. No upload or store submission occurs. Build numbers are 1–9999. Watch embedding is off. The App Store ID is optional here. The API ID and hash belong to Cat, independent of Apple signing.

The pinned Make.py exposes --disableExtensions for generateProject. Its build action uses the default six extensions from Telegram/BUILD. Keep that graph and its profiles until a smaller device build has startup and messaging evidence. Use one explicit Apple App ID per bundle and grant the same App Group to the main app and its .Share, .NotificationContent, .NotificationService, .Widget, .SiriIntents and .BroadcastUpload extensions. Keep the seven matching unexpired profiles in SIGNING/profiles/. Make.py requires an aps-environment on the main profile. This entitlement alone does not establish push support. For development, use an Apple Development identity with its private key available in the active keychains. All seven profiles must include the same valid certificate and at least one common registered device. See [Apple development provisioning](https://developer.apple.com/help/account/provisioning-profiles/create-a-development-provisioning-profile/). See [Apple registered-device provisioning](https://developer.apple.com/help/account/provisioning-profiles/create-an-ad-hoc-provisioning-profile).

## GitHub setup

Require independent reviewers and restrict cat-development and cat-release environments to the protected default branch. Keep the credentials distinct. Provide these environment secrets through approved private channels.

Use the [protected environment checklist](cli/configuration.md#protected-github-environments) for secret names and archive layouts. Use an approved private asset store to avoid the [48 KB secret limit](https://docs.github.com/en/actions/reference/security/secrets).

The protected step supplies CAT_APP_LOGO_FILE and CAT_LOCALIZATION_STRINGS_FILE as relative paths and fixes CAT_DEFAULT_LANGUAGE and CAT_DEFAULT_DIRECTION to fa and rtl. No GitHub Variables or physical dotenv file are required. The PR workflow validates the safe example and uses synthetic fixtures. It receives no product or signing secrets.

The job stages private material under RUNNER_TEMP, uses a temporary keychain and restores the search list on exit. Keychain commands receive passwords through standard input. The loader excludes CAT_* from child environments. The asset downloader alone receives the read-only asset token as GH_TOKEN. Never share private signing logs or raw Bazel output.

The loader stages a Base64 PEM in a private temporary directory with mode 0600 through patch application. Make.py receives an automatically generated 0600 JSON file under a unique private .work/build-* directory. Upstream also writes build-input/configuration-repository/variables.bzl and copies profiles there. The build uses a per-run Bazel user root and removes the entire temporary build directory on success or failure. Make.py maps --bazelUserRoot to --output_user_root. Leave --cacheDir (disk cache) and --cacheHost (remote cache and downloader) unset. Avoid system or user Bazel RC settings that enable them. Compiled state can contain private values. This trades repeated compilation and external downloads for isolation. Initialized Git dependencies with matching origins and commits are copied locally without hardlinks and recursively checked. A hard kill can leave private files behind. Inspect only the abandoned run directory after confirming no active build. A separate prepare command intentionally retains its patched source under .work/.

The GitHub CLI requires authentication and a clean HEAD matching the remote default branch. It dispatches via the [workflow API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event), reads the returned run ID and watches only that run. If the response lacks an ID, inspect Actions before manually retrying. Use download with the exact ID to recover a finished run. The CLI checks the workflow path, SHA, artifact name, hashes, metadata and signature. Verify on macOS.

## Output

See the [run files and evidence table](cli/build.md#run-files). Start metadata precedes input validation. Failures record a stage, exit code and exception category. Make.py phase labels are inferred from output and can be approximate. Local diagnostics.log is mode 0600. CI publishes only allowlisted artifacts and controlled build.log milestones. Failed runs upload only safe metadata and build.log.

Metadata includes the manifest hash, fixed locale settings and build evidence. It excludes product identity, endpoint, key material, private paths and asset fingerprints. A metadata change alone cannot switch the signed verifier to package-only checks. Review rendered icon appearance separately. Checksums establish integrity within a run. No byte-identical rebuild guarantee is made.
