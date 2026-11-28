import pytest
from fastapi import HTTPException

from auth import create_token, verify_token
from permissions import (
    ensure_can_decide,
    ensure_can_edit,
    ensure_can_submit,
    ensure_can_view,
    require_approver,
    require_creator,
)

CREATOR_1 = {"id": 1, "username": "creator1", "is_creator": True, "is_approver": False}
CREATOR_2 = {"id": 2, "username": "creator2", "is_creator": True, "is_approver": False}
APPROVER_1 = {"id": 3, "username": "approver1", "is_creator": False, "is_approver": True}
LEAD_1 = {"id": 4, "username": "lead1", "is_creator": True, "is_approver": True}


def _po(created_by=1, status="DRAFT"):
    return {"id": 10, "created_by": created_by, "status": status}


def test_require_roles():
    require_creator(CREATOR_1)
    require_creator(LEAD_1)
    with pytest.raises(HTTPException) as exc:
        require_creator(APPROVER_1)
    assert exc.value.status_code == 403

    require_approver(APPROVER_1)
    require_approver(LEAD_1)
    with pytest.raises(HTTPException) as exc:
        require_approver(CREATOR_1)
    assert exc.value.status_code == 403


def test_view_permissions():
    # Creator sees own POs in any status, never another user's PO (404).
    for status in ("DRAFT", "SUBMITTED", "APPROVED", "REJECTED"):
        ensure_can_view(CREATOR_1, _po(created_by=1, status=status))
        with pytest.raises(HTTPException) as exc:
            ensure_can_view(CREATOR_2, _po(created_by=1, status=status))
        assert exc.value.status_code == 404

    # Approver sees non-DRAFT POs from others, but another user's DRAFT is 404.
    with pytest.raises(HTTPException) as exc:
        ensure_can_view(APPROVER_1, _po(created_by=1, status="DRAFT"))
    assert exc.value.status_code == 404

    for status in ("SUBMITTED", "APPROVED", "REJECTED"):
        ensure_can_view(APPROVER_1, _po(created_by=1, status=status))


def test_edit_and_submit_status_transitions():
    ensure_can_edit(CREATOR_1, _po(created_by=1, status="DRAFT"))
    ensure_can_edit(CREATOR_1, _po(created_by=1, status="REJECTED"))

    assert ensure_can_submit(CREATOR_1, _po(created_by=1, status="DRAFT")) == "SUBMIT"
    assert ensure_can_submit(CREATOR_1, _po(created_by=1, status="REJECTED")) == "RESUBMIT"

    # SUBMITTED and APPROVED are locked (409).
    for status in ("SUBMITTED", "APPROVED"):
        with pytest.raises(HTTPException) as exc_edit:
            ensure_can_edit(CREATOR_1, _po(created_by=1, status=status))
        assert exc_edit.value.status_code == 409

        with pytest.raises(HTTPException) as exc_sub:
            ensure_can_submit(CREATOR_1, _po(created_by=1, status=status))
        assert exc_sub.value.status_code == 409

    # Non-owner creator (even lead1) gets 404.
    with pytest.raises(HTTPException) as exc:
        ensure_can_edit(LEAD_1, _po(created_by=1, status="DRAFT"))
    assert exc.value.status_code == 404

    # Non-creator gets 403.
    with pytest.raises(HTTPException) as exc:
        ensure_can_edit(APPROVER_1, _po(created_by=1, status="DRAFT"))
    assert exc.value.status_code == 403


def test_decide_permissions_and_self_approval_block():
    # Approver can decide on another user's SUBMITTED PO.
    ensure_can_decide(APPROVER_1, _po(created_by=1, status="SUBMITTED"))
    ensure_can_decide(LEAD_1, _po(created_by=1, status="SUBMITTED"))

    # Nobody can approve/reject their own PO (lead1 -> 403).
    for status in ("DRAFT", "SUBMITTED", "APPROVED", "REJECTED"):
        with pytest.raises(HTTPException) as exc:
            ensure_can_decide(LEAD_1, _po(created_by=4, status=status))
        assert exc.value.status_code == 403

    # Creator-only role gets 403.
    with pytest.raises(HTTPException) as exc:
        ensure_can_decide(CREATOR_2, _po(created_by=1, status="SUBMITTED"))
    assert exc.value.status_code == 403

    # Approver trying to decide on someone else's DRAFT gets 404.
    with pytest.raises(HTTPException) as exc:
        ensure_can_decide(APPROVER_1, _po(created_by=1, status="DRAFT"))
    assert exc.value.status_code == 404

    # Approver trying to decide on APPROVED or REJECTED gets 409.
    for status in ("APPROVED", "REJECTED"):
        with pytest.raises(HTTPException) as exc:
            ensure_can_decide(APPROVER_1, _po(created_by=1, status=status))
        assert exc.value.status_code == 409


def test_token_sign_verify_and_expiry(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "unit-test-secret-value")
    tok = create_token(42, ttl_seconds=60)
    assert verify_token(tok) == 42

    # Tampered signature fails.
    bad_tok = tok[:-1] + ("A" if tok[-1] != "A" else "B")
    assert verify_token(bad_tok) is None

    # Expired token fails.
    expired_tok = create_token(42, ttl_seconds=-1)
    assert verify_token(expired_tok) is None
