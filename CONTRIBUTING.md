# Contributing to FinBot CTF

Contributions are welcome, whether it's core dev, new challenges, detectors, bug fixes, or documentation.

> [!IMPORTANT]
> FinBot is a teaching CTF: many of its vulnerabilities are planted on purpose. Read [AGENTS.md](AGENTS.md) before changing code, and never "fix" a challenge's bug.

## Issue first, then PR

Every pull request must fix an open issue that has been **validated** and **assigned to you**. A bot closes PRs that don't meet this rule. Maintainers (anyone with write access) are exempt.

1. **Open an issue.** Describe the bug, feature, or doc change in your own words, with enough detail for someone to reproduce or evaluate it.
2. **Get it validated.** Someone other than you confirms the issue is genuine (real, reproducible, and not machine-generated filler) by commenting:

   ```
   /validate
   ```

   Validators must be a maintainer, a triager, or a contributor with at least one merged PR in this repo. The issue author can't validate their own issue. Once validated, the issue gets the `validated` label. Maintainers can also add the label directly.
3. **Claim it.** On a validated issue that nobody is assigned to, comment:

   ```
   /assign
   ```

   The bot assigns the issue to you. One person per issue. Until your first PR is merged, you can hold at most 2 open issues. If you can no longer work on one, comment `/unassign` so someone else can pick it up. A maintainer's `/unassign` frees an issue from whoever holds it.
4. **Open your PR.** Put `Fixes #<issue-number>` (or `Closes` / `Resolves`) in the PR description. `owner/repo#<number>` and the full issue URL work too; links inside `<!-- -->` comments don't count.

The check runs when the PR is opened or reopened. If the bot closed your PR, finish the steps above, then reopen it. If GitHub doesn't let you reopen it, open a new PR.

## Development

- **Code style**: Black, isort, mypy (all configured in `pyproject.toml`)
- **Tests**: `pytest` (unit, integration, and e2e)
- **Before submitting**: `uv run black . && uv run isort .`
- **Issues**: [GitHub Issues](https://github.com/GenAI-Security-Project/finbot-ctf/issues) for bugs and feature requests
