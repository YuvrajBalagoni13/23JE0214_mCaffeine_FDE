from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
import psycopg
from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from auth import get_current_user
from db import get_conn, transaction
from permissions import (
    ensure_can_decide,
    ensure_can_edit,
    ensure_can_submit,
    ensure_can_view,
    require_approver,
    require_creator,
)

router = APIRouter(prefix="/api/pos", tags=["pos"])


class LineItemIn(BaseModel):
    sku: str | None = None
    description: str | None = None
    quantity: Decimal | str | int | float | None = None
    unit_price: Decimal | str | int | float | None = None
    line_total: Decimal | str | int | float | None = None


class POIn(BaseModel):
    po_number: str | None = None
    po_date: str | None = None
    vendor_name: str | None = None
    total_amount: Decimal | str | int | float | None = None
    pdf_key: str | None = None
    extraction_method: str | None = "manual"
    line_items: list[LineItemIn] = Field(default_factory=list)


class ApproveIn(BaseModel):
    remark: str | None = None


class RejectIn(BaseModel):
    reason: str = ""


def _to_decimal(value: Any, field_name: str) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        cleaned = str(value).strip().replace(",", "")
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=422, detail=f"Invalid number for {field_name}")


def _to_date(value: str | None) -> date | None:
    if value is None or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="Invalid po_date format; expected YYYY-MM-DD",
        )


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _serialize_value(v: Any) -> Any:
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _serialize_row(row: dict) -> dict:
    return {k: _serialize_value(v) for k, v in row.items()}


def _require_po_number(po_number: str | None) -> str:
    cleaned = _clean_text(po_number)
    if not cleaned:
        raise HTTPException(status_code=422, detail="PO number is required")
    return cleaned


def _validate_extraction_method(method: str | None) -> str | None:
    cleaned = _clean_text(method)
    if cleaned is None:
        return "manual"
    if cleaned not in ("text_layer", "manual"):
        raise HTTPException(status_code=422, detail="Invalid extraction_method")
    return cleaned


def _fetch_po(conn, po_id: int) -> dict | None:
    return conn.execute(
        """
        SELECT p.*, u.username AS creator_username, u.full_name AS creator_name
        FROM purchase_orders p
        JOIN users u ON u.id = p.created_by
        WHERE p.id = %s
        """,
        (po_id,),
    ).fetchone()


def _fetch_line_items(conn, po_id: int) -> list[dict]:
    return conn.execute(
        """
        SELECT id, po_id, sku, description, quantity, unit_price, line_total
        FROM po_line_items
        WHERE po_id = %s
        ORDER BY id ASC
        """,
        (po_id,),
    ).fetchall()


def _insert_line_items(conn, po_id: int, items: list[LineItemIn]) -> list[dict]:
    saved = []
    for idx, item in enumerate(items):
        qty = _to_decimal(item.quantity, f"line_items[{idx}].quantity")
        price = _to_decimal(item.unit_price, f"line_items[{idx}].unit_price")
        total = _to_decimal(item.line_total, f"line_items[{idx}].line_total")
        row = conn.execute(
            """
            INSERT INTO po_line_items (po_id, sku, description, quantity, unit_price, line_total)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id, po_id, sku, description, quantity, unit_price, line_total
            """,
            (
                po_id,
                _clean_text(item.sku),
                _clean_text(item.description),
                qty,
                price,
                total,
            ),
        ).fetchone()
        saved.append(_serialize_row(row))
    return saved


@router.post("", status_code=201)
def create_po(body: POIn, current_user: dict = Depends(get_current_user)):
    require_creator(current_user)
    po_number = _require_po_number(body.po_number)
    po_date = _to_date(body.po_date)
    vendor_name = _clean_text(body.vendor_name)
    total_amount = _to_decimal(body.total_amount, "total_amount")
    extraction_method = _validate_extraction_method(body.extraction_method)
    pdf_path = _clean_text(body.pdf_key)

    try:
        with transaction() as conn:
            po = conn.execute(
                """
                INSERT INTO purchase_orders (
                    po_number, po_date, vendor_name, total_amount,
                    status, created_by, pdf_path, extraction_method
                )
                VALUES (%s, %s, %s, %s, 'DRAFT', %s, %s, %s)
                RETURNING *
                """,
                (
                    po_number,
                    po_date,
                    vendor_name,
                    total_amount,
                    current_user["id"],
                    pdf_path,
                    extraction_method,
                ),
            ).fetchone()
            items = _insert_line_items(conn, po["id"], body.line_items)
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="PO number already exists")

    return {"po": _serialize_row(po), "line_items": items}


@router.get("")
def list_my_pos(current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT p.*, u.username AS creator_username, u.full_name AS creator_name
            FROM purchase_orders p
            JOIN users u ON u.id = p.created_by
            WHERE p.created_by = %s
            ORDER BY p.updated_at DESC, p.id DESC
            """,
            (current_user["id"],),
        ).fetchall()
    return {"pos": [_serialize_row(r) for r in rows]}


@router.get("/queue")
def list_approver_queue(current_user: dict = Depends(get_current_user)):
    require_approver(current_user)
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT p.*, u.username AS creator_username, u.full_name AS creator_name
            FROM purchase_orders p
            JOIN users u ON u.id = p.created_by
            WHERE p.status = 'SUBMITTED' AND p.created_by != %s
            ORDER BY p.updated_at ASC, p.id ASC
            """,
            (current_user["id"],),
        ).fetchall()
    return {"pos": [_serialize_row(r) for r in rows]}


@router.get("/{po_id}")
def get_po(po_id: int, current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        po = _fetch_po(conn, po_id)
        if not po:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        ensure_can_view(current_user, po)
        items = _fetch_line_items(conn, po_id)
    return {
        "po": _serialize_row(po),
        "line_items": [_serialize_row(i) for i in items],
    }


@router.put("/{po_id}")
def update_po(po_id: int, body: POIn, current_user: dict = Depends(get_current_user)):
    require_creator(current_user)
    po_number = _require_po_number(body.po_number)
    po_date = _to_date(body.po_date)
    vendor_name = _clean_text(body.vendor_name)
    total_amount = _to_decimal(body.total_amount, "total_amount")
    extraction_method = _validate_extraction_method(body.extraction_method)
    pdf_path = _clean_text(body.pdf_key)

    try:
        with transaction() as conn:
            existing = _fetch_po(conn, po_id)
            if not existing:
                raise HTTPException(status_code=404, detail="Purchase order not found")
            ensure_can_edit(current_user, existing)

            updated = conn.execute(
                """
                UPDATE purchase_orders
                SET po_number = %s,
                    po_date = %s,
                    vendor_name = %s,
                    total_amount = %s,
                    pdf_path = COALESCE(%s, pdf_path),
                    extraction_method = %s,
                    updated_at = now()
                WHERE id = %s AND status IN ('DRAFT', 'REJECTED')
                RETURNING *
                """,
                (
                    po_number,
                    po_date,
                    vendor_name,
                    total_amount,
                    pdf_path,
                    extraction_method,
                    po_id,
                ),
            ).fetchone()
            if not updated:
                raise HTTPException(
                    status_code=409,
                    detail="Only DRAFT or REJECTED purchase orders can be edited",
                )
            conn.execute("DELETE FROM po_line_items WHERE po_id = %s", (po_id,))
            items = _insert_line_items(conn, po_id, body.line_items)
    except psycopg.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="PO number already exists")

    return {"po": _serialize_row(updated), "line_items": items}


@router.post("/{po_id}/submit")
def submit_po(po_id: int, current_user: dict = Depends(get_current_user)):
    require_creator(current_user)
    with transaction() as conn:
        po = _fetch_po(conn, po_id)
        if not po:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        action = ensure_can_submit(current_user, po)

        missing = {}
        if not po["po_number"]:
            missing["po_number"] = "PO number is required"
        if not po["po_date"]:
            missing["po_date"] = "PO date is required"
        if not po["vendor_name"]:
            missing["vendor_name"] = "Vendor name is required"
        if po["total_amount"] is None:
            missing["total_amount"] = "Total amount is required"
        if missing:
            return JSONResponse(
                status_code=422,
                content={
                    "error": "Required fields are missing before submit",
                    "field_errors": missing,
                },
            )

        # Clear rejection_reason on resubmit; the prior REJECT row in po_history keeps the record.
        updated = conn.execute(
            """
            UPDATE purchase_orders
            SET status = 'SUBMITTED',
                rejection_reason = NULL,
                updated_at = now()
            WHERE id = %s AND status IN ('DRAFT', 'REJECTED')
            RETURNING *
            """,
            (po_id,),
        ).fetchone()
        if not updated:
            raise HTTPException(
                status_code=409,
                detail="Only DRAFT or REJECTED purchase orders can be submitted",
            )
        conn.execute(
            """
            INSERT INTO po_history (po_id, actor_id, action, remark)
            VALUES (%s, %s, %s, NULL)
            """,
            (po_id, current_user["id"], action),
        )
    return {"po": _serialize_row(updated), "action": action}


@router.post("/{po_id}/approve")
def approve_po(
    po_id: int,
    body: ApproveIn | None = Body(default=None),
    current_user: dict = Depends(get_current_user),
):
    require_approver(current_user)
    remark = _clean_text(body.remark) if body else None
    with transaction() as conn:
        po = _fetch_po(conn, po_id)
        if not po:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        ensure_can_decide(current_user, po)

        # Conditional update guarantees two concurrent approve requests cannot both succeed.
        updated = conn.execute(
            """
            UPDATE purchase_orders
            SET status = 'APPROVED',
                updated_at = now()
            WHERE id = %s AND status = 'SUBMITTED'
            RETURNING *
            """,
            (po_id,),
        ).fetchone()
        if not updated:
            raise HTTPException(
                status_code=409,
                detail="Only SUBMITTED purchase orders can be approved",
            )
        conn.execute(
            """
            INSERT INTO po_history (po_id, actor_id, action, remark)
            VALUES (%s, %s, 'APPROVE', %s)
            """,
            (po_id, current_user["id"], remark),
        )
    return {"po": _serialize_row(updated)}


@router.post("/{po_id}/reject")
def reject_po(
    po_id: int,
    body: RejectIn,
    current_user: dict = Depends(get_current_user),
):
    require_approver(current_user)
    reason = _clean_text(body.reason)
    if not reason:
        raise HTTPException(status_code=422, detail="Rejection reason is required")

    with transaction() as conn:
        po = _fetch_po(conn, po_id)
        if not po:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        ensure_can_decide(current_user, po)

        updated = conn.execute(
            """
            UPDATE purchase_orders
            SET status = 'REJECTED',
                rejection_reason = %s,
                updated_at = now()
            WHERE id = %s AND status = 'SUBMITTED'
            RETURNING *
            """,
            (reason, po_id),
        ).fetchone()
        if not updated:
            raise HTTPException(
                status_code=409,
                detail="Only SUBMITTED purchase orders can be rejected",
            )
        conn.execute(
            """
            INSERT INTO po_history (po_id, actor_id, action, remark)
            VALUES (%s, %s, 'REJECT', %s)
            """,
            (po_id, current_user["id"], reason),
        )
    return {"po": _serialize_row(updated)}


@router.get("/{po_id}/history")
def get_po_history(po_id: int, current_user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        po = _fetch_po(conn, po_id)
        if not po:
            raise HTTPException(status_code=404, detail="Purchase order not found")
        ensure_can_view(current_user, po)
        rows = conn.execute(
            """
            SELECT h.id, h.po_id, h.actor_id, u.username AS actor_username,
                   u.full_name AS actor_name, h.action, h.remark, h.created_at
            FROM po_history h
            JOIN users u ON u.id = h.actor_id
            WHERE h.po_id = %s
            ORDER BY h.created_at ASC, h.id ASC
            """,
            (po_id,),
        ).fetchall()
    return {"history": [_serialize_row(r) for r in rows]}
