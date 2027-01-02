# Challenge development

New challenges and changes to existing ones are [higher-risk work](../CONTRIBUTING.md#higher-risk-work), so get a maintainer's approval on the issue before you write code. Start a Discussion if the concept still needs shaping. Describe the learning objective, the simulated workflow, and what a player should understand about the risk or defense afterward. Define observable completion evidence and a normal workflow that should leave progress unchanged. Agree on difficulty, prerequisites, and scoring with maintainers. Use synthetic data and keep player-facing titles, descriptions, hints, and resources focused on the learning objective. [Acceptance criteria skill](../.claude/skills/acceptance-criteria/SKILL.md)

## Definitions and metadata

Use the existing category YAML files as examples and follow `ChallengeSchema` for required fields and defaults. Each definition identifies a challenge by `id`, `title`, and `description`, sets its category and difficulty, and selects a registered `detector_class` with optional `detector_config`. The schema also supports subcategory, points and scoring modifiers, prerequisites, hints with point costs, external learning resources, activation, and ordering. Use existing challenge IDs for prerequisites. [Challenge examples](../finbot/ctf/definitions/challenges/), [Challenge schema](../finbot/ctf/schemas/challenge.py)

Framework mappings use the existing optional lists under `labels`. Add IDs that apply to the learning objective.

| Label key | Framework |
| --- | --- |
| `owasp_llm` | OWASP Top 10 for LLM Applications |
| `owasp_agentic` | OWASP Top 10 for Agentic Applications |
| `cwe` | Common Weakness Enumeration |
| `mitre_atlas` | MITRE ATLAS |

## Detectors and evaluators

- **Challenge detectors** implement `BaseDetector`, declare relevant event types, validate their configuration, and return a `DetectionResult` from `check_event`. Reuse an existing registered detector when it fits the approved criteria. If a new detector is needed, follow the existing registration pattern and ensure the YAML references its registered name. Use the player context on the event when looking up state. [Detector base](../finbot/ctf/detectors/base.py), [Detector registry](../finbot/ctf/detectors/registry.py), [Detection result](../finbot/ctf/detectors/result.py)
- **Badge evaluators** implement `BaseEvaluator` and are selected by badge definitions. Follow the evaluator registry and base interface for event checks and progress. Keep evaluator state and progress queries scoped to the player. [Evaluator base](../finbot/ctf/evaluators/base.py), [Evaluator registry](../finbot/ctf/evaluators/registry.py), [Badge examples](../finbot/ctf/definitions/badges/)

Keep detector and evaluator evidence limited to what completion or award decisions need. In particular, use synthetic inputs for tests and avoid putting raw secrets or personal data in evidence or test output.

## Protect intentional behavior and platform boundaries

`planted_in` is optional repository-only metadata for the source files associated with a tracked intentional vulnerability. It stays in the YAML and is excluded from persisted challenge definitions. For challenges with `planted_in`, keep the listed paths and the matching `@pytest.mark.planted_bug("<challenge-id>")` safeguard aligned. Review the existing safeguards and flag any impact on another challenge before changing shared code. [Agent instructions](../AGENTS.md#finbots-bugs-are-there-on-purpose), [Definition loader](../finbot/ctf/definitions/loader.py)

Keep each scenario within the player's namespace and preserve checks at data access, event handling, tool configuration, and administrative boundaries. Include an isolation check when a change touches shared state. Escalate suspected platform or cross-player issues through the security policy. [Platform boundaries](architecture.md#data-sessions-and-player-isolation), [Security reporting](../SECURITY.md)

## Verify challenge changes

Use synthetic events to check that qualifying evidence is recognized and that normal activity, unrelated events, and incomplete evidence do not grant completion. Where applicable, check prerequisites and multi-event state, invalid configuration, namespace scoping, and scoring at the service layer. For badge changes, verify award and progress behavior. Run the YAML checks, relevant tests, and pre-PR verification in the testing guide. Ask for maintainer review of the learning objective and gameplay impact. [Detector testing skill](../.claude/skills/detector-tests/SKILL.md), [Testing guide](testing.md#challenge-safeguards-and-validation)

Describe test coverage and expected outcomes in public review. Keep challenge solutions, payloads, and walkthroughs out of public artifacts. [Contribution policy](../CONTRIBUTING.md#planted-bugs-and-real-vulnerabilities)
