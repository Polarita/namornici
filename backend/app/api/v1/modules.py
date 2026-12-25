"""Module management routes."""
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.database import get_db
from app.models import Module
from app.api.v1.auth import get_current_user

router = APIRouter()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@router.get("", response_model=list[dict])
def list_modules(
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    modules = db.execute(select(Module)).scalars().all()
    return [
        {
            "id": str(m.id),
            "name": m.name,
            "slug": m.slug,
            "version": m.version,
            "description": m.description,
            "icon": m.icon,
            "is_active": m.is_active,
            "is_installed": m.is_installed,
            "config": m.config,
        }
        for m in modules
    ]


def _get_module_for_admin(module_id: UUID, current_user, db: Session) -> Module:
    if current_user.role != "admin":
        raise HTTPException(403, "Module administration requires admin role")
    module = db.execute(select(Module).where(Module.id == str(module_id))).scalar_one_or_none()
    if not module:
        raise HTTPException(status_code=404, detail="Module not found")
    return module


@router.post("/{module_id}/install")
def install_module(
    module_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    module = _get_module_for_admin(module_id, current_user, db)
    module.is_installed = True
    if module.installed_at is None:
        module.installed_at = _utcnow()
    db.flush()
    return {"status": "installed"}


@router.post("/{module_id}/activate")
def activate_module(
    module_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    module = _get_module_for_admin(module_id, current_user, db)
    module.is_installed = True
    if module.installed_at is None:
        module.installed_at = _utcnow()
    module.is_active = True
    db.flush()
    return {"status": "activated"}


@router.post("/{module_id}/deactivate")
def deactivate_module(
    module_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    module = _get_module_for_admin(module_id, current_user, db)
    module.is_active = False
    db.flush()
    return {"status": "deactivated"}
