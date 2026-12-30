import logging, os, time, uuid
from datetime import datetime, timedelta, timezone
import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error
from dotenv import load_dotenv
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer
from pymongo import MongoClient

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
SECRET = os.environ["JWT_SECRET"]
if len(SECRET) < 32:
    raise RuntimeError("JWT_SECRET must be at least 32 characters")
db = MongoClient(os.getenv("MONGO_URL", "mongodb://localhost:27017"), tz_aware=True)[os.getenv("DB_NAME", "flowcharts")]
ph = PasswordHasher()
bearer = HTTPBearer()

def now():
    return datetime.now(timezone.utc)

def aware(d):
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

def new_id():
    return uuid.uuid4().hex

def create_user(email, name, password, role="student"):
    email = email.lower()
    if db.users.find_one({"email": email}):
        raise HTTPException(409, "Email already exists")
    db.users.insert_one({"_id": new_id(), "email": email, "name": name, "role": role, "password_hash": ph.hash(password)})

_tries = {}

def login(email, password, ip):
    key = (ip, email.lower())
    recent = [t for t in _tries.get(key, []) if time.time() - t < 300]
    if len(recent) >= 5:
        raise HTTPException(429, "Too many attempts. Try again in 5 minutes.")
    user = db.users.find_one({"email": key[1]})
    try:
        ph.verify(user["password_hash"] if user else ph.hash("x"), password)
        assert user
    except (Argon2Error, AssertionError):
        _tries[key] = recent + [time.time()]
        raise HTTPException(401, "Wrong email or password")
    _tries.pop(key, None)
    token = jwt.encode({"sub": user["_id"], "exp": now() + timedelta(hours=4)}, SECRET, algorithm="HS256")
    return {"token": token, "role": user["role"], "name": user["name"]}

def current_user(cred=Depends(bearer)):
    try:
        uid = jwt.decode(cred.credentials, SECRET, algorithms=["HS256"])["sub"]
    except jwt.PyJWTError:
        raise HTTPException(401, "Please sign in again")
    user = db.users.find_one({"_id": uid})
    if not user:
        raise HTTPException(401, "Please sign in again")
    return user

def require(role):
    def check(user=Depends(current_user)):
        if user["role"] != role:
            raise HTTPException(403, "Not allowed")
        return user
    return check
