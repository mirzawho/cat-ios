# Build and signing

The manual workflow runs only on a reviewed default branch in a private repository. The current public repository may run validation. Do not put signing resources or private artifacts there. A private build repository or a visibility change requires owner approval. Check branch protection, independent review, protected environments and artifact access before enabling signing.

## Toolchain

Layer 233 requires Xcode 27.1 and macOS 27. Check xcodebuild -version and xcode-select -p. The CLI verifies the Apple Silicon Bazel 9.2.0 binary against versions.json before execution. It uses .work/bazel-9.2.0-darwin-arm64 or downloads the exact upstream release. The global bazel command may be Bazelisk. Use an approved toolchain. No version overrides are used.

The [xcode-27 image](https://github.com/actions/runner-images/blob/main/images/macos/xcode-27-arm64-Readme.md) lists Xcode 27.1. The [hosted runner specification](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) lists 3 cores, 7 GB RAM and 14 GB SSD for standard ARM64. Full source, submodules, Bazel outputs and symbols may exceed that capacity. Record df -h and actual peak disk, memory and duration on the first authorized run. A successful build on this image is unverified.

If necessary, use a dedicated owner-approved, disposable Apple Silicon runner with adequate disk and Xcode 27.1. Restrict its group to the private repository and reviewed ipa.yml on the protected default branch. Require the cat-ios-approved label. Never run PR code on it. Use one runner per machine, isolate signing identities and destroy the temporary VM after execution. See [runner access controls](https://docs.github.com/en/actions/how-tos/manage-runners/self-hosted-runners/manage-access).

## Signed device builds

Development uses debug_arm64 with development profiles. Release uses release_arm64 with registered-device Ad Hoc profiles and requires a runtime-verified layer. Both use the upstream Make.py build, --configurationPath, --codesigningInformationPath, --buildNumber and --outputBuildArtifactsPath. No upload or store submission occurs. Build numbers are 1–9999. Watch embedding is off. The App Store ID is optional here. The API ID and hash belong to Cat, independent of Apple signing.

Use one explicit Apple App ID per bundle and grant the same App Group to the main app and its .Share, .NotificationContent, .NotificationService, .Widget, .SiriIntents and .BroadcastUpload extensions. Keep the seven matching unexpired profiles in SIGNING/profiles/. Make.py requires an aps-environment on the main profile. This entitlement alone does not establish push support. For local builds use the matching signing identity in the operator's keychain. See [Apple registered-device provisioning](https://developer.apple.com/help/account/provisioning-profiles/create-an-ad-hoc-provisioning-profile).

## GitHub setup

Require independent reviewers and restrict cat-development and cat-release environments to the protected default branch. Keep the credentials distinct. Provide these environment secrets through approved private channels.

- CAT_CONFIG_B64 contains base64 of config.json.
- CAT_PROFILES_B64 contains base64 of a ZIP with the seven .mobileprovision files at its root.
- CAT_P12_B64 and CAT_P12_PASSWORD contain the certificate with its signing key and password.
- CAT_ASSETS_TOKEN grants read-only access to the private product asset repository. CAT_ASSETS_REPO, CAT_ASSETS_ID and CAT_ASSETS_SHA256 are environment variables for the repository, exact GitHub release asset ID and SHA-256 of the ZIP. Its root contains logo.png, fa.strings and server_rsa_public_key.pem. Use an existing approved private asset store. The separate asset avoids the [48 KB secret limit](https://docs.github.com/en/actions/reference/security/secrets).

The job validates inputs, stages private material under RUNNER_TEMP, uses a temporary keychain and restores the search list on exit. Use isolated runners because macOS security commands pass passwords to a local process. Secrets are removed from the environment before invoking upstream scripts. Never share private signing logs or raw Bazel output. Private build workspaces may contain API credentials. Retire them securely after the run. Never reuse a failed workspace.

The GitHub CLI requires authentication and a clean HEAD matching the remote default branch. It dispatches via the [workflow API](https://docs.github.com/en/rest/actions/workflows#create-a-workflow-dispatch-event), reads the returned run ID and watches only that run. If the response lacks an ID, inspect Actions before manually retrying. Use download with the exact ID to recover a finished run. The CLI checks the workflow path, SHA, artifact name, hashes, metadata and signature. Verify on macOS.

## Output

build/<layer>/<run-id>/ holds Cat.ipa, optional Cat.DSYMs.zip, build.log, build-info.json, patch-report.json and checksums.sha256. Build logs contain controlled milestones and the exit code. Failed runs record available evidence and cannot pass verify. Verification checks bundle identity, versions, URL schemes, primary icon metadata, Persian resources, extensions, codesign, team, App Group and provisioning entitlements. Review rendered icon appearance separately. Checksums establish integrity within a run. No byte-identical rebuild guarantee is made.
