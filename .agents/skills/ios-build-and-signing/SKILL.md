---
name: ios-build-and-signing
description: Inspect Cat build prerequisites, signing or IPA evidence.
---

# ios-build-and-signing

Read docs/build.md and pinned Make.py before invoking. Start with python3 -m cli setup --layer 233 --dry-run. Confirm the actual Xcode and first-launch status, SDK and pinned Bazel. Never run an installer without approval. For experimental local work require the explicit override per invocation. Use doctor --layer 233 --signing PATH to check the active Xcode, Bazel digest, app identity and seven matching profiles. Inspect private diagnostics.log locally and report only controlled stages and exit codes. Never enable shared Bazel caches. Require explicit build selection and protected signing. Verify the exact run with python3 -m cli verify --layer 233 --run-id ID. Inspect entitlements and record installation separately.
