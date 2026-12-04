from sqlalchemy import inspect

from app.db import engine


def test_home_page_serves(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "mock data" in r.text


def test_tables_created(client):
    names = set(inspect(engine).get_table_names())
    assert {"patient", "prescription", "checkin", "message", "flag", "systemevent"} <= names
