#!/usr/bin/env python3
"""Shopify Embedded App backend for Lyria Music Publisher."""

from __future__ import annotations

import base64
import html
import json
import mimetypes
import os
import re
import secrets
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from shopify_api import (
    CREDIT_PACKS,
    PLANS,
    ShopStore,
    create_shopify_credit_purchase,
    create_shopify_subscription,
    exchange_oauth_token,
    exchange_session_token_for_offline_token,
    is_shopify_configured,
    local_dev_shop,
    publish_release_to_shopify,
    refresh_offline_token,
    valid_shop_domain,
    verify_app_bridge_jwt,
    verify_shopify_hmac,
    verify_webhook_hmac,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
AUDIO_DIR = DATA_DIR / "audio"
PREVIEW_DIR = DATA_DIR / "previews"
COVER_DIR = DATA_DIR / "covers"
BUNDLE_DIR = DATA_DIR / "bundles"
ENV_FILE = BASE_DIR / ".env"

GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_API_REVISION = "2026-05-20"
COWRITER_MODEL = "gemini-4-hydrogen"
COVER_ART_MODEL = "gemini-nano-banana-2.1"
ALLOWED_MODELS = {"lyria-3.5", "lyria-3-clip-preview"}
ALLOWED_FORMATS = {"audio/mp3", "audio/wav"}
REQUEST_TIMEOUT_SECONDS = 300

CREDIT_COSTS = {
    "lyria-3.5": 5,
    "lyria-3-clip-preview": 3,
    "cover_art": 2,
    "cowrite": 1,
}

STORE = ShopStore(DATA_DIR / "shopify_store.db")


def load_dotenv(env_path: Path) -> None:
    """Load simple KEY=VALUE pairs from .env into os.environ without overriding."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ and value != "your_paid_tier_gemini_api_key_here":
            os.environ[key] = value


def ensure_storage() -> None:
    for folder in (DATA_DIR, AUDIO_DIR, PREVIEW_DIR, COVER_DIR, BUNDLE_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def get_gemini_key(override_key: str | None = None) -> str:
    if override_key and override_key.strip():
        return override_key.strip()
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key and env_key != "your_paid_tier_gemini_api_key_here":
        return env_key
    return ""


def ext_for_mime(mime_type: str, default: str = "mp3") -> str:
    norm = (mime_type or "").lower()
    if "wav" in norm:
        return "wav"
    if "png" in norm:
        return "png"
    if "jpeg" in norm or "jpg" in norm:
        return "jpg"
    if "webp" in norm:
        return "webp"
    return default


def _extract_error_message(raw_err: str, fallback: str) -> str:
    try:
        parsed = json.loads(raw_err)
    except Exception:
        return raw_err or fallback
    if isinstance(parsed, list) and parsed:
        parsed = parsed[0]
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])
        if isinstance(err, str) and err:
            return err
        if parsed.get("message"):
            return str(parsed["message"])
    return raw_err or fallback


def call_interactions_api(*, api_key: str, body: dict[str, Any], timeout: int = REQUEST_TIMEOUT_SECONDS) -> dict[str, Any]:
    req = urllib.request.Request(
        GEMINI_INTERACTIONS_URL,
        data=json.dumps(body).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Api-Revision": GEMINI_API_REVISION,
            "x-goog-api-key": api_key.strip(),
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
            if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                return parsed[0]
            if not isinstance(parsed, dict):
                raise RuntimeError(f"Unexpected Gemini API response type: {type(parsed).__name__}")
            return parsed
    except urllib.error.HTTPError as exc:
        raw_err = exc.read().decode("utf-8", errors="replace")
        message = _extract_error_message(raw_err, str(exc))
        raise RuntimeError(f"Gemini API error ({exc.code}): {message}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error calling Gemini API: {exc.reason}") from exc
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"Error calling Gemini API: {exc}") from exc


def extract_outputs(response_json: dict[str, Any]) -> dict[str, Any]:
    audio_bytes: bytes | None = None
    audio_mime = "audio/mp3"
    image_bytes: bytes | None = None
    image_mime = "image/png"
    text_blocks: list[str] = []

    for step in response_json.get("steps", []) or []:
        if step.get("type") != "model_output":
            continue
        for block in step.get("content", []) or []:
            btype = block.get("type")
            if btype == "audio" and block.get("data"):
                audio_bytes = base64.b64decode(block["data"])
                audio_mime = block.get("mime_type") or audio_mime
            elif btype == "image" and block.get("data"):
                image_bytes = base64.b64decode(block["data"])
                image_mime = block.get("mime_type") or image_mime
            elif btype == "text" and block.get("text"):
                text_blocks.append(block["text"])

    return {
        "audio_bytes": audio_bytes,
        "audio_mime": audio_mime,
        "image_bytes": image_bytes,
        "image_mime": image_mime,
        "text": "\n\n".join(text_blocks).strip(),
    }


def generate_cover_file(*, api_key: str, release_id: str, title: str, prompt: str) -> tuple[str, str]:
    art_prompt = (
        f"Square digital album cover art for '{title}'. Theme: {prompt}. "
        "Clean editorial cover art, rich lighting, no overlaid text or watermarks."
    )
    resp = call_interactions_api(
        api_key=api_key,
        body={
            "model": COVER_ART_MODEL,
            "input": art_prompt,
            "response_format": {"type": "image", "aspect_ratio": "1:1", "image_size": "1K"},
        },
        timeout=120,
    )
    if resp.get("status") == "failed":
        raise RuntimeError(resp.get("error", {}).get("message") or "Cover art failed.")
    outputs = extract_outputs(resp)
    if not outputs["image_bytes"]:
        raise RuntimeError("Cover art model returned no image.")
    ext = ext_for_mime(outputs["image_mime"], default="png")
    filename = f"{release_id}.{ext}"
    ensure_storage()
    (COVER_DIR / filename).write_bytes(outputs["image_bytes"])
    return filename, f"/media/cover/{filename}"


def build_digital_bundle(release: dict[str, Any]) -> tuple[str, str]:
    """Create a downloadable digital delivery ZIP containing audio, cover art, lyrics, and license."""
    ensure_storage()
    release_id = release["id"]
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", release["title"]).strip("_") or release_id
    bundle_filename = f"{release_id}_{safe_slug[:32]}.zip"
    bundle_path = BUNDLE_DIR / bundle_filename

    license_text = (
        f"LYRIA MUSIC PUBLISHER — DIGITAL AUDIO LICENSE\n"
        f"=============================================\n"
        f"Release Title: {release['title']}\n"
        f"Release ID: {release_id}\n"
        f"Store: {release['shop_domain']}\n"
        f"License Type: {release.get('license_type') or 'Royalty-Free Commercial'}\n"
        f"Genre: {release.get('genre') or 'Custom'}\n"
        f"Tempo / Key: {release.get('bpm') or 110} BPM · {release.get('musical_key') or 'Auto'}\n"
        f"Issued At: {release.get('created_at')}\n\n"
        f"This digital release includes the master audio file and artwork.\n"
    )

    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        audio_path = AUDIO_DIR / Path(release["audio_filename"]).name
        if audio_path.is_file():
            zf.write(audio_path, arcname=f"{safe_slug}{audio_path.suffix}")
        if release.get("cover_filename"):
            cover_path = COVER_DIR / Path(release["cover_filename"]).name
            if cover_path.is_file():
                zf.write(cover_path, arcname=f"cover{cover_path.suffix}")
        if release.get("lyrics"):
            zf.writestr("lyrics.txt", release["lyrics"])
        zf.writestr("LICENSE.txt", license_text)

    return bundle_filename, f"/media/bundle/{bundle_filename}"


def sanitize_title(prompt: str, custom_title: str | None) -> str:
    if custom_title and custom_title.strip():
        return custom_title.strip()[:80]
    cleaned = re.sub(r"\s+", " ", prompt).strip()
    return cleaned if len(cleaned) <= 48 else cleaned[:45].rstrip() + "..."


class ShopifyPublisherHandler(BaseHTTPRequestHandler):
    """HTTP handler for Shopify OAuth, Embedded Admin UI, Billing, Publishing, and Webhooks."""

    server_version = "ShopifyLyriaPublisher/1.0"

    def log_message(self, format: str, *args: Any) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        try:
            print(f"[{ts}] {self.address_string()} - {format % args}", flush=True)
        except OSError:
            pass

    def _safe_write(self, data: bytes) -> None:
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._safe_write(raw)

    def _send_html(self, html_text: str, status: int = HTTPStatus.OK) -> None:
        raw = html_text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self._safe_write(raw)

    def _send_redirect(self, location: str) -> None:
        self.send_response(HTTPStatus.FOUND)
        self.send_header("Location", location)
        self.end_headers()

    def _read_raw_body(self, max_bytes: int = 120 * 1024 * 1024) -> bytes:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return b""
        if length > max_bytes:
            raise ValueError("Payload too large.")
        return self.rfile.read(length)

    def _read_json_body(self) -> dict[str, Any]:
        raw = self._read_raw_body()
        if not raw:
            return {}
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def _resolve_shop(self, query_params: dict[str, str] | None = None, payload: dict[str, Any] | None = None) -> str:
        """Resolve active shop domain from App Bridge JWT, query param, or Local Dev Shop."""
        auth_header = self.headers.get("Authorization", "")
        if auth_header.startswith("Bearer ") and is_shopify_configured():
            token = auth_header[len("Bearer ") :].strip()
            secret = os.environ.get("SHOPIFY_API_SECRET", "").strip()
            client_id = os.environ.get("SHOPIFY_API_KEY", "").strip()
            claims = verify_app_bridge_jwt(token, secret, client_id)
            if claims and claims.get("dest"):
                host = urlparse(claims["dest"]).netloc
                shop = valid_shop_domain(host)
                if shop:
                    existing = STORE.get_shop_with_token(shop)
                    expires_at = float((existing or {}).get("token_expires_at") or 0)
                    needs_fresh = (
                        not existing
                        or not existing.get("access_token")
                        or expires_at <= time.time() + 120
                    )
                    if needs_fresh:
                        try:
                            tok_data = exchange_session_token_for_offline_token(
                                shop=shop,
                                session_token=token,
                                client_id=client_id,
                                client_secret=secret,
                            )
                            STORE.ensure_shop(
                                shop,
                                access_token=tok_data["access_token"],
                                refresh_token=tok_data["refresh_token"],
                                token_expires_at=tok_data["expires_at"],
                            )
                        except Exception:
                            STORE.ensure_shop(shop)
                    return shop

        if query_params and query_params.get("shop"):
            shop = valid_shop_domain(query_params["shop"])
            if shop:
                return shop

        if payload and payload.get("shop"):
            shop = valid_shop_domain(str(payload["shop"]))
            if shop:
                return shop

        if not is_shopify_configured():
            return local_dev_shop()
        return ""

    def _get_live_access_token(self, shop_domain: str) -> str:
        """Return a valid expiring Shopify Admin API access token, refreshing via refresh_token if needed."""
        shop_row = STORE.get_shop_with_token(shop_domain) or {}
        token = str(shop_row.get("access_token") or "")
        refresh_tok = str(shop_row.get("refresh_token") or "")
        expires_at = float(shop_row.get("token_expires_at") or 0)
        if refresh_tok and (not token or expires_at <= time.time() + 120) and is_shopify_configured():
            try:
                tok_data = refresh_offline_token(
                    shop=shop_domain,
                    refresh_token=refresh_tok,
                    client_id=os.environ.get("SHOPIFY_API_KEY", "").strip(),
                    client_secret=os.environ.get("SHOPIFY_API_SECRET", "").strip(),
                )
                STORE.ensure_shop(
                    shop_domain,
                    access_token=tok_data["access_token"],
                    refresh_token=tok_data["refresh_token"],
                    token_expires_at=tok_data["expires_at"],
                )
                return tok_data["access_token"]
            except Exception:
                pass
        return token

    def _serve_file(self, file_path: Path, *, support_ranges: bool = False, attachment: bool = False) -> None:
        if not file_path.is_file():
            self._send_json({"error": "File not found"}, HTTPStatus.NOT_FOUND)
            return

        mime_type, _ = mimetypes.guess_type(str(file_path))
        overrides = {
            ".mp3": "audio/mpeg",
            ".wav": "audio/wav",
            ".zip": "application/zip",
            ".js": "application/javascript; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".html": "text/html; charset=utf-8",
        }
        mime_type = overrides.get(file_path.suffix.lower()) or mime_type or "application/octet-stream"
        data = file_path.read_bytes()
        if file_path.name == "index.html" and is_shopify_configured():
            api_key = os.environ.get("SHOPIFY_API_KEY", "").strip()
            if api_key and b"app-bridge.js" not in data:
                snippet = (
                    f'  <meta name="shopify-api-key" content="{html.escape(api_key, quote=True)}" />\n'
                    '  <script src="https://cdn.shopify.com/shopifycloud/app-bridge.js"></script>\n'
                    "</head>"
                ).encode("utf-8")
                data = data.replace(b"</head>", snippet, 1)
        total = len(data)
        range_header = self.headers.get("Range") if support_ranges else None

        if range_header and range_header.startswith("bytes="):
            spec = range_header.replace("bytes=", "", 1).split(",")[0].strip()
            s_str, e_str = (spec.split("-", 1) + [""])[:2]
            start = max(0, int(s_str) if s_str else 0)
            end = min(total - 1, int(e_str) if e_str else total - 1)
            if start > end or start >= total:
                self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                self.send_header("Content-Range", f"bytes */{total}")
                self.end_headers()
                return
            chunk = data[start : end + 1]
            self.send_response(HTTPStatus.PARTIAL_CONTENT)
            self.send_header("Content-Type", mime_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            self.send_header("Content-Length", str(len(chunk)))
            self.end_headers()
            self._safe_write(chunk)
            return

        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", mime_type)
        if support_ranges:
            self.send_header("Accept-Ranges", "bytes")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{file_path.name}"')
        if file_path.suffix.lower() == ".html" and is_shopify_configured():
            self.send_header("Content-Security-Policy", "frame-ancestors https://*.myshopify.com https://admin.shopify.com;")
        self.send_header("Content-Length", str(total))
        self.end_headers()
        self._safe_write(data)

    def _app_origin(self) -> str:
        env_url = os.environ.get("APP_URL", "").strip().rstrip("/")
        if env_url:
            return env_url
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        host = self.headers.get("Host") or "127.0.0.1:8790"
        return f"{proto}://{host}"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        q = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}

        if path == "/healthz":
            self._send_json({"ok": True})
            return

        if path == "/privacy":
            self._send_html(
                """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>Privacy Policy — Lyria Music Publisher</title>
<style>body{font-family:-apple-system,BlinkMacSystemFont,sans-serif;max-width:720px;margin:48px auto;padding:0 20px;line-height:1.6;color:#111827}h1{margin-bottom:8px}</style></head>
<body><h1>Privacy Policy — Lyria Music Publisher</h1>
<p>Lyria Music Publisher only stores the Shopify store domain, OAuth access token, credit ledger, and generated music release metadata needed to publish digital audio products to your Shopify store.</p>
<p>We do not sell merchant or customer data. In compliance with Shopify GDPR webhooks (<code>customers/data_request</code>, <code>customers/redact</code>, <code>shop/redact</code>), all store records and generated media files are permanently deleted when a store requests redaction or uninstalls.</p></body></html>"""
            )
            return

        if path == "/terms":
            self._send_html(
                """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><title>Terms of Service — Lyria Music Publisher</title>
<style>body{font-family:-apple-system,BlinkMacSystemFont,sans-serif;max-width:720px;margin:48px auto;padding:0 20px;line-height:1.6;color:#111827}h1{margin-bottom:8px}h2{margin-top:24px;font-size:18px}</style></head>
<body><h1>Terms of Service — Lyria Music Publisher</h1>
<p>By installing or using Lyria Music Publisher (&ldquo;the App&rdquo;) on your Shopify store, you agree to these Terms of Service.</p>
<h2>1. Service Description</h2>
<p>The App enables Shopify merchants to generate original AI audio tracks, cover art, and product copy using Google Gemini models and publish digital audio products to their Shopify store.</p>
<h2>2. Billing &amp; Credits</h2>
<p>All subscription plans and credit packs are billed through the Shopify Billing API. You may cancel your subscription or uninstall the App at any time through your Shopify Admin.</p>
<h2>3. Acceptable Use &amp; Content Responsibility</h2>
<p>You are responsible for ensuring that prompts, lyrics, metadata, and published digital products comply with applicable copyright laws, Shopify&rsquo;s Acceptable Use Policy, and Google Gemini API terms.</p>
<h2>4. Availability &amp; Liability</h2>
<p>The App is provided &ldquo;as is&rdquo; without warranties of uninterrupted availability. To the maximum extent permitted by law, the App developer is not liable for indirect or consequential damages arising from use of the App.</p>
<h2>5. Data &amp; Uninstallation</h2>
<p>See our <a href="/privacy">Privacy Policy</a> for details on data handling and automatic deletion upon store uninstallation or GDPR redaction requests.</p></body></html>"""
            )
            return

        if path == "/auth/install":
            self._handle_auth_install(q)
            return
        if path == "/auth/callback":
            self._handle_auth_callback(q)
            return
        if path == "/api/billing/confirm":
            self._handle_billing_confirm(q)
            return

        if path == "/api/session":
            shop_domain = self._resolve_shop(q)
            if not shop_domain:
                self._send_json({"error": "Missing or invalid shop domain. Open via Shopify Admin."}, HTTPStatus.UNAUTHORIZED)
                return
            shop = STORE.ensure_shop(shop_domain)
            self._send_json(
                {
                    "ok": True,
                    "shop": shop,
                    "shopify_configured": is_shopify_configured(),
                    "shopify_api_key": os.environ.get("SHOPIFY_API_KEY", "").strip(),
                    "has_env_gemini_key": bool(get_gemini_key()),
                    "plans": PLANS,
                    "credit_packs": CREDIT_PACKS,
                    "credit_costs": CREDIT_COSTS,
                }
            )
            return

        if path == "/api/releases":
            shop_domain = self._resolve_shop(q)
            if not shop_domain:
                self._send_json({"error": "Missing shop context."}, HTTPStatus.UNAUTHORIZED)
                return
            STORE.ensure_shop(shop_domain)
            self._send_json({"releases": STORE.list_releases(shop_domain)})
            return

        media_map = {
            "/media/audio/": (AUDIO_DIR, True, False),
            "/media/preview/": (PREVIEW_DIR, True, False),
            "/media/cover/": (COVER_DIR, False, False),
            "/media/bundle/": (BUNDLE_DIR, False, True),
        }
        for prefix, (directory, rng, attach) in media_map.items():
            if path.startswith(prefix):
                filename = Path(path[len(prefix) :]).name
                self._serve_file(directory / filename, support_ranges=rng, attachment=attach)
                return

        rel = "index.html" if path == "/" else path.lstrip("/")
        target = (STATIC_DIR / rel).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())):
            self._send_json({"error": "Forbidden"}, HTTPStatus.FORBIDDEN)
            return
        self._serve_file(target)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        routes = {
            "/api/generate": self._handle_generate,
            "/api/save-demo": self._handle_save_demo,
            "/api/cowrite": self._handle_cowrite,
            "/api/cover-art": self._handle_cover_art,
            "/api/preview-clip": self._handle_save_preview_clip,
            "/api/shopify/publish": self._handle_shopify_publish,
            "/api/billing/subscribe": self._handle_billing_subscribe,
            "/api/billing/topup": self._handle_billing_topup,
            "/webhooks/app/uninstalled": self._handle_webhook_uninstall,
            "/webhooks/compliance": self._handle_webhook_compliance,
        }
        handler = routes.get(parsed.path)
        if handler:
            handler()
            return
        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/releases/"):
            release_id = parsed.path[len("/api/releases/") :].strip()
            shop_domain = self._resolve_shop()
            if not shop_domain:
                self._send_json({"error": "Unauthorized"}, HTTPStatus.UNAUTHORIZED)
                return
            removed = STORE.delete_release(release_id, shop_domain)
            if not removed:
                self._send_json({"error": "Release not found"}, HTTPStatus.NOT_FOUND)
                return
            self._delete_release_files(removed)
            self._send_json({"deleted": release_id})
            return
        self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

    @staticmethod
    def _delete_release_files(release: dict[str, Any]) -> None:
        pairs = [
            (AUDIO_DIR, release.get("audio_filename")),
            (PREVIEW_DIR, release.get("preview_filename")),
            (COVER_DIR, release.get("cover_filename")),
            (BUNDLE_DIR, release.get("bundle_filename")),
        ]
        for folder, fname in pairs:
            if fname:
                p = (folder / Path(fname).name).resolve()
                if p.is_file() and str(p).startswith(str(folder.resolve())):
                    p.unlink()

    def _handle_auth_install(self, q: dict[str, str]) -> None:
        shop = valid_shop_domain(q.get("shop"))
        if not shop:
            self._send_json({"error": "Invalid shop parameter (expected *.myshopify.com)."}, HTTPStatus.BAD_REQUEST)
            return
        if not is_shopify_configured():
            self._send_redirect(f"/?shop={urllib.parse.quote(shop)}")
            return

        client_id = os.environ["SHOPIFY_API_KEY"].strip()
        scopes = os.environ.get("SHOPIFY_SCOPES", "read_products,write_products,write_files").strip()
        redirect_uri = f"{self._app_origin()}/auth/callback"
        state = secrets.token_hex(16)
        auth_url = (
            f"https://{shop}/admin/oauth/authorize?"
            + urllib.parse.urlencode(
                {
                    "client_id": client_id,
                    "scope": scopes,
                    "redirect_uri": redirect_uri,
                    "state": state,
                }
            )
        )
        self._send_redirect(auth_url)

    def _handle_auth_callback(self, q: dict[str, str]) -> None:
        shop = valid_shop_domain(q.get("shop"))
        code = q.get("code", "").strip()
        secret = os.environ.get("SHOPIFY_API_SECRET", "").strip()
        client_id = os.environ.get("SHOPIFY_API_KEY", "").strip()

        if not shop or not code:
            self._send_json({"error": "Missing shop or OAuth code."}, HTTPStatus.BAD_REQUEST)
            return
        if not verify_shopify_hmac(q, secret):
            self._send_json({"error": "Invalid Shopify HMAC signature."}, HTTPStatus.UNAUTHORIZED)
            return

        try:
            tok_data = exchange_oauth_token(shop=shop, code=code, client_id=client_id, client_secret=secret)
        except Exception as exc:
            self._send_json({"error": f"OAuth exchange failed: {exc}"}, HTTPStatus.BAD_GATEWAY)
            return

        STORE.ensure_shop(
            shop,
            access_token=tok_data["access_token"],
            refresh_token=tok_data["refresh_token"],
            token_expires_at=tok_data["expires_at"],
        )
        self._send_redirect(f"https://{shop}/admin/apps/{client_id}")

    def _handle_webhook_uninstall(self) -> None:
        raw = self._read_raw_body()
        secret = os.environ.get("SHOPIFY_API_SECRET", "").strip()
        if secret and not verify_webhook_hmac(raw, self.headers.get("X-Shopify-Hmac-Sha256"), secret):
            self._send_json({"error": "Invalid webhook HMAC"}, HTTPStatus.UNAUTHORIZED)
            return
        shop = valid_shop_domain(self.headers.get("X-Shopify-Shop-Domain"))
        if shop:
            STORE.mark_uninstalled(shop)
        self._send_json({"ok": True})

    def _handle_webhook_compliance(self) -> None:
        """Handle mandatory Shopify GDPR compliance webhooks (customers/data_request, customers/redact, shop/redact)."""
        raw = self._read_raw_body()
        secret = os.environ.get("SHOPIFY_API_SECRET", "").strip()
        if secret and not verify_webhook_hmac(raw, self.headers.get("X-Shopify-Hmac-Sha256"), secret):
            self._send_json({"error": "Invalid webhook HMAC"}, HTTPStatus.UNAUTHORIZED)
            return
        topic = (self.headers.get("X-Shopify-Topic") or "").strip().lower()
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        shop = valid_shop_domain(payload.get("shop_domain") or self.headers.get("X-Shopify-Shop-Domain"))
        if topic == "shop/redact" and shop:
            removed_releases = STORE.delete_shop_data(shop)
            for rel in removed_releases:
                self._delete_release_files(rel)
        self._send_json({"ok": True, "topic": topic})

    def _handle_billing_subscribe(self) -> None:
        try:
            payload = self._read_json_body()
            shop_domain = self._resolve_shop(payload=payload)
            if not shop_domain:
                self._send_json({"error": "Unauthorized shop"}, HTTPStatus.UNAUTHORIZED)
                return
            plan_id = str(payload.get("plan_id") or "creator")
            plan = PLANS.get(plan_id)
            if not plan:
                self._send_json({"error": "Invalid plan_id"}, HTTPStatus.BAD_REQUEST)
                return

            token = self._get_live_access_token(shop_domain)
            return_url = f"{self._app_origin()}/api/billing/confirm?shop={urllib.parse.quote(shop_domain)}&kind=plan&id={plan_id}"
            res = create_shopify_subscription(shop=shop_domain, access_token=token, plan_id=plan_id, return_url=return_url)
            if res["mode"] == "local_preview":
                updated = STORE.adjust_credits(
                    shop_domain,
                    int(plan["monthly_credits"]),
                    f"plan:{plan_id}",
                    new_plan=plan_id,
                    subscription_id=f"local_sub_{plan_id}",
                )
                self._send_json({"mode": "local_preview", "shop": updated})
                return
            self._send_json(res)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _handle_billing_topup(self) -> None:
        try:
            payload = self._read_json_body()
            shop_domain = self._resolve_shop(payload=payload)
            if not shop_domain:
                self._send_json({"error": "Unauthorized shop"}, HTTPStatus.UNAUTHORIZED)
                return
            pack_id = str(payload.get("pack_id") or "pack_50")
            pack = CREDIT_PACKS.get(pack_id)
            if not pack:
                self._send_json({"error": "Invalid pack_id"}, HTTPStatus.BAD_REQUEST)
                return

            token = self._get_live_access_token(shop_domain)
            return_url = f"{self._app_origin()}/api/billing/confirm?shop={urllib.parse.quote(shop_domain)}&kind=pack&id={pack_id}"
            res = create_shopify_credit_purchase(shop=shop_domain, access_token=token, pack_id=pack_id, return_url=return_url)
            if res["mode"] == "local_preview":
                updated = STORE.adjust_credits(shop_domain, int(pack["credits"]), f"topup:{pack_id}")
                self._send_json({"mode": "local_preview", "shop": updated})
                return
            self._send_json(res)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _handle_billing_confirm(self, q: dict[str, str]) -> None:
        shop = valid_shop_domain(q.get("shop"))
        kind = q.get("kind", "")
        item_id = q.get("id", "")
        charge_id = q.get("charge_id", "")
        if shop and kind == "plan" and item_id in PLANS:
            plan = PLANS[item_id]
            STORE.adjust_credits(shop, int(plan["monthly_credits"]), f"shopify_sub:{item_id}", ref_id=charge_id, new_plan=item_id, subscription_id=charge_id)
        elif shop and kind == "pack" and item_id in CREDIT_PACKS:
            pack = CREDIT_PACKS[item_id]
            STORE.adjust_credits(shop, int(pack["credits"]), f"shopify_pack:{item_id}", ref_id=charge_id)

        client_id = os.environ.get("SHOPIFY_API_KEY", "").strip()
        if shop and client_id:
            self._send_redirect(f"https://{shop}/admin/apps/{client_id}")
        else:
            self._send_redirect("/")

    def _require_shop_and_gemini(self) -> tuple[dict[str, Any], str, str] | None:
        try:
            payload = self._read_json_body()
        except Exception as exc:
            self._send_json({"error": f"Invalid JSON: {exc}"}, HTTPStatus.BAD_REQUEST)
            return None
        shop_domain = self._resolve_shop(payload=payload)
        if not shop_domain:
            self._send_json({"error": "Missing shop context."}, HTTPStatus.UNAUTHORIZED)
            return None
        gemini_key = get_gemini_key(payload.get("api_key"))
        if not gemini_key:
            self._send_json({"error": "Enter your paid-tier Gemini API key in Studio Settings.", "code": "MISSING_API_KEY"}, HTTPStatus.UNAUTHORIZED)
            return None
        STORE.ensure_shop(shop_domain)
        return payload, shop_domain, gemini_key

    def _handle_generate(self) -> None:
        ctx = self._require_shop_and_gemini()
        if not ctx:
            return
        payload, shop_domain, gemini_key = ctx

        prompt = str(payload.get("prompt") or "").strip()
        if not prompt:
            self._send_json({"error": "Prompt is required."}, HTTPStatus.BAD_REQUEST)
            return

        model = str(payload.get("model") or "lyria-3.5").strip()
        if model not in ALLOWED_MODELS:
            model = "lyria-3.5"
        output_format = str(payload.get("format") or "audio/mp3").strip()
        if output_format not in ALLOWED_FORMATS:
            output_format = "audio/mp3"

        needed = CREDIT_COSTS[model] + (CREDIT_COSTS["cover_art"] if payload.get("generate_cover") else 0)
        shop_info = STORE.ensure_shop(shop_domain)
        if shop_info["credits"] < needed:
            self._send_json({"error": f"Need {needed} credits (balance: {shop_info['credits']}).", "code": "INSUFFICIENT_CREDITS"}, HTTPStatus.PAYMENT_REQUIRED)
            return

        body: dict[str, Any] = {"model": model, "input": prompt}
        if model == "lyria-3.5" and output_format == "audio/wav":
            body["response_format"] = {"type": "audio", "mime_type": "audio/wav"}

        try:
            resp = call_interactions_api(api_key=gemini_key, body=body)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)
            return

        if resp.get("status") == "failed":
            err_obj = resp.get("error")
            err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj or "")
            self._send_json({"error": err_msg or "Generation failed."}, HTTPStatus.BAD_GATEWAY)
            return

        outputs = extract_outputs(resp)
        if not outputs["audio_bytes"]:
            self._send_json({"error": "Lyria returned no audio data."}, HTTPStatus.BAD_GATEWAY)
            return

        release_id = uuid.uuid4().hex[:12]
        ext = ext_for_mime(outputs["audio_mime"])
        audio_filename = f"{release_id}.{ext}"
        ensure_storage()
        (AUDIO_DIR / audio_filename).write_bytes(outputs["audio_bytes"])

        title = sanitize_title(prompt, payload.get("title"))
        release: dict[str, Any] = {
            "id": release_id,
            "shop_domain": shop_domain,
            "title": title,
            "prompt": prompt,
            "lyrics": outputs["text"],
            "genre": str(payload.get("genre") or ""),
            "mood": str(payload.get("mood") or ""),
            "bpm": int(payload.get("bpm") or 110),
            "musical_key": str(payload.get("musical_key") or ""),
            "license_type": str(payload.get("license_type") or "Royalty-Free Commercial"),
            "price": str(payload.get("price") or "19.99"),
            "model": model,
            "mime_type": outputs["audio_mime"],
            "audio_filename": audio_filename,
            "audio_url": f"/media/audio/{audio_filename}",
            "preview_filename": audio_filename,
            "preview_url": f"/media/audio/{audio_filename}",
            "publish_status": "draft_local",
            "size_bytes": len(outputs["audio_bytes"]),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        cover_warning = None
        if payload.get("generate_cover"):
            try:
                cf, curl = generate_cover_file(api_key=gemini_key, release_id=release_id, title=title, prompt=prompt)
                release["cover_filename"] = cf
                release["cover_url"] = curl
            except Exception as exc:
                cover_warning = str(exc)

        bf, burl = build_digital_bundle(release)
        release["bundle_filename"] = bf
        release["bundle_url"] = burl
        STORE.save_release(release)

        charge = CREDIT_COSTS[model] + (CREDIT_COSTS["cover_art"] if release.get("cover_url") else 0)
        updated_shop = STORE.adjust_credits(shop_domain, -charge, f"release:{model}", ref_id=release_id)
        out: dict[str, Any] = {"release": release, "shop": updated_shop}
        if cover_warning:
            out["cover_warning"] = cover_warning
        self._send_json(out, HTTPStatus.CREATED)

    def _handle_save_demo(self) -> None:
        """Save an offline browser-synth WAV release so merchants can test Shopify publishing & ZIP bundles locally."""
        try:
            payload = self._read_json_body()
            shop_domain = self._resolve_shop(payload=payload)
            if not shop_domain:
                self._send_json({"error": "Missing shop context."}, HTTPStatus.UNAUTHORIZED)
                return
            audio_b64 = str(payload.get("audio_base64") or "").strip()
            if not audio_b64:
                self._send_json({"error": "Missing audio_base64"}, HTTPStatus.BAD_REQUEST)
                return
            audio_bytes = base64.b64decode(audio_b64)
            release_id = uuid.uuid4().hex[:12]
            audio_filename = f"{release_id}.wav"
            ensure_storage()
            (AUDIO_DIR / audio_filename).write_bytes(audio_bytes)

            prompt = str(payload.get("prompt") or "Demo Beat Release").strip()
            release: dict[str, Any] = {
                "id": release_id,
                "shop_domain": shop_domain,
                "title": sanitize_title(prompt, payload.get("title")),
                "prompt": prompt,
                "lyrics": str(payload.get("lyrics") or "[Storefront Demo Release]"),
                "genre": str(payload.get("genre") or ""),
                "mood": str(payload.get("mood") or ""),
                "bpm": int(payload.get("bpm") or 110),
                "musical_key": str(payload.get("musical_key") or ""),
                "license_type": str(payload.get("license_type") or "Royalty-Free Commercial"),
                "price": str(payload.get("price") or "19.99"),
                "model": "browser-synth-demo",
                "mime_type": "audio/wav",
                "audio_filename": audio_filename,
                "audio_url": f"/media/audio/{audio_filename}",
                "preview_filename": audio_filename,
                "preview_url": f"/media/audio/{audio_filename}",
                "publish_status": "draft_local",
                "size_bytes": len(audio_bytes),
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
            bf, burl = build_digital_bundle(release)
            release["bundle_filename"] = bf
            release["bundle_url"] = burl
            STORE.ensure_shop(shop_domain)
            STORE.save_release(release)
            self._send_json({"release": release}, HTTPStatus.CREATED)
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _handle_save_preview_clip(self) -> None:
        """Save a trimmed 30-second storefront preview WAV for an existing release."""
        try:
            payload = self._read_json_body()
            shop_domain = self._resolve_shop(payload=payload)
            release_id = str(payload.get("release_id") or "").strip()
            audio_b64 = str(payload.get("audio_base64") or "").strip()
            release = STORE.get_release(release_id, shop_domain)
            if not release or not audio_b64:
                self._send_json({"error": "Release or audio missing."}, HTTPStatus.BAD_REQUEST)
                return
            ensure_storage()
            prev_filename = f"{release_id}_preview.wav"
            (PREVIEW_DIR / prev_filename).write_bytes(base64.b64decode(audio_b64))
            release["preview_filename"] = prev_filename
            release["preview_url"] = f"/media/preview/{prev_filename}"
            STORE.save_release(release)
            self._send_json({"release": release})
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)

    def _handle_cowrite(self) -> None:
        ctx = self._require_shop_and_gemini()
        if not ctx:
            return
        payload, shop_domain, gemini_key = ctx

        idea = str(payload.get("idea") or "").strip()
        genre = str(payload.get("genre") or "").strip()
        mood = str(payload.get("mood") or "").strip()
        bpm = payload.get("bpm") or 110
        key = str(payload.get("key") or "").strip()
        instrumental = bool(payload.get("instrumental"))

        instruction = (
            "You are a music producer & Shopify digital product copywriter.\n"
            f"Concept: {idea or 'Original digital music release'}\n"
            f"Genre: {genre or 'Contemporary'}, Mood: {mood or 'Expressive'}, Tempo: {bpm} BPM, Key: {key or 'Auto'}\n"
            f"Mode: {'Instrumental beat/soundtrack' if instrumental else 'Full song with vocals'}\n"
            "Return JSON with: title (2-5 words), prompt (2-3 sentence Lyria 3.5 production prompt), "
            "vocal_style (empty if instrumental), lyrics (structured [Intro],[Verse],[Chorus],[Outro] or empty if instrumental), "
            "product_description (compelling 2-sentence Shopify store product description)."
        )
        schema = {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "prompt": {"type": "string"},
                "vocal_style": {"type": "string"},
                "lyrics": {"type": "string"},
                "product_description": {"type": "string"},
            },
            "required": ["title", "prompt", "vocal_style", "lyrics", "product_description"],
        }
        try:
            resp = call_interactions_api(
                api_key=gemini_key,
                body={
                    "model": COWRITER_MODEL,
                    "input": instruction,
                    "response_format": {"type": "text", "mime_type": "application/json", "schema": schema},
                },
                timeout=90,
            )
            suggestion = json.loads(extract_outputs(resp)["text"])
            updated_shop = STORE.adjust_credits(shop_domain, -CREDIT_COSTS["cowrite"], "cowrite")
            self._send_json({"suggestion": suggestion, "shop": updated_shop})
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)

    def _handle_cover_art(self) -> None:
        ctx = self._require_shop_and_gemini()
        if not ctx:
            return
        payload, shop_domain, gemini_key = ctx

        release_id = str(payload.get("release_id") or "").strip()
        release = STORE.get_release(release_id, shop_domain)
        if not release:
            self._send_json({"error": "Release not found."}, HTTPStatus.NOT_FOUND)
            return

        try:
            cf, curl = generate_cover_file(
                api_key=gemini_key,
                release_id=release_id,
                title=release["title"],
                prompt=release["prompt"],
            )
            release["cover_filename"] = cf
            release["cover_url"] = curl
            bf, burl = build_digital_bundle(release)
            release["bundle_filename"] = bf
            release["bundle_url"] = burl
            STORE.save_release(release)
            updated_shop = STORE.adjust_credits(shop_domain, -CREDIT_COSTS["cover_art"], "cover_art", ref_id=release_id)
            self._send_json({"release": release, "shop": updated_shop})
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)

    def _handle_shopify_publish(self) -> None:
        try:
            payload = self._read_json_body()
            shop_domain = self._resolve_shop(payload=payload)
            if not shop_domain:
                self._send_json({"error": "Missing shop context."}, HTTPStatus.UNAUTHORIZED)
                return

            release_id = str(payload.get("release_id") or "").strip()
            release = STORE.get_release(release_id, shop_domain)
            if not release:
                self._send_json({"error": "Release not found."}, HTTPStatus.NOT_FOUND)
                return

            title = str(payload.get("title") or release["title"]).strip()[:80]
            price = str(payload.get("price") or release.get("price") or "19.99").strip()
            status = str(payload.get("status") or "DRAFT").strip().upper()
            license_type = str(payload.get("license_type") or release.get("license_type") or "Royalty-Free Commercial").strip()
            description = str(payload.get("description") or release["prompt"]).strip()

            release["title"] = title
            release["price"] = price
            release["license_type"] = license_type
            bf, burl = build_digital_bundle(release)
            release["bundle_filename"] = bf
            release["bundle_url"] = burl

            cover_bytes = None
            cover_mime = "image/png"
            if release.get("cover_filename"):
                cp = COVER_DIR / Path(release["cover_filename"]).name
                if cp.is_file():
                    cover_bytes = cp.read_bytes()
                    cover_mime = mimetypes.guess_type(str(cp))[0] or "image/png"

            preview_bytes = None
            preview_mime = "audio/mpeg"
            if release.get("preview_filename"):
                pp = PREVIEW_DIR / Path(release["preview_filename"]).name
                if not pp.is_file():
                    pp = AUDIO_DIR / Path(release["audio_filename"]).name
                if pp.is_file():
                    preview_bytes = pp.read_bytes()
                    preview_mime = "audio/wav" if pp.suffix == ".wav" else "audio/mpeg"

            token = self._get_live_access_token(shop_domain)
            public_preview_url = f"{self._app_origin()}{release['preview_url']}"

            pub = publish_release_to_shopify(
                shop=shop_domain,
                access_token=token,
                release=release,
                price=price,
                status=status,
                license_type=license_type,
                description=description,
                cover_bytes=cover_bytes,
                cover_mime=cover_mime,
                preview_bytes=preview_bytes,
                preview_mime=preview_mime,
                public_preview_url=public_preview_url,
            )

            release["shopify_product_id"] = pub["shopify_product_id"]
            release["shopify_admin_url"] = pub["shopify_admin_url"]
            release["shopify_store_url"] = pub["shopify_store_url"]
            release["publish_status"] = pub["publish_status"]
            STORE.save_release(release)
            self._send_json({"release": release, "simulated": pub["simulated"]})
        except Exception as exc:
            self._send_json({"error": str(exc)}, HTTPStatus.BAD_GATEWAY)


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    load_dotenv(ENV_FILE)
    ensure_storage()
    port = int(os.environ.get("PORT", "8790"))
    default_host = "0.0.0.0" if (os.environ.get("RENDER") or os.environ.get("RAILWAY_ENVIRONMENT")) else "127.0.0.1"
    host = os.environ.get("HOST", default_host)
    server = ReusableThreadingHTTPServer((host, port), ShopifyPublisherHandler)
    print(f"Shopify Lyria Publisher running at http://{host}:{port}")
    if is_shopify_configured():
        print("Shopify Partners credentials detected (Live Embedded Mode).")
    else:
        print(f"Running in Local Merchant Preview Mode ({local_dev_shop()}).")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down Shopify Lyria Publisher.")
        server.server_close()


if __name__ == "__main__":
    main()
