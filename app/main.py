from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlmodel import Session

from app import health, scheduler
from app.api import admin, flags, kpis, patients, webhook
from app.db import engine, init_db

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=BASE / "templates")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with Session(engine) as session:
        scheduler.sweep(session, scheduler.now())
    app.state.llm_warm_up = health.start_warm_up()  # background; never blocks startup
    yield


app = FastAPI(title="RaazMD follow-up bot (mock)", lifespan=lifespan)
app.include_router(patients.router)
app.include_router(webhook.router)
app.include_router(admin.router)
app.include_router(flags.router)
app.include_router(kpis.router)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"active": "home"})


@app.get("/chat")
def chat(request: Request):
    return templates.TemplateResponse(request, "chat.html", {"active": "chat"})


@app.get("/doctor")
def doctor(request: Request):
    return templates.TemplateResponse(request, "doctor.html", {"active": "doctor"})


@app.get("/dashboard")
def dashboard(request: Request):
    return templates.TemplateResponse(request, "dashboard.html", {"active": "dashboard"})
