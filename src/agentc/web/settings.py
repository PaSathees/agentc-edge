"""Settings (Phase 7 S3b-2), simple until S6b: watch-only mode, and what config.toml sets,
shown with a lock because the app can show it but never change it (ADR-011)."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from agentc import config, notify, store
from agentc.web.deps import Cfg, Db, Secret, Shell, pages
from agentc.web.login import Owner, Ways

router = APIRouter(dependencies=[Owner])


@router.get("/settings", response_class=HTMLResponse, dependencies=[Shell])
def settings_page(request: Request, cfg: Cfg, key: Secret, ways: Ways, data: Db) -> HTMLResponse:
    db, site = data
    writable = [config.device(cfg, p).name for p in cfg.plugs
                if config.device(cfg, p).access == "write"]  # fmt: skip
    return pages.TemplateResponse(request, "settings.html", {
        "title": "Settings", "page": "setup", "shadow": store.shadow(db, site_id=site),
        "login": ways.set, "writable": writable, "tok": notify.token(key, "shadow"),
        "goal": cfg.goal, "month_usd": cfg.budget.month_usd})  # fmt: skip
