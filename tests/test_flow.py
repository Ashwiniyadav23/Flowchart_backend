import io, os
from datetime import datetime, timedelta, timezone
os.environ["JWT_SECRET"] = "test-secret-" * 4
import mongomock, pytest
from fastapi.testclient import TestClient
from PIL import Image
from app import core, evaluation, main, storage

Q = {"id": "q1", "text": "Even or odd", "max_marks": 5,
     "criteria": [{"id": "c1", "title": "Logic", "marks": 5}]}
A = {"title": "T", "time_limit_min": 30, "deadline": "2099-01-01T00:00:00Z", "questions": [Q]}

@pytest.fixture
def client(monkeypatch):
    fake = mongomock.MongoClient(tz_aware=True).db
    for m in (core, evaluation, main):
        monkeypatch.setattr(m, "db", fake)
    monkeypatch.setenv("CLOUDINARY_ENABLED", "false")
    core.create_user("a@x.com", "Admin", "password123", "admin")
    core.create_user("s@x.com", "Stu", "password123")
    return TestClient(main.app)

def auth(c, email):
    t = c.post("/api/auth/login", json={"email": email, "password": "password123"}).json()["token"]
    return {"Authorization": f"Bearer {t}"}

def test_cors_allows_configured_frontend_origin(client):
    origins = [
        origin.strip().rstrip("/")
        for origin in os.getenv("FRONTEND_ORIGINS", "http://localhost:5173").split(",")
        if origin.strip()
    ]
    origin = origins[0]
    response = client.options(
        "/api/auth/login",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 200
    expected_origin = "*" if "*" in origins else origin
    assert response.headers["access-control-allow-origin"] == expected_origin

def test_rubric_must_add_up(client):
    bad = {**A, "questions": [{**Q, "max_marks": 9}]}
    assert client.post("/api/admin/assessments", json=bad, headers=auth(client, "a@x.com")).status_code == 422

def test_student_cannot_use_admin_api(client):
    assert client.get("/api/admin/assessments", headers=auth(client, "s@x.com")).status_code == 403

def test_expired_attempt_cannot_be_submitted(client):
    a, s = auth(client, "a@x.com"), auth(client, "s@x.com")
    aid = client.post("/api/admin/assessments", json=A, headers=a).json()["_id"]
    client.post(f"/api/admin/assessments/{aid}/publish", headers=a)
    at = client.post(f"/api/student/assessments/{aid}/start", headers=s).json()["attempt_id"]
    core.db.attempts.update_one(
        {"_id": at},
        {"$set": {"expires_at": datetime.now(timezone.utc) - timedelta(seconds=1)}},
    )
    response = client.post(f"/api/student/attempts/{at}/submit", headers=s)
    assert response.status_code == 409
    assert core.db.attempts.find_one({"_id": at})["submitted_at"] is None

def test_student_can_register_and_sign_in(client):
    response = client.post("/api/auth/register", json={
        "name": "New Student", "email": "new@x.com", "password": "password123"
    })
    assert response.status_code == 201
    assert response.json()["role"] == "student"
    assert response.json()["name"] == "New Student"
    assert client.post("/api/auth/register", json={
        "name": "Duplicate", "email": "new@x.com", "password": "password123"
    }).status_code == 409

def test_cloudinary_failure_returns_service_unavailable(client, monkeypatch):
    monkeypatch.setenv("CLOUDINARY_ENABLED", "true")
    def reject_upload(*args, **kwargs):
        raise storage.cloudinary.exceptions.AuthorizationRequired("cloud_name is disabled")
    monkeypatch.setattr(storage.cloudinary.uploader, "upload", reject_upload)
    a, s = auth(client, "a@x.com"), auth(client, "s@x.com")
    aid = client.post("/api/admin/assessments", json=A, headers=a).json()["_id"]
    client.post(f"/api/admin/assessments/{aid}/publish", headers=a)
    at = client.post(f"/api/student/assessments/{aid}/start", headers=s).json()["attempt_id"]
    png = io.BytesIO(); Image.new("RGB", (20, 20), "white").save(png, "PNG")
    response = client.put(
        f"/api/student/attempts/{at}/questions/q1/images/1",
        files={"image": ("a.png", png.getvalue())},
        headers=s,
    )
    assert response.status_code == 503
    assert "Cloudinary storage is unavailable" in response.json()["detail"]

@pytest.mark.parametrize("unclear,status,total", [(False, "evaluated", 4), (True, "pending_review", 0)])
def test_full_flow(client, unclear, status, total):
    a, s = auth(client, "a@x.com"), auth(client, "s@x.com")
    aid = client.post("/api/admin/assessments", json=A, headers=a).json()["_id"]
    client.post(f"/api/admin/assessments/{aid}/publish", headers=a)
    at = client.post(f"/api/student/assessments/{aid}/start", headers=s).json()["attempt_id"]
    png = io.BytesIO(); Image.new("RGB", (20, 20), "white").save(png, "PNG")
    base = f"/api/student/attempts/{at}"
    assert client.put(f"{base}/questions/q1/images/1", files={"image": ("a.png", png.getvalue())}, headers=s).status_code == 200
    client.post(f"{base}/submit", headers=s)
    marks = [] if unclear else [{"id": "c1", "marks": 4, "reason": "ok"}]
    assert evaluation.process_one(lambda q, i: {"unclear": unclear, "criteria": marks})
    r = client.get(base, headers=s).json()
    assert (r["status"], r["total"]) == (status, total)
    ov = {"criteria": [{"id": "c1", "marks": 3, "reason": "checked"}]}
    client.put(f"/api/admin/answers/{r['answers'][0]['id']}/override", json=ov, headers=a)
    assert client.get(base, headers=s).json()["total"] == 3
