"""Email + password accounts with server-side sessions (httpOnly cookie)."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import smtplib
import threading
from datetime import timedelta
from email.message import EmailMessage

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import ratelimit as rl
from .db import AuthSession, Learner, PasswordReset, SessionLocal, utcnow

COOKIE = "cb_session"
SESSION_DAYS = 30
# Set COOKIE_SECURE=1 when serving over HTTPS.
COOKIE_SECURE = os.environ.get("COOKIE_SECURE") == "1"
_SCRYPT = dict(n=2**14, r=8, p=1, dklen=32)
RESET_MINUTES = 60
APP_URL = os.environ.get("APP_URL", "http://localhost:8710").rstrip("/")
log = logging.getLogger("auth")

router = APIRouter(prefix="/api/auth")


def get_db():
    with SessionLocal() as db:
        yield db


# ---------- passwords ----------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    _, salt, dk = stored.split("$")
    test = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), **_SCRYPT)
    return hmac.compare_digest(test.hex(), dk)


_DUMMY_HASH = hash_password(secrets.token_hex(8))  # equalises timing for unknown emails


# ---------- sessions ----------

def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _start_session(db: Session, user: Learner, response: Response) -> None:
    token = secrets.token_urlsafe(32)
    db.execute(delete(AuthSession).where(AuthSession.expires_at < utcnow()))
    db.add(AuthSession(token_hash=_token_hash(token), learner_id=user.id,
                       expires_at=utcnow() + timedelta(days=SESSION_DAYS)))
    db.commit()
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=COOKIE_SECURE, path="/")


def current_user(request: Request, db: Session = Depends(get_db)) -> Learner:
    token = request.cookies.get(COOKIE)
    if token:
        s = db.scalar(select(AuthSession).where(AuthSession.token_hash == _token_hash(token)))
        if s and s.expires_at > utcnow():
            return s.learner
    raise HTTPException(401, "Not signed in")


def require_admin(user: Learner = Depends(current_user)) -> Learner:
    if user.role != "admin":
        raise HTTPException(403, "Admins only")
    return user


def user_out(u: Learner) -> dict:
    return {"id": u.id, "name": u.name, "email": u.email, "role": u.role}


# ---------- routes ----------

class RegisterIn(BaseModel):
    name: str
    email: str
    password: str


class LoginIn(BaseModel):
    email: str
    password: str


@router.post("/register")
def register(body: RegisterIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = rl.client_ip(request)
    rl.check((rl.register_ip, ip))
    rl.hit((rl.register_ip, ip))
    name, email = body.name.strip(), body.email.strip().lower()
    if not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "Enter a name and a valid email")
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    if db.scalar(select(Learner).where(func.lower(Learner.email) == email)):
        raise HTTPException(409, "An account with that email already exists")
    user = db.scalar(select(Learner).where(Learner.name == name))
    if user and user.password_hash:
        raise HTTPException(409, "That name is taken")
    # The first account with a password administers the app.
    first = db.scalar(select(func.count()).select_from(Learner).where(Learner.password_hash.is_not(None))) == 0
    if not user:  # a learner created before login existed keeps their history
        user = Learner(name=name)
        db.add(user)
    user.email, user.password_hash = email, hash_password(body.password)
    user.role = "admin" if first else "learner"
    db.commit()
    _start_session(db, user, response)
    return user_out(user)


@router.post("/login")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email, ip = body.email.strip().lower(), rl.client_ip(request)
    fail_keys = ((rl.login_fail_ip_email, f"{ip}|{email}"), (rl.login_fail_email, email))
    rl.check((rl.login_ip, ip), *fail_keys)
    rl.hit((rl.login_ip, ip))
    user = db.scalar(select(Learner).where(func.lower(Learner.email) == email))
    if not verify_password(body.password, user.password_hash if user else _DUMMY_HASH) or not user:
        rl.hit(*fail_keys)
        raise HTTPException(401, "Wrong email or password")
    rl.login_fail_ip_email.reset(f"{ip}|{email}")
    _start_session(db, user, response)
    return user_out(user)


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    token = request.cookies.get(COOKIE)
    if token:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _token_hash(token)))
        db.commit()
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: Learner = Depends(current_user)):
    return user_out(user)


# ---------- password reset ----------

def create_reset_link(db: Session, user: Learner) -> str:
    """A single-use link valid for RESET_MINUTES. Earlier unused links for the user stop working."""
    db.execute(delete(PasswordReset).where(
        (PasswordReset.learner_id == user.id) | (PasswordReset.expires_at < utcnow())))
    token = secrets.token_urlsafe(32)
    db.add(PasswordReset(token_hash=_token_hash(token), learner_id=user.id,
                         expires_at=utcnow() + timedelta(minutes=RESET_MINUTES)))
    db.commit()
    return f"{APP_URL}/reset?token={token}"


def _send_reset_email(to: str, name: str, link: str) -> None:
    host = os.environ.get("SMTP_HOST")
    if not host:
        # No mail server configured: the link goes to the server log for whoever runs the app.
        log.warning("Password reset requested for %s; SMTP_HOST is not set, so the link is logged "
                    "instead of emailed: %s", to, link)
        return
    msg = EmailMessage()
    msg["Subject"] = "Reset your Course Builder password"
    msg["From"] = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER") or f"no-reply@{host}"
    msg["To"] = to
    msg.set_content(f"Hi {name},\n\nUse this link to choose a new password. It works once and expires in "
                    f"{RESET_MINUTES} minutes:\n\n{link}\n\nIf you didn't ask for this, ignore this email; "
                    "your password hasn't changed.\n")
    try:
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=20) as smtp:
            if os.environ.get("SMTP_STARTTLS", "1") == "1":
                smtp.starttls()
            if os.environ.get("SMTP_USER"):
                smtp.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            smtp.send_message(msg)
    except Exception:  # noqa: BLE001
        log.exception("Couldn't send the password reset email to %s", to)


class ForgotIn(BaseModel):
    email: str


class ResetIn(BaseModel):
    token: str
    password: str


@router.post("/forgot")
def forgot(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    """Always answers the same way, so it can't be used to find out who has an account."""
    email, ip = body.email.strip().lower(), rl.client_ip(request)
    rl.check((rl.forgot_ip, ip), (rl.forgot_email, email))
    rl.hit((rl.forgot_ip, ip), (rl.forgot_email, email))
    user = db.scalar(select(Learner).where(func.lower(Learner.email) == email))
    if user and user.password_hash:
        link = create_reset_link(db, user)
        # Send in the background so response time doesn't reveal whether the account exists.
        threading.Thread(target=_send_reset_email, args=(user.email, user.name, link), daemon=True).start()
    return {"ok": True, "message": "If that email has an account, a reset link is on its way."}


@router.post("/reset")
def reset_password(body: ResetIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = rl.client_ip(request)
    rl.check((rl.reset_ip, ip))
    rl.hit((rl.reset_ip, ip))
    r = db.scalar(select(PasswordReset).where(PasswordReset.token_hash == _token_hash(body.token)))
    if not r or r.used_at or r.expires_at < utcnow():
        raise HTTPException(400, "This reset link is invalid or has expired. Ask for a new one.")
    if len(body.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    user = r.learner
    user.password_hash = hash_password(body.password)
    r.used_at = utcnow()
    # Sign out everywhere: whoever knew the old password loses access.
    db.execute(delete(AuthSession).where(AuthSession.learner_id == user.id))
    db.commit()
    rl.login_fail_email.reset(user.email.lower())
    _start_session(db, user, response)
    return user_out(user)
