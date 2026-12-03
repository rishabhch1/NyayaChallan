"""Migrate legacy `user_accounts` and `users` rows into `citizens` and `advocates` tables,
and backfill `challans.citizen_id` and `challans.assigned_advocate_id`.

Usage:
    python migrate.py
"""
import re
from sqlalchemy import inspect, select, text
from passlib.context import CryptContext

from main import Advocate, Challan, Citizen, SessionLocal, engine, upgrade_database

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def normalize_phone(value: str) -> str:
    digits = re.sub(r"[\s\-()]", "", value or "")
    digits = re.sub(r"^(\+91|91(?=\d{10}$)|0(?=\d{10}$))", "", digits)
    return digits


def run_migration():
    upgrade_database()
    insp = inspect(engine)
    tables = set(insp.get_table_names())

    migrated_citizens = 0
    migrated_advocates = 0
    linked_challans = 0

    with SessionLocal() as db:
        # 1. Migrate legacy `user_accounts` (email/password modal accounts)
        if "user_accounts" in tables:
            rows = db.execute(
                text("SELECT id, name, email, password_hash, role, bar_council_id FROM user_accounts")
            ).fetchall()
            for row in rows:
                _, name, email, pw_hash, role, bar_id = row
                email = (email or "").strip().lower()
                if not email:
                    continue
                if role == "advocate":
                    if not db.scalar(select(Advocate.id).where(Advocate.email == email)):
                        db.add(Advocate(
                            name=(name or "Advocate").strip(),
                            email=email,
                            password_hash=pw_hash,
                            bar_council_id=(bar_id or "LEGACY-PENDING").strip().upper(),
                            verified=False,
                        ))
                        migrated_advocates += 1
                else:
                    if not db.scalar(select(Citizen.id).where(Citizen.email == email)):
                        placeholder_mobile = f"000000{row[0]:04d}"[-10:]
                        while db.scalar(select(Citizen.id).where(Citizen.mobile == placeholder_mobile)):
                            placeholder_mobile = f"000001{row[0]:04d}"[-10:]
                        db.add(Citizen(
                            name=(name or "Citizen").strip(),
                            mobile=placeholder_mobile,
                            email=email,
                            password_hash=pw_hash,
                        ))
                        migrated_citizens += 1
            db.commit()

        # 2. Migrate legacy `users` (mobile/PIN dashboard accounts) -> hash PIN with bcrypt
        if "users" in tables:
            rows = db.execute(
                text("SELECT id, name, phone_number, pin, created_at FROM users")
            ).fetchall()
            for row in rows:
                uid, name, phone, pin, created_at = row
                mobile = normalize_phone(phone)
                if not mobile:
                    continue
                if not db.scalar(select(Citizen.id).where(Citizen.mobile == mobile)):
                    legacy_email = f"{mobile}@migrated.nyayachallan.local"
                    db.add(Citizen(
                        name=(name or "Citizen").strip(),
                        mobile=mobile,
                        email=legacy_email,
                        password_hash=pwd_context.hash(str(pin or "0000")),
                    ))
                    migrated_citizens += 1
            db.commit()

        # 3. Backfill `challans.citizen_id` and `challans.assigned_advocate_id`
        challans = db.scalars(select(Challan)).all()
        for c in challans:
            changed = False
            if c.citizen_id is None and c.phone_number:
                citizen = db.scalar(select(Citizen).where(Citizen.mobile == normalize_phone(c.phone_number)))
                if citizen:
                    c.citizen_id = citizen.id
                    changed = True
            if c.assigned_advocate_id is None and c.assigned_lawyer:
                adv = db.scalar(select(Advocate).where(Advocate.name == c.assigned_lawyer))
                if adv:
                    c.assigned_advocate_id = adv.id
                    changed = True
            if changed:
                linked_challans += 1
        db.commit()

    print(
        f"Migration complete: {migrated_citizens} citizens, "
        f"{migrated_advocates} advocates migrated; {linked_challans} challans linked."
    )


if __name__ == "__main__":
    run_migration()
