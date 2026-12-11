import app
from fastapi.testclient import TestClient
import hashlib, hmac, json

def test_health():
    assert app.health()["status"]=="ok"

def test_signature_verification():
    body=b'{"type":"payment.succeeded"}'
    sig=hmac.new(app.WEBHOOK_SECRET.encode(),body,hashlib.sha256).hexdigest()
    assert app.verify_signature(body,sig)
    assert not app.verify_signature(body,"bad")

def test_paid_order_download_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(app,"DB",str(tmp_path/"store.db"))
    asset=tmp_path/"guide.txt"
    asset.write_text("Purchased guide",encoding="utf-8")
    client=TestClient(app.app)
    product=client.post("/api/admin/products",headers={"x-admin-key":app.os.getenv("ADMIN_API_KEY","development-admin-key-change-me")},json={
        "slug":"safari-guide","title":"Safari Guide","description":"A digital guide","price_minor":120000,"currency":"KES","asset_path":str(asset)
    })
    assert product.status_code==200
    order=client.post("/api/orders",json={"product_id":product.json()["id"],"email":"buyer@example.com"})
    assert order.status_code==200
    payload={"event_id":"evt_001","type":"payment.succeeded","order_id":order.json()["order_id"],"payment_reference":"pay_001","amount_minor":120000,"currency":"KES"}
    body=json.dumps(payload).encode()
    signature=hmac.new(app.WEBHOOK_SECRET.encode(),body,hashlib.sha256).hexdigest()
    paid=client.post("/api/webhooks/payment",content=body,headers={"x-factory-signature":signature,"content-type":"application/json"})
    assert paid.status_code==200
    token=paid.json()["delivery_token"]
    download=client.get("/download/"+token)
    assert download.status_code==200
    assert download.content==b"Purchased guide"
    assert client.get("/download/"+token).status_code==410
