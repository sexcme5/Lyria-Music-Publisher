# Lyria Music Publisher — Shopify App Store App

A Shopify Embedded Admin App + Theme App Extension that lets Shopify merchants compose original AI music tracks, beats, and sample packs with **Gemini Lyria 3.5**, generate cover art with **Nano Banana 2.1**, write descriptions/lyrics with **Gemini 4 Hydrogen**, and publish them directly as **digital Shopify products** with an embedded storefront audio preview player.

## Features
- **Digital Music & Beat Pack Studio:** Full Lyria 3.5 composer with unlimited genres, moods, instruments, BPM, keys, custom lyrics, and cover art.
- **One-Click Shopify Product Publishing:** Creates draft or active products via Shopify Admin GraphQL (`productCreate`, `productVariantsBulkUpdate`, `stagedUploadsCreate`, `fileCreate`), attaches cover artwork, uploads a preview clip, and stores track metadata in product metafields (`lyria_studio.preview_audio_url` and `lyria_studio.track_meta`).
- **Storefront Audio Preview Extension:** Ready-to-deploy Shopify Theme App Extension (`extensions/audio-preview-block/blocks/audio_preview.liquid`) for Shopify product pages.
- **Shopify Billing API Integration:** Uses `appSubscriptionCreate` (recurring merchant plans) and `appPurchaseOneTimeCreate` (credit packs) as required by the Shopify App Store.
- **Mandatory Compliance & Security:** Shopify OAuth + HMAC verification, App Bridge session JWT validation, `frame-ancestors` CSP header, `/privacy` policy route, `/healthz` healthcheck, and GDPR webhooks (`customers/data_request`, `customers/redact`, `shop/redact`, `app/uninstalled`).
- **Cloud-Ready Deployment:** Includes `Dockerfile`, `render.yaml`, and `package.json` for Render/Railway/Fly.io + Shopify CLI.

## Local Quick Start
```bash
cp .env.example .env
# Add your paid-tier GEMINI_API_KEY in .env (or paste it in the UI)
python3 server.py
```
Open **http://127.0.0.1:8790** in your browser.

## Deploying to Cloud + Shopify Partners
1. **Create an app in [Shopify Partners](https://partners.shopify.com/)** and copy its **Client ID** (`SHOPIFY_API_KEY`) and **Client secret** (`SHOPIFY_API_SECRET`).
2. **Deploy this folder via Docker** to **Render** (using `render.yaml`), **Railway**, or **Fly.io** to get your public `https://...` URL (`APP_URL`), and set:
   - `GEMINI_API_KEY`
   - `SHOPIFY_API_KEY`
   - `SHOPIFY_API_SECRET`
   - `APP_URL` (e.g. `https://lyria-music-publisher.onrender.com`)
3. **Update [shopify.app.toml](shopify.app.toml)** with your real `client_id`, `application_url`, and `redirect_urls` (`https://YOUR-APP-URL/auth/callback`).
4. **Deploy the Shopify config & Theme App Extension:**
   ```bash
   npm run shopify:deploy
   ```
5. **Install on your Development Store:** Visit `https://YOUR-APP-URL/auth/install?shop=YOUR-DEV-STORE.myshopify.com`, test publishing a track, and submit for Shopify App Store review (use `https://YOUR-APP-URL/privacy` as your App Store Privacy Policy URL).
