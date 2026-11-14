"""Email + password accounts with a signed session cookie.

The cookie is `user_id.expiry.signature` (HMAC-SHA256 with SECRET_KEY), so checking it needs no
database lookup. A cookie rather than a bearer token because <img> and download links must carry it too."""
import hashlib
import hmac
import os
import re
import time

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from . import db
from .config import SECRET_KEY, SESSION_DAYS

COOKIE = "docintel_session"
EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
router = APIRouter(prefix="/api/auth")


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return salt.hex() + ":" + digest.hex()


def check_password(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split(":")[0])
    return hmac.compare_digest(hash_password(password, salt), stored)


def _sign(payload: str) -> str:
    return hmac.new(SECRET_KEY.encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_token(user_id: int) -> str:
    payload = f"{user_id}.{int(time.time()) + SESSION_DAYS * 86400}"
    return f"{payload}.{_sign(payload)}"


def read_token(token: str | None) -> int | None:
    """The user id if the token is ours and has not expired."""
    try:
        user_id, expiry, sig = token.split(".")
        if hmac.compare_digest(sig, _sign(f"{user_id}.{expiry}")) and int(expiry) > time.time():
            return int(user_id)
    except (AttributeError, ValueError):
        pass
    return None


async def require_user(request: Request):
    """Dependency for every data route. Async on purpose: a context variable set here is visible to
    the endpoint, which is not true when FastAPI runs a sync dependency in a worker thread."""
    user_id = read_token(request.cookies.get(COOKIE))
    if user_id is None:
        raise HTTPException(401, "Sign in to continue")
    db.current_user.set(user_id)


class Credentials(BaseModel):
    email: str
    password: str


def start_session(response: Response, user_id: int):
    response.set_cookie(COOKIE, make_token(user_id), max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax")


@router.post("/register")
def register(c: Credentials, response: Response):
    email = c.email.strip().lower()
    if not EMAIL_RX.match(email):
        raise HTTPException(400, "Enter a valid email address")
    if len(c.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    if db.get_user(email):
        raise HTTPException(409, "An account with this email already exists")
    start_session(response, db.add_user(email, hash_password(c.password)))
    return {"email": email}


@router.post("/login")
def login(c: Credentials, response: Response):
    user = db.get_user(c.email.strip().lower())
    if not user or not check_password(c.password, user["password_hash"]):
        raise HTTPException(401, "Wrong email or password")
    start_session(response, user["id"])
    return {"email": user["email"]}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}


@router.get("/me")
def me(request: Request):
    user_id = read_token(request.cookies.get(COOKIE))
    user = db.one("SELECT email FROM users WHERE id=%s", (user_id,)) if user_id else None
    if not user:
        raise HTTPException(401, "Not signed in")
    return user
