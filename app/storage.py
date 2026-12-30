import os
import logging

import cloudinary
import cloudinary.uploader
import cloudinary.utils
from fastapi import HTTPException

log = logging.getLogger("storage")


def enabled():
    return os.getenv("CLOUDINARY_ENABLED", "false").lower() in ("1", "true", "yes")


def configure():
    cloudinary.config(
        cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
        api_key=os.getenv("CLOUDINARY_API_KEY"),
        api_secret=os.getenv("CLOUDINARY_API_SECRET"),
        secure=True,
    )


def save(db, fid, owner, data):
    if not enabled():
        db.files.insert_one({"_id": fid, "owner": owner, "data": data})
        return

    configure()
    try:
        result = cloudinary.uploader.upload(
            data,
            public_id=fid,
            folder="flowchart-submissions",
            resource_type="image",
            overwrite=False,
            invalidate=True,
        )
    except cloudinary.exceptions.Error as exc:
        log.exception("Cloudinary image upload failed")
        raise HTTPException(
            503,
            "Cloudinary storage is unavailable. Check that the account is active and try again.",
        ) from exc
    db.files.insert_one({
        "_id": fid,
        "owner": owner,
        "public_id": result["public_id"],
        "secure_url": result["secure_url"],
    })


def delete(db, fid):
    record = db.files.find_one({"_id": fid})
    if not record:
        return
    if record.get("public_id"):
        configure()
        cloudinary.uploader.destroy(record["public_id"], invalidate=True, resource_type="image")
    db.files.delete_one({"_id": fid})


def download(db, fid):
    record = db.files.find_one({"_id": fid})
    if not record:
        raise LookupError("Stored image not found")
    if record.get("data") is not None:
        return bytes(record["data"])

    configure()
    url, _ = cloudinary.utils.cloudinary_url(
        record["public_id"],
        format="jpg",
        resource_type="image",
        type="upload",
        secure=True,
        sign_url=True,
    )
    import httpx
    response = httpx.get(url, timeout=30)
    response.raise_for_status()
    return response.content


def delivery_url(db, fid):
    record = db.files.find_one({"_id": fid})
    if not record or not record.get("public_id"):
        return None
    configure()
    url, _ = cloudinary.utils.cloudinary_url(
        record["public_id"],
        format="jpg",
        resource_type="image",
        type="upload",
        secure=True,
        sign_url=True,
    )
    return url
