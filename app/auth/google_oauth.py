"""Google OAuth helpers for the optional YouTube channel connection
(see app/routers/channel.py). There is no app login — the desktop app is local.
"""

from __future__ import annotations

import html as html_lib

from fastapi.responses import HTMLResponse
from google_auth_oauthlib.flow import Flow

from app.config import get_settings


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


def build_flow(scopes: list[str], state: str | None = None, code_verifier: str | None = None) -> Flow:
    """`code_verifier` must be the one from the flow that built the sign-in URL (PKCE), or
    Google rejects the token exchange with "Missing code verifier"."""
    flow = Flow.from_client_config(_client_config(), scopes=scopes, state=state, code_verifier=code_verifier)
    flow.redirect_uri = get_settings().google_redirect_uri
    return flow


def _oauth_done_html(title: str, message: str) -> HTMLResponse:
    safe_title = html_lib.escape(title)
    safe_message = html_lib.escape(message)
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>{safe_title}</title>
<style>
  body {{ margin:0; font-family:-apple-system,sans-serif; background:#f6f7f9; color:#1b1f24;
         display:flex; align-items:center; justify-content:center; min-height:100vh; }}
  .box {{ background:#fff; border:1px solid #e4e7eb; border-radius:14px;
          padding:28px 32px; max-width:420px; text-align:center; box-shadow:0 4px 18px rgba(0,0,0,.06); }}
  h2 {{ margin:0 0 8px; font-size:20px; }}
  p {{ margin:0; color:#5f6b7a; font-size:14px; line-height:1.5; }}
</style>
</head>
<body><div class="box"><h2>{safe_title}</h2><p>{safe_message}</p></div></body>
</html>"""
    )
