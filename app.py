import hashlib, hmac, json, os, secrets, sqlite3, time
from datetime import datetime, timezone
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Header
from fastapi.responses import HTMLResponse, FileResponse
from pydantic import BaseModel, Field

DB=os.getenv("DATABASE_PATH","./data/products.db")
WEBHOOK_SECRET=os.getenv("WEBHOOK_SECRET","development-webhook-secret-change-me")
DOWNLOAD_SECRET=os.getenv("DOWNLOAD_SECRET","development-download-secret-change-me")
TTL=int(os.getenv("DOWNLOAD_TTL_SECONDS","86400"))
ADMIN_API_KEY=os.getenv("ADMIN_API_KEY","development-admin-key-change-me")
PRODUCTS_DIR=Path(os.getenv("PRODUCTS_DIR","./assets")).resolve()
app=FastAPI(title="Digital Product Factory",version="1.0.0")

def db():
    Path(DB).parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row
    c.executescript("""
    CREATE TABLE IF NOT EXISTS products(id INTEGER PRIMARY KEY,slug TEXT UNIQUE,title TEXT,description TEXT,price_minor INTEGER,currency TEXT,asset_path TEXT,active INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,product_id INTEGER,email TEXT,amount_minor INTEGER,currency TEXT,status TEXT,created_at TEXT,payment_ref TEXT,token_hash TEXT,token_expires INTEGER,downloaded INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS events(event_id TEXT PRIMARY KEY,received_at TEXT);
    """)
    return c

class ProductIn(BaseModel):
    slug:str=Field(min_length=2,max_length=80,pattern=r"^[a-z0-9-]+$")
    title:str=Field(min_length=2,max_length=160)
    description:str=Field(default="",max_length=2000)
    price_minor:int=Field(gt=0)
    currency:str=Field(default="KES",min_length=3,max_length=3)
    asset_path:str=Field(min_length=1,max_length=500)

class OrderIn(BaseModel):
    product_id:int
    email:str=Field(min_length=5,max_length=254)

@app.get("/",response_class=HTMLResponse)
def home():
    c=db(); products=[dict(x) for x in c.execute("SELECT id,slug,title,description,price_minor,currency FROM products WHERE active=1 ORDER BY id DESC")]; c.close()
    cards="".join(f"<article><h2>{p['title']}</h2><p>{p['description']}</p><b>{p['currency']} {p['price_minor']/100:.2f}</b><p>Product ID: {p['id']}</p></article>" for p in products)
    return f"<html><body style='font:16px system-ui;max-width:850px;margin:3rem auto'><h1>Digital Product Store</h1>{cards or '<p>No products published yet.</p>'}<p><a href='/docs'>API documentation</a></p></body></html>"

@app.post("/api/admin/products")
def add_product(p:ProductIn,x_admin_key:str|None=Header(default=None)):
    if not secrets.compare_digest(x_admin_key or "",ADMIN_API_KEY): raise HTTPException(401,"Admin API key required")
    candidate=Path(p.asset_path)
    if candidate.is_absolute(): raise HTTPException(400,"Use an asset filename relative to PRODUCTS_DIR")
    asset=(PRODUCTS_DIR/candidate).resolve()
    if PRODUCTS_DIR not in asset.parents or not asset.is_file(): raise HTTPException(400,"Asset must be an existing file inside PRODUCTS_DIR")
    c=db()
    try:
        cur=c.execute("INSERT INTO products(slug,title,description,price_minor,currency,asset_path) VALUES(?,?,?,?,?,?)",(p.slug,p.title,p.description,p.price_minor,p.currency.upper(),str(asset)))
        c.commit(); return {"id":cur.lastrowid,"slug":p.slug}
    except sqlite3.IntegrityError: raise HTTPException(409,"Product slug already exists")
    finally: c.close()

@app.get("/api/products")
def products():
    c=db(); rows=c.execute("SELECT id,slug,title,description,price_minor,currency FROM products WHERE active=1 ORDER BY id DESC").fetchall(); c.close()
    return [dict(x) for x in rows]

@app.post("/api/orders")
def create_order(o:OrderIn):
    c=db(); p=c.execute("SELECT * FROM products WHERE id=? AND active=1",(o.product_id,)).fetchone()
    if not p: c.close(); raise HTTPException(404,"Product not found")
    oid=secrets.token_urlsafe(18)
    c.execute("INSERT INTO orders(id,product_id,email,amount_minor,currency,status,created_at) VALUES(?,?,?,?,?,?,?)",(oid,p["id"],o.email,p["price_minor"],p["currency"],"pending",datetime.now(timezone.utc).isoformat()))
    c.commit(); c.close()
    return {"order_id":oid,"amount_minor":p["price_minor"],"currency":p["currency"],"status":"pending","message":"Complete payment with your configured provider. This API does not collect card or mobile-money details."}

def verify_signature(body:bytes,signature:str):
    expected=hmac.new(WEBHOOK_SECRET.encode(),body,hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected,signature or "")

@app.post("/api/webhooks/payment")
async def payment_webhook(request:Request):
    body=await request.body()
    if not verify_signature(body,request.headers.get("x-factory-signature","")): raise HTTPException(401,"Invalid webhook signature")
    try: event=json.loads(body)
    except json.JSONDecodeError: raise HTTPException(400,"Invalid JSON")
    if event.get("type")!="payment.succeeded": return {"received":True,"ignored":True}
    eid=str(event.get("event_id","")); oid=str(event.get("order_id","")); reference=str(event.get("payment_reference",""))
    if not eid or not oid or not reference: raise HTTPException(400,"Missing event_id, order_id or payment_reference")
    c=db()
    c.execute("BEGIN IMMEDIATE")
    if c.execute("SELECT 1 FROM events WHERE event_id=?",(eid,)).fetchone(): c.close(); return {"received":True,"duplicate":True}
    order=c.execute("SELECT * FROM orders WHERE id=?",(oid,)).fetchone()
    if not order: c.close(); raise HTTPException(404,"Order not found")
    if int(event.get("amount_minor",-1))!=order["amount_minor"] or str(event.get("currency","")).upper()!=order["currency"]:
        c.close(); raise HTTPException(400,"Payment amount or currency mismatch")
    token=secrets.token_urlsafe(32); expires=int(time.time())+TTL
    updated=c.execute("UPDATE orders SET status='paid',payment_ref=?,token_hash=?,token_expires=? WHERE id=? AND status='pending'",(reference,hashlib.sha256(token.encode()).hexdigest(),expires,oid))
    if updated.rowcount != 1:
        c.rollback(); c.close(); raise HTTPException(409,"Order is not pending or has already been paid")
    c.execute("INSERT INTO events(event_id,received_at) VALUES(?,?)",(eid,datetime.now(timezone.utc).isoformat()))
    c.commit(); c.close()
    return {"received":True,"order_id":oid,"delivery_token":token,"expires_at":expires}

@app.get("/download/{token}")
def download(token:str):
    token_hash=hashlib.sha256(token.encode()).hexdigest()
    c=db(); row=c.execute("SELECT o.*,p.asset_path FROM orders o JOIN products p ON p.id=o.product_id WHERE o.token_hash=?",(token_hash,)).fetchone()
    if not row: c.close(); raise HTTPException(404,"Invalid download token")
    if row["status"]!="paid" or row["token_expires"]<int(time.time()) or row["downloaded"]:
        c.close(); raise HTTPException(410,"Download token expired or already used")
    path=Path(row["asset_path"]).resolve()
    if not path.is_file(): c.close(); raise HTTPException(404,"Digital asset unavailable")
    updated=c.execute("UPDATE orders SET downloaded=1 WHERE id=? AND downloaded=0 AND status='paid' AND token_expires>=?",(row["id"],int(time.time())))
    if updated.rowcount != 1:
        c.close(); raise HTTPException(410,"Download token expired or already used")
    c.commit(); c.close()
    return FileResponse(path,filename=path.name)

@app.get("/health")
def health(): return {"status":"ok"}
