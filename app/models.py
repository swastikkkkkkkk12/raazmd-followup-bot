"""Tables. All timestamps are naive datetimes in IST (Asia/Kolkata)."""

from datetime import time
from typing import Optional

from pydantic import NaiveDatetime
from sqlmodel import Field, SQLModel


class Patient(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    phone_masked: str  # masked only, e.g. "+91 98xxx xx210"
    language: str = "en"  # "en" | "hinglish"
    consent: bool = True
    opted_out: bool = False
    quiet_start: time = time(22, 0)
    quiet_end: time = time(8, 0)


class Prescription(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    patient_id: int = Field(foreign_key="patient.id", index=True)
    plan_name: str  # "Plan A" | "Plan B" | "Plan C"; never a medicine name
    approved_at: NaiveDatetime
    days_supply: int = 30
    approved_by: str


class Checkin(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    prescription_id: int = Field(foreign_key="prescription.id", index=True)
    day_offset: str  # "2" | "7" | "14" | "refill"
    due_at: NaiveDatetime
    status: str = Field(default="scheduled", index=True)  # scheduled|sent|replied|missed
    sent_at: Optional[NaiveDatetime] = None
    replied_at: Optional[NaiveDatetime] = None


class Message(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    patient_id: int = Field(foreign_key="patient.id", index=True)
    checkin_id: Optional[int] = Field(default=None, foreign_key="checkin.id")
    direction: str  # "out" | "in"
    body: str
    created_at: NaiveDatetime
    # inbound only: ok | missed | red_flag | stopped | asked_human | unclear | problem | mild | opted_out
    label: Optional[str] = None


class Flag(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    patient_id: int = Field(foreign_key="patient.id", index=True)
    message_id: Optional[int] = Field(default=None, foreign_key="message.id")
    category: str  # red_flag | stopped | no_reply | asked_human
    source: str  # rules | llm | rules_only
    reason: str
    status: str = Field(default="open", index=True)  # open | actioned
    outcome: Optional[str] = None  # real | false_alarm
    action_type: Optional[str] = None  # called | messaged
    created_at: NaiveDatetime = Field(index=True)
    actioned_at: Optional[NaiveDatetime] = None


class SystemEvent(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    kind: str  # llm_down | llm_recovered | send_failed | send_recovered
    detail: str
    created_at: NaiveDatetime
    resolved: bool = False
    patient_id: Optional[int] = None  # send_failed: whose check-in to retry
