# Digital Product Factory

A lightweight digital-download storefront backend. It manages product metadata, creates pending orders, verifies signed payment-provider webhooks, and issues time-limited download tokens only after a verified paid event.

## Run
Python 3.11+
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --reload
```
Open /docs. Set `DATABASE_PATH`, `PRODUCTS_DIR`, `ADMIN_API_KEY`, and `WEBHOOK_SECRET` in the environment. Place files to sell inside `PRODUCTS_DIR`; the app rejects paths outside this directory. Never commit real secrets. The admin key protects product creation.

## Workflow
1. Add products through the admin API (protect this API behind authentication before public launch).
2. Create an order using `POST /api/orders`.
3. Integrate a real payment provider and configure it to send the documented HMAC-signed webhook payload.
4. Only a valid `payment.succeeded` event changes an order to paid and creates a delivery token.
5. Buyer downloads using `GET /download/{token}`; tokens expire and are single-use.

The included webhook format is a provider-neutral adapter contract, not a live payment gateway. Do not accept browser redirects or client-submitted payment status as proof of payment. Production needs provider-specific signature verification, authentication/authorization, rate limiting, malware scanning of uploaded files, object storage, email delivery, tax/compliance handling and backups.
