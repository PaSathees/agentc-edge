"""Edit groups (Phase 7 S3b-2): the owner makes, names and orders the groups on Devices, and
moves devices between them. Drag sends the same form as the up and down buttons, so a
keyboard or any phone can do it all without dragging. Every change needs the form token."""

from typing import Annotated, Any
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from wattsitter import notify, store
from wattsitter.web import home
from wattsitter.web.deps import Cfg, Db, Secret, Shell, Tok, pages
from wattsitter.web.devices import placed
from wattsitter.web.login import Owner

router = APIRouter(dependencies=[Owner])
Field = Annotated[str, Form()]
WHAT = ("plug", "group")


@router.get("/groups", response_class=HTMLResponse, dependencies=[Shell])
def edit(request: Request, cfg: Cfg, key: Secret, data: Db) -> HTMLResponse:
    """Each group with its devices, a grip to drag, and up and down buttons."""
    db, site = data
    plugs = placed(cfg, db, site)
    groups = [{"id": g.id, "name": g.name,
               "rows": [{**home.look(cfg, plugs[m][0], plugs[m][1]), "plug": plugs[m][0]}
                        for m in g.macs if m in plugs],
               "empty": not g.macs}
              for g in store.groups(db, site_id=site)]  # fmt: skip
    return pages.TemplateResponse(request, "groups.html", {
        "title": "Edit groups", "page": "setup", "groups": groups,
        "tok": notify.token(key, "groups")})  # fmt: skip


@router.post("/groups/new")
def new(tok: Tok, name: Field, key: Secret, data: Db) -> RedirectResponse:
    db, site = _checked(key, tok, data)
    try:
        gid = store.add_group(db, site_id=site, name=name)
    except ValueError as err:
        raise HTTPException(422, str(err)) from None
    return _back(f"group-{gid}")


@router.post("/groups/{gid}/name")
def rename(gid: int, tok: Tok, name: Field, key: Secret, data: Db) -> RedirectResponse:
    db, site = _checked(key, tok, data)
    try:
        store.rename_group(db, site_id=site, group_id=gid, name=name)
    except KeyError:
        raise HTTPException(404, "No such group") from None
    except ValueError as err:
        raise HTTPException(422, str(err)) from None
    return _back(f"group-{gid}")


@router.post("/groups/{gid}/remove")
def remove(gid: int, tok: Tok, key: Secret, data: Db) -> RedirectResponse:
    db, site = _checked(key, tok, data)
    if not store.remove_group(db, site_id=site, group_id=gid):
        raise HTTPException(409, "Move its devices to another group first")
    return _back("")


@router.post("/groups/step")
def step(tok: Tok, what: Field, ref: Field, dir: Field, key: Secret,  # noqa: A002
         data: Db) -> RedirectResponse:  # fmt: skip
    """The up and down buttons: one place, into the next group at the ends."""
    db, site = _checked(key, tok, data)
    if what not in WHAT or dir not in ("up", "down"):
        raise HTTPException(422, "A plug or a group, up or down")
    try:
        if what == "plug":
            store.step_plug(db, site_id=site, mac=_mac(db, site, ref), up=dir == "up")
            return _back(f"plug-{ref}")
        store.step_group(db, site_id=site, group_id=_id(ref), up=dir == "up")
    except KeyError:
        raise HTTPException(404, "Not found") from None
    return _back(f"group-{ref}")


@router.post("/groups/drop")
def drop(tok: Tok, what: Field, ref: Field, key: Secret, data: Db, to: Field = "",
         before: Field = "") -> RedirectResponse:  # fmt: skip
    """A drag let go: a device into a group before another device (or last), or a group
    before another group (or last)."""
    db, site = _checked(key, tok, data)
    if what not in WHAT:
        raise HTTPException(422, "A plug or a group")
    try:
        if what == "plug":
            store.move_plug(db, site_id=site, mac=_mac(db, site, ref), group_id=_id(to),
                            before=_mac(db, site, before) if before else None)  # fmt: skip
            return _back(f"plug-{ref}")
        store.move_group(db, site_id=site, group_id=_id(ref),
                         before=_id(before) if before else None)  # fmt: skip
    except KeyError:
        raise HTTPException(404, "Not found") from None
    return _back(f"group-{ref}")


def _checked(key: str, tok: str, data: Any) -> Any:
    if not notify.valid(key, tok, "groups"):
        raise HTTPException(403, "Not a form from this hub")
    return data


def _mac(db: Any, site: int, plug: str) -> str:
    if (mac := store.plug_macs(db, site_id=site).get(plug)) is None:
        raise KeyError(plug)
    return mac


def _id(ref: str) -> int:
    try:
        return int(ref)
    except ValueError:
        raise KeyError(ref) from None


def _back(anchor: str) -> RedirectResponse:
    return RedirectResponse(f"/groups#{quote(anchor)}" if anchor else "/groups", status_code=303)
