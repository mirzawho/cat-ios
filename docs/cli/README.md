# Cat iOS CLI handbook

Run `python3 -m cli` from the repository root. The CLI checks your Mac, selects the upstream revision for an API layer, applies Cat patches in a private checkout and builds an iPhone package when you ask it to.

> [!IMPORTANT]
> Layer 233 is **unverified**. Its [manifest](../../patchs/233/cli.json) pins Telegram iOS `release-13.2`. A successful check says nothing about installation or Cat connectivity. Keep test builds private.

## Quick start

**1. Inspect a fresh checkout.** Start with Git and Python 3.9 or newer. On a Mac without Git, follow the [bootstrap steps](setup.md#before-you-start).

```bash
git clone https://github.com/mirzawho/cat-ios.git
cd cat-ios
python3 -m cli list
python3 -m cli validate
python3 -m cli setup --layer 233 --dry-run
```

**2. Prepare dependencies.** Run the interactive command when you're ready to approve any required downloads. You can do this without Cat credentials.

```bash
python3 -m cli setup --layer 233
```

**3. Check your inputs.** Follow [Configuration](configuration.md) to create `.env` and add the approved public key and logo. This example uses the unsigned path, which needs no Apple Team ID or provisioning profiles.

```bash
python3 -m cli plan --layer 233 --mode unsigned
python3 -m cli doctor --layer 233 --mode unsigned
```

Check `missing` in the plan even if the command exits successfully. Doctor checks the selected inputs, source and tools together. If Xcode is the only blocker, you can still inspect the patched source.

**4. Prepare a private source tree.** This step is optional. The CLI prints the path to the checkout and leaves it available for inspection.

```bash
python3 -m cli prepare --layer 233 --mode unsigned
```

Stop here if you only need source. When you're ready for a device build, choose a [build workflow](build.md). Each build starts with a new checkout.

## From checkout to device

```mermaid
flowchart TD
    A[Setup] --> B[Configure Cat]
    B --> C[Plan]
    C --> D[Doctor]
    C --> E[Prepare source for inspection]
    D --> F[Build IPA from a fresh checkout]
    F --> G[Verify the original package]
    G -->|Unsigned| H[External signing]
    G -->|Signed| I[Authorized device installation]
    H --> I
    I --> J[Separate runtime checks]
```

The source inspection branch ends at `prepare`. A build compiles and packages the app. In signed modes it also signs the app. For an unsigned IPA, the signing tool handles that step later. Installation always happens outside Cat CLI.

## Find the right command

| Goal | Commands | Guide |
| --- | --- | --- |
| Check a layer or plan | `list`, `validate`, `plan` | [Command reference](commands.md) |
| Get the required tools | `setup` | [Setup](setup.md) |
| Check private inputs and readiness | `doctor` | [Configuration](configuration.md) |
| Inspect source or translations | `source`, `prepare`, `translations` | [Source and catalogs](commands.md#source-and-catalogs) |
| Package or check a run | `build`, `verify`, `download` | [Builds and artifacts](build.md) |
| Sign a private copy externally | `verify`, then Sideloadly | [Sideloadly](sideloadly.md) |

For a failed check, start with [Troubleshooting](troubleshooting.md). For the underlying constraints, see [layer notes](../../patchs/233/README.md), [build and signing details](../build.md) and [acceptance criteria](../acceptance.md).
