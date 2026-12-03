"""NyayaChallan: Traffic Challan Settlement and Court Assistance (MVP).

Run:  uvicorn main:app --reload
"""
from datetime import date, datetime, timedelta, timezone
import html
import io
import math
import os
from pathlib import Path
import re
import secrets
import time
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from passlib.context import CryptContext
from pydantic import BaseModel, Field
from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, create_engine, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

# ---------------------------------------------------------------- configuration
BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'nyayachallan.db'}")
ADMIN_PIN = os.getenv("ADMIN_PIN", "1234")
LAWYERS = {
    i: {"id": i, "name": n, "pin": p}
    for i, n, p in (
        entry.split("|") for entry in os.getenv(
            "LAWYERS", "DEMO-ADV-01|Adv. Demo Sharma|2468;DEMO-ADV-02|Adv. Demo Khan|1357"
        ).split(";") if entry.strip()
    )
}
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

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# 1. User Database Model (Citizens & Advocates)
class UserDB(Base):
    __tablename__ = "users"

    id = mapped_column(Integer, primary_key=True, index=True)
    name = mapped_column(String(100))
    email = mapped_column(String(100), unique=True, index=True)
    password_hash = mapped_column(String(255))
    role = mapped_column(String(20), default="user")  # "user" or "advocate"
    bar_council_id = mapped_column(String(50), nullable=True)
    created_at = mapped_column(DateTime, default=utcnow)


# 2. Challan Database Model
class Challan(Base):
    __tablename__ = "challans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tracking_code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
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


def upgrade_database():
    Base.metadata.create_all(engine)


upgrade_database()


def get_db():
    with SessionLocal() as db:
        yield db


# ---------------------------------------------------------------- Frontend Routing
@app.get("/", include_in_schema=False)
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/login.html", include_in_schema=False)
def login_page():
    return FileResponse(BASE_DIR / "static" / "login.html")


# ---------------------------------------------------------------- Authentication APIs
class SignupRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: str
    password: str = Field(min_length=6)
    role: str = "user"
    bar_council_id: Optional[str] = None


class LoginRequest(BaseModel):
    email: str
    password: str


@app.post("/api/signup", status_code=201)
def signup(data: SignupRequest, db: Session = Depends(get_db)):
    existing = db.query(UserDB).filter(UserDB.email == data.email).first()
    if existing:
        raise HTTPException(status_code=400, detail="Email already registered!")

    hashed = pwd_context.hash(data.password)
    user = UserDB(
        name=data.name,
        email=data.email,
        password_hash=hashed,
        role=data.role,
        bar_council_id=data.bar_council_id if data.role == "advocate" else None
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"message": "Account created successfully!", "role": user.role}


@app.post("/api/login")
def login(data: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(UserDB).filter(UserDB.email == data.email).first()
    if not user or not pwd_context.verify(data.password, user.password_hash):
        raise HTTPException(status_code=400, detail="Invalid email or password!")

    return {
        "message": "Login successful!",
        "token": f"nyaya_secure_token_{user.id}",
        "role": user.role,
        "name": user.name
    }


# ---------------------------------------------------------------- Fees & Helpers
@app.get("/api/fees")
def fees():
    return {"slabs": [{"up_to": limit, "fee": fee} for limit, fee in FEE_SLABS]}


def calculate_fee(amount: float) -> float:
    for limit, fee in FEE_SLABS:
        if limit is None or amount <= limit:
            return float(fee)
    raise ValueError("FEE_SLABS must end with an open slab")


def clean_name(value: str) -> str:
    value = " ".join(value.split())
    if not 2 <= len(value) <= 100:
        raise HTTPException(400, "Enter your full name (2 to 100 characters).")
    return value


def clean_phone(value: str) -> str:
    digits = re.sub(r"[\s\-()]", "", value)
    digits = re.sub(r"^(\+91|91(?=\d{10}$)|0(?=\d{10}$))", "", digits)
    if not re.fullmatch(r"[6-9][0-9]{9}", digits):
        raise HTTPException(400, "Enter a valid 10-digit Indian mobile number.")
    return digits


def clean_vehicle(value: str) -> str:
    plate = re.sub(r"[\s\-]", "", value).upper()
    regular = r"[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{4}"
    bharat_series = r"[0-9]{2}BH[0-9]{4}[A-Z]{1,2}"
    if not re.fullmatch(f"{regular}|{bharat_series}", plate):
        raise HTTPException(400, "Enter a valid vehicle number, for example DL01AB1234.")
    return plate


def clean_challan_no(value: str) -> str:
    number = value.strip().upper()
    if not re.fullmatch(r"[A-Z0-9/\-]{5,40}", number):
        raise HTTPException(400, "Challan number should be 5 to 40 letters, digits, '/' or '-'.")
    return number


def clean_utr(value: str) -> str:
    utr = re.sub(r"\s", "", value)
    if not re.fullmatch(r"[0-9]{12}", utr):
        raise HTTPException(400, "UPI UTR is the 12-digit reference number shown in your payment app.")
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


def iso(dt: datetime) -> str:
    return dt.replace(tzinfo=timezone.utc).isoformat()


def ist_text(dt: datetime) -> str:
    return dt.replace(tzinfo=timezone.utc).astimezone(IST).strftime("%d %b %Y, %I:%M %p IST")


def find_by_code(db: Session, tracking_code: str) -> Challan:
    code = tracking_code.strip().upper()
    challan = db.scalar(select(Challan).where(Challan.tracking_code == code))
    if challan is None:
        raise HTTPException(404, "No case found for this tracking code.")
    return challan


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
        lines.append(f"Hearing date: {c.hearing_date}")
    if c.remarks:
        lines.append(f"Remarks: {c.remarks}")
    return "\n".join(lines)


def whatsapp_link(phone: str, message: str) -> str:
    return f"https://wa.me/91{phone}?text={quote(message)}"


# ---------------------------------------------------------------- Challan Submission & Tracking
@app.post("/api/submit", status_code=201)
def submit(
    name: str = Form(...),
    phone: str = Form(...),
    vehicle_no: str = Form(...),
    challan_no: str = Form(...),
    original_amount: float = Form(...),
    utr_number: str = Form(...),
    challan_file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    name = clean_name(name)
    phone = clean_phone(phone)
    vehicle_no = clean_vehicle(vehicle_no)
    challan_no = clean_challan_no(challan_no)
    utr_number = clean_utr(utr_number)
    
    if db.scalar(select(Challan.id).where(Challan.utr_number == utr_number)):
        raise HTTPException(409, "This UTR number has already been used.")
    if db.scalar(select(Challan.id).where(Challan.challan_number == challan_no)):
        raise HTTPException(409, "This challan has already been submitted.")

    data = challan_file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File is larger than 5 MB.")
    extension = detect_extension(data)
    if extension is None:
        raise HTTPException(400, "Upload a valid PDF, JPG, PNG or WEBP file.")

    stored_name = f"{uuid.uuid4().hex}{extension}" if 'uuid' in globals() else f"{int(time.time())}{extension}"
    # fallback import uuid if needed
    import uuid
    stored_name = f"{uuid.uuid4().hex}{extension}"
    destination = UPLOAD_DIR / stored_name
    destination.write_bytes(data)

    fee = calculate_fee(original_amount)
    try:
        challan = Challan(
            tracking_code=f"TMP-{uuid.uuid4().hex}",
            user_name=name,
            phone_number=phone,
            vehicle_number=vehicle_no,
            challan_number=challan_no,
            original_amount=round(original_amount, 2),
            service_fee=fee,
            file_path=f"uploads/{stored_name}",
            utr_number=utr_number,
            status="SUBMITTED",
        )
        db.add(challan)
        db.flush()
        challan.tracking_code = f"CHL-{1000 + challan.id}"
        challan.events.append(StatusEvent(status="SUBMITTED", remarks="Application received."))
        db.commit()
    except Exception:
        db.rollback()
        destination.unlink(missing_ok=True)
        raise

    return {"tracking_code": challan.tracking_code, "service_fee": fee, "status": challan.status}


@app.get("/api/track/{tracking_code}")
def track(tracking_code: str, db: Session = Depends(get_db)):
    c = find_by_code(db, tracking_code)
    current = STATUSES.index(c.status)
    reached = {event.status: iso(event.created_at) for event in c.events}

    return {
        "tracking_code": c.tracking_code,
        "user_name": c.user_name,
        "phone_number": c.phone_number,
        "vehicle_number": c.vehicle_number,
        "original_amount": c.original_amount,
        "service_fee": c.service_fee,
        "status": c.status,
        "status_label": STATUS_LABELS[c.status],
        "remarks": c.remarks,
        "assigned_lawyer": c.assigned_lawyer,
        "hearing_date": c.hearing_date,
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
    }