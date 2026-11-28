from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from auth import (
    COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_token,
    get_current_user,
    verify_password,
)
from db import get_conn

router = APIRouter(prefix="/api", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


@router.post("/login")
def login(body: LoginRequest, response: Response):
    username = body.username.strip()
    if not username or not body.password:
        raise HTTPException(status_code=401, detail="Invalid username or password")

    with get_conn() as conn:
        user = conn.execute(
            """
            SELECT id, username, full_name, password_hash, is_creator, is_approver
            FROM users
            WHERE username = %s
            """,
            (username,),
        ).fetchone()

    if not user or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid username or password")

    token = create_token(user["id"])
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )
    return {
        "token": token,
        "user": {
            "id": user["id"],
            "username": user["username"],
            "full_name": user["full_name"],
            "is_creator": user["is_creator"],
            "is_approver": user["is_approver"],
        },
    }


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return {"message": "Logged out"}


@router.get("/me")
def me(current_user: dict = Depends(get_current_user)):
    return {"user": current_user}
