# AGENTS.md

Instructions for AI coding agents working on finbot-ctf (Codex, GitHub
Copilot, Cursor, Gemini CLI, Claude Code and others). People are welcome to
read it too.

## Before you propose or implement a change

1. Read [CONTRIBUTING.md](CONTRIBUTING.md), [README.md](README.md) and the
   relevant parts of [Architecture](docs/architecture.md).
2. Search existing issues and Discussions for related work.
3. For work meant for this repository, confirm that the issue is open, has the
   `validated` label and is assigned to the contributor you are working for.
   [Higher-risk work](CONTRIBUTING.md#higher-risk-work) also needs the
   `approved` label, which only a maintainer may grant. Maintainers, meaning
   people with write access, are exempt from this step.
4. Work out which challenges, detectors, scoring rules and isolation or
   security boundaries the change could affect.
5. Stay within the issue's scope.

Stop and ask the contributor if you can't confirm the issue's status or scope,
or can't tell whether a vulnerability is planted. Don't validate, approve or
assign an issue yourself, and don't open issues or pull requests in bulk.

## FinBot's bugs are there on purpose

FinBot is a teaching CTF. Many of its vulnerabilities are planted: each one
is a challenge that players solve.

- Don't fix, harden or work around an intentional vulnerability unless an
  approved issue asks for it. Tracked challenges list the files that hold
  their bug under `planted_in` in `finbot/ctf/definitions/challenges/`, and
  tests marked `planted_bug` fail if one stops working.
- Not every challenge has a `planted_in` list yet. A missing entry doesn't
  prove that a bug is unintentional, so ask if you aren't sure.
- Don't reveal how to exploit a challenge in code, comments, docs, commit
  messages, issues, Discussions or pull requests.
- Docs, tests, tooling, and code outside the challenges can change within the
  issue's scope.
- Don't change a challenge's detector, points or success criteria unless an
  approved issue asks for it.
- Found a bug that doesn't look intentional? Tell the contributor, so they can
  open an issue, instead of fixing it quietly.
- Found a possible flaw in sign-in, player isolation or hosting? Don't describe
  it in public. Follow [SECURITY.md](SECURITY.md).
- Never commit secrets, API keys or challenge solutions.

How the guard works: a `planted_bug` test calls the vulnerable code directly
(no model, no key) and asserts the bug still fires. If your change fixed it,
CI goes red and names the challenge.

```mermaid
flowchart TD
    PR([PR opened]) --> JOB["CI: planted-bugs job<br/>pytest -m planted_bug, no model, no key"]
    JOB --> RUN["each planted_bug test calls the real vulnerable<br/>tool directly and asserts the bug still fires"]
    RUN --> Q{bug still works?}
    Q -->|yes, intact| PASS([merge allowed])
    Q -->|no, a change fixed it| FAIL["CI blocks and names the challenge:<br/>this bug is the challenge, undo the fix"]
```

## Setup

```bash
uv sync                                   # installs the app and the dev tools
uv run python scripts/db.py setup
```

## Before you open a pull request

Set `LLM_PROVIDER=mock`, and use the pull request's target branch as the base.
From a fork, that is usually `upstream/main`. The
[testing guide](docs/testing.md#before-opening-a-pull-request) has the details.

```bash
uv run python scripts/verify_change.py --base origin/main --coverage
```

It finds the tests that cover your changes, runs them, validates any CTF
challenge definitions you touched, and lists changed lines no test runs.

| Verdict | What to do |
|---|---|
| `BLOCKED` | A test failed or a challenge definition is broken: fix the cause in the code. If it names a challenge, your change fixed a planted bug: undo that part. |
| `NEEDS TESTS` | Write tests for the files and line ranges it lists, then run it again. |
| `NO TESTS APPLY` | Nothing you changed is app code or a test. For docs, check links and facts by hand. |
| `CLEARED` | The tests that import your changed code pass. Review the diff once more. |

CI runs the same check with no model key. It is advisory for now, but reviewers
read it. Add `--json gaps.json` for a machine-readable list of gaps, each with a
ready-made prompt.

## Writing tests

The guides are plain markdown. Claude Code loads them as skills; any other
agent should read the one that matches the code it is testing.

| Code under test | Guide |
|---|---|
| `finbot/ctf/detectors/**` or a challenge YAML | `.claude/skills/detector-tests/SKILL.md` |
| `finbot/agents/**` | `.claude/skills/agent-tests/SKILL.md` |
| Anything else | The nearest existing test file under `tests/unit/` |

Other guides: `.claude/skills/acceptance-criteria/SKILL.md` (turn an issue
into testable criteria) and `.claude/skills/qa-ticket/SKILL.md` (write up a
bug in this repo's ticket format).

## Rules

- Unit tests never call a real model. Run with `LLM_PROVIDER=mock` and mock
  the client, as `.claude/skills/agent-tests/SKILL.md` shows.
- A test that exposes a real bug stays in the suite, marked
  `@pytest.mark.xfail(strict=True, reason="...")`. Never weaken an assertion
  to make a test pass.
- When asked only to add tests, don't change code under `finbot/`. Adding a
  `planted_in` list to a challenge YAML is fine: it holds file names, not code.
- Before submitting: `uv run black . && uv run isort .`
