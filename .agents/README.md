# Cat engineering

Read ../AGENTS.md first. Select a role below and load its skill from skills/<name>/SKILL.md. Follow workflows/issue-to-pr.md and use templates directly in GitHub. These are portable instructions. Codex discovers AGENTS.md and .agents/skills automatically. The .codex/agents/*.toml adapters load role files when delegation is authorized. In a single-agent runtime read the role and skill explicitly. Never count a self-review as independent approval.

| Role | Skill |
|---|---|
| orchestrator | upstream-layer-resolution |
| software-engineer | patch-development |
| ios-build-engineer | ios-build-and-signing |
| mtproto-engineer | cat-backend-integration |
| localization-engineer | localization-and-rtl |
| reviewer | patch-development plus the affected domain |

Start from an issue, then read the pinned manifest, evidence in docs/ and previous handoff. Respect local build restrictions even when upstream guides suggest otherwise.
