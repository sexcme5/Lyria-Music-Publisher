#!/usr/bin/env python3
"""Shopify OAuth, App Bridge JWT, Admin GraphQL, Billing, and GDPR compliance helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SHOPIFY_API_VERSION = "2025-10"
SHOP_DOMAIN_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9\-]*\.myshopify\.com$")

PLANS = {
    "creator": {
        "name": "Creator Plan",
        "price_usd": 19.0,
        "monthly_credits": 150,
        "description": "150 release credits/month + unlimited mastering & storefront previews",
    },
    "label_pro": {
        "name": "Label Pro Plan",
        "price_usd": 49.0,
        "monthly_credits": 500,
        "description": "500 release credits/month + priority publishing & commercial packs",
    },
}

CREDIT_PACKS = {
    "pack_50": {"name": "50 Release Credits", "price_usd": 9.0, "credits": 50},
    "pack_200": {"name": "200 Release Credits", "price_usd": 29.0, "credits": 200},
}


def valid_shop_domain(shop: str | None) -> str:
    """Validate and normalize a *.myshopify.com domain."""
    cleaned = (shop or "").strip().lower()
    if not SHOP_DOMAIN_RE.match(cleaned):
        return ""
    return cleaned


def is_shopify_configured() -> bool:
    return bool(os.environ.get("SHOPIFY_API_KEY", "").strip() and os.environ.get("SHOPIFY_API_SECRET", "").strip())


def local_dev_shop() -> str:
    return valid_shop_domain(os.environ.get("LOCAL_DEV_SHOP")) or "demo-beats-store.myshopify.com"


def verify_shopify_hmac(params: dict[str, str], secret: str) -> bool:
    """Verify Shopify OAuth callback HMAC-SHA256 query signature."""
    given_hmac = params.get("hmac", "")
    if not given_hmac or not secret:
        return False
    filtered = {k: v for k, v in params.items() if k not in {"hmac", "signature"}}
    message = "&".join(f"{k}={filtered[k]}" for k in sorted(filtered.keys()))
    digest = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(digest, given_hmac)


def verify_webhook_hmac(raw_body: bytes, hmac_header: str | None, secret: str) -> bool:
    """Verify Shopify webhook X-Shopify-Hmac-Sha256 header."""
    if not hmac_header or not secret:
        return False
    digest = base64.b64encode(hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()).decode("utf-8")
    return hmac.compare_digest(digest, hmac_header.strip())


def _b64url_decode(segment: str) -> bytes:
    pad = "=" * ((4 - len(segment) % 4) % 4)
    return base64.urlsafe_b64decode(segment + pad)


def verify_app_bridge_jwt(token: str, secret: str, expected_aud: str) -> dict[str, Any] | None:
    """Verify a Shopify App Bridge HS256 session JWT and return claims."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or not secret:
        return None
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("utf-8")
    expected_sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    ).rstrip(b"=").decode("utf-8")
    if not hmac.compare_digest(expected_sig, sig_b64):
        return None

    try:
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        return None

    now = time.time()
    if claims.get("exp", 0) < now or claims.get("nbf", 0) > now + 30:
        return None
    if expected_aud and claims.get("aud") != expected_aud:
        return None
    return claims


class ShopStore:
    """SQLite persistence for Shopify merchant shops, releases, and credits."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS shops (
                    shop_domain TEXT PRIMARY KEY,
                    access_token TEXT NOT NULL DEFAULT '',
                    plan TEXT NOT NULL DEFAULT 'free_trial',
                    credits INTEGER NOT NULL DEFAULT 25,
                    subscription_id TEXT DEFAULT '',
                    installed_at TEXT NOT NULL,
                    uninstalled_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS releases (
                    id TEXT PRIMARY KEY,
                    shop_domain TEXT NOT NULL,
                    title TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    lyrics TEXT DEFAULT '',
                    genre TEXT DEFAULT '',
                    mood TEXT DEFAULT '',
                    bpm INTEGER DEFAULT 110,
                    musical_key TEXT DEFAULT '',
                    license_type TEXT DEFAULT 'Royalty-Free Commercial',
                    price TEXT DEFAULT '19.99',
                    model TEXT NOT NULL,
                    mime_type TEXT DEFAULT 'audio/mpeg',
                    audio_filename TEXT NOT NULL,
                    audio_url TEXT NOT NULL,
                    preview_filename TEXT DEFAULT '',
                    preview_url TEXT DEFAULT '',
                    cover_filename TEXT DEFAULT '',
                    cover_url TEXT DEFAULT '',
                    bundle_filename TEXT DEFAULT '',
                    bundle_url TEXT DEFAULT '',
                    shopify_product_id TEXT DEFAULT '',
                    shopify_admin_url TEXT DEFAULT '',
                    shopify_store_url TEXT DEFAULT '',
                    publish_status TEXT NOT NULL DEFAULT 'draft_local',
                    size_bytes INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS credit_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    shop_domain TEXT NOT NULL,
                    delta INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    ref_id TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(shops)").fetchall()}
            if "refresh_token" not in cols:
                conn.execute("ALTER TABLE shops ADD COLUMN refresh_token TEXT NOT NULL DEFAULT ''")
            if "token_expires_at" not in cols:
                conn.execute("ALTER TABLE shops ADD COLUMN token_expires_at REAL NOT NULL DEFAULT 0")

    def ensure_shop(
        self,
        shop_domain: str,
        access_token: str = "",
        refresh_token: str = "",
        token_expires_at: float = 0.0,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM shops WHERE shop_domain = ?", (shop_domain,)).fetchone()
            if not row:
                conn.execute(
                    "INSERT OR IGNORE INTO shops (shop_domain, access_token, refresh_token, token_expires_at, plan, credits, installed_at) VALUES (?, ?, ?, ?, 'free_trial', 25, ?)",
                    (shop_domain, access_token, refresh_token, float(token_expires_at or 0.0), now),
                )
                conn.execute(
                    "INSERT INTO credit_ledger (shop_domain, delta, reason, ref_id, created_at) VALUES (?, 25, 'trial_credits', '', ?)",
                    (shop_domain, now),
                )
            elif access_token:
                conn.execute(
                    "UPDATE shops SET access_token = ?, refresh_token = ?, token_expires_at = ?, uninstalled_at = '' WHERE shop_domain = ?",
                    (access_token, refresh_token, float(token_expires_at or 0.0), shop_domain),
                )
            row = conn.execute("SELECT * FROM shops WHERE shop_domain = ?", (shop_domain,)).fetchone()
        return self._public_shop(row)

    def get_shop_with_token(self, shop_domain: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM shops WHERE shop_domain = ?", (shop_domain,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _public_shop(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "shop_domain": row["shop_domain"],
            "plan": row["plan"],
            "credits": row["credits"],
            "subscription_id": row["subscription_id"],
            "installed_at": row["installed_at"],
            "has_live_token": bool(row["access_token"]),
        }

    def mark_uninstalled(self, shop_domain: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE shops SET access_token = '', refresh_token = '', token_expires_at = 0, uninstalled_at = ? WHERE shop_domain = ?",
                (now, shop_domain),
            )

    def delete_shop_data(self, shop_domain: str) -> list[dict[str, Any]]:
        """GDPR shop/redact cleanup: return release rows for file removal, then purge DB records."""
        releases = self.list_releases(shop_domain)
        with self._connect() as conn:
            conn.execute("DELETE FROM releases WHERE shop_domain = ?", (shop_domain,))
            conn.execute("DELETE FROM credit_ledger WHERE shop_domain = ?", (shop_domain,))
            conn.execute("DELETE FROM shops WHERE shop_domain = ?", (shop_domain,))
        return releases

    def adjust_credits(
        self,
        shop_domain: str,
        delta: int,
        reason: str,
        ref_id: str = "",
        new_plan: str | None = None,
        subscription_id: str | None = None,
    ) -> dict[str, Any]:
        self.ensure_shop(shop_domain)
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            row = conn.execute("SELECT credits, plan, subscription_id FROM shops WHERE shop_domain = ?", (shop_domain,)).fetchone()
            new_balance = int(row["credits"]) + int(delta)
            if new_balance < 0:
                raise ValueError("Insufficient shop credits. Upgrade your plan or add a credit pack.")
            plan_val = new_plan or row["plan"]
            sub_val = subscription_id if subscription_id is not None else row["subscription_id"]
            conn.execute(
                "UPDATE shops SET credits = ?, plan = ?, subscription_id = ? WHERE shop_domain = ?",
                (new_balance, plan_val, sub_val, shop_domain),
            )
            conn.execute(
                "INSERT INTO credit_ledger (shop_domain, delta, reason, ref_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (shop_domain, int(delta), reason, ref_id, now),
            )
            updated = conn.execute("SELECT * FROM shops WHERE shop_domain = ?", (shop_domain,)).fetchone()
        return self._public_shop(updated)

    def save_release(self, release: dict[str, Any]) -> dict[str, Any]:
        cols = [
            "id", "shop_domain", "title", "prompt", "lyrics", "genre", "mood", "bpm", "musical_key",
            "license_type", "price", "model", "mime_type", "audio_filename", "audio_url",
            "preview_filename", "preview_url", "cover_filename", "cover_url", "bundle_filename",
            "bundle_url", "shopify_product_id", "shopify_admin_url", "shopify_store_url",
            "publish_status", "size_bytes", "created_at",
        ]
        placeholders = ", ".join("?" for _ in cols)
        col_names = ", ".join(cols)
        vals = [release.get(c, "" if c not in {"bpm", "size_bytes"} else 0) for c in cols]
        with self._connect() as conn:
            conn.execute(f"INSERT OR REPLACE INTO releases ({col_names}) VALUES ({placeholders})", vals)
        return release

    def list_releases(self, shop_domain: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM releases WHERE shop_domain = ? ORDER BY created_at DESC",
                (shop_domain,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_release(self, release_id: str, shop_domain: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM releases WHERE id = ? AND shop_domain = ?",
                (release_id, shop_domain),
            ).fetchone()
        return dict(row) if row else None

    def delete_release(self, release_id: str, shop_domain: str) -> dict[str, Any] | None:
        existing = self.get_release(release_id, shop_domain)
        if not existing:
            return None
        with self._connect() as conn:
            conn.execute("DELETE FROM releases WHERE id = ? AND shop_domain = ?", (release_id, shop_domain))
        return existing


def exchange_oauth_token(*, shop: str, code: str, client_id: str, client_secret: str) -> dict[str, Any]:
    """Exchange Shopify OAuth authorization code for an expiring offline access token."""
    url = f"https://{shop}/admin/oauth/access_token"
    payload = json.dumps(
        {"client_id": client_id, "client_secret": client_secret, "code": code, "expiring": 1}
    ).encode("utf-8")
    req = urllib.request.Request(url, data=payload, method="POST", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        token = data.get("access_token", "")
        if not token:
            raise RuntimeError("Shopify did not return an access_token.")
        expires_in = int(data.get("expires_in") or 3600)
        return {
            "access_token": token,
            "refresh_token": str(data.get("refresh_token") or ""),
            "expires_at": time.time() + expires_in,
        }


def exchange_session_token_for_offline_token(
    *, shop: str, session_token: str, client_id: str, client_secret: str
) -> dict[str, Any]:
    """Exchange a Shopify App Bridge session JWT for an expiring offline Admin API access token."""
    url = f"https://{shop}/admin/oauth/access_token"
    form = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": session_token,
            "subject_token_type": "urn:ietf:params:oauth:token-type:id_token",
            "requested_token_type": "urn:shopify:params:oauth:token-type:offline-access-token",
            "expiring": "1",
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=form,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        token = data.get("access_token", "")
        if not token:
            raise RuntimeError("Shopify token exchange did not return an access_token.")
        expires_in = int(data.get("expires_in") or 3600)
        return {
            "access_token": token,
            "refresh_token": str(data.get("refresh_token") or ""),
            "expires_at": time.time() + expires_in,
        }


def refresh_offline_token(
    *, shop: str, refresh_token: str, client_id: str, client_secret: str
) -> dict[str, Any]:
    """Refresh an expired Shopify offline access token using its refresh_token."""
    url = f"https://{shop}/admin/oauth/access_token"
    form = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=form,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=30, context=ssl.create_default_context()) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        token = data.get("access_token", "")
        if not token:
            raise RuntimeError("Shopify token refresh did not return an access_token.")
        expires_in = int(data.get("expires_in") or 3600)
        return {
            "access_token": token,
            "refresh_token": str(data.get("refresh_token") or refresh_token),
            "expires_at": time.time() + expires_in,
        }


def shopify_graphql(*, shop: str, access_token: str, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute a Shopify Admin GraphQL API query/mutation."""
    url = f"https://{shop}/admin/api/{SHOPIFY_API_VERSION}/graphql.json"
    body = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "X-Shopify-Access-Token": access_token,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60, context=ssl.create_default_context()) as resp:
            parsed = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Shopify GraphQL error ({exc.code}): {raw}") from exc

    if parsed.get("errors"):
        raise RuntimeError(f"Shopify GraphQL errors: {json.dumps(parsed['errors'])}")
    return parsed.get("data", {})


def upload_file_to_shopify(
    *,
    shop: str,
    access_token: str,
    file_bytes: bytes,
    filename: str,
    mime_type: str,
    resource: str = "FILE",
) -> str:
    """Upload binary media to Shopify staged storage and return its resourceUrl."""
    staged_mutation = """
    mutation stagedUploadsCreate($input: [StagedUploadInput!]!) {
      stagedUploadsCreate(input: $input) {
        stagedTargets {
          url
          resourceUrl
          parameters { name value }
        }
        userErrors { field message }
      }
    }
    """
    data = shopify_graphql(
        shop=shop,
        access_token=access_token,
        query=staged_mutation,
        variables={
            "input": [
                {
                    "filename": filename,
                    "mimeType": mime_type,
                    "resource": resource,
                    "httpMethod": "POST",
                    "fileSize": str(len(file_bytes)),
                }
            ]
        },
    )
    result = data.get("stagedUploadsCreate", {})
    if result.get("userErrors"):
        raise RuntimeError(f"Staged upload failed: {result['userErrors']}")
    target = result["stagedTargets"][0]

    # Build multipart/form-data upload body
    boundary = f"----LyriaBoundary{secrets.token_hex(8)}"
    chunks: list[bytes] = []
    for param in target.get("parameters", []):
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{param["name"]}"\r\n\r\n'.encode("utf-8"))
        chunks.append(f"{param['value']}\r\n".encode("utf-8"))

    chunks.append(f"--{boundary}\r\n".encode("utf-8"))
    chunks.append(
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n".encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))

    upload_req = urllib.request.Request(
        target["url"],
        data=b"".join(chunks),
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(upload_req, timeout=120, context=ssl.create_default_context()) as resp:
        if resp.status not in (200, 201, 204):
            raise RuntimeError(f"Shopify file upload failed with status {resp.status}")
    return target["resourceUrl"]


def publish_release_to_shopify(
    *,
    shop: str,
    access_token: str,
    release: dict[str, Any],
    price: str,
    status: str,
    license_type: str,
    description: str,
    cover_bytes: bytes | None,
    cover_mime: str,
    preview_bytes: bytes | None,
    preview_mime: str,
    public_preview_url: str,
) -> dict[str, Any]:
    """Publish a generated music release as a digital Shopify product (or simulate in Local Dev Mode)."""
    if not access_token:
        sim_id = f"gid://shopify/Product/{int(time.time())}"
        numeric_id = sim_id.rsplit("/", 1)[-1]
        handle = re.sub(r"[^a-z0-9]+", "-", release["title"].lower()).strip("-") or "track"
        return {
            "shopify_product_id": sim_id,
            "shopify_admin_url": f"https://{shop}/admin/products/{numeric_id}",
            "shopify_store_url": f"https://{shop}/products/{handle}",
            "publish_status": f"{status.lower()}_local_preview",
            "simulated": True,
        }

    # Upload cover art & preview file to Shopify CDN if available
    cover_resource_url = ""
    if cover_bytes and release.get("cover_filename"):
        cover_resource_url = upload_file_to_shopify(
            shop=shop,
            access_token=access_token,
            file_bytes=cover_bytes,
            filename=release["cover_filename"],
            mime_type=cover_mime or "image/png",
            resource="IMAGE",
        )

    preview_cdn_url = public_preview_url
    if preview_bytes and release.get("preview_filename"):
        preview_resource_url = upload_file_to_shopify(
            shop=shop,
            access_token=access_token,
            file_bytes=preview_bytes,
            filename=release["preview_filename"],
            mime_type=preview_mime or "audio/mpeg",
            resource="FILE",
        )
        file_create_mutation = """
        mutation fileCreate($files: [FileCreateInput!]!) {
          fileCreate(files: $files) {
            files {
              ... on GenericFile { url }
            }
            userErrors { field message }
          }
        }
        """
        file_res = shopify_graphql(
            shop=shop,
            access_token=access_token,
            query=file_create_mutation,
            variables={
                "files": [
                    {
                        "originalSource": preview_resource_url,
                        "contentType": "FILE",
                        "alt": f"{release['title']} Preview",
                    }
                ]
            },
        )
        created_files = file_res.get("fileCreate", {}).get("files") or []
        if created_files and created_files[0].get("url"):
            preview_cdn_url = created_files[0]["url"]

    track_meta = f"{release.get('genre') or 'Original'} · {release.get('bpm') or 110} BPM · {release.get('musical_key') or 'Auto'} · {license_type}"
    safe_desc = html.escape(description).replace("\n", "<br>")
    desc_html = (
        f"<p>{safe_desc}</p>"
        f"<ul>"
        f"<li><strong>License:</strong> {html.escape(license_type)}</li>"
        f"<li><strong>Genre:</strong> {html.escape(str(release.get('genre') or 'Custom'))}</li>"
        f"<li><strong>Tempo / Key:</strong> {release.get('bpm') or 110} BPM · {html.escape(str(release.get('musical_key') or 'Auto'))}</li>"
        f"<li><strong>Audio Spec:</strong> 44.1 kHz Stereo Digital Download</li>"
        f"</ul>"
    )

    tags = ["digital-music", "lyria-studio", license_type]
    if release.get("genre"):
        tags.extend([g.strip() for g in str(release["genre"]).split("/") if g.strip()])

    product_create_mutation = """
    mutation productCreate($product: ProductCreateInput!, $media: [CreateMediaInput!]) {
      productCreate(product: $product, media: $media) {
        product {
          id
          title
          handle
          onlineStoreUrl
          variants(first: 1) {
            nodes { id }
          }
        }
        userErrors { field message }
      }
    }
    """
    media_input = (
        [{"originalSource": cover_resource_url, "mediaContentType": "IMAGE", "alt": release["title"]}]
        if cover_resource_url
        else []
    )

    prod_res = shopify_graphql(
        shop=shop,
        access_token=access_token,
        query=product_create_mutation,
        variables={
            "product": {
                "title": release["title"],
                "descriptionHtml": desc_html,
                "productType": "Digital Music",
                "tags": tags[:15],
                "status": "ACTIVE" if status.upper() == "ACTIVE" else "DRAFT",
                "metafields": [
                    {
                        "namespace": "lyria_studio",
                        "key": "preview_audio_url",
                        "type": "single_line_text_field",
                        "value": preview_cdn_url,
                    },
                    {
                        "namespace": "lyria_studio",
                        "key": "track_meta",
                        "type": "single_line_text_field",
                        "value": track_meta,
                    },
                ],
            },
            "media": media_input,
        },
    )
    pc = prod_res.get("productCreate", {})
    if pc.get("userErrors"):
        raise RuntimeError(f"Shopify productCreate error: {pc['userErrors']}")

    product = pc["product"]
    product_id = product["id"]
    variant_nodes = product.get("variants", {}).get("nodes") or []
    if variant_nodes:
        variant_mutation = """
        mutation productVariantsBulkUpdate($productId: ID!, $variants: [ProductVariantsBulkInput!]!) {
          productVariantsBulkUpdate(productId: $productId, variants: $variants) {
            userErrors { field message }
          }
        }
        """
        shopify_graphql(
            shop=shop,
            access_token=access_token,
            query=variant_mutation,
            variables={
                "productId": product_id,
                "variants": [{"id": variant_nodes[0]["id"], "price": str(price)}],
            },
        )

    numeric_id = product_id.rsplit("/", 1)[-1]
    return {
        "shopify_product_id": product_id,
        "shopify_admin_url": f"https://{shop}/admin/products/{numeric_id}",
        "shopify_store_url": product.get("onlineStoreUrl") or f"https://{shop}/products/{product['handle']}",
        "publish_status": status.lower(),
        "simulated": False,
    }


def create_shopify_subscription(*, shop: str, access_token: str, plan_id: str, return_url: str, test: bool = True) -> dict[str, Any]:
    """Create a recurring app subscription using Shopify Billing GraphQL API."""
    plan = PLANS.get(plan_id)
    if not plan:
        raise ValueError(f"Unknown plan: {plan_id}")
    if not access_token:
        return {"mode": "local_preview", "plan": plan_id}

    mutation = """
    mutation appSubscriptionCreate($name: String!, $lineItems: [AppSubscriptionLineItemInput!]!, $returnUrl: URL!, $test: Boolean) {
      appSubscriptionCreate(name: $name, lineItems: $lineItems, returnUrl: $returnUrl, test: $test) {
        confirmationUrl
        appSubscription { id status }
        userErrors { field message }
      }
    }
    """
    res = shopify_graphql(
        shop=shop,
        access_token=access_token,
        query=mutation,
        variables={
            "name": plan["name"],
            "returnUrl": return_url,
            "test": test,
            "lineItems": [
                {
                    "plan": {
                        "appRecurringPricingDetails": {
                            "price": {"amount": plan["price_usd"], "currencyCode": "USD"},
                            "interval": "EVERY_30_DAYS",
                        }
                    }
                }
            ],
        },
    )
    sub = res.get("appSubscriptionCreate", {})
    if sub.get("userErrors"):
        raise RuntimeError(f"Shopify Billing error: {sub['userErrors']}")
    return {
        "mode": "shopify",
        "confirmation_url": sub["confirmationUrl"],
        "subscription_id": sub["appSubscription"]["id"],
    }


def create_shopify_credit_purchase(*, shop: str, access_token: str, pack_id: str, return_url: str, test: bool = True) -> dict[str, Any]:
    """Create a one-time credit pack charge via Shopify Billing GraphQL API."""
    pack = CREDIT_PACKS.get(pack_id)
    if not pack:
        raise ValueError(f"Unknown credit pack: {pack_id}")
    if not access_token:
        return {"mode": "local_preview", "pack": pack_id}

    mutation = """
    mutation appPurchaseOneTimeCreate($name: String!, $price: MoneyInput!, $returnUrl: URL!, $test: Boolean) {
      appPurchaseOneTimeCreate(name: $name, price: $price, returnUrl: $returnUrl, test: $test) {
        confirmationUrl
        appPurchaseOneTime { id status }
        userErrors { field message }
      }
    }
    """
    res = shopify_graphql(
        shop=shop,
        access_token=access_token,
        query=mutation,
        variables={
            "name": pack["name"],
            "price": {"amount": pack["price_usd"], "currencyCode": "USD"},
            "returnUrl": return_url,
            "test": test,
        },
    )
    charge = res.get("appPurchaseOneTimeCreate", {})
    if charge.get("userErrors"):
        raise RuntimeError(f"Shopify Billing error: {charge['userErrors']}")
    return {
        "mode": "shopify",
        "confirmation_url": charge["confirmationUrl"],
        "charge_id": charge["appPurchaseOneTime"]["id"],
    }
