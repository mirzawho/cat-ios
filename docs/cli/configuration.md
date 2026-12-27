# Private configuration

[CLI handbook](README.md) · [Setup](setup.md) · [Build workflows](build.md)

Setup works without product data. For a plan or a build, use the [tracked template](../../.env.example) and values approved for your Cat environment. The examples below show formats only.

## Create your local file

```text
cat-ios/
├── .env                         # Private, ignored
├── .env.example                 # Tracked template
├── config/
│   ├── logo.png
│   ├── server_rsa_public_key.pem
│   ├── fa.strings               # Optional
│   └── signing/
│       └── profiles/            # Signed local builds only
├── Telegram-iOS/                # Pinned upstream
└── patchs/                      # Layer manifests and patches
```

Create `.env` only if the path is unused. The guard preserves an existing file or symlink.

```bash
if [ ! -e .env ] && [ ! -L .env ]; then
  (umask 077; cp .env.example .env && chmod 600 .env)
fi
git check-ignore .env config/logo.png config/server_rsa_public_key.pem
```

> [!WARNING]
> Dotenv is plaintext. Edit it privately, keep it out of shared backups and never paste it into an issue or log. Use a regular UTF-8 file up to 64 KiB, with no group or other permissions. Inside the repository the file must be ignored and untracked. Symlinks are rejected.

Use one `KEY=value` per line. Blank lines and comments are fine. Quote values containing spaces or comment characters. Unknown keys, duplicates and malformed entries fail. The CLI reads data without shell execution or variable expansion.

**Precedence** runs from explicit process variables, including empty values, to `.env`, then built-in defaults. `--env-file PATH` replaces the default file for that invocation. Asset paths still start at the repository root. Use simple relative paths without symlinks or parent traversal.

```bash
python3 -m cli plan --layer 233 --mode unsigned --env-file config/test.env
```

## Server and RSA key

| Variable | Purpose | Required when | Example format |
| --- | --- | --- | --- |
| `CAT_SERVER_HOST` | Cat endpoint as an IPv4 literal | Server patch | `192.0.2.10` (documentation address) |
| `CAT_SERVER_PORT` | TCP port | Server patch | `1–65535` |
| `CAT_SERVER_DC_ID` | Initial logical datacenter | Server patch | `1–5` for layer 233 |
| `CAT_SERVER_RSA_SHA256` | Approved fingerprint | Server patch | 64 lowercase hex digits |
| `CAT_SERVER_RSA_PUBLIC_KEY_FILE` | Public PEM path | File source | `config/server_rsa_public_key.pem` |
| `CAT_SERVER_RSA_PUBLIC_KEY_B64` | Encoded public PEM | Base64 source | One Base64 line |

Enter a numeric IPv4 address. Hostnames, multicast addresses and the unspecified address are rejected.

Use the approved **2048-bit RSA public key**. The CLI accepts a single `PUBLIC KEY` or `RSA PUBLIC KEY` PEM. Choose one source.

- **Local file** — keep the template's file path and leave the Base64 field empty. If the file variable is absent and no Base64 value is set, the CLI uses the default path.
- **Base64** — encode the entire PEM, including its header and footer. Clear the template's file value or leave the file variable unset. Two nonempty sources fail. The CLI stages a private temporary PEM for validation and removes it afterward.

Obtain the expected SHA-256 of the DER **SubjectPublicKeyInfo** independently from a trusted owner. A digest calculated from the same unverified download cannot authenticate that key. The public key stays out of Git for operational privacy. Anyone with the IPA can recover it.

## App identity and assets

| Variable | Purpose | Required when | Example format |
| --- | --- | --- | --- |
| `CAT_APP_BUNDLE_ID` | Independent bundle ID | Identity, verification | `com.example.catdev` |
| `CAT_APP_TEAM_ID` | Apple signing team | Signed identity and verification | 10 uppercase letters or digits |
| `CAT_APP_API_ID` | Cat backend API ID | Identity patch | `1–2147483647` |
| `CAT_APP_API_HASH` | Cat backend API hash | Identity patch | 32 hex digits |
| `CAT_APP_URL_SCHEME` | App links | Identity, verification | `cat-demo` |
| `CAT_APP_NAME` | Display name | Name patch, verification | `Cat` (default) |
| `CAT_APP_APPSTORE_ID` | Store listing | Optional | Positive decimal ID |
| `CAT_APP_LOGO_FILE` | Launcher artwork | Logo patch | `config/logo.png` |
| `CAT_LOCALIZATION_STRINGS_FILE` | Persian catalog | Localization | `config/fa.strings` |
| `CAT_DEFAULT_LANGUAGE` | Initial language | Localization | `fa` |
| `CAT_DEFAULT_DIRECTION` | Layout direction | RTL | `rtl` |

Use Cat's backend credentials and a distinct app identity. The name is 1–32 ASCII letters, digits, spaces or hyphens, starting with a letter or digit. Use a unique lowercase scheme of 2–41 characters. The CLI rejects reserved schemes and Telegram branding in the name or bundle ID.

Use a **1024 × 1024 PNG with no alpha channel**, even if all pixels look opaque. The four default device patches need no Persian catalog. Only `fa` and `rtl` are accepted when their respective patches are enabled.

For unsigned mode, leave the team field empty and omit `--signing`. For signed local builds, supply `--signing config/signing` and the [seven profiles](build.md#c-apple-development-signing). To verify an existing run, supply the expected name, bundle ID and scheme. Signed verification and downloads also require the team ID.

## Protected GitHub environments

The private workflow reads process variables directly. It skips the default `.env` and uses protected environment secrets. The public repository can run validation only.

| Secret group | Names and contents |
| --- | --- |
| Server | `CAT_SERVER_HOST`, `CAT_SERVER_PORT`, `CAT_SERVER_DC_ID`, `CAT_SERVER_RSA_PUBLIC_KEY_B64`, `CAT_SERVER_RSA_SHA256` |
| Identity | `CAT_APP_NAME`, `CAT_APP_BUNDLE_ID`, `CAT_APP_TEAM_ID`, `CAT_APP_API_ID`, `CAT_APP_API_HASH`, `CAT_APP_URL_SCHEME`, optional `CAT_APP_APPSTORE_ID` |
| Profiles | `CAT_PROFILES_B64` — Base64 ZIP of seven profiles at its root |
| Certificate | `CAT_P12_B64` and `CAT_P12_PASSWORD` — signing identity with private key and its password |
| Assets | `CAT_ASSETS_TOKEN` (read-only), `CAT_ASSETS_REPO`, `CAT_ASSETS_ID` (numeric release asset ID), `CAT_ASSETS_SHA256` (ZIP digest) |

The asset ZIP contains `logo.png` and, if selected, `fa.strings` at its root. The workflow supplies asset paths and locale defaults. Keep `CAT_SERVER_RSA_PUBLIC_KEY_FILE` unset in CI. The inputs `CAT_LAYER`, `CAT_MODE`, `CAT_PATCHES` and `CAT_NUMBER` come from dispatch, not the dotenv file. See the [protected workflow](../../.github/workflows/ipa.yml) and [signing notes](../build.md#github-setup).

## Migrating from private JSON

Keep the old `config/config.json` and any existing `.env` intact. Transfer the server and app fields privately into the corresponding variables above. Map language, direction and strings file to the three localization fields. Prefix paths formerly relative to `config/` with `config/`. Leave optional nulls empty. Confirm the fingerprint independently and run `plan` and `doctor` before retiring the old file with owner approval.
