from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlmodel import Session

from app.api import patients, webhook
from app import scheduler
from app.db import engine, init_db

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=BASE / "templates")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    with Session(engine) as session:
        scheduler.sweep(session, scheduler.now())
    yield


app = FastAPI(title="RaazMD follow-up bot (mock)", lifespan=lifespan)
app.include_router(patients.router)
app.include_router(webhook.router)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/")
def index(request: Request):
    return templates.TemplateResponse(request, "index.html")


@app.get("/chat")
def chat(request: Request):
    return templates.TemplateResponse(request, "chat.html")
