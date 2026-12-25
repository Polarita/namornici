"""Private voyage documents, scoped to an authorized vessel and storage namespace."""
import os
import shutil
import stat
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from uuid import uuid4
from typing import Optional
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.access import require_logbook, require_vessel, accessible_vessel_ids
from app.config import settings
from app.services.ai_rate_limit import check_ai_rate_limit
from app.database import get_db
from app.models import VoyageDocument, Logbook, Vessel
from app.api.v1.auth import get_current_user
from app.services.document_ai import process_voyage_document_ai

router = APIRouter()
# Keep module-level UPLOAD_DIR so tests can monkeypatch it directly.
UPLOAD_DIR = os.path.join(os.getcwd(), "uploads", "voyages")
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_EXTRACT_BYTES = 100 * 1024 * 1024
MAX_EXTRACT_FILES = 1000


class PathRequest(BaseModel):
    logbook_id: Optional[str] = None
    vessel_id: Optional[str] = None
    file_path: str
    title: Optional[str] = None


class UrlRequest(BaseModel):
    logbook_id: Optional[str] = None
    vessel_id: Optional[str] = None
    url: str
    title: Optional[str] = None


class VoyageDocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    logbook_id: Optional[str] = None
    vessel_id: Optional[str] = None
    doc_type: str
    title: str
    file_path: Optional[str] = None
    url: Optional[str] = None
    file_size: Optional[int] = None
    file_type: Optional[str] = None
    ai_status: str = "pending"
    ai_summary: Optional[str] = None
    created_at: Optional[datetime] = None


def resolve_scope(db, user, logbook_id=None, vessel_id=None):
    logbook = require_logbook(db, logbook_id, user) if logbook_id else None
    if vessel_id:
        vessel = require_vessel(db, vessel_id, user)
        if logbook and logbook.vessel_id != vessel.id:
            raise HTTPException(403, "Document vessel/logbook mismatch")
    elif logbook:
        vessel = require_vessel(db, logbook.vessel_id, user)
    else:
        vessel = db.query(Vessel).filter(Vessel.owner_id == str(user.id)).first()
        if not vessel:
            raise HTTPException(400, "An authorized vessel or logbook is required")
    if not logbook:
        logbook = (
            db.query(Logbook)
            .filter_by(vessel_id=vessel.id, status="active")
            .order_by(Logbook.created_at.desc())
            .first()
        )
    return vessel.id, logbook.id if logbook else None


def scope_root(vessel_id, logbook_id):
    return Path(UPLOAD_DIR).resolve() / str(logbook_id or vessel_id)


def confined_path(root, path):
    root = root.resolve()
    candidate = Path(path).resolve()
    if candidate != root and root not in candidate.parents:
        raise HTTPException(400, "Path is outside the document storage namespace")
    return candidate


def require_document(db, doc_id, user):
    doc = db.get(VoyageDocument, str(doc_id))
    if not doc:
        raise HTTPException(404, "Document not found")
    if doc.logbook_id:
        logbook = require_logbook(db, doc.logbook_id, user)
        if doc.vessel_id and logbook.vessel_id != doc.vessel_id:
            raise HTTPException(403, "Document vessel/logbook mismatch")
    elif doc.vessel_id:
        require_vessel(db, doc.vessel_id, user)
    else:
        raise HTTPException(403, "Document has no authorized owner")
    return doc


def relative_upload_name(name):
    name = name or ""
    path = PurePosixPath(name.replace("\\", "/"))
    if (
        not path.parts
        or path.is_absolute()
        or any(part in ("..", ".") or part.startswith(".") or ":" in part for part in path.parts)
        or path.name.lower() in ("thumbs.db", "desktop.ini")
    ):
        raise HTTPException(400, "Invalid upload path")
    return path


def safe_extract(archive, destination):
    """Stream-extract ZIP entries while enforcing real decompressed byte and file caps."""
    destination = Path(destination).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    total_written = 0
    try:
        with zipfile.ZipFile(archive) as z:
            entries = z.infolist()
            if len(entries) > MAX_EXTRACT_FILES:
                raise HTTPException(413, "Archive has too many entries")
            if sum(i.file_size for i in entries) > MAX_EXTRACT_BYTES:
                raise HTTPException(413, "Archive is too large")
            for item in entries:
                if item.is_dir():
                    name = relative_upload_name(item.filename.rstrip("/"))
                    target_dir = confined_path(destination, destination / str(name))
                    target_dir.mkdir(parents=True, exist_ok=True)
                    continue
                name = relative_upload_name(item.filename)
                if stat.S_ISLNK(item.external_attr >> 16):
                    raise HTTPException(400, "Archive symlinks are not allowed")
                out_path = confined_path(destination, destination / str(name))
                out_path.parent.mkdir(parents=True, exist_ok=True)
                with z.open(item) as src, out_path.open("xb") as dst:
                    while chunk := src.read(65536):
                        total_written += len(chunk)
                        if total_written > MAX_EXTRACT_BYTES:
                            raise HTTPException(413, "Archive exceeds maximum extracted size")
                        dst.write(chunk)
    except zipfile.BadZipFile:
        raise HTTPException(400, "Invalid ZIP archive")


def remove_document_file(db: Session, doc: VoyageDocument):
    """Safely remove a document's file/directory inside its namespace if unshared."""
    if not doc.file_path:
        return
    shared = (
        db.query(VoyageDocument.id)
        .filter(VoyageDocument.file_path == doc.file_path, VoyageDocument.id != doc.id)
        .first()
    )
    if shared is not None:
        return
    root = scope_root(doc.vessel_id, doc.logbook_id)
    try:
        path = confined_path(root, doc.file_path)
    except HTTPException:
        # Legacy host paths outside storage namespace must never be unlinked
        return
    if path == root.resolve():
        return
    if path.is_file() or path.is_symlink():
        path.unlink(missing_ok=True)
    elif path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
    # Remove empty parent UUID directory if it sits strictly inside scope_root
    parent = path.parent
    if parent != root.resolve() and root.resolve() in parent.parents:
        try:
            parent.rmdir()
        except OSError:
            pass


def analyze_local(db, doc, user):
    vessel_id = doc.vessel_id
    if not vessel_id and doc.logbook_id:
        lb = db.get(Logbook, doc.logbook_id)
        vessel_id = lb.vessel_id if lb else None
    if not vessel_id:
        raise HTTPException(403, "Document has no authorized vessel")
    require_vessel(db, vessel_id, user, owner_only=True)
    if not settings.AI_ENABLED:
        return {"status": "disabled"}
    if doc.url:
        raise HTTPException(409, "Remote URL analysis requires a separately secured fetcher")
    if not doc.file_path:
        raise HTTPException(400, "Document has no local file path to analyze")
    root = scope_root(vessel_id, doc.logbook_id)
    path = confined_path(root, doc.file_path)
    if path.is_dir():
        for child in path.rglob("*"):
            confined_path(root, child)
    check_ai_rate_limit(str(user.id), bucket="general")
    return process_voyage_document_ai(db, doc.id)


def save_document(db, **values):
    doc = VoyageDocument(**values)
    db.add(doc)
    db.flush()
    db.refresh(doc)
    return doc


@router.post("/upload", response_model=VoyageDocumentResponse)
async def upload_document(
    logbook_id: Optional[str] = Form(None),
    vessel_id: Optional[str] = Form(None),
    file: UploadFile = File(...),
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    v_id, l_id = resolve_scope(db, current_user, logbook_id, vessel_id)
    name = relative_upload_name(file.filename)
    root = scope_root(v_id, l_id)
    target = root / str(uuid4())
    path = confined_path(root, target / str(name))
    path.parent.mkdir(parents=True, exist_ok=True)
    size = 0
    try:
        with path.open("xb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "Upload is too large")
                out.write(chunk)
        final_path = path
        doc_type = "file"
        if path.suffix.lower() == ".zip":
            final_path = path.with_suffix("")
            safe_extract(path, final_path)
            path.unlink(missing_ok=True)
            doc_type = "folder"
        return save_document(
            db,
            vessel_id=v_id,
            logbook_id=l_id,
            doc_type=doc_type,
            title=str(name),
            file_path=str(final_path),
            file_size=size,
            file_type=file.content_type,
            ai_status="pending",
        )
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise


@router.post("/add-path", response_model=VoyageDocumentResponse)
def add_path_document(
    data: PathRequest,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    v_id, l_id = resolve_scope(db, current_user, data.logbook_id, data.vessel_id)
    root = scope_root(v_id, l_id)
    raw = Path(data.file_path)
    path = confined_path(root, raw if raw.is_absolute() else root / raw)
    if not path.exists():
        raise HTTPException(404, "Document path not found")
    return save_document(
        db,
        vessel_id=v_id,
        logbook_id=l_id,
        doc_type="folder" if path.is_dir() else "file",
        title=data.title or path.name,
        file_path=str(path),
        ai_status="pending",
    )


@router.post("/add-url", response_model=VoyageDocumentResponse)
def add_url_document(
    data: UrlRequest,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    v_id, l_id = resolve_scope(db, current_user, data.logbook_id, data.vessel_id)
    url = urlsplit(data.url)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password:
        raise HTTPException(400, "An HTTP(S) URL without credentials is required")
    return save_document(
        db,
        vessel_id=v_id,
        logbook_id=l_id,
        doc_type="url",
        title=data.title or data.url,
        url=data.url,
        ai_status="pending",
    )


@router.get("/list/{identifier}", response_model=list[VoyageDocumentResponse])
def list_voyage_documents(
    identifier: str,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(VoyageDocument)
    if identifier in ("all", "general", "undefined", "null"):
        ids = accessible_vessel_ids(db, current_user)
        if not ids:
            return []
        logbook_ids = db.query(Logbook.id).filter(Logbook.vessel_id.in_(ids))
        query = query.filter(
            (VoyageDocument.vessel_id.in_(ids)) | (VoyageDocument.logbook_id.in_(logbook_ids))
        )
    elif db.get(Logbook, identifier):
        require_logbook(db, identifier, current_user)
        query = query.filter(VoyageDocument.logbook_id == identifier)
    else:
        require_vessel(db, identifier, current_user)
        query = query.filter(VoyageDocument.vessel_id == identifier)

    result = []
    for doc in query.order_by(VoyageDocument.created_at.desc()).all():
        try:
            require_document(db, doc.id, current_user)
        except HTTPException as err:
            if err.status_code not in (403, 404):
                raise
        else:
            result.append(doc)
    return result


@router.post("/{doc_id}/analyze")
def retrigger_ai_analysis(
    doc_id: str,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = require_document(db, doc_id, current_user)
    return analyze_local(db, doc, current_user)


@router.delete("/{doc_id}", status_code=204)
def delete_voyage_document(
    doc_id: str,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = require_document(db, doc_id, current_user)
    remove_document_file(db, doc)
    db.delete(doc)
    db.flush()
