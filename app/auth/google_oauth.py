"""'Sign in with Google' — opens in the user's system browser from Electron
and redirects back to the local sidecar loopback callback.
"""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from google_auth_oauthlib.flow import Flow
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException

from app.auth.crypto import encrypt
from app.auth.deps import get_current_user, get_or_create_desktop_user
from app.config import get_settings
from app.database import get_db
from app.models import User

router = APIRouter(prefix="/auth", tags=["auth"])

LOGIN_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/drive.file",
]


def _client_config() -> dict:
    s = get_settings()
    return {
        "web": {
            "client_id": s.google_client_id,
            "client_secret": s.google_client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [s.google_redirect_uri],
        }
    }


def build_flow(scopes: list[str], state: str | None = None) -> Flow:
    flow = Flow.from_client_config(_client_config(), scopes=scopes, state=state)
    flow.redirect_uri = get_settings().google_redirect_uri
    return flow


def _oauth_done_html(title: str, message: str) -> HTMLResponse:
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{title}</title>
<style>
  body {{ margin:0; font-family:-apple-system,sans-serif; background:#1f1f1f; color:#f1f1f1;
         display:flex; align-items:center; justify-content:center; min-height:100vh; }}
  .box {{ background:#282828; border:1px solid rgba(255,255,255,0.12); border-radius:12px;
          padding:28px 32px; max-width:420px; text-align:center; }}
  h2 {{ margin:0 0 8px; font-size:20px; }}
  p {{ margin:0; color:#aaa; font-size:14px; line-height:1.5; }}
</style>
</head>
<body><div class="box"><h2>{title}</h2><p>{message}</p></div></body>
</html>"""
    )


@router.get("/google/start")
def start_google_login(request: Request):
    s = get_settings()
    if not s.google_client_id or not s.google_client_secret:
        raise HTTPException(
            status_code=400,
            detail="Configure Google Client ID and Client Secret in Setup & Settings first.",
        )
    flow = build_flow(LOGIN_SCOPES)
    auth_url, state = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )
    request.session["oauth_state"] = state
    return RedirectResponse(auth_url)


@router.get("/callback")
def callback(request: Request, code: str, state: str, db: Session = Depends(get_db)):
    if state != request.session.get("oauth_state"):
        return _oauth_done_html("Invalid OAuth state", "Please start sign-in again from the Creator Studio app.")

    flow = build_flow(LOGIN_SCOPES, state=state)
    flow.fetch_token(code=code)
    creds = flow.credentials

    import google.auth.transport.requests
    from google.oauth2 import id_token as google_id_token

    idinfo = google_id_token.verify_oauth2_token(
        creds.id_token, google.auth.transport.requests.Request(), get_settings().google_client_id
    )
    google_id = idinfo["sub"]

    user = db.query(User).filter_by(google_id=google_id).one_or_none()
    if user is None and get_settings().desktop_local_mode:
        # Upgrade the initial local desktop workspace profile in place so local assets stay attached.
        local_user = db.query(User).filter_by(google_id="desktop-local").one_or_none()
        if local_user is not None:
            user = local_user
            user.google_id = google_id
            user.email = idinfo.get("email", user.email)
    if user is None:
        user = User(google_id=google_id, email=idinfo.get("email", ""))
        db.add(user)

    user.name = idinfo.get("name", user.name)
    user.picture_url = idinfo.get("picture", user.picture_url)
    user.drive_access_token_enc = encrypt(creds.token)
    if creds.refresh_token:
        user.drive_refresh_token_enc = encrypt(creds.refresh_token)
    if creds.expiry:
        user.drive_token_expiry = creds.expiry.replace(tzinfo=dt.timezone.utc)

    db.commit()
    db.refresh(user)
    request.session["user_id"] = user.id
    request.session.pop("oauth_state", None)
    return _oauth_done_html(
        "Google account connected",
        "You can close this browser tab and return to Creator Studio.",
    )


@router.post("/disconnect")
def disconnect_google(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user.drive_access_token_enc = ""
    user.drive_refresh_token_enc = ""
    user.drive_token_expiry = None
    db.commit()
    request.session.clear()
    return {"ok": True}


@router.get("/me")
def auth_me(user: User = Depends(get_current_user)):
    s = get_settings()
    return {
        "user": {
            "id": user.id,
            "name": user.name,
            "email": user.email,
            "picture_url": user.picture_url,
            "google_connected": bool(user.drive_access_token_enc),
        },
        "google_configured": bool(s.google_client_id and s.google_client_secret),
    }
