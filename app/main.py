from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request as HttpRequest
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.orm import Session
from urllib.parse import quote

from . import worker
from .admin.auth import NotAuthenticated
from .admin.routes import public_router as admin_public_router, router as admin_router, templates
from .config import settings
from .db import get_session, init_db
from .models import Artifact

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("axmail")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    stop = asyncio.Event()
    task = None
    if settings.worker_enabled:
        task = asyncio.create_task(worker.run_forever(stop))
    log.info("%s 시작 · 전송=%s · AI=%s · 영상=%s", settings.service_name, settings.mail_transport,
             "on" if settings.llm_configured else "off", "on" if settings.video_configured else "off")
    yield
    stop.set()
    if task:
        try:
            await asyncio.wait_for(task, timeout=10)
        except Exception:  # noqa: BLE001
            task.cancel()


app = FastAPI(title="메일로AX", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(admin_public_router)
app.include_router(admin_router)

from .trial import router as trial_router  # noqa: E402

app.include_router(trial_router)


@app.exception_handler(NotAuthenticated)
async def _not_authenticated(request: HttpRequest, exc: NotAuthenticated):
    from fastapi.responses import JSONResponse, RedirectResponse
    from urllib.parse import quote as _q

    if request.method == "GET" and "/api/" not in request.url.path:
        nxt = request.url.path + (("?" + request.url.query) if request.url.query else "")
        return RedirectResponse(f"/admin/login?next={_q(nxt)}", status_code=303)
    return JSONResponse({"detail": "관리자 로그인이 필요합니다."}, status_code=401)
app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")


APP_VERSION = "2026.12.11-whisper-offline"  # 배포 반영 확인용

@app.get("/healthz")
def healthz():
    return {"ok": True, "transport": settings.mail_transport, "llm": settings.llm_configured,
            "video": settings.video_configured, "worker": worker.get_kv("worker").get("at"),
            "llm_thinking": not settings.llm_disable_thinking, "version": APP_VERSION}


@app.get("/", response_class=HTMLResponse)
def home(request: HttpRequest):
    from . import manual

    return templates.TemplateResponse(request, "home.html", {
        "address": settings.service_address,
        "domains": settings.allowed_domains,
        "forms": manual.forms_with_links(settings.service_address),
        "commands": manual.REPLY_COMMANDS,
        "samples": manual.sample_files(),
        "kit_size": len(manual.kit_zip()),
        "max_mb": settings.max_attachment_mb,
        "media_mb": settings.max_media_mb,
    })


@app.get("/samples/kit.zip")
def sample_kit():
    from . import manual

    return Response(manual.kit_zip(), media_type="application/zip", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote("메일로AX_테스트키트.zip")})


@app.get("/files/{token}")
def file_by_token(token: str, s: Session = Depends(get_session)):
    """회신 메일의 내려받기 링크(영상 등). 추측 불가능한 토큰으로만 접근."""
    if len(token) < 24:
        raise HTTPException(404)
    a = s.scalar(select(Artifact).where(Artifact.token == token, Artifact.kind.in_(["video", "card", "subtitle", "thumbnail"])))
    if not a:
        raise HTTPException(404)
    return Response(a.data, media_type=a.mime,
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(a.filename)}"})
