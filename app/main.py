import io, logging, os
from datetime import timedelta
from fastapi import Depends, FastAPI, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from PIL import Image, ImageOps
from pymongo.errors import DuplicateKeyError
from .core import aware, create_user, current_user, db, login, new_id, now, require
from .evaluation import check_marks, submit_attempt
from .schemas import Assessment, Login, Override, Student
from . import storage

log = logging.getLogger("api")
app = FastAPI(title="Flowchart assessments")
default_frontend_origins = [
    "http://localhost:5173",
    "https://flowchart-frontend.vercel.app",
    "https://flowchart-frontend-git-main-ashwinis-projects-6bc9cd01.vercel.app",
]
frontend_origins = [
    origin
    for origin in dict.fromkeys(
        origin.strip().rstrip("/")
        for origin in (
            default_frontend_origins
            + os.getenv("FRONTEND_ORIGINS", "").split(",")
        )
        if origin.strip()
    )
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=frontend_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
admin, student = require("admin"), require("student")

def get(col, query):
    doc = db[col].find_one(query)
    if not doc:
        raise HTTPException(404, "Not found")
    return doc

def save_image(upload: UploadFile, owner):
    raw = upload.file.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "Image must be 8 MB or smaller")
    try:
        img = Image.open(io.BytesIO(raw))
        if img.format not in ("JPEG", "PNG", "WEBP"):
            raise ValueError
        img = ImageOps.exif_transpose(img).convert("RGB")
    except Exception:
        raise HTTPException(415, "Upload a JPEG, PNG or WebP image")
    img.thumbnail((2048, 2048))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88)   # re-encoding strips metadata
    fid = new_id()
    storage.save(db, fid, owner, out.getvalue())
    return fid

@app.post("/api/auth/login")
def do_login(body: Login, request: Request):
    return login(body.email, body.password, request.client.host)

@app.post("/api/auth/register", status_code=201)
def register_student(body: Student, request: Request):
    try:
        create_user(body.email, body.name, body.password)
    except DuplicateKeyError:
        raise HTTPException(409, "Email already exists")
    return login(body.email, body.password, request.client.host)

@app.get("/api/files/{fid}")
def file(fid: str, user=Depends(current_user)):
    f = get("files", {"_id": fid})
    if user["role"] != "admin" and f["owner"] != user["_id"]:
        raise HTTPException(404, "Not found")
    if f.get("public_id"):
        url = storage.delivery_url(db, fid)
        return RedirectResponse(url, status_code=307)
    return Response(storage.download(db, fid), media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})

@app.get("/api/admin/assessments")
def assessments(_=Depends(admin)):
    return list(db.assessments.find({"status": {"$ne": "archived"}}))

def doc_from(body, old=None):
    d = body.model_dump()
    refs = {q["id"]: q.get("reference_id") for q in (old or {}).get("questions", [])}
    for q in d["questions"]:
        q["reference_id"] = refs.get(q["id"])
    return d

def editable(aid):
    a = get("assessments", {"_id": aid})
    if db.attempts.find_one({"assessment_id": aid}):
        raise HTTPException(409, "Students have started this assessment, so it can't be edited")
    return a

@app.post("/api/admin/assessments", status_code=201)
def create(body: Assessment, _=Depends(admin)):
    d = {**doc_from(body), "_id": new_id(), "status": "draft"}
    db.assessments.insert_one(d)
    return d

@app.put("/api/admin/assessments/{aid}")
def edit(aid: str, body: Assessment, _=Depends(admin)):
    db.assessments.update_one({"_id": aid}, {"$set": doc_from(body, editable(aid))})
    return {"ok": True}

@app.post("/api/admin/assessments/{aid}/publish")
def publish(aid: str, _=Depends(admin)):
    if aware(get("assessments", {"_id": aid})["deadline"]) <= now():
        raise HTTPException(422, "Deadline must be in the future")
    db.assessments.update_one({"_id": aid}, {"$set": {"status": "published"}})
    return {"ok": True}

@app.delete("/api/admin/assessments/{aid}")
def delete(aid: str, _=Depends(admin)):
    if db.attempts.find_one({"assessment_id": aid}):
        db.assessments.update_one({"_id": aid}, {"$set": {"status": "archived"}})
    else:
        db.assessments.delete_one({"_id": aid})
    return {"ok": True}

@app.put("/api/admin/assessments/{aid}/questions/{qid}/reference")
def reference(aid: str, qid: str, image: UploadFile, user=Depends(admin)):
    a = editable(aid)
    q = next((q for q in a["questions"] if q["id"] == qid), None)
    if not q:
        raise HTTPException(404, "Save the question first")
    q["reference_id"] = save_image(image, user["_id"])
    db.assessments.update_one({"_id": aid}, {"$set": {"questions": a["questions"]}})
    return {"ok": True}

def view(at, staff=False):
    answers = list(db.answers.find({"attempt_id": at["_id"]}).sort("order", 1))
    total, statuses, out = 0, [], []
    for a in answers:
        ov, res = a.get("override"), a.get("result")
        final = ov or (res if a["status"] == "evaluated" else None)
        score = sum(c["marks"] for c in final["criteria"]) if final else None
        total += score or 0
        status = "evaluated" if ov else a["status"]
        statuses.append(status)
        q = a["question"]
        item = {"id": a["_id"], "question_id": q["id"], "text": q["text"], "max_marks": q["max_marks"],
                "images": a["images"], "status": status}
        if at.get("submitted_at"):
            item.update(score=score, rubric=q["criteria"], criteria=(final or {}).get("criteria", []),
                        suggestions=(res or {}).get("suggestions", []), feedback=(ov or {}).get("feedback", ""),
                        review_reason=(res or {}).get("review_reason", "") if not ov else "")
        if staff:
            item["ai_result"] = res
        out.append(item)
    if not at.get("submitted_at"):
        status = "in_progress"
    elif {"queued", "processing"} & set(statuses):
        status = "evaluating"
    elif {"pending_review", "failed"} & set(statuses):
        status = "pending_review"
    else:
        status = "evaluated"
    return {"id": at["_id"], "status": status, "total": total, "expires_at": aware(at["expires_at"]),
            "max_total": sum(a["question"]["max_marks"] for a in answers), "answers": out}

@app.get("/api/admin/submissions")
def submissions(_=Depends(admin)):
    rows = []
    for at in db.attempts.find({"submitted_at": {"$ne": None}}):
        v = view(at, True)
        v["student"] = get("users", {"_id": at["student_id"]})["name"]
        v["title"] = (db.assessments.find_one({"_id": at["assessment_id"]}) or {}).get("title", "")
        rows.append(v)
    return rows

def submitted_answer(answer_id):
    a = get("answers", {"_id": answer_id})
    if not get("attempts", {"_id": a["attempt_id"]}).get("submitted_at"):
        raise HTTPException(409, "Not submitted yet")
    return a

@app.put("/api/admin/answers/{answer_id}/override")
def override(answer_id: str, body: Override, user=Depends(admin)):
    a = submitted_answer(answer_id)
    try:
        check_marks(body.criteria, a["question"]["criteria"])
    except ValueError as e:
        raise HTTPException(422, str(e))
    db.answers.update_one({"_id": answer_id}, {"$set": {"override": {**body.model_dump(), "by": user["_id"], "at": now()}}})
    log.info("Override answer=%s admin=%s marks=%s", answer_id, user["_id"], body.model_dump())
    return {"ok": True}

@app.post("/api/admin/answers/{answer_id}/re-evaluate")
def reevaluate(answer_id: str, _=Depends(admin)):
    if not submitted_answer(answer_id)["images"]:
        raise HTTPException(409, "No images to evaluate")
    db.answers.update_one({"_id": answer_id}, {"$set": {"status": "queued", "run_after": 0, "tries": 0},
                                               "$unset": {"override": ""}})
    return {"ok": True}

def assigned(a, user):
    return not a["student_emails"] or user["email"] in a["student_emails"]

@app.get("/api/student/assessments")
def mine(user=Depends(student)):
    out = []
    for a in db.assessments.find({"status": "published"}):
        if assigned(a, user):
            at = db.attempts.find_one({"assessment_id": a["_id"], "student_id": user["_id"]})
            out.append({"id": a["_id"], "title": a["title"], "time_limit_min": a["time_limit_min"],
                        "deadline": aware(a["deadline"]), "attempt_id": at and at["_id"]})
    return out

@app.post("/api/student/assessments/{aid}/start")
def start(aid: str, user=Depends(student)):
    a = get("assessments", {"_id": aid, "status": "published"})
    if not assigned(a, user):
        raise HTTPException(404, "Not found")
    key = f"{aid}:{user['_id']}"   # one attempt per student
    if not db.attempts.find_one({"_id": key}):
        if now() >= aware(a["deadline"]):
            raise HTTPException(409, "The deadline has passed")
        try:
            db.attempts.insert_one({"_id": key, "assessment_id": aid, "student_id": user["_id"], "submitted_at": None,
                "expires_at": min(now() + timedelta(minutes=a["time_limit_min"]), aware(a["deadline"]))})
            db.answers.insert_many([{"_id": new_id(), "attempt_id": key, "order": i, "question": q,
                                     "images": {}, "status": "draft"} for i, q in enumerate(a["questions"])])
        except DuplicateKeyError:
            pass
    return {"attempt_id": key}

def own(attempt_id, user):
    return get("attempts", {"_id": attempt_id, "student_id": user["_id"]})

def open_attempt(attempt_id, user):
    at = own(attempt_id, user)
    if at.get("submitted_at") or now() >= aware(at["expires_at"]):
        raise HTTPException(409, "This attempt is closed")
    return at

@app.get("/api/student/attempts/{attempt_id}")
def attempt(attempt_id: str, user=Depends(student)):
    return view(own(attempt_id, user))

@app.put("/api/student/attempts/{attempt_id}/questions/{qid}/images/{pos}")
def upload(attempt_id: str, qid: str, pos: int, image: UploadFile, user=Depends(student)):
    open_attempt(attempt_id, user)
    if pos not in (1, 2):
        raise HTTPException(422, "Only two images per question")
    a = get("answers", {"attempt_id": attempt_id, "question.id": qid})
    fid = save_image(image, user["_id"])
    db.answers.update_one({"_id": a["_id"]}, {"$set": {f"images.{pos}": fid}})
    if str(pos) in a["images"]:
        storage.delete(db, a["images"][str(pos)])
    return {"file_id": fid}

@app.post("/api/student/attempts/{attempt_id}/submit")
def submit(attempt_id: str, user=Depends(student)):
    open_attempt(attempt_id, user)
    submit_attempt(attempt_id)
    return {"ok": True}
