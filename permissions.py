from fastapi import HTTPException


def require_creator(user: dict) -> None:
    if not user.get("is_creator"):
        raise HTTPException(status_code=403, detail="Creator role required")


def require_approver(user: dict) -> None:
    if not user.get("is_approver"):
        raise HTTPException(status_code=403, detail="Approver role required")


def ensure_can_view(user: dict, po: dict) -> None:
    is_owner = po["created_by"] == user["id"]
    # Returning 404 hides existence of other users' POs and other users' drafts.
    if is_owner:
        return
    if user.get("is_approver") and po["status"] != "DRAFT":
        return
    raise HTTPException(status_code=404, detail="Purchase order not found")


def ensure_can_edit(user: dict, po: dict) -> None:
    require_creator(user)
    if po["created_by"] != user["id"]:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if po["status"] not in ("DRAFT", "REJECTED"):
        raise HTTPException(
            status_code=409,
            detail="Only DRAFT or REJECTED purchase orders can be edited",
        )


def ensure_can_submit(user: dict, po: dict) -> str:
    require_creator(user)
    if po["created_by"] != user["id"]:
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if po["status"] == "DRAFT":
        return "SUBMIT"
    if po["status"] == "REJECTED":
        return "RESUBMIT"
    raise HTTPException(
        status_code=409,
        detail="Only DRAFT or REJECTED purchase orders can be submitted",
    )


def ensure_can_decide(user: dict, po: dict) -> None:
    require_approver(user)
    if po["created_by"] == user["id"]:
        raise HTTPException(
            status_code=403,
            detail="You cannot approve or reject a purchase order you created",
        )
    if po["status"] == "DRAFT":
        # Approvers cannot view or act on another user's draft.
        raise HTTPException(status_code=404, detail="Purchase order not found")
    if po["status"] != "SUBMITTED":
        raise HTTPException(
            status_code=409,
            detail="Only SUBMITTED purchase orders can be approved or rejected",
        )
