"""मेवाड़ सालवी समाज — FastAPI बैकएंड"""
import csv, hashlib, io, logging, os, secrets, time
from collections import defaultdict, deque
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import JSON, Column, DateTime, Integer, MetaData, String, Table, create_engine, func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

url = os.getenv("DATABASE_URL", "").strip()
if not url:
    if os.getenv("RENDER"):  # Render की डिस्क मिट जाती है, इसलिए असली डेटाबेस ज़रूरी
        raise RuntimeError("DATABASE_URL सेट करें")
    url = "sqlite:///samaj.db"
for old in ("postgresql://", "postgres://"):
    if url.startswith(old):
        url = "postgresql+psycopg://" + url[len(old):]

# pre_ping + recycle: Neon के सो जाने के बाद टूटे कनेक्शन अपने-आप बदल जाते हैं
db = create_engine(url, pool_pre_ping=True, pool_recycle=240)
meta = MetaData()
rows = Table("entries", meta,
    Column("id", Integer, primary_key=True),
    Column("kind", String(10), index=True, nullable=False),
    Column("key", String(64), unique=True, nullable=False),  # दोहरी एंट्री रोकता है
    Column("created", DateTime(timezone=True), nullable=False),
    Column("data", JSON, nullable=False))
meta.create_all(db)

class Form(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, str_max_length=500)
    website: str = ""  # honeypot: इसे सिर्फ़ bot भरते हैं

MOBILE = r"^\+?[0-9 \-]{10,15}$"
EMAIL = r"^$|^[^@\s]+@[^@\s]+\.[^@\s]+$"

class Member(Form):
    name: str = Field(min_length=2)
    age: int = Field(ge=1, le=120)
    gender: str = Field(min_length=1)
    marital: str = ""
    gotra: str = Field(min_length=1)
    village: str = Field(min_length=1)
    father: str = Field(min_length=1)
    mother: str = Field(min_length=1)
    spouse: str = ""
    children: int = Field(0, ge=0, le=30)
    work: str = Field(min_length=1)
    edu: str = ""
    mobile: str = Field(pattern=MOBILE)
    wa: str = ""
    email: str = Field("", pattern=EMAIL)
    city: str = Field(min_length=1)
    addr: str = ""
    consent: bool

class Contact(Form):
    name: str = Field(min_length=2)
    mobile: str = Field(pattern=MOBILE)
    email: str = Field("", pattern=EMAIL)
    subject: str = ""
    message: str = Field(min_length=2)

MODELS = {"members": Member, "contact": Contact}
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
hits: dict[str, deque] = defaultdict(deque)

def limit(request: Request):
    """एक IP से एक मिनट में 30 से ज़्यादा फ़ॉर्म नहीं"""
    now, q = time.monotonic(), hits[request.client.host]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= 30:
        raise HTTPException(429, "थोड़ी देर बाद प्रयास करें")
    q.append(now)

@app.exception_handler(SQLAlchemyError)
def db_error(request, exc):
    logging.error("database error: %s", type(exc).__name__)
    return JSONResponse({"detail": "database unavailable"}, 503)

def save(kind: str, form: Form, *unique: str):
    if form.website:
        return
    data = form.model_dump(exclude={"website"})
    raw = "|".join([kind, *(str(data[f]).lower().replace(" ", "") for f in unique)])
    try:
        with db.begin() as c:
            c.execute(rows.insert().values(kind=kind, key=hashlib.sha256(raw.encode()).hexdigest(),
                      created=datetime.now(timezone.utc), data=data))
    except IntegrityError:
        pass  # वही एंट्री पहले से सेव है

@app.post("/api/members", status_code=201, dependencies=[Depends(limit)])
def add_member(m: Member):
    if not m.consent:
        raise HTTPException(400, "सहमति ज़रूरी है")
    save("members", m, "name", "father", "mobile")
    return {"ok": True}

@app.post("/api/contact", status_code=201, dependencies=[Depends(limit)])
def add_contact(f: Contact):
    save("contact", f, "mobile", "message")
    return {"ok": True}

@app.get("/health")
def health():
    with db.connect() as c:
        c.execute(text("select 1"))
    return {"ok": True}

def admin(request: Request, cred: HTTPBasicCredentials = Depends(HTTPBasic())):
    limit(request)
    pw = os.getenv("ADMIN_PASSWORD", "")
    if not pw or not secrets.compare_digest(cred.password.encode(), pw.encode()):
        raise HTTPException(401, "Wrong password", {"WWW-Authenticate": "Basic"})

@app.get("/admin", response_class=HTMLResponse, dependencies=[Depends(admin)])
def dashboard():
    with db.connect() as c:
        n = dict(c.execute(select(rows.c.kind, func.count()).group_by(rows.c.kind)).all())
    return ('<meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<body style="font:20px sans-serif;padding:24px"><h2>समाज एडमिन</h2>'
            f'<p><a href="/admin/members.csv">सदस्य आवेदन डाउनलोड ({n.get("members", 0)})</a></p>'
            f'<p><a href="/admin/contact.csv">संदेश डाउनलोड ({n.get("contact", 0)})</a></p>')

def safe(v):  # Excel formula injection से बचाव
    v = str(v)
    return "'" + v if v.startswith(("=", "+", "-", "@")) else v

@app.get("/admin/{kind}.csv", dependencies=[Depends(admin)])
def export(kind: str):
    if kind not in MODELS:
        raise HTTPException(404)
    cols = [f for f in MODELS[kind].model_fields if f != "website"]
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["id", "date (UTC)", *cols])
    with db.connect() as c:
        for r in c.execute(select(rows).where(rows.c.kind == kind).order_by(rows.c.id)):
            w.writerow([r.id, r.created, *[safe(r.data.get(k, "")) for k in cols]])
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={kind}.csv"})

app.mount("/", StaticFiles(directory="static", html=True))
