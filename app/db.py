import os

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./raaz.db")

_kwargs = {"connect_args": {"check_same_thread": False}}
if DATABASE_URL in ("sqlite://", "sqlite:///:memory:"):
    _kwargs["poolclass"] = StaticPool  # one shared in-memory DB (tests)

engine = create_engine(DATABASE_URL, **_kwargs)


# Indexes the dashboard queries rely on. IF NOT EXISTS, so older databases get them too.
INDEXES = {
    "ix_flag_status": "flag (status)",
    "ix_flag_created_at": "flag (created_at)",
    "ix_message_patient_id": "message (patient_id)",
    "ix_checkin_status": "checkin (status)",
}


def init_db() -> None:
    from app import models  # noqa: F401  registers the tables

    SQLModel.metadata.create_all(engine)
    upgrade(engine)


def upgrade(eng) -> None:
    """Small in-place upgrades for databases made by earlier phases (no migration tool)."""
    with eng.begin() as conn:
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(message)")}
        if columns and "label" not in columns:
            conn.exec_driver_sql("ALTER TABLE message ADD COLUMN label VARCHAR")
        columns = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(systemevent)")}
        if columns and "patient_id" not in columns:
            conn.exec_driver_sql("ALTER TABLE systemevent ADD COLUMN patient_id INTEGER")
        for name, target in INDEXES.items():
            conn.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS {name} ON {target}")


def reset_db() -> None:
    from app import models  # noqa: F401

    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)


def get_session():
    with Session(engine) as session:
        yield session
