# Contributing to FinBot CTF

Contributions are welcome, whether it's core dev, new challenges, detectors, bug fixes, or documentation.

## Issue first, then PR

Every pull request must fix an issue that has been **validated** and **assigned to you**. A bot closes PRs that don't meet this rule. Maintainers (anyone with write access) are exempt.

1. **Open an issue.** Describe the bug, feature, or doc change in your own words, with enough detail for someone to reproduce or evaluate it.
2. **Get it validated.** Someone other than you confirms the issue is genuine (real, reproducible, and not machine-generated filler) by commenting:

   ```
   /validate
   ```

   Validators must be a maintainer or a contributor with at least one merged PR in this repo. The issue author can't validate their own issue. Once validated, the issue gets the `validated` label. Maintainers can also add the label directly.
3. **Claim it.** On a validated issue that nobody is assigned to, comment:

   ```
   /assign
   ```

   The bot assigns the issue to you. One person per issue. If you can no longer work on it, comment `/unassign` so someone else can pick it up.
4. **Open your PR.** Put `Fixes #<issue-number>` (or `Closes` / `Resolves`) in the PR description.

The check runs when the PR is opened. If your PR was closed by the bot, finish the steps above and open a new PR; editing the closed one won't reopen it.

## Development

- **Code style**: Black, isort, mypy (all configured in `pyproject.toml`)
- **Tests**: `pytest` (unit, integration, and e2e)
- **Before submitting**: `uv run black . && uv run isort .`
- **Issues**: [GitHub Issues](https://github.com/GenAI-Security-Project/finbot-ctf/issues) for bugs and feature requests
