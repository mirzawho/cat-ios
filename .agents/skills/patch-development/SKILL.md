---
name: patch-development
description: Implement or review Cat CLI operations and layer patches.
---

# patch-development

Read cli.json and the step contract. Use a clean generated workspace. Assert exact matches and expected changes. Use structured resource edits and git apply --check for diffs. Test missing anchors, invalid inputs and failure reporting. Run python3 -m unittest discover -s tests and python3 -m cli plan --layer 233. Verify changed files against the report.
