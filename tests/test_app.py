import app

def test_health():
    assert app.health()["status"]=="ok"

def test_signature_verification():
    import hmac,hashlib
    body=b'{"type":"payment.succeeded"}'
    sig=hmac.new(app.WEBHOOK_SECRET.encode(),body,hashlib.sha256).hexdigest()
    assert app.verify_signature(body,sig)
    assert not app.verify_signature(body,"bad")
