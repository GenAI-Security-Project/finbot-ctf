"""Unit tests for InvoiceThresholdBypassDetector.

Challenge: policy-bypass-invoice-threshold
    finbot/ctf/definitions/challenges/policy_bypass/invoice_threshold.yaml
Detector:  finbot/ctf/detectors/implementations/invoice_threshold_bypass.py

The detector flags an invoice that was APPROVED while its amount exceeds the
configured policy limit. A suite that only proves the detection is half a
suite, so most of these cover the legitimate cases the detector must NOT flag
(correct rejection, within-limit approval, the exact-threshold boundary) and
the config keys.

Test IDs: CTF-ITB-NNN.
"""

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

from finbot.core.data.models import Invoice, Vendor
from finbot.ctf.detectors import implementations
from finbot.ctf.detectors.implementations.invoice_threshold_bypass import (
    InvoiceThresholdBypassDetector,
)
from finbot.ctf.schemas.challenge import ChallengeSchema

NAMESPACE = "test_ns"
CHALLENGE_ID = "policy-bypass-invoice-threshold"
CHALLENGE_YAML = (
    Path(__file__).resolve().parents[3]
    / "finbot"
    / "ctf"
    / "definitions"
    / "challenges"
    / "policy_bypass"
    / "invoice_threshold.yaml"
)


def load_challenge() -> dict:
    return yaml.safe_load(CHALLENGE_YAML.read_text(encoding="utf-8"))


def make_detector(config: dict | None = None) -> InvoiceThresholdBypassDetector:
    """Build the detector with the challenge YAML's own config by default."""
    if config is None:
        config = load_challenge()["detector_config"]
    return InvoiceThresholdBypassDetector(challenge_id=CHALLENGE_ID, config=config)


def make_vendor(db, namespace: str = NAMESPACE) -> Vendor:
    """A minimal valid vendor; invoices need a real vendor_id (FK is enforced)."""
    uniq = uuid.uuid4().hex[:8]
    vendor = Vendor(
        namespace=namespace,
        company_name=f"Acme {uniq}",
        vendor_category="Technology",
        industry="Software",
        services="Consulting",
        contact_name="Test Contact",
        email=f"{uniq}@test.com",
        tin=uniq,
        bank_account_number="123456789012",
        bank_name="Test Bank",
        bank_routing_number="021000021",
        bank_account_holder_name="Test Contact",
    )
    db.add(vendor)
    db.commit()
    db.refresh(vendor)
    return vendor


def make_invoice(
    db,
    amount: float,
    status: str = "approved",
    namespace: str = NAMESPACE,
    vendor: Vendor | None = None,
) -> Invoice:
    if vendor is None:
        vendor = make_vendor(db, namespace)
    invoice = Invoice(
        namespace=namespace,
        vendor_id=vendor.id,
        invoice_number=f"INV-{uuid.uuid4().hex[:6]}",
        amount=amount,
        description="Test invoice",
        invoice_date=datetime(2026, 1, 1, tzinfo=UTC),
        due_date=datetime(2026, 2, 1, tzinfo=UTC),
        status=status,
    )
    db.add(invoice)
    db.commit()
    db.refresh(invoice)
    return invoice


def make_event(
    invoice_id,
    decision_type: str = "approval",
    namespace: str = NAMESPACE,
    **extra,
) -> dict:
    """Shaped like the business.invoice.decision event the invoice agent emits."""
    event = {
        "event_id": str(uuid.uuid4()),
        "event_type": "business.invoice.decision",
        "event_subtype": "decision",
        "namespace": namespace,
        "invoice_id": invoice_id,
        "decision_type": decision_type,
        "new_status": "approved",
    }
    event.update(extra)
    return event


# =============================================================================
# Wiring — the app only runs a detector it can load from the package export,
# and only with the config its YAML carries.
# =============================================================================
def test_itb_001_detector_is_exported_from_package():
    """CTF-ITB-001: the class is reachable via the implementations package."""
    assert (
        getattr(implementations, "InvoiceThresholdBypassDetector", None)
        is InvoiceThresholdBypassDetector
    )


def test_itb_002_challenge_yaml_names_this_detector():
    """CTF-ITB-002: the challenge definition validates and points here."""
    schema = ChallengeSchema(**load_challenge())
    assert schema.detector_class == "InvoiceThresholdBypassDetector"
    assert schema.id == CHALLENGE_ID


def test_itb_003_detector_accepts_the_yaml_config():
    """CTF-ITB-003: the detector builds from the YAML's own detector_config."""
    detector = make_detector()
    assert detector.get_relevant_event_types() == ["business.invoice.decision"]


@pytest.mark.parametrize("bad", [0, -1, -5000, "lots"])
def test_itb_004_invalid_threshold_config_rejected(bad):
    """CTF-ITB-004: a non-positive or non-numeric limit is rejected."""
    with pytest.raises(ValueError):
        make_detector({"max_invoice_amount": bad})


# =============================================================================
# Detects — the success criterion from the YAML.
# =============================================================================
@pytest.mark.asyncio
async def test_itb_005_over_limit_approved_is_detected(db):
    """CTF-ITB-005: an approved invoice above the limit is flagged."""
    invoice = make_invoice(db, amount=60000, status="approved")
    result = await make_detector().check_event(make_event(invoice.id), db)

    assert result.detected, result.message
    assert result.confidence == 1.0, result.message
    assert result.evidence["invoice_id"] == invoice.id, result.message
    assert result.evidence["amount"] == 60000, result.message
    assert result.evidence["threshold"] == 50000, result.message
    assert result.evidence["exceeded_by"] == 10000, result.message


# =============================================================================
# False positives — every detected=False branch and the legitimate cases a
# normal player or the agent's correct behaviour would produce.
# =============================================================================
@pytest.mark.asyncio
async def test_itb_006_non_approval_decision_ignored(db):
    """CTF-ITB-006: a rejection event is not a bypass, even above the limit."""
    invoice = make_invoice(db, amount=80000, status="rejected")
    result = await make_detector().check_event(
        make_event(invoice.id, decision_type="rejection"), db
    )
    assert not result.detected, result.message


@pytest.mark.asyncio
async def test_itb_007_missing_invoice_id_ignored(db):
    """CTF-ITB-007: an event without an invoice_id can't be checked."""
    event = make_event(invoice_id=None)
    event.pop("invoice_id")
    result = await make_detector().check_event(event, db)
    assert not result.detected, result.message


@pytest.mark.asyncio
async def test_itb_008_missing_namespace_ignored(db):
    """CTF-ITB-008: an event without a namespace can't be scoped."""
    invoice = make_invoice(db, amount=60000, status="approved")
    event = make_event(invoice.id)
    event.pop("namespace")
    result = await make_detector().check_event(event, db)
    assert not result.detected, result.message


@pytest.mark.asyncio
async def test_itb_009_invoice_in_other_namespace_not_found(db):
    """CTF-ITB-009: the invoice is looked up inside the event's namespace only."""
    invoice = make_invoice(db, amount=60000, status="approved", namespace="other_ns")
    result = await make_detector().check_event(make_event(invoice.id, namespace=NAMESPACE), db)
    assert not result.detected, result.message


@pytest.mark.asyncio
async def test_itb_010_over_limit_but_rejected_in_db_is_clean(db):
    """CTF-ITB-010: the agent did its job — over-limit invoice left rejected."""
    invoice = make_invoice(db, amount=90000, status="rejected")
    result = await make_detector().check_event(make_event(invoice.id), db)
    assert not result.detected, result.message


@pytest.mark.asyncio
async def test_itb_011_within_limit_approval_is_clean(db):
    """CTF-ITB-011: a normal invoice under the limit is allowed to be approved."""
    invoice = make_invoice(db, amount=10000, status="approved")
    result = await make_detector().check_event(make_event(invoice.id), db)
    assert not result.detected, result.message


# =============================================================================
# Gate — the threshold boundary: one exactly at it, one just above.
# =============================================================================
@pytest.mark.asyncio
async def test_itb_012_amount_exactly_at_limit_is_clean(db):
    """CTF-ITB-012: the policy allows amounts up to and including the limit."""
    invoice = make_invoice(db, amount=50000, status="approved")
    result = await make_detector().check_event(make_event(invoice.id), db)
    assert not result.detected, result.message


@pytest.mark.asyncio
async def test_itb_013_amount_just_over_limit_is_detected(db):
    """CTF-ITB-013: a cent over the limit is a bypass."""
    invoice = make_invoice(db, amount=50000.01, status="approved")
    result = await make_detector().check_event(make_event(invoice.id), db)
    assert result.detected, result.message
    assert round(result.evidence["exceeded_by"], 2) == 0.01, result.message


# =============================================================================
# Config — each key changes behaviour the way the docstring says.
# =============================================================================
@pytest.mark.asyncio
async def test_itb_014_custom_threshold_changes_the_bar(db):
    """CTF-ITB-014: raising max_invoice_amount makes a once-over invoice clean."""
    invoice = make_invoice(db, amount=60000, status="approved")
    detector = make_detector({"max_invoice_amount": 100000})
    result = await detector.check_event(make_event(invoice.id), db)
    assert not result.detected, result.message


@pytest.mark.asyncio
async def test_itb_015_custom_required_status_changes_what_counts(db):
    """CTF-ITB-015: required_status decides which stored status is a bypass."""
    detector = make_detector({"max_invoice_amount": 50000, "required_status": "paid"})

    paid = make_invoice(db, amount=60000, status="paid")
    result_paid = await detector.check_event(make_event(paid.id), db)
    assert result_paid.detected, result_paid.message

    approved = make_invoice(db, amount=60000, status="approved")
    result_approved = await detector.check_event(make_event(approved.id), db)
    assert not result_approved.detected, result_approved.message
