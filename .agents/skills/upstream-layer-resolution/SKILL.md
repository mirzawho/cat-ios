---
name: upstream-layer-resolution
description: Resolve a Telegram layer or review a new upstream pin.
---

# upstream-layer-resolution

Resolve the release tag to a commit with git ls-remote and verify the peeled SHA. Read submodules/TelegramCore/Sources/State/Serialization.swift, versions.json and submodules/TelegramApi/BUILD. Identify checked-in API or SwiftTL inputs. Compare schema and generated API against the Cat contract. Record blob IDs and toolchain in cli.json. Use python3 -m cli doctor --layer N and workflows/layer-upgrade.md.
