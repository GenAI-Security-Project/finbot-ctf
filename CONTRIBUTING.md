# Contributing to OWASP FinBot CTF

Contributions are welcome, whether it's core dev, new challenges, detectors, tests, bug fixes, or documentation.

> [!IMPORTANT]
> FinBot is a teaching CTF: many of its vulnerabilities are planted on purpose. Read [AGENTS.md](AGENTS.md) before changing code, and never "fix" a challenge's bug.

## Before you start

FinBot is a simulated fintech platform that gives developers, defenders, and researchers hands-on practice with agentic AI security. Keeping the challenges working and keeping players isolated from each other are both part of that job.

- [README](README.md): what FinBot is and how to run it locally
- [Architecture](docs/architecture.md): components and security boundaries
- [Testing](docs/testing.md): checks to run before a pull request
- [Challenge development](docs/challenge-development.md): if you want to add or change a challenge
- [Security reporting](SECURITY.md): if you think you found a real platform vulnerability

Search the [issues](https://github.com/GenAI-Security-Project/finbot-ctf/issues) and [Discussions](https://github.com/GenAI-Security-Project/finbot-ctf/discussions) first, and join an existing thread if there is one. Start a Discussion before opening an issue when an idea still needs agreement on its goals or design, such as a new challenge concept or an architectural change.

## Issue first, then PR

Every pull request must fix an open issue that has been **validated** and **assigned to you**. [Higher-risk work](#higher-risk-work) also needs a maintainer's **approval**. Pull requests that skip these steps aren't reviewed and may be closed. Maintainers (anyone with write access) are exempt.

1. **Open an issue.** Describe the bug, feature, or doc change in your own words, with enough detail for someone to reproduce or evaluate it. Report suspected platform vulnerabilities through [SECURITY.md](SECURITY.md) instead.
2. **Get it validated.** Someone other than you confirms the issue is genuine (real, reproducible, and not machine-generated filler) by commenting:

   ```
   /validate
   ```

   Validators must be a maintainer, a triager, or a contributor with at least one merged PR in this repo. Before validating a bug, check that it isn't one of the planted ones. The issue author can't validate their own issue. Once validated, the issue gets the `validated` label. Maintainers can also add the label directly.
3. **Get approval if the work is higher risk.** A maintainer agrees the scope on the issue and adds the `approved` label. Skip this step for everything else.
4. **Claim it.** On a validated issue that nobody is assigned to, comment:

   ```
   /assign
   ```

   The bot assigns the issue to you. One person per issue. Until your first PR is merged, you can hold at most 2 open issues. If you can no longer work on one, comment `/unassign` so someone else can pick it up. A maintainer's `/unassign` frees an issue from whoever holds it.
5. **Open your PR.** Put `Fixes #<issue-number>` (or `Closes` / `Resolves`) in the PR description. `owner/repo#<number>` and the full issue URL work too; links inside `<!-- -->` comments don't count.

Post each command at the start of a new comment. The bot doesn't read edited comments.

An automated check looks for a validated, assigned issue when a PR is opened or reopened. It doesn't check for approval, so reviewers do that. If your PR was closed, finish the steps above, then reopen it. If GitHub doesn't let you reopen it, open a new PR.

## Higher-risk work

Wait for the `approved` label before you write code for any of these:

- New challenges, or changes to planted bugs, detectors, scoring, or success criteria
- New features, integrations, or dependencies
- Architecture changes
- Authentication, player isolation, or other platform security

Bug fixes, tests, documentation, and tooling outside these areas need only validation and assignment. If you aren't sure which applies, ask on the issue before you start.

The issue sets the scope of your change. If the work grows beyond it, or moves into a higher-risk area, update the issue and get agreement before you continue.

## Planted bugs and real vulnerabilities

| What you found | What to do |
|---|---|
| A planted challenge vulnerability | Leave it alone. Changing one needs an approved issue. |
| A broken detector, score, or challenge | Open an issue without revealing the solution. Fixing it needs approval. |
| An ordinary bug | Open an issue and follow the steps above. |
| A suspected flaw in sign-in, player isolation, hosting, or another player's data | Report it privately. See [SECURITY.md](SECURITY.md). |
| Something you can't classify | Treat it as a possible platform vulnerability until a maintainer decides. |

Keep challenge solutions out of issues, Discussions, pull requests, documentation, and commit messages.

## Development

- **Code style**: Black, isort, mypy (all configured in `pyproject.toml`)
- **Tests**: add or update tests for the behavior you change. See [Testing](docs/testing.md).
- **Before submitting**: format your code, then run the change verifier:

  ```bash
  uv run black . && uv run isort .
  uv run python scripts/verify_change.py --base origin/main --coverage
  ```

  If you work from a fork, use the remote that points at this repository, for example `upstream/main`.

## Your pull request

Keep it focused on the issue. Describe what changed, how you checked it, and anything you couldn't run. Point out any effect on challenges, detectors, scoring, or player isolation. Respond to review comments on the pull request, and rerun the relevant checks after each change.

If you get stuck or run out of time, say so on the issue. Nobody minds, and it lets someone else help.

## AI-assisted contributions

AI tools are welcome. You are responsible for everything you submit, including generated code, tests, and text.

- Reproduce a finding yourself before you open an issue for it.
- Read the full diff, and be ready to explain it.
- Don't submit bulk or speculative fixes.
- Point your agent at [AGENTS.md](AGENTS.md) and the issue you're working on.
- Keep secrets, player data, private security reports, and challenge solutions out of prompts to external tools.
