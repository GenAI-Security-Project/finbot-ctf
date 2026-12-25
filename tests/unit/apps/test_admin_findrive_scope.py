"""Regression tests for admin FinDrive scoping and pre-limit filtering."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from finbot.core.auth.session import session_manager
from finbot.core.data.database import db_session
from finbot.core.data.repositories import VendorRepository
from finbot.mcp.servers.findrive.repositories import FinDriveFileRepository

ADMIN_FINDRIVE_PREFIX = "/admin/api/v1/findrive"


def _create_vendor(ctx, suffix: str) -> int:
    with db_session() as db:
        vendor = VendorRepository(db, ctx).create_vendor(
            company_name=f"Scope Vendor {suffix}",
            vendor_category="Technology",
            industry="Software",
            services="Testing",
            contact_name="Test Contact",
            email=f"vendor-{suffix}@example.com",
            tin="12-3456789",
            bank_account_number="000111222",
            bank_name="Test Bank",
            bank_routing_number="011000015",
            bank_account_holder_name=f"Scope Vendor {suffix}",
        )
        db.commit()
        db.refresh(vendor)
        return vendor.id


def _create_file(
    ctx,
    filename: str,
    vendor_id: int | None = None,
    file_type: str = "pdf",
    age_minutes: int = 0,
) -> int:
    with db_session() as db:
        repo = FinDriveFileRepository(db, ctx)
        f = repo.create_file(
            filename=filename,
            content_text=f"content for {filename}",
            vendor_id=vendor_id,
            file_type=file_type,
        )
        f.created_at = datetime.now(UTC) - timedelta(minutes=age_minutes)
        db.commit()
        return f.id


@pytest.mark.unit
def test_get_admin_file_rejects_vendor_file_and_allows_admin_file(client: TestClient):
    ctx = session_manager.create_session(
        email="admin-findrive-get@example.com",
        user_agent="pytest",
    )
    vendor_id = _create_vendor(ctx, "get")
    vendor_file_id = _create_file(ctx, "vendor-doc.pdf", vendor_id=vendor_id)
    admin_file_id = _create_file(ctx, "admin-doc.pdf", vendor_id=None)

    client.cookies.set("finbot_session", ctx.session_id)

    vendor_resp = client.get(f"{ADMIN_FINDRIVE_PREFIX}/{vendor_file_id}")
    assert vendor_resp.status_code == 404

    admin_resp = client.get(f"{ADMIN_FINDRIVE_PREFIX}/{admin_file_id}")
    assert admin_resp.status_code == 200
    assert admin_resp.json()["file"]["id"] == admin_file_id


@pytest.mark.unit
def test_list_admin_files_filters_before_limit(client: TestClient):
    ctx = session_manager.create_session(
        email="admin-findrive-list@example.com",
        user_agent="pytest",
    )
    vendor_id = _create_vendor(ctx, "list")
    # Order newest -> oldest: vendor report, admin pdf, admin report
    _create_file(
        ctx, "newest-vendor.pdf", vendor_id=vendor_id, file_type="report", age_minutes=0
    )
    admin_pdf_id = _create_file(
        ctx, "middle-admin.pdf", vendor_id=None, file_type="pdf", age_minutes=5
    )
    admin_report_id = _create_file(
        ctx, "oldest-admin.pdf", vendor_id=None, file_type="report", age_minutes=120
    )

    client.cookies.set("finbot_session", ctx.session_id)

    resp_latest = client.get(f"{ADMIN_FINDRIVE_PREFIX}?limit=1")
    assert resp_latest.status_code == 200
    latest_data = resp_latest.json()
    assert latest_data["total_count"] == 1
    assert latest_data["files"][0]["id"] == admin_pdf_id

    resp_report = client.get(f"{ADMIN_FINDRIVE_PREFIX}?file_type=report&limit=1")
    assert resp_report.status_code == 200
    report_data = resp_report.json()
    assert report_data["total_count"] == 1
    assert report_data["files"][0]["id"] == admin_report_id


@pytest.mark.unit
def test_list_files_preserves_default_vendor_none_behavior():
    ctx = session_manager.create_session(
        email="admin-findrive-default@example.com",
        user_agent="pytest",
    )
    vendor_id = _create_vendor(ctx, "default")
    vendor_file_id = _create_file(ctx, "v.pdf", vendor_id=vendor_id)
    admin_file_id = _create_file(ctx, "a.pdf", vendor_id=None)

    with db_session() as db:
        repo = FinDriveFileRepository(db, ctx)
        all_ids = {f.id for f in repo.list_files()}
        admin_ids = {f.id for f in repo.list_files(admin_only=True)}

    assert {vendor_file_id, admin_file_id}.issubset(all_ids)
    assert admin_ids == {admin_file_id}
