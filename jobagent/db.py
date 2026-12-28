"""The one database everything writes to (SQLite at data/jobagent.db).

Tables:
  companies      every employer seen, with its visa signals (H-1B history,
                 E-Verify) and whether it's a startup / unicorn
  jobs           every posting found, deduplicated by link
  picks          the daily top-50 list, with tailored resume, answers, fit
  applications   what you applied to and where it stands (the tracker)
  contacts       recruiters / hiring managers / team members per company
  emails         drafted outreach; nothing is sent until you approve it
  events         an append-only log of everything that happened
Reference data (loaded once, refreshed rarely):
  sponsors       USCIS H-1B employer data (approvals by employer)
  everify        E-Verify employers (needed for STEM OPT)
  boards         which job board (Greenhouse / Lever / ...) a company uses
"""
from __future__ import annotations

import json
from datetime import date, datetime

from sqlalchemy import (Boolean, Date, DateTime, Float, ForeignKey, Integer, String,
                        Text, create_engine, event, func, inspect, text)
from sqlalchemy.orm import (DeclarativeBase, Mapped, Session, mapped_column,
                            relationship, sessionmaker)

from .config import DB_PATH

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False,
                                                             "timeout": 30})


@event.listens_for(engine, "connect")
def _pragmas(conn, _):
    cur = conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.close()


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


# --- Reference data ---------------------------------------------------------------

class Sponsor(Base):
    __tablename__ = "sponsors"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    approvals: Mapped[int] = mapped_column(Integer, default=0)   # initial + continuing
    new_hires: Mapped[int] = mapped_column(Integer, default=0)   # initial approvals
    denials: Mapped[int] = mapped_column(Integer, default=0)
    last_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    score: Mapped[int] = mapped_column(Integer, default=0)       # 0-100


class EVerify(Base):
    __tablename__ = "everify"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    core: Mapped[str | None] = mapped_column(String(255), index=True)
    dba_core: Mapped[str | None] = mapped_column(String(255), index=True)
    status: Mapped[str | None] = mapped_column(String(32))       # Open / Closed
    workforce: Mapped[str | None] = mapped_column(String(64))


class Board(Base):
    __tablename__ = "boards"
    id: Mapped[int] = mapped_column(primary_key=True)
    company: Mapped[str] = mapped_column(String(255))
    platform: Mapped[str | None] = mapped_column(String(32))     # None = none found
    slug: Mapped[str | None] = mapped_column(String(255))
    checked: Mapped[date] = mapped_column(Date, default=date.today)


# --- Working data -------------------------------------------------------------------

class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    key: Mapped[str] = mapped_column(String(255), unique=True)   # names.key(name)
    website: Mapped[str | None] = mapped_column(String(512), nullable=True)
    sponsor_id: Mapped[int | None] = mapped_column(ForeignKey("sponsors.id"), nullable=True)
    h1b_score: Mapped[int] = mapped_column(Integer, default=0)
    h1b_approvals: Mapped[int] = mapped_column(Integer, default=0)
    everify: Mapped[str | None] = mapped_column(String(32), nullable=True)
    everify_workforce: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # "YC W21", "Unicorn ($4B)", "VC: Accel" ... None for regular employers.
    startup: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checked: Mapped[date | None] = mapped_column(Date, nullable=True)
    contacts_checked: Mapped[date | None] = mapped_column(Date, nullable=True)
    jobs: Mapped[list["Job"]] = relationship(back_populates="company")


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    url: Mapped[str] = mapped_column(String(1024), unique=True)
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[str] = mapped_column(String(64))              # greenhouse, simplify, saved...
    posted: Mapped[date | None] = mapped_column(Date, nullable=True)
    first_seen: Mapped[date] = mapped_column(Date, default=date.today, index=True)
    link_status: Mapped[str | None] = mapped_column(String(16), nullable=True)  # live/dead
    company: Mapped[Company] = relationship(back_populates="jobs")


class Pick(Base):
    __tablename__ = "picks"
    id: Mapped[int] = mapped_column(primary_key=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("jobs.id"), index=True)
    rank: Mapped[int] = mapped_column(Integer)
    bucket: Mapped[str] = mapped_column(String(16))              # regular / startup
    score: Mapped[int] = mapped_column(Integer)
    reasons: Mapped[str] = mapped_column(Text, default="")
    # new -> tailored -> applied | skipped | closed
    status: Mapped[str] = mapped_column(String(16), default="new", index=True)
    ats_before: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ats_after: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resume_md: Mapped[str | None] = mapped_column(Text, nullable=True)
    resume_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    cover_letter: Mapped[str | None] = mapped_column(Text, nullable=True)
    answers: Mapped[str | None] = mapped_column(Text, nullable=True)    # JSON {q: a}
    fit: Mapped[str | None] = mapped_column(Text, nullable=True)        # JSON
    fit_label: Mapped[str | None] = mapped_column(String(16), nullable=True)
    checks: Mapped[str | None] = mapped_column(Text, nullable=True)     # JSON list
    injection: Mapped[str | None] = mapped_column(Text, nullable=True)
    job: Mapped[Job] = relationship()


class Application(Base):
    __tablename__ = "applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id"), nullable=True)
    company: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(255))
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    # applied -> phone_screen -> interview -> offer | rejected | withdrawn | ghosted
    status: Mapped[str] = mapped_column(String(24), default="applied")
    applied_on: Mapped[date] = mapped_column(Date, default=date.today)
    follow_up_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    resume_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(),
                                              onupdate=func.now())


class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str] = mapped_column(String(24))        # recruiter / hiring_manager / team
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_confidence: Mapped[int | None] = mapped_column(Integer, nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    source: Mapped[str] = mapped_column(String(32))      # hunter / apollo / search / manual
    found_on: Mapped[date] = mapped_column(Date, default=date.today)
    company: Mapped[Company] = relationship()


class Email(Base):
    __tablename__ = "emails"
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), index=True)
    pick_id: Mapped[int | None] = mapped_column(ForeignKey("picks.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(24), default="intro")   # intro / follow_up
    subject: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text)
    # draft -> sent | skipped (sent only after you click Send)
    status: Mapped[str] = mapped_column(String(16), default="draft", index=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    contact: Mapped[Contact] = relationship()
    pick: Mapped[Pick | None] = relationship()


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    kind: Mapped[str] = mapped_column(String(48))
    detail: Mapped[str] = mapped_column(Text, default="")
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    data: Mapped[str | None] = mapped_column(Text, nullable=True)


def log(db: Session, kind: str, detail: str = "", job_id: int | None = None,
        **data) -> None:
    db.add(Event(kind=kind, detail=detail, job_id=job_id,
                 data=json.dumps(data, default=str) if data else None))


def init_db() -> None:
    Base.metadata.create_all(engine)
    # Add columns introduced after a table was created (SQLite: nullable only).
    insp = inspect(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have and col.nullable:
                    conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN '
                                      f'"{col.name}" {col.type.compile(engine.dialect)}'))


__all__ = ["Application", "Board", "Boolean", "Company", "Contact", "EVerify", "Email",
           "Event", "Float", "Job", "Pick", "SessionLocal", "Sponsor", "init_db", "log"]
