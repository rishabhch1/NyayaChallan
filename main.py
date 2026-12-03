"""NyayaChallan: Traffic Challan Settlement and Court Assistance (MVP).

Run:  uvicorn main:app --reload
"""
import base64
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import html
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import time
from typing import Literal, Optional
from urllib.parse import quote
import uuid

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from passlib.context import CryptContext
from pydantic import BaseModel, Field
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

# ---------------------------------------------------------------- configuration
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'nyayachallan.db'}")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)
UPI_ID = os.getenv("UPI_ID", "nyayachallan@upi")
SUPPORT_WHATSAPP = re.sub(r"[^0-9]", "", os.getenv("SUPPORT_WHATSAPP", ""))
ADMIN_PIN = os.getenv("ADMIN_PIN", "1234")
JWT_SECRET = os.getenv("JWT_SECRET", "nyayachallan-dev-secret-change-in-production")
JWT_TTL_SECONDS = int(os.getenv("JWT_TTL_SECONDS", str(7 * 24 * 3600)))
OCR_DEMO = os.getenv("OCR_DEMO") == "1"
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_CHALLAN_AMOUNT = 200_000

FEE_SLABS = [(1000, 299), (2500, 499), (5000, 799), (10000, 1199), (None, 1999)]

STATUSES = ["SUBMITTED", "DOCUMENT_VERIFIED", "LAWYER_ASSIGNED", "IN_COURT", "RESOLVED"]
Status = Literal["SUBMITTED", "DOCUMENT_VERIFIED", "LAWYER_ASSIGNED", "IN_COURT", "RESOLVED"]
STATUS_LABELS = {
    "SUBMITTED": "Submitted",
    "DOCUMENT_VERIFIED": "Document Verified",
    "LAWYER_ASSIGNED": "Lawyer Assigned",
    "IN_COURT": "In Court",
    "RESOLVED": "Resolved",
}
IST = timezone(timedelta(hours=5, minutes=30))

# ---------------------------------------------------------------- app and database
app = FastAPI(title="NyayaChallan", version="0.2.0")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Citizen(Base):
    __tablename__ = "citizens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    mobile: Mapped[str] = mapped_column(String(15), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    challans: Mapped[list["Challan"]] = relationship(back_populates="citizen")


class Advocate(Base):
    __tablename__ = "advocates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    bar_council_id: Mapped[str] = mapped_column(String(50))
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    challans: Mapped[list["Challan"]] = relationship(back_populates="advocate")


class Challan(Base):
    __tablename__ = "challans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tracking_code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    citizen_id: Mapped[Optional[int]] = mapped_column(ForeignKey("citizens.id"), nullable=True, index=True)
    assigned_advocate_id: Mapped[Optional[int]] = mapped_column(ForeignKey("advocates.id"), nullable=True, index=True)
    user_name: Mapped[str] = mapped_column(String(100))
    phone_number: Mapped[str] = mapped_column(String(15), index=True)
    vehicle_number: Mapped[str] = mapped_column(String(15), index=True)
    challan_number: Mapped[str] = mapped_column(String(40), index=True)
    original_amount: Mapped[float] = mapped_column(Float)
    service_fee: Mapped[float] = mapped_column(Float)
    file_path: Mapped[str] = mapped_column(String(255))
    utr_number: Mapped[str] = mapped_column(String(30), unique=True)
    status: Mapped[str] = mapped_column(String(30), default="SUBMITTED")
    remarks: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    assigned_lawyer: Mapped[str] = mapped_column(String(100), default="")
    hearing_date: Mapped[str] = mapped_column(String(10), default="")

    citizen: Mapped[Optional[Citizen]] = relationship(back_populates="challans")
    advocate: Mapped[Optional[Advocate]] = relationship(back_populates="challans")
    events: Mapped[list["StatusEvent"]] = relationship(
        back_populates="challan", order_by="StatusEvent.id", cascade="all, delete-orphan"
    )


class StatusEvent(Base):
    __tablename__ = "status_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    challan_id: Mapped[int] = mapped_column(ForeignKey("challans.id"), index=True)
    status: Mapped[str] = mapped_column(String(30))
    remarks: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    hearing_date: Mapped[str] = mapped_column(String(10), default="")
    wa_message: Mapped[str] = mapped_column(String(1000), default="")
    wa_link: Mapped[str] = mapped_column(String(3000), default="")

    challan: Mapped[Challan] = relationship(back_populates="events")


NEW_COLUMNS = {
    "challans": {"assigned_lawyer": 100, "hearing_date": 10},
    "status_events": {"hearing_date": 10, "wa_message": 1000, "wa_link": 3000},
}
NEW_INT_COLUMNS = {
    "challans": ["citizen_id", "assigned_advocate_id"],
}


def upgrade_database():
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        for table, columns in NEW_COLUMNS.items():
            present = {c["name"] for c in inspect(connection).get_columns(table)}
            for name, size in columns.items():
                if name not in present:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} VARCHAR({size}) NOT NULL DEFAULT ''"))
        for table, columns in NEW_INT_COLUMNS.items():
            present = {c["name"] for c in inspect(connection).get_columns(table)}
            for name in columns:
                if name not in present:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} INTEGER"))


upgrade_database()


def get_db():
    with SessionLocal() as db:
        yield db


# ---------------------------------------------------------------- frontend route
@app.get("/", include_in_schema=False)
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/api/config")
def public_config():
    return {
        "upi_id": UPI_ID,
        "support_whatsapp": SUPPORT_WHATSAPP,
        "slabs": [{"up_to": limit, "fee": fee} for limit, fee in FEE_SLABS],
    }


# ---------------------------------------------------------------- JWT & RBAC helpers
def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_token(sub: int, role: str, name: str, email: str = "") -> str:
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url_encode(json.dumps({
        "sub": sub,
        "role": role,
        "name": name,
        "email": email,
        "exp": int(time.time()) + JWT_TTL_SECONDS,
    }, separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = _b64url_encode(hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{sig}"


def decode_token(token: str) -> dict:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("Invalid token format")
        header_b64, payload_b64, sig_b64 = parts
        signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
        expected_sig = _b64url_encode(hmac.new(JWT_SECRET.encode("utf-8"), signing_input, hashlib.sha256).digest())
        if not hmac.compare_digest(sig_b64, expected_sig):
            raise ValueError("Invalid signature")
        payload = json.loads(_b64url_decode(payload_b64))
        if int(payload.get("exp", 0)) < int(time.time()):
            raise ValueError("Token expired")
        return payload
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired session. Please log in.")


def extract_bearer_token(authorization: str) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required. Please log in.")
    return authorization[7:].strip()


def get_current_payload(authorization: str = Header(default="")) -> dict:
    return decode_token(extract_bearer_token(authorization))


def require_citizen(payload: dict = Depends(get_current_payload), db: Session = Depends(get_db)) -> Citizen:
    if payload.get("role") != "citizen":
        raise HTTPException(status_code=403, detail="Citizen access required.")
    citizen = db.get(Citizen, int(payload["sub"]))
    if not citizen:
        raise HTTPException(status_code=401, detail="Citizen account not found. Please log in again.")
    return citizen


def require_advocate(payload: dict = Depends(get_current_payload), db: Session = Depends(get_db)) -> Advocate:
    if payload.get("role") != "advocate":
        raise HTTPException(status_code=403, detail="Advocate access required.")
    advocate = db.get(Advocate, int(payload["sub"]))
    if not advocate:
        raise HTTPException(status_code=401, detail="Advocate account not found. Please log in again.")
    if not advocate.verified:
        raise HTTPException(status_code=403, detail="Your advocate account is pending admin approval.")
    return advocate


# ---------------------------------------------------------------- modal email/password auth routes
class SignupRequest(BaseModel):
    name: str
    email: str
    password: str
    role: str = "citizen"
    mobile: Optional[str] = None
    bar_council_id: Optional[str] = None


class LoginRequest(BaseModel):
    email: str
    password: str
    role: Optional[str] = None


@app.post("/api/signup", status_code=201)
def signup(data: SignupRequest, db: Session = Depends(get_db)):
    name = clean_name(data.name)
    email = data.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise bad("Enter a valid email address.")
    if len(data.password) < 6:
        raise bad("Password must be at least 6 characters.")

    role = "citizen" if data.role in ("user", "citizen") else data.role
    if role not in ("citizen", "advocate"):
        raise bad("Invalid role selected.")

    hashed_password = pwd_context.hash(data.password)

    if role == "advocate":
        bar_id = (data.bar_council_id or "").strip().upper()
        if len(bar_id) < 3:
            raise bad("Bar Council ID is required for advocate registration.")
        if db.scalar(select(Advocate.id).where(Advocate.email == email)):
            raise HTTPException(status_code=400, detail="An advocate with this email is already registered.")
        adv = Advocate(
            name=name,
            email=email,
            password_hash=hashed_password,
            bar_council_id=bar_id,
            verified=False,
        )
        db.add(adv)
        db.commit()
        return {
            "message": "Advocate account created! Admin approval is required before you can log in.",
            "role": "advocate",
            "verified": False,
        }

    mobile = clean_phone(data.mobile or "")
    if db.scalar(select(Citizen.id).where(Citizen.email == email)):
        raise HTTPException(status_code=400, detail="Email already registered!")
    if db.scalar(select(Citizen.id).where(Citizen.mobile == mobile)):
        raise HTTPException(status_code=400, detail="Mobile number already registered!")
    citizen = Citizen(
        name=name,
        mobile=mobile,
        email=email,
        password_hash=hashed_password,
    )
    db.add(citizen)
    db.commit()
    return {"message": "Citizen account created successfully!", "role": "citizen"}


@app.post("/api/login")
def login(data: LoginRequest, db: Session = Depends(get_db)):
    email = data.email.strip().lower()
    req_role = "citizen" if data.role == "user" else data.role

    citizen = db.scalar(select(Citizen).where(Citizen.email == email)) if req_role in (None, "citizen") else None
    advocate = db.scalar(select(Advocate).where(Advocate.email == email)) if req_role in (None, "advocate") else None

    if citizen and pwd_context.verify(data.password, citizen.password_hash):
        token = create_token(citizen.id, "citizen", citizen.name, citizen.email)
        return {
            "message": "Login successful!",
            "token": token,
            "role": "citizen",
            "name": citizen.name,
            "email": citizen.email,
            "mobile": citizen.mobile,
        }

    if advocate and pwd_context.verify(data.password, advocate.password_hash):
        if not advocate.verified:
            raise HTTPException(status_code=403, detail="Your advocate account is pending admin approval.")
        token = create_token(advocate.id, "advocate", advocate.name, advocate.email)
        return {
            "message": "Login successful!",
            "token": token,
            "role": "advocate",
            "name": advocate.name,
            "email": advocate.email,
            "bar_council_id": advocate.bar_council_id,
        }

    raise HTTPException(status_code=400, detail="Invalid email or password!")


# ---------------------------------------------------------------- helpers
def calculate_fee(amount: float) -> float:
    for limit, fee in FEE_SLABS:
        if limit is None or amount <= limit:
            return float(fee)
    raise ValueError("FEE_SLABS must end with an open slab")


def iso(dt: datetime) -> str:
    return dt.replace(tzinfo=timezone.utc).isoformat()


def ist_text(dt: datetime) -> str:
    return dt.replace(tzinfo=timezone.utc).astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def bad(message: str) -> HTTPException:
    return HTTPException(status_code=400, detail=message)


def clean_name(value: str) -> str:
    value = " ".join(value.split())
    if not 2 <= len(value) <= 100:
        raise bad("Enter your full name (2 to 100 characters).")
    return value


def clean_phone(value: str) -> str:
    digits = re.sub(r"[\s\-()]", "", value)
    digits = re.sub(r"^(\+91|91(?=\d{10}$)|0(?=\d{10}$))", "", digits)
    if not re.fullmatch(r"[6-9][0-9]{9}", digits):
        raise bad("Enter a valid 10-digit Indian mobile number.")
    return digits


def clean_vehicle(value: str) -> str:
    plate = re.sub(r"[\s\-]", "", value).upper()
    regular = r"[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{4}"
    bharat_series = r"[0-9]{2}BH[0-9]{4}[A-Z]{1,2}"
    if not re.fullmatch(f"{regular}|{bharat_series}", plate):
        raise bad("Enter a valid vehicle number, for example DL01AB1234.")
    return plate


def clean_challan_no(value: str) -> str:
    number = value.strip().upper()
    if not re.fullmatch(r"[A-Z0-9/\-]{5,40}", number):
        raise bad("Challan number should be 5 to 40 letters, digits, '/' or '-'.")
    return number


def clean_utr(value: str) -> str:
    utr = re.sub(r"\s", "", value)
    if not re.fullmatch(r"[0-9]{12}", utr):
        raise bad("UPI UTR is the 12-digit reference number shown in your payment app.")
    return utr


def detect_extension(data: bytes) -> Optional[str]:
    if data.startswith(b"%PDF-"):
        return ".pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def mask_name(name: str) -> str:
    return " ".join(part[0] + "*" * (len(part) - 1) for part in name.split())


def mask_phone(phone: str) -> str:
    return "******" + phone[-4:]


def mask_vehicle(plate: str) -> str:
    return plate[:4] + "*" * max(len(plate) - 8, 0) + plate[-4:]


def find_by_code(db: Session, tracking_code: str) -> Challan:
    code = tracking_code.strip().upper()
    challan = db.scalar(select(Challan).where(Challan.tracking_code == code))
    if challan is None:
        raise HTTPException(404, "No case found for this tracking code.")
    return challan


def today_ist() -> str:
    return datetime.now(IST).date().isoformat()


def pretty_date(value: str) -> str:
    return date.fromisoformat(value).strftime("%d %b %Y")


def whatsapp_message(c: Challan) -> str:
    lines = [
        f"NyayaChallan update for {c.tracking_code}",
        f"Dear {c.user_name},",
        f"Vehicle: {c.vehicle_number}",
        f"Status: {STATUS_LABELS[c.status]}",
    ]
    if c.assigned_lawyer:
        lines.append(f"Advocate: {c.assigned_lawyer}")
    if c.hearing_date and c.status != "RESOLVED":
        lines.append(f"Hearing date: {pretty_date(c.hearing_date)}")
    if c.remarks:
        lines.append(f"Remarks: {c.remarks}")
    return "\n".join(lines)


def whatsapp_link(phone: str, message: str) -> str:
    return f"https://wa.me/91{phone}?text={quote(message)}"


def admin_record(c: Challan) -> dict:
    return {
        "id": c.id,
        "tracking_code": c.tracking_code,
        "user_name": c.user_name,
        "phone_number": c.phone_number,
        "vehicle_number": c.vehicle_number,
        "challan_number": c.challan_number,
        "original_amount": c.original_amount,
        "service_fee": c.service_fee,
        "utr_number": c.utr_number,
        "status": c.status,
        "remarks": c.remarks,
        "created_at": iso(c.created_at),
        "assigned_lawyer": c.assigned_lawyer,
        "assigned_advocate_id": c.assigned_advocate_id,
        "hearing_date": c.hearing_date,
        "whatsapp_link": whatsapp_link(c.phone_number, whatsapp_message(c)),
        "notifications": [
            {"at": iso(e.created_at), "message": e.wa_message, "link": e.wa_link}
            for e in reversed(c.events) if e.wa_link
        ],
        "file_url": f"/api/admin/challans/{c.id}/file",
        "file_type": Path(c.file_path).suffix.lstrip("."),
    }


# ---------------------------------------------------------------- admin & lawyer PIN
_failed_pins: dict[str, list[float]] = {}
LOCK_WINDOW = 300
MAX_FAILURES = 5


def check_secret(key: str, supplied: str, expected: str, wrong: str):
    now = time.monotonic()
    recent = [t for t in _failed_pins.get(key, []) if now - t < LOCK_WINDOW]
    _failed_pins[key] = recent
    if len(recent) >= MAX_FAILURES:
        raise HTTPException(429, "Too many wrong attempts. Try again in 5 minutes.")
    if not secrets.compare_digest(supplied.encode(), expected.encode()):
        recent.append(now)
        raise HTTPException(401, wrong)
    _failed_pins.pop(key, None)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def require_admin(request: Request, authorization: str = Header(default=""), x_admin_pin: str = Header(default="")):
    if authorization and authorization.lower().startswith("bearer "):
        payload = decode_token(authorization[7:].strip())
        if payload.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Admin access required.")
        return payload
    check_secret(f"admin:{client_ip(request)}", x_admin_pin, ADMIN_PIN, "Incorrect admin PIN.")
    return {"sub": 0, "role": "admin", "name": "Admin"}


class AdminLoginRequest(BaseModel):
    pin: str = Field(min_length=1, max_length=40)


@app.post("/api/admin/login")
def admin_login(body: AdminLoginRequest, request: Request):
    check_secret(f"admin:{client_ip(request)}", body.pin, ADMIN_PIN, "Incorrect admin PIN.")
    token = create_token(0, "admin", "Admin")
    return {"message": "Admin login successful!", "token": token, "role": "admin", "name": "Admin"}


# ---------------------------------------------------------------- fees & citizen dashboard
@app.get("/api/fees")
def fees():
    return {"slabs": [{"up_to": limit, "fee": fee} for limit, fee in FEE_SLABS]}


@app.get("/api/user/dashboard")
def user_dashboard(
    citizen: Citizen = Depends(require_citizen),
    db: Session = Depends(get_db),
):
    query = select(Challan).where(Challan.citizen_id == citizen.id).order_by(Challan.id.desc())
    challans = db.scalars(query).all()
    saved_vehicles = list(dict.fromkeys(c.vehicle_number for c in challans))
    return {
        "user": {"id": citizen.id, "name": citizen.name, "mobile": citizen.mobile, "email": citizen.email},
        "saved_vehicles": saved_vehicles,
        "challans": [
            {
                "tracking_code": c.tracking_code,
                "vehicle_number": c.vehicle_number,
                "challan_number": c.challan_number,
                "original_amount": c.original_amount,
                "service_fee": c.service_fee,
                "status": c.status,
                "status_label": STATUS_LABELS[c.status],
                "assigned_lawyer": c.assigned_lawyer,
                "hearing_date": c.hearing_date,
                "remarks": c.remarks,
                "created_at": iso(c.created_at),
            }
            for c in challans
        ],
    }


@app.post("/api/submit", status_code=201)
def submit(
    name: str = Form(...),
    phone: str = Form(...),
    vehicle_no: str = Form(...),
    challan_no: str = Form(...),
    original_amount: float = Form(...),
    utr_number: str = Form(...),
    challan_file: UploadFile = File(...),
    payload: dict = Depends(get_current_payload),
    db: Session = Depends(get_db),
):
    name = clean_name(name)
    phone = clean_phone(phone)
    vehicle_no = clean_vehicle(vehicle_no)
    challan_no = clean_challan_no(challan_no)
    utr_number = clean_utr(utr_number)
    if not math.isfinite(original_amount) or not 1 <= original_amount <= MAX_CHALLAN_AMOUNT:
        raise bad(f"Challan amount must be between Rs 1 and Rs {MAX_CHALLAN_AMOUNT:,}.")

    if db.scalar(select(Challan.id).where(Challan.utr_number == utr_number)):
        raise HTTPException(409, "This UTR number has already been used.")
    if db.scalar(select(Challan.id).where(Challan.challan_number == challan_no)):
        raise HTTPException(409, "This challan has already been submitted. Contact support for help.")

    data = challan_file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File is larger than 5 MB.")
    extension = detect_extension(data)
    if extension is None:
        raise bad("Upload a PDF, JPG, PNG or WEBP file.")

    stored_name = f"{uuid.uuid4().hex}{extension}"
    destination = UPLOAD_DIR / stored_name
    destination.write_bytes(data)

    citizen_id = int(payload["sub"]) if payload.get("role") == "citizen" else None
    fee = calculate_fee(original_amount)
    try:
        challan = Challan(
            tracking_code=f"TMP-{uuid.uuid4().hex}",
            citizen_id=citizen_id,
            user_name=name,
            phone_number=phone,
            vehicle_number=vehicle_no,
            challan_number=challan_no,
            original_amount=round(original_amount, 2),
            service_fee=fee,
            file_path=f"uploads/{stored_name}",
            utr_number=utr_number,
            status="SUBMITTED",
            remarks="",
        )
        db.add(challan)
        db.flush()
        challan.tracking_code = f"CHL-{1000 + challan.id}"
        challan.events.append(StatusEvent(status="SUBMITTED", remarks="Application received."))
        db.commit()
    except IntegrityError:
        db.rollback()
        destination.unlink(missing_ok=True)
        raise HTTPException(409, "This submission conflicts with an existing record.")
    except Exception:
        db.rollback()
        destination.unlink(missing_ok=True)
        raise

    return {"tracking_code": challan.tracking_code, "service_fee": fee, "status": challan.status}


@app.get("/api/track/{tracking_code}")
def track(tracking_code: str, db: Session = Depends(get_db)):
    c = find_by_code(db, tracking_code)
    current = STATUSES.index(c.status)
    reached = {}
    for event in c.events:
        reached[event.status] = iso(event.created_at)

    return {
        "tracking_code": c.tracking_code,
        "user_name": mask_name(c.user_name),
        "phone_number": mask_phone(c.phone_number),
        "vehicle_number": mask_vehicle(c.vehicle_number),
        "original_amount": c.original_amount,
        "service_fee": c.service_fee,
        "status": c.status,
        "status_label": STATUS_LABELS[c.status],
        "remarks": c.remarks,
        "assigned_lawyer": c.assigned_lawyer,
        "assigned_advocate_id": c.assigned_advocate_id,
        "hearing_date": c.hearing_date,
        "created_at": iso(c.created_at),
        "timeline": [
            {
                "status": s,
                "label": STATUS_LABELS[s],
                "state": "done" if i < current or c.status == "RESOLVED"
                         else "current" if i == current else "pending",
                "at": reached.get(s) if i <= current else None,
            }
            for i, s in enumerate(STATUSES)
        ],
        "history": [
            {"label": STATUS_LABELS[e.status], "remarks": e.remarks, "at": iso(e.created_at)}
            for e in reversed(c.events)
        ],
        "receipt_url": f"/api/receipt/{c.tracking_code}" if c.status == "RESOLVED" else None,
    }


@app.get("/api/receipt/{tracking_code}", response_class=HTMLResponse)
def receipt(tracking_code: str, db: Session = Depends(get_db)):
    c = find_by_code(db, tracking_code)
    if c.status != "RESOLVED":
        raise HTTPException(403, "The receipt is available after the case is resolved.")
    resolved_at = next((e.created_at for e in reversed(c.events) if e.status == "RESOLVED"), c.created_at)
    rows = [
        ("Tracking code", c.tracking_code),
        ("Applicant", mask_name(c.user_name)),
        ("Vehicle number", mask_vehicle(c.vehicle_number)),
        ("Challan number", c.challan_number),
        ("Challan amount (as declared)", f"Rs {c.original_amount:,.2f}"),
        ("NyayaChallan service fee", f"Rs {c.service_fee:,.2f}"),
        ("UPI UTR (as declared)", "********" + c.utr_number[-4:]),
        ("Applied on", ist_text(c.created_at)),
        ("Marked resolved on", ist_text(resolved_at)),
        ("Closing remarks", c.remarks or "-"),
    ]
    body = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in rows)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>Receipt {html.escape(c.tracking_code)}</title>
<style>body{{font-family:Arial,sans-serif;color:#0F172A;max-width:640px;margin:32px auto;padding:0 16px}}
table{{width:100%;border-collapse:collapse}}th,td{{border:1px solid #CBD5E1;padding:8px;text-align:left;font-size:14px}}
th{{width:42%;background:#F8FAFC}}p{{font-size:12px;color:#475569}}</style></head><body>
<h2>NyayaChallan: Service Receipt</h2><table>{body}</table>
<p>This is a receipt for NyayaChallan's service. It is not a government or court receipt and is not proof
that a fine has been paid. Keep the court or e-Challan receipt for that purpose.</p></body></html>"""
    return HTMLResponse(
        page, headers={"Content-Disposition": f'attachment; filename="receipt-{c.tracking_code}.html"'}
    )


# ---------------------------------------------------------------- help assistant (rule based)
CHAT_RULES = {
    "court": (["court jana", "go to court", "appear", "appearance", "hearing", "visit court", "कोर्ट", "अदालत जाना", "पेश"],
        "Not always. For many compoundable offences an advocate can appear for you after you sign a Vakalatnama. The court or Lok Adalat can still ask you to attend, and some offences require it.",
        "हमेशा नहीं। कई कंपाउंडेबल मामलों में वकालतनामा पर हस्ताक्षर के बाद वकील आपकी ओर से पेश हो सकता है। फिर भी कोर्ट या लोक अदालत आपको बुला सकती है, और कुछ अपराधों में आपका आना ज़रूरी होता है।"),
    "time": (["how long", "time", "days", "kitna time", "kab tak", "duration", "समय", "कितने दिन", "कब तक"],
        "There is no fixed time. It depends on the court's calendar or the next notified Lok Adalat date, and on whether your documents are complete. Check the Track Status tab for updates.",
        "कोई तय समय नहीं है। यह कोर्ट की तारीख या अगली घोषित लोक अदालत और आपके दस्तावेज़ों पर निर्भर करता है। अपडेट के लिए 'स्थिति देखें' टैब खोलें।"),
    "difference": (["difference", "antar", "farak", "fine amount", "includes fine", "अंतर", "फ़र्क", "जुर्माना"],
        "The service fee is what you pay NyayaChallan for our work. The fine or compounding amount is fixed by the authority or court and is paid separately.",
        "सेवा शुल्क NyayaChallan के काम के लिए है। जुर्माना या कंपाउंडिंग राशि प्राधिकरण या कोर्ट तय करता है और अलग से भरनी होती है।"),
    "fee": (["fee", "fees", "charge", "charges", "price", "cost", "kitna paisa", "शुल्क", "फीस", "कीमत"], "", ""),
    "lokadalat": (["lok adalat", "lokadalat", "adalat", "लोक अदालत"],
        "Lok Adalat is a settlement forum under the Legal Services Authorities Act, 1987. Traffic matters are taken up on notified dates if that state or district lists them. Any reduction is decided there and is not guaranteed.",
        "लोक अदालत, विधिक सेवा प्राधिकरण अधिनियम, 1987 के तहत समझौते का मंच है। राज्य या ज़िला जिन ट्रैफ़िक मामलों को सूचीबद्ध करे, वे घोषित तारीखों पर सुने जाते हैं। छूट वहीं तय होती है और इसकी गारंटी नहीं है।"),
    "compound": (["compound", "compoundable", "compounding", "settle", "offence", "offense", "drunk", "कंपाउंड", "अपराध", "समझौता"],
        "A compoundable offence can be closed by paying a settlement amount. Whether yours qualifies depends on the section and your state's rules. Serious cases such as drunk driving usually need a regular court process.",
        "कंपाउंडेबल अपराध समझौता राशि देकर बंद किया जा सकता है। आपका मामला इसमें आता है या नहीं, यह धारा और राज्य के नियमों पर निर्भर है। शराब पीकर गाड़ी चलाने जैसे गंभीर मामलों में आम तौर पर नियमित कोर्ट प्रक्रिया होती है।"),
    "documents": (["document", "documents", "papers", "upload", "vakalatnama", "kagaz", "दस्तावेज़", "कागज़", "वकालतनामा"],
        "To apply, upload the challan copy or screenshot (PDF, JPG, PNG or WEBP, up to 5 MB). We may later ask for your RC, driving licence and a signed Vakalatnama.",
        "आवेदन के लिए चालान की कॉपी या स्क्रीनशॉट अपलोड करें (PDF, JPG, PNG या WEBP, 5 MB तक)। बाद में RC, ड्राइविंग लाइसेंस और हस्ताक्षरित वकालतनामा माँगा जा सकता है।"),
    "payment": (["utr", "upi", "payment", "paid", "refund", "भुगतान", "रिफंड"],
        "After paying by UPI, enter the 12-digit UTR from your payment app. Our team checks it against the bank statement. For refunds or a failed payment, please contact support on WhatsApp.",
        "UPI से भुगतान के बाद अपने पेमेंट ऐप का 12 अंकों का UTR डालें। हमारी टीम उसे बैंक स्टेटमेंट से मिलाती है। रिफंड या अटके भुगतान के लिए WhatsApp पर संपर्क करें।"),
    "track": (["track", "status", "tracking", "स्थिति", "ट्रैक"],
        "Open the Track Status tab and enter your tracking code, for example CHL-1001. Or log in to My Dashboard to see all your cases automatically.",
        "'स्थिति देखें' टैब में अपना ट्रैकिंग कोड डालें (जैसे CHL-1001), या अपने सभी केस एक साथ देखने के लिए 'मेरा डैशबोर्ड' में लॉग इन करें।"),
    "greeting": (["hi", "hello", "hey", "namaste", "नमस्ते"],
        "Hello. Ask me about challans, compounding, service fees or Lok Adalat.",
        "नमस्ते। चालान, कंपाउंडिंग, सेवा शुल्क या लोक अदालत के बारे में पूछें।"),
}
CHAT_FALLBACK = (
    "I can answer questions on challans, compounding, service fees, documents, payment and Lok Adalat. For advice on your own case, use the WhatsApp button.",
    "मैं चालान, कंपाउंडिंग, सेवा शुल्क, दस्तावेज़, भुगतान और लोक अदालत से जुड़े सवालों के जवाब दे सकता हूँ। अपने मामले पर सलाह के लिए WhatsApp बटन दबाएँ।",
)


def keyword_hit(keyword: str, text_val: str) -> bool:
    if keyword.isascii():
        return re.search(rf"\b{re.escape(keyword)}\b", text_val) is not None
    return keyword in text_val


def fee_reply(text_val: str, hindi: bool) -> str:
    found = re.search(r"(?:rs\.?|₹|challan of|fine of)\s*([0-9][0-9,]{1,8})|\b([0-9][0-9,]{2,8})\b", text_val)
    if found:
        amount = float((found.group(1) or found.group(2)).replace(",", ""))
        if 1 <= amount <= MAX_CHALLAN_AMOUNT:
            fee = calculate_fee(amount)
            if hindi:
                return f"₹{amount:,.0f} के चालान पर हमारा सेवा शुल्क ₹{fee:,.0f} है। जुर्माना अलग है।"
            return f"For a challan of ₹{amount:,.0f}, our service fee is ₹{fee:,.0f}. The fine is separate."
    parts = [
        (f"₹{limit:,} तक: ₹{fee:,}" if hindi else f"up to ₹{limit:,}: ₹{fee:,}") if limit
        else (f"उससे अधिक: ₹{fee:,}" if hindi else f"above that: ₹{fee:,}")
        for limit, fee in FEE_SLABS
    ]
    return ("सेवा शुल्क (जुर्माना अलग): " if hindi else "Service fee (fine not included): ") + "; ".join(parts) + "."


HINGLISH_WORDS = {"kya", "kaise", "kitna", "kitni", "hai", "hain", "mujhe", "mera", "meri", "karna", "karein", "karu", "chahiye", "namaste", "kab"}
_COURT_HINGLISH = ("Lok Adalat ya traffic court mein challan settle karwane ke liye aap hamare portal par apply kar sakte hain. "
                   "Compoundable mamlon mein Vakalatnama ke baad hamare verified advocates aapke behalf par appear kar sakte hain. "
                   "Court bulaye to aapko bhi jana pad sakta hai.")
_WELCOME_HINGLISH = ("Namaste! NyayaChallan mein aapka swagat hai. Kya aapko apne pending traffic challan ke settlement "
                     "ke baare mein kuch janna hai?")
HINGLISH_REPLIES = {
    "court": _COURT_HINGLISH,
    "lokadalat": _COURT_HINGLISH,
    "fee": f"Hamari service fee challan amount ke hisab se ₹{FEE_SLABS[0][1]} se shuru hoti hai. Isme advocate assistance aur tracking shamil hai. Fine alag hai.",
    "track": "Apna case track karne ke liye 'Track Status' tab par click karein ya 'My Dashboard' mein login karke apne saare cases ek sath dekhein.",
    "greeting": _WELCOME_HINGLISH,
    "fallback": _WELCOME_HINGLISH,
}


def chat_reply(message: str, lang: str = "en") -> tuple[str, str]:
    text_val = " ".join(message.lower().split())
    hindi = lang == "hi" or re.search(r"[ऀ-ॿ]", text_val) is not None
    code = re.search(r"\bchl-?\s?([0-9]{4,})\b", text_val)
    if code:
        c = f"CHL-{code.group(1)}"
        return "track", (f"{c} की स्थिति 'स्थिति देखें' टैब में देखें।" if hindi else f"Please enter {c} in the Track Status tab to see its status.")
    scores = {name: sum(keyword_hit(k, text_val) for k in rule[0]) for name, rule in CHAT_RULES.items()}
    if any(v for k, v in scores.items() if k != "greeting"):
        scores["greeting"] = 0
    intent = max(scores, key=scores.get)
    if not scores[intent]:
        intent = "fallback"
    words = set(re.findall(r"[a-z]+", text_val))
    has_amount = re.search(r"[0-9]{3,}", text_val) is not None
    if not hindi and words & HINGLISH_WORDS and intent in HINGLISH_REPLIES and not (intent == "fee" and has_amount):
        return intent, HINGLISH_REPLIES[intent]
    if intent == "fallback":
        return "fallback", CHAT_FALLBACK[hindi]
    if intent == "fee":
        return intent, fee_reply(text_val, hindi)
    return intent, CHAT_RULES[intent][2 if hindi else 1]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=500)
    lang: Literal["en", "hi"] = "en"


@app.post("/api/chat")
def chat(request: ChatRequest, payload: dict = Depends(get_current_payload)):
    intent, reply = chat_reply(request.message, request.lang)
    return {"intent": intent, "reply": reply}


# ---------------------------------------------------------------- admin endpoints
@app.get("/api/admin/challans", dependencies=[Depends(require_admin)])
def list_challans(db: Session = Depends(get_db)):
    return [admin_record(c) for c in db.scalars(select(Challan).order_by(Challan.id.desc()))]


@app.get("/api/admin/advocates", dependencies=[Depends(require_admin)])
def list_admin_advocates(db: Session = Depends(get_db)):
    advs = db.scalars(select(Advocate).order_by(Advocate.id.desc())).all()
    return [
        {
            "id": a.id,
            "name": a.name,
            "email": a.email,
            "bar_council_id": a.bar_council_id,
            "verified": a.verified,
            "created_at": iso(a.created_at),
        }
        for a in advs
    ]


class AdvocateApproval(BaseModel):
    verified: bool


@app.patch("/api/admin/advocates/{advocate_id}", dependencies=[Depends(require_admin)])
def approve_advocate(advocate_id: int, body: AdvocateApproval, db: Session = Depends(get_db)):
    adv = db.get(Advocate, advocate_id)
    if not adv:
        raise HTTPException(404, "Advocate not found.")
    adv.verified = body.verified
    db.commit()
    return {"id": adv.id, "name": adv.name, "verified": adv.verified}


class ChallanUpdate(BaseModel):
    status: Optional[Status] = None
    remarks: Optional[str] = Field(default=None, max_length=500)
    assigned_lawyer: Optional[str] = Field(default=None, max_length=100)
    assigned_advocate_id: Optional[int] = None
    hearing_date: Optional[str] = Field(default=None, max_length=10)


def clean_hearing_date(value: str, current: str) -> str:
    value = value.strip()
    if not value or value == current:
        return value
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError
        date.fromisoformat(value)
    except ValueError:
        raise bad("Hearing date must be a valid date in YYYY-MM-DD format.")
    if value < today_ist():
        raise bad("A new hearing date cannot be in the past.")
    return value


def apply_update(db: Session, c: Challan, update: ChallanUpdate):
    before = (c.status, c.remarks, c.assigned_lawyer, c.assigned_advocate_id, c.hearing_date)
    hearing = c.hearing_date if update.hearing_date is None else clean_hearing_date(update.hearing_date, c.hearing_date)
    lawyer = c.assigned_lawyer
    advocate_id = c.assigned_advocate_id

    if update.assigned_advocate_id is not None:
        if update.assigned_advocate_id <= 0:
            lawyer, advocate_id = "", None
        else:
            adv = db.scalar(select(Advocate).where(Advocate.id == update.assigned_advocate_id, Advocate.verified == True))
            if not adv:
                raise bad("Choose a verified advocate from the registered list.")
            lawyer, advocate_id = adv.name, adv.id
    elif update.assigned_lawyer is not None:
        req_name = update.assigned_lawyer.strip()
        if not req_name:
            lawyer, advocate_id = "", None
        elif req_name != c.assigned_lawyer:
            adv = db.scalar(select(Advocate).where(Advocate.name == req_name, Advocate.verified == True))
            if not adv:
                raise bad("Choose a verified advocate from the registered list.")
            lawyer, advocate_id = adv.name, adv.id

    status = update.status or c.status
    remarks = c.remarks if update.remarks is None else update.remarks.strip()
    if (status, remarks, lawyer, advocate_id, hearing) == before:
        return
    notify = status != c.status or hearing != c.hearing_date
    c.status, c.remarks, c.assigned_lawyer, c.assigned_advocate_id, c.hearing_date = (
        status, remarks, lawyer, advocate_id, hearing
    )
    event = StatusEvent(status=status, remarks=remarks, hearing_date=hearing)
    if notify:
        event.wa_message = whatsapp_message(c)
        event.wa_link = whatsapp_link(c.phone_number, event.wa_message)
    c.events.append(event)
    db.commit()


@app.patch("/api/admin/challans/{challan_id}", dependencies=[Depends(require_admin)])
def update_challan(challan_id: int, update: ChallanUpdate, db: Session = Depends(get_db)):
    c = db.get(Challan, challan_id)
    if c is None:
        raise HTTPException(404, "Record not found.")
    apply_update(db, c, update)
    return admin_record(c)


@app.get("/api/admin/challans/{challan_id}/file", dependencies=[Depends(require_admin)])
def challan_file(challan_id: int, db: Session = Depends(get_db)):
    c = db.get(Challan, challan_id)
    if c is None:
        raise HTTPException(404, "Record not found.")
    path = UPLOAD_DIR / Path(c.file_path).name
    if not path.is_file():
        raise HTTPException(404, "Uploaded file is missing from the server.")
    return FileResponse(path, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


# ---------------------------------------------------------------- advocate portal
@app.get("/api/lawyers")
def lawyers(db: Session = Depends(get_db)):
    advs = db.scalars(select(Advocate).where(Advocate.verified == True).order_by(Advocate.name)).all()
    return [{"id": a.id, "name": a.name, "bar_council_id": a.bar_council_id} for a in advs]


def lawyer_record(c: Challan) -> dict:
    return {
        "id": c.id,
        "tracking_code": c.tracking_code,
        "vehicle_number": c.vehicle_number,
        "challan_number": c.challan_number,
        "original_amount": c.original_amount,
        "status": c.status,
        "remarks": c.remarks,
        "created_at": iso(c.created_at),
        "assigned_lawyer": c.assigned_lawyer,
        "assigned_advocate_id": c.assigned_advocate_id,
        "hearing_date": c.hearing_date,
        "file_url": f"/api/lawyer/challans/{c.id}/file",
        "file_type": Path(c.file_path).suffix.lstrip("."),
    }


def assigned_case(db: Session, challan_id: int, advocate: Advocate) -> Challan:
    c = db.get(Challan, challan_id)
    if c is None or c.assigned_advocate_id != advocate.id:
        raise HTTPException(404, "This case is not assigned to you.")
    return c


@app.get("/api/lawyer/challans")
def lawyer_challans(advocate: Advocate = Depends(require_advocate), db: Session = Depends(get_db)):
    query = select(Challan).where(Challan.assigned_advocate_id == advocate.id).order_by(Challan.id.desc())
    return [lawyer_record(c) for c in db.scalars(query)]


@app.patch("/api/lawyer/challans/{challan_id}")
def lawyer_update(challan_id: int, update: ChallanUpdate, advocate: Advocate = Depends(require_advocate), db: Session = Depends(get_db)):
    c = assigned_case(db, challan_id, advocate)
    if update.assigned_lawyer is not None or update.assigned_advocate_id is not None:
        raise HTTPException(403, "Only the admin can reassign a case.")
    if update.status and update.status != c.status and update.status not in ("LAWYER_ASSIGNED", "IN_COURT", "RESOLVED"):
        raise HTTPException(403, "Advocates cannot move a case back to intake stages.")
    apply_update(db, c, update)
    return lawyer_record(c)


@app.get("/api/lawyer/challans/{challan_id}/file")
def lawyer_file(challan_id: int, advocate: Advocate = Depends(require_advocate), db: Session = Depends(get_db)):
    assigned_case(db, challan_id, advocate)
    return challan_file(challan_id, db)


# ---------------------------------------------------------------- document reading (OCR)
def read_document_text(data: bytes, extension: str) -> tuple[str, str]:
    try:
        if extension == ".pdf":
            from pypdf import PdfReader
            pages = PdfReader(io.BytesIO(data)).pages
            found = "\n".join((pages[i].extract_text() or "") for i in range(min(len(pages), 3)))
            return found, "pypdf" if found.strip() else "none"
        import pytesseract
        from PIL import Image
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > 25_000_000:
            return "", "none"
        found = pytesseract.image_to_string(image.convert("L"), timeout=20)
        return found, "tesseract" if found.strip() else "none"
    except Exception:
        return "", "none"


def extract_fields(raw: str) -> dict:
    upper = raw.upper()
    fields = {}
    vehicle = re.search(r"\b([A-Z]{2}[ \-]?[0-9]{1,2}[ \-]?[A-Z]{1,3}[ \-]?[0-9]{4}|[0-9]{2}[ \-]?BH[ \-]?[0-9]{4}[ \-]?[A-Z]{1,2})\b", upper)
    if vehicle:
        fields["vehicle_number"] = re.sub(r"[ \-]", "", vehicle.group(1))
    else:
        loose = re.search(r"\b([A-Z]{2})[ \-]?([0-9OI]{2})[ \-]?([A-Z]{1,3})[ \-]?([0-9OI]{4})\b", upper)
        if loose and sum(ch.isdigit() for ch in loose.group(2) + loose.group(4)) >= 3:
            state, district, series, serial = loose.groups()
            digits = str.maketrans("OI", "01")
            fields["vehicle_number"] = state + district.translate(digits) + series + serial.translate(digits)
    for number in re.finditer(r"CHALL?AN[ \t]*(?:NUMBER|NO\b\.?|ID\b|#)[ \t]*[:\-#]?\s*([A-Z0-9][A-Z0-9/\-]{4,39})", upper):
        if any(ch.isdigit() for ch in number.group(1)):
            fields["challan_number"] = number.group(1).rstrip("-/")
            break
    money = r"[^0-9\n]{0,25}?([0-9][0-9,]*(?:\.[0-9]{1,2})?)(?![0-9/\-])"
    for label in (r"TOTAL (?:FINE|AMOUNT|PENALTY)", r"(?:FINE|PENALTY|COMPOUNDING) AMOUNT", r"\b(?:AMOUNT|FINE|PENALTY)\b", r"(?:₹|\bRS\b\.?|\bINR\b)"):
        found = re.search(label + money, upper)
        if found:
            value = float(found.group(1).replace(",", ""))
            if 1 <= value <= 200_000:
                fields["original_amount"] = value
                break
    return fields


@app.post("/api/ocr")
def ocr(challan_file: UploadFile = File(...)):
    data = challan_file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File is larger than 5 MB.")
    extension = detect_extension(data)
    if extension is None:
        raise bad("Upload a PDF, JPG, PNG or WEBP file.")
    raw, engine_name = read_document_text(data, extension)
    fields = extract_fields(raw)
    if not fields and OCR_DEMO:
        engine_name = "demo"
        fields = {"vehicle_number": "DL01AB1234", "challan_number": "DEMO-000001", "original_amount": 1000.0}
    return {"engine": engine_name, "fields": fields}


# ---------------------------------------------------------------- vakalatnama
def build_vakalatnama(c) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table

    blank = "______________________"

    def safe(value: str) -> str:
        try:
            value.encode("cp1252")
        except UnicodeEncodeError:
            return blank + " (write by hand)"
        return html.escape(value) if value else blank

    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    body.fontSize, body.leading = 10.5, 15
    name, vehicle, number = safe(c.user_name), safe(c.vehicle_number), safe(c.challan_number)
    advocate = safe(c.assigned_lawyer)
    story = [
        Paragraph("VAKALATNAMA / LETTER OF AUTHORITY (DRAFT)", styles["Title"]),
        Paragraph(f"Before the Court / Lok Adalat at: {blank}", body),
        Paragraph(f"Reference: {safe(c.tracking_code)}", body),
        Spacer(1, 10),
        Table(
            [["Applicant", Paragraph(name, body)], ["Vehicle number", vehicle], ["e-Challan number", Paragraph(number, body)],
             ["Advocate", Paragraph(advocate, body)], ["Advocate enrolment no.", blank]],
            colWidths=[150, 300], style=[("GRID", (0, 0), (-1, -1), 0.5, "#94A3B8"), ("VALIGN", (0, 0), (-1, -1), "TOP")],
        ),
        Spacer(1, 12),
        Paragraph(f"I, <b>{name}</b>, authorise the advocate named above to act, appear and plead for me in the matter of "
                  f"e-Challan <b>{number}</b> relating to vehicle <b>{vehicle}</b>, and to:", body),
    ]
    powers = [
        "file applications, replies and documents, and obtain copies;",
        "appear before the court or Lok Adalat and seek adjournments;",
        "discuss compounding or settlement, and conclude it only on terms I have approved;",
        "collect orders and receipts connected with this matter.",
    ]
    story += [Paragraph(f"{i}. {p}", body) for i, p in enumerate(powers, 1)]
    story += [
        Spacer(1, 8),
        Paragraph("<b>Declaration.</b> The details above are true to my knowledge. I will attend in person if the court "
                  "or Lok Adalat requires it, and I will pay any fine or compounding amount that is lawfully imposed.", body),
        Spacer(1, 40),
        Table([["Signature of applicant", "Accepted: signature of advocate"], ["Date:", "Date:"], ["Place:", "Place:"]],
              colWidths=[225, 225]),
        Spacer(1, 24),
        Paragraph("<i>Draft prepared from details submitted online. It has no effect until signed, accepted and filed. "
                  "Court formats, court fee and welfare stamps differ by state. The advocate must check it before filing.</i>", body),
    ]
    buffer = io.BytesIO()
    SimpleDocTemplate(buffer, pagesize=A4, title=f"Vakalatnama {c.tracking_code}").build(story)
    return buffer.getvalue()


@app.get("/api/vakalatnama/{tracking_code}")
def vakalatnama(tracking_code: str, payload: dict = Depends(get_current_payload), db: Session = Depends(get_db)):
    c = find_by_code(db, tracking_code)
    role = payload.get("role")
    sub = int(payload.get("sub", -1))
    allowed = (
        role == "admin"
        or (role == "citizen" and c.citizen_id == sub)
        or (role == "advocate" and c.assigned_advocate_id == sub)
    )
    if not allowed:
        raise HTTPException(status_code=403, detail="You do not have permission to access this Vakalatnama.")
    return Response(build_vakalatnama(c), media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="vakalatnama-{c.tracking_code}.pdf"', "Cache-Control": "no-store"})
