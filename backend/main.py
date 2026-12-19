from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from collectors import COLLECTORS, collect_all
from collectors import normalize_city, normalize_experience

ROOT = Path(__file__).parent
DB_PATH = ROOT / "jobs.db"
SEED_PATH = ROOT / "seed.json"
COMPANIES_PATH = ROOT / "company_sources.json"
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)

app = FastAPI(title="职位雷达 API", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
sync_state = {"status": "idle", "collected": 0, "errors": [], "updated_at": None}


class SyncRequest(BaseModel):
    companies: list[str] | None = None


def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with closing(connect()) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS jobs (
          id INTEGER PRIMARY KEY, company TEXT NOT NULL, title TEXT NOT NULL,
          city TEXT, category TEXT, experience TEXT, tags TEXT, date TEXT, description TEXT DEFAULT '',
          responsibilities TEXT DEFAULT '', requirements TEXT DEFAULT '', benefits TEXT DEFAULT '',
          source TEXT NOT NULL, first_seen_at TEXT, last_seen_at TEXT, is_active INTEGER DEFAULT 1
        )""")
        count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
        if count == 0:
            seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))["jobs"]
            now = datetime.now(timezone.utc).isoformat()
            conn.executemany("""INSERT INTO jobs
              (id, company, title, city, category, experience, tags, date, description, responsibilities, requirements, benefits, source, first_seen_at, last_seen_at, is_active)
              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)""", [
                (j["id"], j["company"], j["title"], j["city"], j["category"], j["experience"],
                 json.dumps(j["tags"], ensure_ascii=False), j["date"], "", "", "", "", j["source"], now, now) for j in seed
            ])
        columns = {row[1] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        if "description" not in columns:
            conn.execute("ALTER TABLE jobs ADD COLUMN description TEXT DEFAULT ''")
        for column in ("responsibilities", "requirements", "benefits"):
            if column not in columns:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {column} TEXT DEFAULT ''")
        # Normalize rows already present in older databases as well as newly
        # seeded rows.  This keeps city filters aligned with the values exposed
        # by collectors and repairs databases created before the city parser
        # was corrected.
        rows = conn.execute("SELECT id, city, experience FROM jobs").fetchall()
        for row in rows:
            city = normalize_city(row["city"])
            experience = normalize_experience(row["experience"])
            if city != row["city"] or experience != row["experience"]:
                conn.execute("UPDATE jobs SET city=?, experience=? WHERE id=?", (city, experience, row["id"]))
        conn.commit()


@app.on_event("startup")
def startup():
    init_db()


def serialize(row):
    item = dict(row)
    item["city"] = normalize_city(item.get("city"))
    item["experience"] = normalize_experience(item.get("experience"))
    item["tags"] = json.loads(item["tags"] or "[]")
    item["description"] = item.get("description") or ""
    for field in ("responsibilities", "requirements", "benefits"):
        item[field] = item.get(field) or ""
    item.pop("first_seen_at", None)
    item.pop("last_seen_at", None)
    item.pop("is_active", None)
    return item


@app.get("/api/health")
def health():
    with closing(connect()) as conn:
        total = conn.execute("SELECT COUNT(*) FROM jobs WHERE is_active=1").fetchone()[0]
    return {"status": "ok", "active_jobs": total}


@app.get("/api/companies")
def companies():
    return {"items": json.loads(COMPANIES_PATH.read_text(encoding="utf-8"))}


@app.get("/api/jobs")
def list_jobs(q: str = Query(""), company: list[str] | None = Query(None), city: list[str] | None = Query(None), category: list[str] | None = Query(None), experience: list[str] | None = Query(None), limit: int = Query(500, ge=1, le=10000)):
    clauses = ["is_active=1"]
    params: list[str | int] = []
    if q:
        clauses.append("(title LIKE ? OR company LIKE ? OR tags LIKE ?)")
        params.extend([f"%{q}%"] * 3)
    for field, values in (("company", company), ("city", city), ("category", category), ("experience", experience)):
        if values:
            if field == "experience":
                values = ["不限制" if value == "不限" else value for value in values]
            clauses.append(f"{field} IN ({','.join('?' for _ in values)})")
            params.extend(values)
    where = ' AND '.join(clauses)
    count_sql = f"SELECT COUNT(*) FROM jobs WHERE {where}"
    params_for_rows = list(params)
    params_for_rows.append(limit)
    sql = f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC LIMIT ?"
    with closing(connect()) as conn:
        total = conn.execute(count_sql, params).fetchone()[0]
        rows = conn.execute(sql, params_for_rows).fetchall()
    return {"items": [serialize(r) for r in rows], "total": total}


@app.post("/api/sync")
def sync_jobs(background_tasks: BackgroundTasks, request: SyncRequest | None = None):
    companies = request.companies if request else None
    if sync_state["status"] == "running":
        return {"status": "running", "message": "已有同步任务在运行"}
    sync_state.update({"status": "running", "collected": 0, "errors": [], "updated_at": None})
    background_tasks.add_task(run_sync, companies)
    return {"status": "queued", "message": "同步任务已开始"}


@app.get("/api/sync/status")
def sync_status():
    return sync_state


@app.get("/api/sync/logs")
def sync_logs(limit: int = Query(20, ge=1, le=100)):
    files = sorted(LOG_DIR.glob("sync_*.json"), reverse=True)[:limit]
    return {"items": [json.loads(path.read_text(encoding="utf-8")) for path in files]}


@app.get("/api/verification/logs")
def verification_logs(limit: int = Query(20, ge=1, le=100)):
    files = sorted(LOG_DIR.glob("verification_*.json"), reverse=True)[:limit]
    return {"items": [json.loads(path.read_text(encoding="utf-8")) for path in files]}


def run_sync(companies: list[str] | None = None):
    started = datetime.now(timezone.utc)
    started_perf = time.perf_counter()
    requested = list(companies or COLLECTORS.keys())
    jobs, errors = collect_all(companies)
    now = datetime.now(timezone.utc).isoformat()
    inserted = 0
    with closing(connect()) as conn:
        for job in jobs:
            conn.execute("""INSERT INTO jobs
              (id, company, title, city, category, experience, tags, date, description, responsibilities, requirements, benefits, source, first_seen_at, last_seen_at, is_active)
              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
              ON CONFLICT(id) DO UPDATE SET city=excluded.city, category=excluded.category,
              experience=excluded.experience, tags=excluded.tags, date=excluded.date,
              description=excluded.description, responsibilities=excluded.responsibilities,
              requirements=excluded.requirements, benefits=excluded.benefits,
              source=excluded.source, last_seen_at=excluded.last_seen_at, is_active=1""",
              (job.stable_id, job.company, job.title, job.city, job.category, job.experience,
               json.dumps(job.tags, ensure_ascii=False), job.date, job.description,
               job.responsibilities, job.requirements, job.benefits, job.source, now, now))
            inserted += 1
        conn.commit()
    finished = datetime.now(timezone.utc)
    summary = []
    for company in requested:
        company_jobs = [job for job in jobs if job.company == company]
        company_errors = [item["error"] for item in errors if item["company"] == company]
        summary.append({"company": company, "success_count": len(company_jobs), "failure_reasons": company_errors})
    log_record = {
        "sync_id": started.strftime("%Y%m%dT%H%M%SZ"),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_ms": round((time.perf_counter() - started_perf) * 1000),
        "requested_companies": requested,
        "success_count": inserted,
        "failure_count": len(errors),
        "company_summary": summary,
        "errors": errors,
        "jobs": [{"id": job.stable_id, "company": job.company, "title": job.title, "city": job.city, "source": job.source} for job in jobs],
    }
    log_path = LOG_DIR / f"sync_{log_record['sync_id']}.json"
    log_path.write_text(json.dumps(log_record, ensure_ascii=False, indent=2), encoding="utf-8")
    sync_state.update({"status": "completed", "collected": inserted, "errors": errors,
                       "updated_at": finished.isoformat(), "log_file": str(log_path.name)})


# 单服务模式下，FastAPI 同时提供前端文件和 API，避免 8080/8000 两个进程不同步。
app.mount("/", StaticFiles(directory=ROOT.parent, html=True), name="frontend")
