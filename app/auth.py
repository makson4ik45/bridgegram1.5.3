import os
import random
import re
import smtplib
from email.mime.text import MIMEText
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from pydantic import BaseModel, EmailStr

from .database import SessionLocal
from .models import User, AuthCode

router = APIRouter(prefix="/auth", tags=["auth"])


# ---------- DB ----------
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ---------- Utils ----------
USERNAME_REGEX = r"^@[a-zA-Z0-9_]{4,31}$"


def generate_code() -> str:
    return str(random.randint(100000, 999999))


def code_expires(minutes: int = 5) -> datetime:
    return datetime.utcnow() + timedelta(minutes=minutes)


def is_valid_username(username: str) -> bool:
    return re.match(USERNAME_REGEX, username) is not None


# ---------- EMAIL (Gmail SMTP 587) ----------
def send_email_code(to_email: str, code: str) -> None:
    smtp_email = os.getenv("SMTP_EMAIL")
    smtp_password = os.getenv("SMTP_PASSWORD")

    if not smtp_email or not smtp_password:
        raise RuntimeError("SMTP_EMAIL или SMTP_PASSWORD не заданы")

    msg = MIMEText(
        f"Ваш код для входа в Bridgegram: {code}\n\n"
        f"Код действует 5 минут.\n\n"
        f"Если это были не вы — просто проигнорируйте письмо."
    )
    msg["Subject"] = "Bridgegram — код входа"
    msg["From"] = smtp_email
    msg["To"] = to_email

    try:
        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(smtp_email, smtp_password)
        server.sendmail(smtp_email, to_email, msg.as_string())
        server.quit()
    except Exception as e:
        raise RuntimeError(f"Ошибка отправки письма: {e}")


# ---------- Schemas ----------
class SendCodeSchema(BaseModel):
    email: EmailStr


class LoginSchema(BaseModel):
    email: EmailStr
    code: str


class RegisterSchema(BaseModel):
    email: EmailStr
    username: str
    code: str


# ---------- Routes ----------
@router.post("/send-code")
def send_code(data: SendCodeSchema, db: Session = Depends(get_db)):
    email = data.email
    code = generate_code()

    db.query(AuthCode).filter(AuthCode.email == email).delete()

    db.add(AuthCode(
        email=email,
        code=code,
        expires_at=code_expires(5)
    ))
    db.commit()

    try:
        send_email_code(email, code)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

    return {"message": "Код отправлен на почту"}


@router.post("/login")
def login(data: LoginSchema, request: Request, db: Session = Depends(get_db)):
    record = db.query(AuthCode).filter(
        AuthCode.email == data.email,
        AuthCode.code == data.code,
        AuthCode.expires_at > datetime.utcnow()
    ).first()

    if not record:
        raise HTTPException(status_code=400, detail="Неверный или просроченный код")

    user = db.query(User).filter(User.email == data.email).first()

    if not user:
        return {"need_register": True}

    db.delete(record)
    db.commit()

    request.session["user_id"] = user.id

    return {"id": user.id, "username": user.username}


@router.post("/register")
def register(data: RegisterSchema, request: Request, db: Session = Depends(get_db)):
    if not is_valid_username(data.username):
        raise HTTPException(status_code=400, detail="Username должен начинаться с @ и быть 4–31 символ")

    if db.query(User).filter(User.username == data.username).first():
        raise HTTPException(status_code=400, detail="Username занят")

    if db.query(User).filter(User.email == data.email).first():
        raise HTTPException(status_code=400, detail="Аккаунт с таким email уже существует")

    record = db.query(AuthCode).filter(
        AuthCode.email == data.email,
        AuthCode.code == data.code,
        AuthCode.expires_at > datetime.utcnow()
    ).first()

    if not record:
        raise HTTPException(status_code=400, detail="Неверный или просроченный код")

    user = User(email=data.email, username=data.username)

    db.add(user)
    db.delete(record)
    db.commit()
    db.refresh(user)

    request.session["user_id"] = user.id

    return {"message": "Аккаунт создан", "username": user.username}


@router.get("/check-username")
def check_username(username: str, db: Session = Depends(get_db)):
    return {
        "available": db.query(User).filter(User.username == username).first() is None
    }
