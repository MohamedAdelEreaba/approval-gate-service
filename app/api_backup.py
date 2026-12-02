"""Bulk import/export for identity, plus full-system backup & restore.

Per-entity endpoints (roles/groups/users) are guarded by that entity's own manage
permission. The whole-system backup bundle is guarded by `system.backup` — it can
read and overwrite everything, so it's a deliberately high privilege.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import audit, backup
from . import permissions as perms
from .db import get_db
from .security import require

router = APIRouter(prefix="/api", tags=["backup"])


# ---- per-entity bulk import/export ----------------------------------------
class ImportIn(BaseModel):
    items: list[dict] = []
    replace: bool = False


def _export(section: str):
    def handler(db=Depends(get_db), _u=Depends(require(backup.SECTION_PERM[section]))):
        return {"version": 1, "section": section,
                "items": backup.export_section(db, section)}
    return handler


def _import(section: str):
    def handler(body: ImportIn, db=Depends(get_db),
                user=Depends(require(backup.SECTION_PERM[section]))):
        result = backup.import_section(db, section, body.items, body.replace, user.label())
        audit.record(db, f"{section}.imported", target=f"{section}:bulk",
                     **audit.for_actor(user),
                     summary=f"bulk import {section}: {result}")
        db.commit()
        return {"ok": True, **result}
    return handler


for _s in ("roles", "groups", "users"):
    router.add_api_route(f"/{_s}-export", _export(_s), methods=["GET"],
                         summary=f"Export all {_s} (JSON)")
    router.add_api_route(f"/{_s}-import", _import(_s), methods=["POST"],
                         summary=f"Bulk import {_s} (JSON)")


# ---- full-system backup & restore -----------------------------------------
@router.get("/backup/sections", summary="What a backup can contain")
def backup_sections(_u=Depends(require(perms.SYSTEM_BACKUP))):
    return {"sections": backup.SECTIONS}


@router.get("/backup/export", summary="Export a full-system backup bundle")
def backup_export(include: str = "", secrets: bool = False, db=Depends(get_db),
                  user=Depends(require(perms.SYSTEM_BACKUP))):
    includes = [s.strip() for s in include.split(",") if s.strip()] or list(backup.SECTIONS)
    unknown = [s for s in includes if s not in backup.SECTIONS]
    if unknown:
        raise HTTPException(400, f"unknown section(s): {', '.join(unknown)}")
    bundle = backup.export_bundle(db, includes, include_secrets=secrets)
    audit.record(db, "backup.exported", target="backup:bundle", **audit.for_actor(user),
                 summary=f"exported backup: {', '.join(includes)}"
                         f"{' (with secrets)' if secrets else ''}")
    db.commit()
    return bundle


class RestoreIn(BaseModel):
    bundle: dict
    include: list[str] = []      # empty = every section present in the bundle
    replace: bool = False


@router.post("/backup/import", summary="Restore from a backup bundle")
def backup_import(body: RestoreIn, db=Depends(get_db),
                  user=Depends(require(perms.SYSTEM_BACKUP))):
    present = list((body.bundle or {}).get("sections", {}).keys())
    includes = [s for s in (body.include or present) if s in backup.SECTIONS]
    if not includes:
        raise HTTPException(400, "nothing to restore — no known sections selected/present")
    results = backup.import_bundle(db, body.bundle, includes, body.replace, user.label())
    audit.record(db, "backup.restored", target="backup:bundle", **audit.for_actor(user),
                 summary=f"restored backup ({'replace' if body.replace else 'merge'}): "
                         f"{', '.join(results.keys())}", commit=True)
    return {"ok": True, "restored": results}
