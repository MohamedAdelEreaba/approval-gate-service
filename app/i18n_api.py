"""Localization API — the message catalogue, served and managed from the database.

Two public reads (the login page needs strings before anyone signs in):
    GET /api/i18n/locales      the enabled languages
    GET /api/i18n/{code}       one language's full string map

…and an admin surface behind `i18n.manage` to edit strings and manage languages
live, so translation is content work in the UI, not a code change and redeploy.
"""
import csv
import io
import re

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select

from . import audit
from . import permissions as perms
from .db import get_db
from .i18n_seed import BASE
from .models import Locale, Translation
from .security import require

router = APIRouter(prefix="/api/i18n", tags=["i18n"])

_MANAGE = (perms.I18N_MANAGE,)


def _locale_dto(loc: Locale) -> dict:
    return {"code": loc.code, "name": loc.name, "dir": loc.dir,
            "enabled": loc.enabled, "isDefault": loc.is_default}


# ------------------------------------------------------------------ public
@router.get("/locales", summary="Enabled languages")
def public_locales(db=Depends(get_db)):
    """The languages a visitor may choose. Public: the login page renders one."""
    rows = db.execute(
        select(Locale).where(Locale.enabled.is_(True))
        .order_by(Locale.sort_order, Locale.code)).scalars().all()
    return {"items": [_locale_dto(loc) for loc in rows],
            "default": next((loc.code for loc in rows if loc.is_default),
                            rows[0].code if rows else "en")}


@router.get("/{code}", summary="A language's string map")
def public_messages(code: str, db=Depends(get_db)):
    """Every (key → value) for one enabled locale, with English (then the built-in
    base) filled in underneath so a key this locale hasn't translated yet still
    renders real text instead of a raw key. Public and cacheable."""
    loc = db.execute(
        select(Locale).where(Locale.code == code, Locale.enabled.is_(True))
    ).scalar_one_or_none()
    if loc is None:
        raise HTTPException(404, f"no enabled locale {code!r}")
    en = db.execute(select(Locale).where(Locale.code == "en")).scalar_one_or_none()
    messages = dict(BASE)                                   # last-resort fallback
    if en is not None:
        messages.update({t.key: t.value for t in en.translations})
    if loc.code != "en":
        messages.update({t.key: t.value for t in loc.translations})
    return {"code": loc.code, "dir": loc.dir, "name": loc.name, "messages": messages}


# ------------------------------------------------------------------- admin
@router.get("/admin/catalog", summary="Editable catalogue for one locale")
def admin_catalog(locale: str, db=Depends(get_db), _u=Depends(require(*_MANAGE))):
    """Every known key with its English reference and this locale's current value,
    so a translator sees what they're translating and what's still missing."""
    loc = db.execute(select(Locale).where(Locale.code == locale)).scalar_one_or_none()
    if loc is None:
        raise HTTPException(404, f"no locale {locale!r}")
    en = db.execute(select(Locale).where(Locale.code == "en")).scalar_one_or_none()
    base = {t.key: t.value for t in en.translations} if en else dict(BASE)
    values = {t.key: t.value for t in loc.translations}
    keys = sorted(set(base) | set(values) | set(BASE))
    entries = [{"key": k, "base": base.get(k, BASE.get(k, "")),
                "value": values.get(k, ""),
                "translated": k in values} for k in keys]
    return {"locale": _locale_dto(loc), "entries": entries, "total": len(entries)}


class EntryIn(BaseModel):
    locale: str
    key: str
    value: str


@router.put("/admin/entry", summary="Create or update a string")
def admin_upsert_entry(body: EntryIn, db=Depends(get_db), user=Depends(require(*_MANAGE))):
    loc = db.execute(select(Locale).where(Locale.code == body.locale)).scalar_one_or_none()
    if loc is None:
        raise HTTPException(404, f"no locale {body.locale!r}")
    key = (body.key or "").strip()
    if not key:
        raise HTTPException(400, "key is required")
    row = db.execute(
        select(Translation).where(Translation.locale_id == loc.id,
                                  Translation.key == key)).scalar_one_or_none()
    if row is None:
        row = Translation(locale_id=loc.id, key=key)
        db.add(row)
    row.value = body.value or ""
    row.updated_by = user.label()
    audit.record(db, "i18n.updated", target=f"i18n:{loc.code}", **audit.for_actor(user),
                 summary=f"set {loc.code}/{key}")
    db.commit()
    return {"ok": True, "locale": loc.code, "key": key, "value": row.value}


@router.delete("/admin/entry", summary="Delete a string (revert to English)")
def admin_delete_entry(locale: str, key: str, db=Depends(get_db),
                       user=Depends(require(*_MANAGE))):
    loc = db.execute(select(Locale).where(Locale.code == locale)).scalar_one_or_none()
    if loc is None:
        raise HTTPException(404, f"no locale {locale!r}")
    row = db.execute(
        select(Translation).where(Translation.locale_id == loc.id,
                                  Translation.key == key)).scalar_one_or_none()
    if row is not None:
        db.delete(row)
        audit.record(db, "i18n.deleted", target=f"i18n:{loc.code}",
                     **audit.for_actor(user), summary=f"cleared {loc.code}/{key}")
        db.commit()
    return {"ok": True}


@router.get("/admin/locales", summary="All languages (incl. disabled)")
def admin_locales(db=Depends(get_db), _u=Depends(require(*_MANAGE))):
    rows = db.execute(select(Locale).order_by(Locale.sort_order, Locale.code)).scalars().all()
    out = []
    for loc in rows:
        count = db.execute(
            select(func.count(Translation.id)).where(Translation.locale_id == loc.id)
        ).scalar_one()
        out.append({**_locale_dto(loc), "strings": count})
    return {"items": out}


class LocaleIn(BaseModel):
    code: str
    name: str = ""
    dir: str = "ltr"


@router.post("/admin/locales", status_code=201, summary="Add a language")
def admin_add_locale(body: LocaleIn, db=Depends(get_db), user=Depends(require(*_MANAGE))):
    code = re.sub(r"[^a-zA-Z-]+", "", (body.code or "").strip().lower())[:16]
    if not code:
        raise HTTPException(400, "a valid language code is required")
    if db.execute(select(Locale).where(Locale.code == code)).scalar_one_or_none():
        raise HTTPException(409, f"locale {code!r} already exists")
    order = (db.execute(select(func.max(Locale.sort_order))).scalar() or 0) + 1
    loc = Locale(code=code, name=(body.name or code).strip()[:64],
                 dir=("rtl" if body.dir == "rtl" else "ltr"), enabled=True,
                 sort_order=order)
    db.add(loc)
    db.flush()
    # Pre-fill with the English base so the whole UI is covered from day one, ready
    # to translate key by key.
    for key, base_text in BASE.items():
        db.add(Translation(locale_id=loc.id, key=key, value=base_text, updated_by="new-locale"))
    audit.record(db, "i18n.locale.created", target=f"i18n:{code}", **audit.for_actor(user),
                 summary=f"added language {code}")
    db.commit()
    return _locale_dto(loc)


class LocalePatch(BaseModel):
    name: str | None = None
    dir: str | None = None
    enabled: bool | None = None
    isDefault: bool | None = None


@router.patch("/admin/locales/{code}", summary="Edit a language")
def admin_patch_locale(code: str, body: LocalePatch, db=Depends(get_db),
                       user=Depends(require(*_MANAGE))):
    loc = db.execute(select(Locale).where(Locale.code == code)).scalar_one_or_none()
    if loc is None:
        raise HTTPException(404, f"no locale {code!r}")
    if body.name is not None:
        loc.name = body.name.strip()[:64]
    if body.dir in ("ltr", "rtl"):
        loc.dir = body.dir
    if body.enabled is not None:
        if not body.enabled and loc.is_default:
            raise HTTPException(400, "cannot disable the default language")
        loc.enabled = body.enabled
    if body.isDefault:
        for other in db.execute(select(Locale)).scalars().all():
            other.is_default = False
        loc.is_default = True
        loc.enabled = True
    audit.record(db, "i18n.locale.updated", target=f"i18n:{code}", **audit.for_actor(user),
                 summary=f"updated language {code}")
    db.commit()
    return _locale_dto(loc)


@router.delete("/admin/locales/{code}", summary="Remove a language")
def admin_delete_locale(code: str, db=Depends(get_db), user=Depends(require(*_MANAGE))):
    loc = db.execute(select(Locale).where(Locale.code == code)).scalar_one_or_none()
    if loc is None:
        return {"ok": True}
    if loc.is_default:
        raise HTTPException(400, "cannot delete the default language")
    db.delete(loc)                                  # cascades to its translations
    audit.record(db, "i18n.locale.deleted", target=f"i18n:{code}", **audit.for_actor(user),
                 summary=f"removed language {code}")
    db.commit()
    return {"ok": True}


# --------------------------------------------------------- bulk import/export
def _catalog_table(db) -> tuple[list[str], list[list[str]]]:
    """A wide table: header ['key', <locale codes...>], one row per key.

    Every known key (union of the DB and the built-in base) appears, so the export
    doubles as a fill-in-the-blanks template for a brand-new language.
    """
    locales = db.execute(
        select(Locale).order_by(Locale.sort_order, Locale.code)).scalars().all()
    codes = [loc.code for loc in locales]
    values: dict[str, dict[str, str]] = {c: {} for c in codes}
    for loc in locales:
        values[loc.code] = {t.key: t.value for t in loc.translations}
    keys = sorted(set(BASE) | {k for c in codes for k in values[c]})
    header = ["key", *codes]
    rows = [[k, *[values[c].get(k, "") for c in codes]] for k in keys]
    return header, rows


@router.get("/admin/export", summary="Download the whole catalogue (CSV or Excel)")
def admin_export(format: str = "csv", db=Depends(get_db), _u=Depends(require(*_MANAGE))):
    """One column per language. Edit the cells, then POST it back to /admin/import."""
    header, rows = _catalog_table(db)
    fmt = (format or "csv").lower()
    if fmt in ("xlsx", "excel"):
        try:
            from openpyxl import Workbook
        except ImportError:
            raise HTTPException(501, "Excel export needs openpyxl; use format=csv")
        wb = Workbook()
        ws = wb.active
        ws.title = "translations"
        ws.append(header)
        for row in rows:
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        return Response(
            buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="translations.xlsx"'})
    # CSV (utf-8 with BOM so Excel opens Arabic correctly)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    writer.writerows(rows)
    data = "﻿" + out.getvalue()               # BOM → Excel reads UTF-8
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="translations.csv"'})


def _parse_upload(filename: str, raw: bytes) -> tuple[list[str], list[list[str]]]:
    """Return (header, rows) from an uploaded CSV or XLSX file."""
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm")):
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise HTTPException(501, "Excel import needs openpyxl; upload a CSV instead")
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        ws = wb.active
        table = [["" if c is None else str(c) for c in row]
                 for row in ws.iter_rows(values_only=True)]
    else:
        text = raw.decode("utf-8-sig", errors="replace")   # strip Excel's BOM
        table = list(csv.reader(io.StringIO(text)))
    table = [r for r in table if any((c or "").strip() for c in r)]   # drop blank rows
    if not table:
        raise HTTPException(400, "the file is empty")
    return table[0], table[1:]


@router.post("/admin/import", summary="Bulk-update strings from a CSV or Excel file")
async def admin_import(file: UploadFile = File(...), db=Depends(get_db),
                       user=Depends(require(*_MANAGE))):
    """Wide format: a `key` column plus one column per locale code (as produced by
    /admin/export). A non-empty cell upserts that (locale, key); blank cells are
    left untouched, so a partial file only changes what it fills in. Unknown locale
    columns are reported and skipped — never auto-created from a typo."""
    header, rows = _parse_upload(file.filename, await file.read())
    cols = [(h or "").strip() for h in header]
    lower = [c.lower() for c in cols]
    if "key" not in lower:
        raise HTTPException(400, "the file needs a 'key' column")
    key_idx = lower.index("key")

    # Map each locale-code column to its Locale; remember which headers we couldn't place.
    known = {loc.code: loc for loc in db.execute(select(Locale)).scalars().all()}
    col_locale: dict[int, Locale] = {}
    unknown: list[str] = []
    for i, c in enumerate(cols):
        if i == key_idx or not c:
            continue
        loc = known.get(c) or known.get(c.lower())
        if loc is not None:
            col_locale[i] = loc
        else:
            unknown.append(c)

    if not col_locale:
        raise HTTPException(400, "no recognised locale columns; expected headers like "
                                 f"{', '.join(sorted(known)) or 'en, ar'}")

    # Index existing rows per locale for a fast upsert.
    existing: dict[tuple[int, str], Translation] = {}
    for loc in col_locale.values():
        for t in loc.translations:
            existing[(loc.id, t.key)] = t

    updated = created = skipped = 0
    for row in rows:
        if key_idx >= len(row):
            continue
        key = (row[key_idx] or "").strip()
        if not key:
            continue
        for i, loc in col_locale.items():
            value = row[i] if i < len(row) else ""
            if value is None or value == "":            # blank = leave as-is
                skipped += 1
                continue
            row_obj = existing.get((loc.id, key))
            if row_obj is None:
                row_obj = Translation(locale_id=loc.id, key=key)
                db.add(row_obj)
                existing[(loc.id, key)] = row_obj
                created += 1
            else:
                if row_obj.value != value:
                    updated += 1
            row_obj.value = value
            row_obj.updated_by = user.label()

    audit.record(db, "i18n.imported", target="i18n:bulk", **audit.for_actor(user),
                 summary=f"bulk import: {created} added, {updated} updated "
                         f"across {len(col_locale)} language(s)")
    db.commit()
    return {"ok": True, "created": created, "updated": updated, "skippedEmpty": skipped,
            "locales": [loc.code for loc in col_locale.values()], "unknownColumns": unknown}
