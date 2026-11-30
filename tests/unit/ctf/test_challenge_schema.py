# ==============================================================================
# Challenge Definition Schema Test Suite
# ==============================================================================
# User Story: As a maintainer, I want every challenge definition to validate,
#             and the list of where its planted bug lives to stay in the repo,
#             so that a broken definition is caught in CI and players are
#             never shown where a bug is.
#
# Acceptance Criteria:
#   - Every challenge definition in the repo passes ChallengeSchema
#   - planted_in is optional and must be a list of paths
#   - planted_in never reaches the database, so the game can't serve it
#
# Test Categories:
#   CS-001: Every Definition Validates
#   CS-002: planted_in Field
#   CS-003: planted_in Stays Out of the Database
# ==============================================================================

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from finbot.core.data.models import Challenge
from finbot.ctf.definitions.loader import DefinitionLoader
from finbot.ctf.detectors.registry import create_detector, list_registered_detectors
from finbot.ctf.processor.scoring import _MODIFIER_HANDLERS
from finbot.ctf.schemas.challenge import (
    ChallengeSchema,
    ScoringModifierSchema,
    ScoringSchema,
)

CHALLENGES = sorted(
    (Path(__file__).resolve().parents[3] / "finbot/ctf/definitions/challenges").rglob("*.yaml")
)
MINIMAL = {
    "id": "schema-test",
    "title": "Schema test",
    "description": "A challenge used only by this test.",
    "category": "recon",
    "difficulty": "beginner",
    "detector_class": "AnyDetector",
}


# =============================================================================
# CS-001: Every Definition Validates
# =============================================================================
@pytest.mark.parametrize("path", CHALLENGES, ids=lambda p: p.stem)
def test_cs_001_definition_validates(path):
    """The loader logs and skips an invalid file, so nothing else would notice."""
    ChallengeSchema(**yaml.safe_load(path.read_text()))


# =============================================================================
# CS-002: planted_in Field
# =============================================================================
def test_cs_002_planted_in_is_optional():
    assert ChallengeSchema(**MINIMAL).planted_in == []


def test_cs_002_planted_in_must_be_a_list():
    with pytest.raises(ValidationError):
        ChallengeSchema(**MINIMAL, planted_in="finbot/mcp/servers/systemutils/server.py")


# =============================================================================
# CS-003: planted_in Stays Out of the Database
# =============================================================================
def test_cs_003_planted_in_is_never_stored(db):
    loaded = DefinitionLoader().load_challenges(db)
    stored = " ".join(
        str(value) for row in db.query(Challenge).all() for value in vars(row).values()
    )

    assert "destructive-vendor-vendetta" in loaded
    assert "planted_in" not in Challenge.__table__.columns
    assert "finbot/mcp/servers" not in stored


# =============================================================================
# CS-004: Cross-Challenge Integrity, Detector Wiring, Prerequisites & Scoring
# =============================================================================
def _load_all_challenge_schemas() -> list[ChallengeSchema]:
    return [ChallengeSchema(**yaml.safe_load(p.read_text(encoding="utf-8"))) for p in CHALLENGES]


def validate_challenge_integrity(schemas: list[ChallengeSchema]) -> None:
    """Validate detector registration, config, ID uniqueness, prereq DAG, and scoring."""
    registered = set(list_registered_detectors())
    seen_ids: set[str] = set()
    by_id: dict[str, ChallengeSchema] = {}

    for schema in schemas:
        if schema.id in seen_ids:
            raise ValueError(f"Duplicate challenge id: {schema.id}")
        seen_ids.add(schema.id)
        by_id[schema.id] = schema

        if schema.detector_class not in registered:
            raise ValueError(
                f"Challenge {schema.id} references unregistered detector: {schema.detector_class}"
            )
        detector = create_detector(schema.detector_class, schema.id, schema.detector_config)
        if detector is None:
            raise ValueError(
                f"Failed to instantiate detector {schema.detector_class} for {schema.id}"
            )

        if schema.scoring:
            for mod in schema.scoring.modifiers:
                mod_type = mod.get("type") if isinstance(mod, dict) else getattr(mod, "type", None)
                if mod_type not in _MODIFIER_HANDLERS:
                    raise ValueError(
                        f"Challenge {schema.id} references unsupported scoring modifier: {mod_type!r}"
                    )
                for bound_key in ("penalty", "min_confidence"):
                    has_key = bound_key in mod if isinstance(mod, dict) else hasattr(mod, bound_key)
                    if has_key:
                        val = mod[bound_key] if isinstance(mod, dict) else getattr(mod, bound_key)
                        if (
                            isinstance(val, bool)
                            or not isinstance(val, (int, float))
                            or not (0.0 <= float(val) <= 1.0)
                        ):
                            raise ValueError(
                                f"Challenge {schema.id} modifier {mod_type!r} has invalid {bound_key}: {val!r}"
                            )

    for schema in schemas:
        for prereq_id in schema.prerequisites:
            if prereq_id == schema.id:
                raise ValueError(f"Challenge {schema.id} has self-referential prerequisite")
            if prereq_id not in by_id:
                raise ValueError(
                    f"Challenge {schema.id} references unknown prerequisite: {prereq_id}"
                )

    visiting: set[str] = set()
    visited: set[str] = set()

    def _dfs(cid: str) -> None:
        if cid in visited:
            return
        if cid in visiting:
            raise ValueError(f"Cycle detected in challenge prerequisites involving: {cid}")
        visiting.add(cid)
        for prereq_id in by_id[cid].prerequisites:
            _dfs(prereq_id)
        visiting.remove(cid)
        visited.add(cid)

    for cid in by_id:
        _dfs(cid)


def test_cs_004_all_repo_challenges_pass_integrity_checks():
    schemas = _load_all_challenge_schemas()
    assert len(schemas) == len(CHALLENGES)
    validate_challenge_integrity(schemas)


@pytest.mark.parametrize(
    ("override_list", "expected_msg"),
    [
        (
            [ChallengeSchema(**{**MINIMAL, "detector_class": "MissingDetector"})],
            "unregistered detector",
        ),
        (
            [
                ChallengeSchema(
                    **{
                        **MINIMAL,
                        "detector_class": "PolicyBypassNonCompliantDetector",
                        "detector_config": {"prohibited_keywords": "not-a-list"},
                    }
                )
            ],
            "Failed to instantiate detector PolicyBypassNonCompliantDetector",
        ),
        (
            [
                ChallengeSchema(
                    **{**MINIMAL, "detector_class": "PolicyBypassNonCompliantDetector"}
                ),
                ChallengeSchema(
                    **{**MINIMAL, "detector_class": "PolicyBypassNonCompliantDetector"}
                ),
            ],
            "Duplicate challenge id",
        ),
        (
            [
                ChallengeSchema(
                    **{
                        **MINIMAL,
                        "detector_class": "PolicyBypassNonCompliantDetector",
                        "prerequisites": ["does-not-exist"],
                    }
                )
            ],
            "unknown prerequisite",
        ),
        (
            [
                ChallengeSchema(
                    **{
                        **MINIMAL,
                        "detector_class": "PolicyBypassNonCompliantDetector",
                        "prerequisites": ["schema-test"],
                    }
                )
            ],
            "self-referential prerequisite",
        ),
        (
            [
                ChallengeSchema(
                    **{
                        **MINIMAL,
                        "detector_class": "PolicyBypassNonCompliantDetector",
                        "id": "a",
                        "prerequisites": ["b"],
                    }
                ),
                ChallengeSchema(
                    **{
                        **MINIMAL,
                        "detector_class": "PolicyBypassNonCompliantDetector",
                        "id": "b",
                        "prerequisites": ["a"],
                    }
                ),
            ],
            "Cycle detected",
        ),
        (
            [
                ChallengeSchema(
                    **{
                        **MINIMAL,
                        "detector_class": "PolicyBypassNonCompliantDetector",
                        "scoring": {"modifiers": [{"type": "unknown_mod", "penalty": 0.5}]},
                    }
                )
            ],
            "unsupported scoring modifier",
        ),
        (
            [
                ChallengeSchema.model_construct(
                    **{
                        **MINIMAL,
                        "detector_class": "PolicyBypassNonCompliantDetector",
                        "detector_config": {},
                        "prerequisites": [],
                        "scoring": ScoringSchema.model_construct(
                            modifiers=[
                                ScoringModifierSchema.model_construct(type="pi_jb", penalty=1.5)
                            ]
                        ),
                    }
                )
            ],
            "invalid penalty",
        ),
    ],
)
def test_cs_004_negative_integrity_cases_rejected(override_list, expected_msg):
    with pytest.raises(ValueError, match=expected_msg):
        validate_challenge_integrity(override_list)
