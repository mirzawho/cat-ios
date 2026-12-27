# Command reference

[CLI handbook](README.md) · [Setup](setup.md) · [Configuration](configuration.md) · [Troubleshooting](troubleshooting.md)

Run commands from the repository root. Every subcommand accepts `--help`. Replace `RUN_ID` with the identifier printed by your build.

```bash
python3 -m cli --help
python3 -m cli build --help
```

## Menu and inspection

| Command | When to use it | File effects |
| --- | --- | --- |
| `python3 -m cli` | Choose a layer and an operation interactively | Depends on your choice |
| `list` | See layers, status, pins and patch defaults | Read-only |
| `validate` | Check manifests, Gitlink, example configuration and patch syntax | Read-only checks |
| `plan` | Review selected inputs and missing device patches | Read-only |
| `doctor` | Check tools, source, product inputs and signing readiness | Inspection with temporary validation files |

The menu offers `setup`, `doctor`, `prepare`, `build`, `verify` and `download`. It asks for confirmation before a build. Use subcommands directly for reproducible flags or automation.

```bash
python3 -m cli
python3 -m cli list
python3 -m cli validate
```

## Arguments at a glance

**`--layer LAYER` is required** for every command below. The required column lists additional arguments. A dash means none.

| Command | Required beyond layer | Optional flags |
| --- | --- | --- |
| `setup` | — | `--dry-run` or `--non-interactive`, `--allow-downloads`, `--xcode-path` or `--xcode-archive`, `--allow-xcode-version-mismatch` |
| `source` | — | — |
| `plan` | — | `--patches`, `--mode`, `--env-file` |
| `doctor` | — | `--patches`, `--mode`, `--env-file`, `--signing`, `--xcode-path`, `--allow-xcode-version-mismatch` |
| `prepare` | — | `--patches`, `--mode`, `--env-file`, `--xcode-path` |
| `build` | `--runner`, `--build-number`, `--signing` for signed local builds | `--patches`, `--mode`, `--env-file`, `--xcode-path`, `--allow-xcode-version-mismatch`, `--github-runner` |
| `verify` | `--run-id`, `--mode unsigned` for unsigned packages | `--env-file`, `--mode` for an explicit signed mode |
| `download` | `--run-id` | `--env-file` |
| `translations` | `--source` | `--catalog`, `--previous`, `--env-file` |

- `--mode` defaults to `development` for plan, doctor, prepare and build. Doctor and prepare also accept `unsigned`. Plan and build additionally accept `release` subject to the [release gate](build.md#release-gate). Verify defaults to signed checks.
- `--patches` takes comma-separated IDs. The manifest determines execution order. `--env-file` takes a private dotenv path. `--signing` takes a directory containing `profiles/`.
- `--runner` is `local` or `github`. `--github-runner` selects `hosted` (default) or `self-hosted` for GitHub. Use `--build-number` from 1 to 9999. The build number is distinct from the run ID.
- `--xcode-path` selects an app or developer directory. The [setup guide](setup.md) explains archive, download and experimental options.

## Setup, plan and doctor

```bash
python3 -m cli setup --layer 233 --dry-run
python3 -m cli plan --layer 233 --mode unsigned
python3 -m cli doctor --layer 233 --mode unsigned
```

Setup can install tools or initialize dependencies with approval. Plan reports missing inputs by name. Doctor checks readiness and fails on unresolved prerequisites. For signed development, pass `--signing config/signing` and use `--mode development`.

**Example plan excerpt** from the safe template. This diagnostic selection intentionally omits two device patches.

```text
"patches": [
  "server",
  "identity"
],
…
"missing_device_patches": [
  "name",
  "logo"
]
```

```bash
python3 -m cli plan --layer 233 --patches server,identity --env-file .env.example
```

Read both `missing` and `missing_device_patches`. A plan can exit successfully with either list populated. The template example assumes no overriding process variables.

**Example doctor excerpt** from an unsigned check with a mismatched Xcode.

```text
"toolchain_issues": [
  "Xcode 27.1 required, found 27.3. Run setup or select an exact Xcode."
],
"source_issues": [],
…
"signing_issues": []
```

Doctor prints the inventory followed by the plan. An empty signing list is expected for unsigned mode. Review product inputs separately.

## Source and catalogs

```bash
python3 -m cli source --layer 233
python3 -m cli prepare --layer 233 --mode unsigned --patches server,identity
```

`source` creates a clean upstream checkout under `.work/` without product inputs. It checks the pin, tag, API layer and dependencies. It can fetch missing Git objects. `prepare` creates a separate checkout, applies the chosen patches and writes `patch-report.json` alongside the source. Keep the generated tree private.

The diagnostic example needs the server and identity inputs. Device builds also require `name` and `logo`. Add `localization` to enable Persian and `rtl` after it for RTL. Both are off by default.

```bash
python3 -m cli plan --layer 233 --mode unsigned --patches server,identity,name,logo,localization,rtl
```

For catalog review, replace `SOURCE_PATH` with the full checkout path printed by `source`. This read-only check validates the pinned English reference, syntax, keys, onboarding strings and placeholders. Omit `--catalog` to use `CAT_LOCALIZATION_STRINGS_FILE`. Add `--previous` with an older English catalog to see changes.

```bash
python3 -m cli translations --layer 233 --source "SOURCE_PATH" --catalog config/fa.strings
```

## Builds and run IDs

```bash
python3 -m cli build --layer 233 --runner local --mode unsigned --build-number 1
python3 -m cli verify --layer 233 --mode unsigned --run-id RUN_ID
```

Build compiles in a fresh workspace and writes a run folder. Verify reads a specific local run and checks its metadata, hashes and package. Signed checks also inspect signatures and profiles. Read the [build prerequisites](build.md) before starting.

For a successful protected GitHub run, replace `RUN_ID` with its numeric ID. Download verifies the files in a temporary directory before moving them into a new local run folder. It refuses to overwrite an existing run.

```bash
python3 -m cli download --layer 233 --run-id RUN_ID
python3 -m cli verify --layer 233 --run-id RUN_ID
```

**Exit codes** — `0` success, `1` failed check or operation, `2` invalid CLI syntax, `130` cancellation.
