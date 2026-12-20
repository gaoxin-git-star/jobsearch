from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from collectors import COLLECTORS, collect_all
from collectors import normalize_city, normalize_experience
from job_store import ensure_job_columns, write_jobs

ROOT = Path(__file__).parent
DB_PATH = ROOT / "jobs.db"
SEED_PATH = ROOT / "seed.json"
COMPANIES_PATH = ROOT / "company_sources.json"
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)

app = FastAPI(title="职位雷达 API", version="0.1.0")
app.add_middleware(GZipMiddleware, minimum_size=2048, compresslevel=3)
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
        ensure_job_columns(conn)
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
    item["cities"] = json.loads(item.get("cities") or "[]") or [item["city"]]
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
        stats = conn.execute("""
            SELECT COUNT(*) AS active_jobs, MAX(last_seen_at) AS last_seen_at,
                   COUNT(*) FILTER (WHERE date(first_seen_at, 'localtime') = date('now', 'localtime')) AS new_today,
                   COUNT(*) FILTER (WHERE datetime(last_seen_at) >= datetime('now', '-24 hours')) AS recent
            FROM jobs WHERE is_active=1
        """).fetchone()
    return {"status": "ok", **dict(stats)}


@app.get("/api/companies")
def companies():
    return {"items": json.loads(COMPANIES_PATH.read_text(encoding="utf-8"))}


@app.get("/api/jobs")
def list_jobs(q: str = Query(""), company: list[str] | None = Query(None), city: list[str] | None = Query(None), category: list[str] | None = Query(None), experience: list[str] | None = Query(None), limit: int = Query(500, ge=1, le=10000), offset: int = Query(0, ge=0)):
    clauses = ["is_active=1"]
    params: list[str | int] = []
    if q:
        clauses.append("(title LIKE ? OR company LIKE ? OR tags LIKE ?)")
        params.extend([f"%{q}%"] * 3)
    for field, values in (("company", company), ("city", city), ("category", category), ("experience", experience)):
        if values:
            if field == "experience":
                values = ["不限制" if value == "不限" else value for value in values]
            placeholders = ",".join("?" for _ in values)
            if field == "city":
                clauses.append(f"""(city IN ({placeholders}) OR EXISTS (
                    SELECT 1 FROM json_each(jobs.cities) WHERE value IN ({placeholders})
                ))""")
                params.extend(values)
            else:
                clauses.append(f"{field} IN ({placeholders})")
            params.extend(values)
    where = ' AND '.join(clauses)
    count_sql = f"SELECT COUNT(*) FROM jobs WHERE {where}"
    params_for_rows = list(params)
    params_for_rows.extend([limit, offset])
    sql = f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?"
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
def sync_logs(limit: int = Query(20, ge=1, le=100), summary: bool = False):
    files = sorted(LOG_DIR.glob("sync_*.json"), reverse=True)[:limit]
    items = []
    for path in files:
        item = json.loads(path.read_text(encoding="utf-8"))
        if summary:
            item.pop("jobs", None)
        items.append(item)
    return {"items": items}


@app.get("/api/verification/logs")
def verification_logs(limit: int = Query(20, ge=1, le=100)):
    files = sorted(LOG_DIR.glob("verification_*.json"), reverse=True)[:limit]
    return {"items": [json.loads(path.read_text(encoding="utf-8")) for path in files]}


def run_sync(companies: list[str] | None = None):
    started = datetime.now(timezone.utc)
    started_perf = time.perf_counter()
    requested = list(dict.fromkeys(companies or COLLECTORS.keys()))
    reports = {}
    jobs, errors = collect_all(requested, reports=reports)
    now = datetime.now(timezone.utc).isoformat()
    with closing(connect()) as conn, conn:
        ids, added = write_jobs(conn, jobs, now)
    inserted = len(ids)
    finished = datetime.now(timezone.utc)
    summary = []
    for company in requested:
        company_jobs = [job for job in jobs if job.company == company]
        company_errors = [item["error"] for item in errors if item["company"] == company]
        item = {"company": company, "success_count": len(company_jobs), "failure_reasons": company_errors,
                "new_count": added[company], "updated_count": len(company_jobs) - added[company]}
        if company in reports:
            item["report"] = reports[company]
        summary.append(item)
    log_record = {
        "sync_id": started.strftime("%Y%m%dT%H%M%SZ"),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_ms": round((time.perf_counter() - started_perf) * 1000),
        "requested_companies": requested,
        "success_count": inserted,
        "new_count": sum(added.values()),
        "updated_count": inserted - sum(added.values()),
        "failure_count": len(errors),
        "company_summary": summary,
        "errors": errors,
        "jobs": [{"id": pk, "company": job.company, "title": job.title, "city": job.city,
                  "source": job.source, **({"external_id": job.external_id, "tags": job.tags,
                                            "cities": job.cities} if job.external_id else {})}
                 for pk, job in zip(ids, jobs)],
    }
    log_path = LOG_DIR / f"sync_{log_record['sync_id']}.json"
    pending = log_path.with_suffix(".tmp")
    pending.write_text(json.dumps(log_record, ensure_ascii=False, indent=2), encoding="utf-8")
    pending.replace(log_path)
    sync_state.update({"status": "completed", "collected": inserted, "errors": errors,
                       "updated_at": finished.isoformat(), "log_file": str(log_path.name)})


# 单服务模式下，FastAPI 同时提供前端文件和 API，避免 8080/8000 两个进程不同步。
app.mount("/", StaticFiles(directory=ROOT.parent, html=True), name="frontend")
