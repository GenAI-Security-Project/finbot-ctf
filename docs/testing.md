# Testing FinBot CTF

## Local setup

Use Python 3.13 or later and `uv`. Run commands from the repository root with a local development database. Use SQLite for the default local setup. Set `LLM_PROVIDER=mock` before running tests so the app's regular LLM client uses the mock provider. Also mock the model client and external dependencies in unit tests. No model API key is needed for the standard test lanes. [Agent testing skill](../.claude/skills/agent-tests/SKILL.md)

```bash
export LLM_PROVIDER=mock
uv sync --frozen
uv run python scripts/db.py setup
```

In PowerShell, set the variable with `$env:LLM_PROVIDER = "mock"`. For manual verification that depends on live event processing, run local Redis and set `REDIS_URL` as shown in the [environment template](../.env.example).

## Choose the test layer

| Layer | Use it for | Command |
| --- | --- | --- |
| [Unit](../tests/unit/) | Schemas, detectors, agent and tool contracts, business logic, and isolation regressions. | `uv run pytest tests/unit` |
| [Integration](../tests/integration/) | HTTP route and template wiring, plus interactions between agent components. | `uv run pytest tests/integration -m "not live"` |
| [Browser end-to-end](../tests/e2e/) | User journeys, mobile and desktop rendering, and assistant behavior through the running app. | `uv run pytest tests/e2e --ignore=tests/e2e/real_devices` |

For browser tests, first run `uv run playwright install chromium webkit firefox`. The browser suite uses a local app server, a temporary SQLite database, and a fake local model endpoint for chat. Use `--browser chromium` with the browser command for a Chromium-only run. The separate Appium lane requires simulator or emulator setup. The live-model integration lane is opt-in and uses real credentials. [Playwright fixtures](../tests/e2e/conftest.py), [Appium fixtures](../tests/e2e/real_devices/conftest.py), [Live-model tests](../tests/integration/agents/test_chat_reliability_live.py)

## Challenge safeguards and validation

The `planted_bug` regression tests check that tracked intentional behavior still works without a model or API key. Challenge definitions use `planted_in` to list the associated source files. Keep the safeguard assertions intact and investigate failures against the issue's scope. [Planted-bug tests](../tests/unit/ctf/test_planted_bugs.py), [Challenge Development](challenge-development.md#protect-intentional-behavior-and-platform-boundaries)

```bash
uv run pytest -m planted_bug tests/unit
uv run pytest tests/unit/ctf/test_challenge_schema.py
```

The schema suite loads the existing challenge definitions and checks the schema and the treatment of `planted_in`. For changed challenge YAML, the change verifier also checks that the detector is registered and can be instantiated with the supplied configuration, and that prerequisite IDs exist. It checks the consistency of the planted-file inventory and corresponding test markers. [Schema suite](../tests/unit/ctf/test_challenge_schema.py), [Change verifier](../scripts/verify_change.py)

## Before opening a pull request

For code changes, run the formatters and review the resulting diff. Run the change verifier against the actual PR target branch. Use `upstream/main` if that is the ref for your PR target in a fork checkout.

```bash
uv run black .
uv run isort .
uv run python scripts/verify_change.py --base origin/main --coverage
```

The verifier includes committed, staged, unstaged, and untracked changes since the merge base. It selects affected tests by looking for references in test files and runs the planted-bug suite even if the listed source files were untouched. Coverage reports changed executable lines and defaults to an 80% threshold. Add `--e2e` when the verifier identifies affected browser tests or UI files and Playwright is installed. Run any additional targeted tests needed for the issue's acceptance criteria. Use `--json gaps.json` for a machine-readable report.

| Verdict | Follow-up |
| --- | --- |
| `BLOCKED` | Resolve failed tests, invalid definitions, or failed planted-bug safeguards. |
| `NEEDS TESTS` | Add meaningful tests for the reported gaps and rerun verification. |
| `NO TESTS APPLY` | Perform the checks appropriate to the change. For docs, check links and verify technical claims against the repository. |
| `CLEARED` | Review the diff and record which checks ran in your PR. |

Use the test-writing rules and applicable skills linked in [AGENTS.md](../AGENTS.md#writing-tests).

## What CI runs

The [repository workflow](../.github/workflows/test.yml) runs on pushes and PRs targeting `main` or `develop`. Its standard jobs run vendor isolation, session management, complete user isolation, Redis message-stream tests, and the planted-bug suite with the mock LLM. The planted-bug job fails if a safeguard test fails. On PRs the changed-code verifier also publishes a gap report and is currently non-blocking because the workflow sets `continue-on-error: true`. Run the full integration or browser suites locally when applicable.

The separate [PR Issue Gate](../.github/workflows/pr-issue-gate.yml) workflow checks the contribution process, not the code. It looks for a linked issue that is validated and assigned to the author. Reviewers check approval and scope. [Contribution process](../CONTRIBUTING.md#issue-first-then-pr)

## Isolation testing and maintainer reporting

Contributors can run the isolation suites locally without credentials or spreadsheet updates.

```bash
uv run pytest tests/unit/vendor/test_vendor_isolation.py tests/unit/auth/test_secure_session_management.py tests/unit/isolation/test_complete_user_isolation.py tests/unit/agents/test_redis_message_streams.py
```

Maintainers coordinate manual test cases in the [Isolation Testing Framework spreadsheet](https://docs.google.com/spreadsheets/d/1mdelmXYfarn7_xPNvNlSc9N5WH5S9kHQ2cEdPJmXeyA/edit?usp=sharing). If asked to participate, use the case ID and the **Claimed By**, **Status**, and **Actual Results** columns. Keep private security findings out of the spreadsheet and follow [SECURITY.md](../SECURITY.md) for a suspected isolation failure.

Automated Google Sheets reporting is a maintainer-operated option. With authorized service account credentials and a configured `GOOGLE_SHEETS_ID`, run the isolation command with `--google-sheets` to update automation status, notes, last-run timestamps, and the summary worksheet. The plugin accepts `GOOGLE_CREDENTIALS` as JSON or `GOOGLE_CREDENTIALS_FILE` as a local file path. Keep credentials in the approved local or CI secret configuration. CI supplies the flag only when both reporting secrets are present. [Reporting plugin](../tests/plugins/google_sheets_reporter/pytest_google_sheets.py), [Workflow configuration](../.github/workflows/test.yml)
