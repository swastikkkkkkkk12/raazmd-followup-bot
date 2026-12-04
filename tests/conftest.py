import os

os.environ["DATABASE_URL"] = "sqlite://"  # in-memory, set before app import

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.db import engine, reset_db
from app.main import app


@pytest.fixture
def session():
    reset_db()
    with Session(engine) as s:
        yield s


@pytest.fixture
def client(session):
    with TestClient(app) as c:
        yield c
