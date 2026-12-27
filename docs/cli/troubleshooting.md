# Troubleshooting

[CLI handbook](README.md) · [Command reference](commands.md) · [Setup](setup.md) · [Build workflows](build.md)

Start with the earliest failing check. Run these from the repository root for an unsigned build. For signed development, use `--mode development` and pass `--signing config/signing` to doctor.

```bash
python3 -m cli setup --layer 233 --dry-run
python3 -m cli plan --layer 233 --mode unsigned
python3 -m cli doctor --layer 233 --mode unsigned
```

A clean inventory can coexist with missing product inputs. Read the `toolchain_issues`, `source_issues` and `signing_issues` lists and the plan's `missing` field separately.

## Xcode and Bazel

| Symptom | What to check | Next step |
| --- | --- | --- |
| Xcode 27.1 missing | No exact match or an explicit path overrides discovery | Run `setup --layer 233` and choose an exact app or [official archive](setup.md#pick-the-right-xcode). |
| Folder name and version disagree | The app has been renamed or updated | Use `xcodebuild -version` with that app's `DEVELOPER_DIR`. Select by actual version. |
| First launch requires interaction | License or component setup is pending | Open the selected app, review Apple's prompts and repeat the dry run. |
| No iOS device SDK | Only simulator SDKs are available | Install the iOS SDK in **Xcode → Settings → Components**. Check `xcodebuild -showsdks` for `iphoneos`. |
| Missing Bazel | The pinned executable is absent from `.work/` | Run interactive setup and approve the download. A global Bazel or Bazelisk does not satisfy this check. |
| Bazel checksum mismatch | The existing binary differs from the manifest | Do not execute it. Preserve the file separately for inspection, then let setup fetch the pinned binary. |
| Bazel is not executable | Permissions changed | Confirm the dry run reports a verified checksum. Restore owner execute permission only on the verified file and recheck. |
| Experimental build fails | The installed version may be incompatible | Check the recorded versions and failure stage. Recheck with the exact Xcode before another authorized build. |

## Source and patches

```bash
git submodule status --recursive
git -C Telegram-iOS status --short
python3 -m cli validate
```

| Symptom | Likely cause | Next step |
| --- | --- | --- |
| Git download fails | Network, DNS or repository access problem | Check GitHub reachability and configured origins. Retry `setup --layer 233` after resolving access. |
| Missing submodule or tag | Incomplete initialization | Use setup to initialize the pinned dependencies. Check for local work first. |
| Dirty checkout or unexpected HEAD | Local changes or an incompatible upstream checkout | Preserve the work and inspect the Gitlink and origin. Use a separate clean clone if necessary. |
| Unregistered `Telegram-iOS/` tree | Files occupy the submodule path | Preserve that tree separately before initialization. |
| Missing device patches | A diagnostic selection reached a device check | Use the four defaults. Include `localization` if selecting `rtl`. |
| Another operation holds the lock | Setup, preparation or a build is active | Let the other operation finish. Keep the lock file in place. |

## Private inputs

Read the [field table](configuration.md) before changing configuration. Inspect only variable names and error messages in shared reports.

| Symptom | Likely cause | Next step |
| --- | --- | --- |
| Missing variables | Blank fields or process overrides | Fill the named fields privately. Check whether an empty process value overrides your file. |
| Dotenv permissions too broad | Group or other access | Run `chmod 600 .env` on the private file you actually use. |
| Dotenv rejected | Tracked file, symlink, duplicate key or invalid syntax | Use an ignored regular file or a path outside the repo. Check the reported line. |
| Missing or invalid RSA key | Wrong file, incomplete Base64 or both sources set | Choose one approved 2048-bit public PEM. Clear the unused source. |
| RSA SPKI SHA-256 mismatch | Wrong key or expected fingerprint | Stop. Confirm the key and digest independently with the backend owner. |
| Logo rejected | Wrong dimensions, format or alpha channel | Export a 1024 × 1024 PNG with no alpha channel. |
| Missing Team ID | Signed mode is selected | Supply the approved team for development. For external signing, use `--mode unsigned` consistently. |
| Profile error | Expired profile, wrong team, missing group or no common certificate or device | Check [all seven profiles](build.md#c-apple-development-signing) and rerun signed doctor. |
| Catalog failure | Invalid syntax, missing keys or placeholders | Run [translations](commands.md#source-and-catalogs) against the pinned English catalog. |

Check the default artwork locally. Doctor checks the PNG header. The logo patch checks the dimensions and alpha channel during preparation.

```bash
sips -g format -g pixelWidth -g pixelHeight -g hasAlpha config/logo.png
```

## Failed builds and verification

Find `build/233/RUN_ID/` using the ID printed by the command. Start with `build-info.json` and `build.log`. For local compiler errors, inspect `diagnostics.log` privately. Stage labels inferred from upstream output can be approximate.

| Symptom | Next step |
| --- | --- |
| Build stopped before creating an IPA | Check the stage and exit code. Resolve the first reported failure. A failed run cannot pass verification. |
| Expected a verified signed build | For an unsigned run, repeat `verify` with `--mode unsigned`. |
| Checksum or metadata mismatch | Use the intact original folder and matching manifest. Never edit hashes to make a run pass. |
| Unsigned bundle contains signing files or extensions | Check that the original came from the unsigned workflow. Keep external signing output separate. |
| App identity mismatch | Check the expected name, bundle ID and scheme against the approved configuration. Signed runs also need the original team. |
| GitHub download fails | Check the exact numeric run ID, successful manual dispatch, access and retention. If the local folder exists, verify it directly. |

```bash
python3 -m cli verify --layer 233 --mode unsigned --run-id RUN_ID
```

For a failure after external signing, use [Sideloadly's installation log and device checks](sideloadly.md#5-check-the-device-separately). Keep the original package and its evidence intact.
