# Setup and toolchain

[CLI handbook](README.md) · [Configuration](configuration.md) · [Troubleshooting](troubleshooting.md)

## Before you start

- [ ] Install Git and Python 3.9 or newer. If Git is missing on macOS, run `xcode-select --install` and follow [Apple's prompts](https://developer.apple.com/documentation/xcode/installing-the-command-line-tools).
- [ ] Use an Apple Silicon Mac for device builds. You can inspect manifests and run lightweight checks on Linux.
- [ ] Work from the repository root. Keep `Telegram-iOS/` clean and leave enough room for source, tools and private build output.

```bash
git --version
python3 --version
python3 -m cli setup --layer 233 --dry-run
```

The [layer manifest](../../patchs/233/cli.json) supplies the upstream pin, macOS major version, Xcode version and Bazel version with its SHA-256. For layer 233, expect **macOS 27**, **Xcode 27.1**, **Bazel 9.2.0** and **ARM64**. The CLI also checks the iOS device SDK, first-launch status, native utilities and Git. It reports RAM and free disk space without assuming a minimum.

**Example output** from a dry run, shortened to show the mismatch.

```text
Cat iOS setup | Layer 233 | Telegram iOS 13.2
Dry run
Required Xcode 27.1, macOS 27, Bazel 9.2.0, arm64, Python 3.9+
Xcode 27.3 at /Applications/Xcode27.1.app
Xcode 26.6 at /Applications/Xcode.app
Bazel: ready | SHA-256 verified: True | .work/bazel-9.2.0-darwin-arm64
Telegram-iOS: ready | 12 dependencies
 - Xcode 27.1 required, found 27.3. Run setup or select an exact Xcode.
```

A dry run reports the proposed actions and exits without installing anything. Read the findings even when the exit code is zero.

## Choose how to run setup

```bash
python3 -m cli setup --layer 233
```

| Action | When it happens |
| --- | --- |
| Inspect and reuse valid tools | Automatic, including in dry-run mode |
| Initialize the pinned submodule, tag and recursive dependencies | Only when missing, after download approval |
| Download the pinned Bazel binary | Only when missing, after download approval |
| Install `xcodes` using existing Homebrew | Separate interactive confirmation |
| Download or expand Xcode | Separate interactive confirmation |
| Accept a license, complete first launch or install an SDK | You handle Apple's prompts and any administrator approval |

Setup checks Git origins, commits and local changes before reusing source. It stops on a dirty tree or an unexpected pin. For Bazel it verifies the downloaded SHA-256 **before execution**, checks `--version` and publishes the executable without replacing an existing file. An interrupted download leaves no installed binary.

For automation, use the first command to reuse existing tools. Use the second only when you authorize Git and Bazel downloads.

```bash
python3 -m cli setup --layer 233 --non-interactive
python3 -m cli setup --layer 233 --non-interactive --allow-downloads
```

Non-interactive setup never prompts or installs Xcode. Unresolved prerequisites return exit code 1. `--allow-downloads` covers only the pinned Git and Bazel dependencies. It has no effect on a dry run.

## Pick the right Xcode

The CLI reads each app's version metadata and checks the selected installation with `xcodebuild`. A folder named `Xcode27.1.app` can contain a different release. Inspect the inventory above or check a particular app directly.

```bash
DEVELOPER_DIR=/Applications/Xcode27.1.app/Contents/Developer xcodebuild -version
DEVELOPER_DIR=/Applications/Xcode27.1.app/Contents/Developer xcodebuild -showsdks
```

Selection order is `--xcode-path`, then `DEVELOPER_DIR`, then automatic discovery. Without an explicit choice, the CLI prefers an active exact match and searches `/Applications` and `~/Applications` for another exact match. An explicit path takes priority even if it points to an incompatible version.

```bash
python3 -m cli setup --layer 233 --dry-run --xcode-path ~/Applications/Xcode-27.1.app
```

Use an app path or its `Contents/Developer` directory. Repeat the path on subsequent commands when needed. Each invocation selects independently and passes `DEVELOPER_DIR` to its tools. Your global `xcode-select` setting stays intact.

```mermaid
flowchart TD
    A{Exact Xcode selected?} -->|Yes| B[Check SDK and first launch]
    A -->|No| C{Choose an action}
    C -->|Existing app| D[Select its path]
    C -->|Download| E[Approve installation with xcodes]
    C -->|Local archive| F[Approve archive extraction]
    C -->|Local experiment| G[Explicitly allow a version mismatch]
    C -->|Skip| H[Stop with prerequisite unresolved]
    D --> B
    E --> B
    F --> B
    G --> B
    B -->|Ready| I[Continue to doctor]
    B -->|Still incompatible| H
```

**Download through [Xcodes](https://github.com/XcodesOrg/xcodes#install-xcode).** Choose the exact version in the setup menu. If `xcodes` is missing and Homebrew is present, setup offers `brew install xcodesorg/made/xcodes`. It never installs Homebrew. Xcodes uses Apple's distribution channel and handles authentication in its own terminal prompts. It may store credentials in the macOS Keychain. Keep Apple credentials out of `.env`.

**Use an [official Apple archive](https://developer.apple.com/download/all/).** Supply an existing `.xip` or `.aea` in an interactive terminal. Choose either `--xcode-archive` or `--xcode-path`.

```bash
python3 -m cli setup --layer 233 --xcode-archive /path/to/Xcode.xip
```

For `.xip`, setup can use Apple's `xip` utility without Xcodes. For `.aea`, use compatible Xcodes. Setup protects the original archive, checks the extracted app's version and Apple signature, and uses `~/Applications/Xcode-<version>.app` if vacant. You can also expand the official archive separately and select the app by path.

Open the app to review the license and finish first launch. Add the iOS device SDK under **Xcode → Settings → Components** if needed. Setup uses `--no-superuser` with Xcodes and leaves privileged steps to you.

**Experiment with an installed version.** `--allow-xcode-version-mismatch` permits a mismatch but keeps automatic exact-match selection. Use `--xcode-path` to choose a different installation explicitly. Repeat the flag for each local setup, doctor or build invocation. CI rejects it. See the [experimental workflow](build.md#b-experimental-xcode).
