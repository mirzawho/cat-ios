# Build and signing

The manual workflow runs only on a reviewed default branch in a private repository. The current public repository may run validation. Do not put signing resources or private artifacts there. A private build repository or a visibility change requires owner approval. Check branch protection, independent review, protected environments and artifact access before enabling signing.

## Toolchain

Layer 233 requires Xcode 27.1 and macOS 27. Check xcodebuild -version and xcode-select -p. The CLI verifies the Apple Silicon Bazel 9.2.0 binary against versions.json before execution. It uses .work/bazel-9.2.0-darwin-arm64 or downloads the exact upstream release. The global bazel command may be Bazelisk. Use an approved toolchain. No version overrides are used.

The [xcode-27 image](https://github.com/actions/runner-images/blob/main/images/macos/xcode-27-arm64-Readme.md) lists Xcode 27.1. The [hosted runner specification](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) lists 3 cores, 7 GB RAM and 14 GB SSD for standard ARM64. Full source, submodules, Bazel outputs and symbols may exceed that capacity. Record df -h and actual peak disk, memory and duration on the first authorized run. A successful build on this image is unverified.

If necessary, use a dedicated owner-approved, disposable Apple Silicon runner with adequate disk and Xcode 27.1. Restrict its group to the private repository and reviewed ipa.yml on the protected default branch. Require the cat-ios-approved label. Never run PR code on it. Use one runner per machine, isolate signing identities and destroy the temporary VM after execution. See [runner access controls](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/manage-access).

## Local development

Run the following read-only checks from the repository. Select an installed Xcode by its actual version. If 27.1 is missing, obtain the matching release from [Apple Developer Downloads](https://developer.apple.com/download/all/) and complete its first-run setup with owner approval. The directory name alone is insufficient. The override below is scoped to the current shell and inherited by Make.py.

```sh
export DEVELOPER_DIR=/Applications/Xcode-27.1.app/Contents/Developer
xcode-select -p
xcodebuild -version
xcodebuild -showsdks
git submodule status --recursive
python3 -m cli doctor --layer 233 --signing /path/to/signing
```

Replace the example directory with the installed 27.1 path. Doctor reports available space, memory and signing identity count without exposing identities. Peak resource needs are unknown. The build can download Bazel after a successful platform check. To stage the public binary ahead of time, use this in a new shell from the repository root. An existing binary must pass doctor.

```sh
(
  set -eu
  mkdir -p .work
  name=bazel-9.2.0-darwin-arm64
  test ! -e ".work/$name"
  tmp=$(mktemp .work/bazel-XXXXXXXX)
  trap 'rm -f "$tmp"' EXIT
  curl --fail --silent --show-error --location --proto '=https' \
    "https://github.com/bazelbuild/bazel/releases/download/9.2.0/$name" -o "$tmp"
  printf '%s  %s\n' dd466352a3e4d3581b8898740ee1ff208866ccbe25f8d367c5dcb950219587e6 "$tmp" | shasum -a 256 -c -
  chmod 700 "$tmp"
  mv -n "$tmp" ".work/$name"
)
```

The development plan selects server,identity,name,logo. Prepare checks the source and inputs in a fresh private directory. It can run before the signing and compiler prerequisites are ready. It leaves a patched source tree for inspection. A build starts from a separate checkout and requires committed infrastructure. Use the [local build command](../README.md) only with explicit approval.

## Local unsigned device package for Sideloadly

Use the [unsigned commands](../README.md) on a clean local branch. This mode requires the same pinned tools and Cat inputs as development. It uses debug_arm64 and an empty internal team_id in the temporary Make.py JSON. It accepts no --signing directory and has no GitHub runner path. The temporary checkout and generated configuration follow the same cleanup rules as signed builds.

The pinned Make.py build parser requires a configuration source. Its --xcodeManagedCodesigning path returns an empty APS environment and copies no profiles. The unsigned identity patch uses that source and adds the existing Bazel disableProvisioningProfiles and disableExtensions settings to the device build. The pinned rules_apple uses disable_legacy_signing to skip bundle signing before provisioning validation. The patch also disables automatic debugger entitlements and omits the main target's entitlement file. This is a device build. The flags exposed only by generateProject are unnecessary.

The pinned rules_apple also schedules an embedded profile partial independently of signing. The unsigned patch skips that partial only for ios_application with disable_legacy_signing and no profile. It edits the nested checkout under the disposable source tree. The intended intermediate is a bundle without a provisioning profile or bundle signature. No separate ad-hoc signing step is needed. The linker may still include an ad-hoc Mach-O seal. The verifier checks the app and rejects provisioning, bundle signatures and extensions. It does not certify the absence of every Mach-O signature or that Sideloadly will accept the package. Actual compatibility needs a separately approved build and device trial.

### Storage and capabilities

The signed client expects a shared container and six extensions. Without the container, AppDelegate returns before account setup. The unsigned patch confines the account root and upstream directory cleanup to Application Support/Cat inside the app sandbox. It preserves the database key and passcode mechanisms. Passcode queries use the validated private Keychain access group derived from the runtime app identifier and signing seed. Background URL sessions use the main app container. Push registration, VoIP push setup, shared storage and all six extensions are absent from this variant.

Use a fresh, distinct test bundle identity. Never replace an existing installation. A new account root can trigger the upstream fresh-installation reset of local secrets. There is no migration from a shared App Group. Verify account persistence and passcode behavior before relying on this variant.

### External signing handoff

1. Check the original Cat.ipa with verify --mode unsigned. Preserve the run folder, metadata and checksums. Work on a private copy because re-signing changes the bytes. Keep the archive and credentials out of public storage.
2. In [Sideloadly](https://sideloadly.io/), select the authorized device and the copy. Use the signing account through the tool. It supports free Apple IDs with a seven-day validity period and can remove app extensions or change the bundle ID. This package already omits extensions. Prefer preserving the configured bundle ID when the signer permits it. Keep the final ID and signing team stable across refreshes to avoid losing access to app storage or Keychain items.
3. The signer supplies the actual team, application identifier and provisioning. Do not request App Groups, push entitlements or custom entitlements for this variant. [Sideloadly's changelog](https://sideloadly.io/changelog.html) describes team selection and limits custom entitlements to paid developer accounts with the relevant feature. Verify the final entitlements and identifiers separately. A free account is not evidence of APNs or group support.
4. Only after separate authorization, test installation, launch, storage, passcode, relaunch and refresh using a fresh test environment. Do not use production credentials until endpoint isolation and the backend contract have been verified. The original run remains package-only. The normal signed verifier checks the existing Cat development and release profiles, so use it only for those builds.

## Signed device builds

Development uses debug_arm64 with development profiles. Release uses release_arm64 with registered-device Ad Hoc profiles and requires a runtime-verified layer. Both use the upstream Make.py build, --configurationPath, --codesigningInformationPath, --buildNumber and --outputBuildArtifactsPath. No upload or store submission occurs. Build numbers are 1–9999. Watch embedding is off. The App Store ID is optional here. The API ID and hash belong to Cat, independent of Apple signing.

The pinned Make.py exposes --disableExtensions for generateProject. Its build action uses the default six extensions from Telegram/BUILD. Keep that graph and its profiles until a smaller device build has startup and messaging evidence. Use one explicit Apple App ID per bundle and grant the same App Group to the main app and its .Share, .NotificationContent, .NotificationService, .Widget, .SiriIntents and .BroadcastUpload extensions. Keep the seven matching unexpired profiles in SIGNING/profiles/. Make.py requires an aps-environment on the main profile. This entitlement alone does not establish push support. For development, use an Apple Development identity with its private key available in the active keychains. All seven profiles must include the same valid certificate and at least one common registered device. See [Apple development provisioning](https://developer.apple.com/help/account/provisioning-profiles/create-a-development-provisioning-profile/). See [Apple registered-device provisioning](https://developer.apple.com/help/account/provisioning-profiles/create-an-ad-hoc-provisioning-profile).

## GitHub setup

Require independent reviewers and restrict cat-development and cat-release environments to the protected default branch. Keep the credentials distinct. Provide these environment secrets through approved private channels.

- Backend secrets include CAT_SERVER_HOST, CAT_SERVER_PORT, CAT_SERVER_DC_ID, CAT_SERVER_RSA_PUBLIC_KEY_B64 and CAT_SERVER_RSA_SHA256. Use single-line Base64 of the approved public PEM and a separately authenticated SHA-256 of the DER SubjectPublicKeyInfo. Leave CAT_SERVER_RSA_PUBLIC_KEY_FILE unset.
- Identity secrets include CAT_APP_NAME, CAT_APP_BUNDLE_ID, CAT_APP_TEAM_ID, CAT_APP_API_ID, CAT_APP_API_HASH and CAT_APP_URL_SCHEME. CAT_APP_APPSTORE_ID is optional.
- CAT_PROFILES_B64 contains base64 of a ZIP with the seven .mobileprovision files at its root.
- CAT_P12_B64 and CAT_P12_PASSWORD contain the certificate with its signing key and password.
- CAT_ASSETS_TOKEN grants read-only access to the private product asset repository. Keep CAT_ASSETS_REPO, CAT_ASSETS_ID and CAT_ASSETS_SHA256 as environment secrets for the repository, exact GitHub release asset ID and SHA-256 of the ZIP. Its root contains logo.png and optionally fa.strings. The catalog is required only for localization. Use an existing approved private asset store. The separate asset avoids the [48 KB secret limit](https://docs.github.com/en/actions/reference/security/secrets).

The protected step supplies CAT_APP_LOGO_FILE and CAT_LOCALIZATION_STRINGS_FILE as relative paths and fixes CAT_DEFAULT_LANGUAGE and CAT_DEFAULT_DIRECTION to fa and rtl. No GitHub Variables or physical dotenv file are required. The PR workflow validates the safe example and uses synthetic fixtures. It receives no product or signing secrets.

The job stages private material under RUNNER_TEMP, uses a temporary keychain and restores the search list on exit. Keychain commands receive passwords through standard input. The loader excludes CAT_* from child environments. The asset downloader alone receives the read-only asset token as GH_TOKEN. Never share private signing logs or raw Bazel output.

The loader stages a Base64 PEM in a private temporary directory with mode 0600 through patch application. Make.py receives an automatically generated 0600 JSON file under a unique private .work/build-* directory. Upstream also writes build-input/configuration-repository/variables.bzl and copies profiles there. The build uses a per-run Bazel user root and removes the entire temporary build directory on success or failure. Make.py maps --bazelUserRoot to --output_user_root. Leave --cacheDir (disk cache) and --cacheHost (remote cache and downloader) unset. Avoid system or user Bazel RC settings that enable them. Compiled state can contain private values. This trades repeated compilation and external downloads for isolation. Initialized Git dependencies with matching origins and commits are copied locally without hardlinks and recursively checked. A hard kill can leave private files behind. Inspect only the abandoned run directory after confirming no active build. A separate prepare command intentionally retains its patched source under .work/.

The GitHub CLI requires authentication and a clean HEAD matching the remote default branch. It dispatches via the [workflow API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event), reads the returned run ID and watches only that run. If the response lacks an ID, inspect Actions before manually retrying. Use download with the exact ID to recover a finished run. The CLI checks the workflow path, SHA, artifact name, hashes, metadata and signature. Verify on macOS.

## Output

build/<layer>/<run-id>/ holds Cat.ipa, optional Cat.DSYMs.zip, build.log, build-info.json, patch-report.json and checksums.sha256. Start metadata precedes input validation. Failures record a stage, exit code and exception category. Make.py phase labels are inferred from output and can be approximate. Local diagnostics.log is mode 0600 and retains filtered compiler messages. Keep it private. CI publishes only allowlisted artifacts and controlled build.log milestones. Failed runs upload only safe metadata and build.log. Metadata includes the manifest hash, fixed locale settings and build evidence. It excludes product identity, endpoint, key material, private paths and asset fingerprints. Failed runs cannot pass verify. The local verifier reads CAT_APP_NAME, CAT_APP_BUNDLE_ID and CAT_APP_URL_SCHEME. Signed verification also reads CAT_APP_TEAM_ID. Unsigned runs require explicit verify --mode unsigned and status package-verified with signature_verified false. A metadata change alone cannot switch the signed verifier to package-only checks. It checks the ordered manifest plan, versions, Icon Composer metadata, ARM64 device executables, extensions, App Group and provisioning entitlements. A nonempty Persian catalog is required only when localization was selected. Review rendered icon appearance separately. Checksums establish integrity within a run. No byte-identical rebuild guarantee is made.
