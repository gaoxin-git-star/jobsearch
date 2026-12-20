from __future__ import annotations

import json
import sqlite3
import threading
import directory
from datetime import datetime, timezone
from contextlib import closing

from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from collectors import normalize_city, normalize_experience


ROOT = Path(__file__).parent
DB_PATH = ROOT / "jobs.db"
LOG_DIR = ROOT / "logs"
LOG_DIR.mkdir(exist_ok=True)

app = FastAPI(title="职位雷达 API", version="2.0.0")
app.add_middleware(GZipMiddleware, minimum_size=2048, compresslevel=3)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
sync_lock = threading.Lock()
sync_state = {"status": "idle", "collected": 0, "errors": [], "updated_at": None}


class SyncRequest(BaseModel):
    companies: list[str] | None = None


def connect():
    conn = sqlite3.connect(DB_PATH, timeout=30)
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
        directory.initialize(conn)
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
    with closing(connect()) as conn:
        conn.execute("BEGIN")
        return directory.overview(conn)


@app.get("/api/job-filters")
def job_filters():
    with closing(connect()) as conn:
        conn.execute("BEGIN")
        return directory.facets(conn)


@app.get("/api/jobs")
def list_jobs(
    q: str = Query(""),
    company: list[str] | None = Query(None),
    city: list[str] | None = Query(None),
    category: list[str] | None = Query(None),
    experience: list[str] | None = Query(None),
    sort: str = "id",
    limit: int = Query(500, ge=1, le=10000),
    offset: int = Query(0, ge=0),
):
    clauses = ["is_active=1"]
    params: list[str | int] = []
    if q:
        clauses.append(
            "(title LIKE ? OR company LIKE ? OR tags LIKE ? OR city LIKE ? OR category LIKE ?)"
        )
        params.extend([f"%{q}%"] * 5)
    for field, values in (
        ("company", company),
        ("city", city),
        ("category", category),
        ("experience", experience),
    ):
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
    where = " AND ".join(clauses)
    count_sql = f"SELECT COUNT(*) FROM jobs WHERE {where}"
    params_for_rows = list(params)
    params_for_rows.extend([limit, offset])
    order = {
        "newest": "date DESC, id DESC",
        "oldest": "COALESCE(date,'')='', date, id DESC",
        "company": "company, id DESC",
        "title": "title, id DESC",
    }.get(sort, "id DESC")
    sql = f"SELECT * FROM jobs WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?"
    with closing(connect()) as conn:
        conn.execute("BEGIN")
        total = conn.execute(count_sql, params).fetchone()[0]
        rows = conn.execute(sql, params_for_rows).fetchall()
    return {"items": [serialize(r) for r in rows], "total": total}


@app.post("/api/sync")
def sync_jobs(background_tasks: BackgroundTasks, request: SyncRequest | None = None):
    companies = request.companies if request else None
    known = {r["company"] for r in directory.sources()}
    if companies is not None and (not companies or set(companies) - known):
        raise HTTPException(400, "请指定企业库中的公司名称")
    with sync_lock:
        if sync_state["status"] == "running":
            return {"status": "running", "message": "已有同步任务在运行"}
        sync_state.clear()
        sync_state.update(
            status="running",
            collected=0,
            errors=[],
            updated_at=None,
            checked=0,
            source_count=len(set(companies or known)),
        )
    background_tasks.add_task(run_sync, companies)
    return {"status": "queued", "message": "同步任务已开始"}


@app.get("/api/sync/status")
def sync_status():
    return sync_state.copy()


@app.get("/api/sync/logs")
def sync_logs(limit: int = Query(20, ge=1, le=100), summary: bool = False):
    files = sorted(LOG_DIR.glob("sync_*.json"), reverse=True)[:limit]
    items = []
    for path in files:
        item = json.loads(path.read_text(encoding="utf-8"))
        item.setdefault("sync_id", path.stem[5:])
        if summary:
            item.pop("jobs", None)
        items.append(item)
    return {"items": items}


@app.get("/api/verification/logs")
def verification_logs(limit: int = Query(20, ge=1, le=100), summary: bool = False):
    files = sorted(LOG_DIR.glob("verification_*.json"), reverse=True)[:limit]
    items = []
    for path in files:
        log = json.loads(path.read_text(encoding="utf-8"))
        if "items" not in log:
            legacy = log.get("results", [])
            log["items"] = [
                dict(
                    r,
                    source_url=r.get("url"),
                    status={
                        "collected": "success",
                        "reachable_no_jobs": "unconfirmed",
                        "error": "failed",
                        "http_error": "failed",
                    }.get(r.get("status"), r.get("status", "pending")),
                )
                for r in legacy
            ]
            if summary:
                log.pop("results", None)
        if summary:
            for item in log["items"]:
                item.pop("ids", None)
            log.pop("legacy_hidden", None)
        items.append(log)
    return {"items": items}


def run_sync(companies: list[str] | None = None):
    def progress(checked, count, total, item):
        sync_state.update(
            checked=checked,
            source_count=count,
            collected=total,
            last_company=item["company"],
            updated_at=item["checked_at"],
        )

    try:
        init_db()
        log = directory.verify(companies, progress, DB_PATH, LOG_DIR)
        errors = [
            dict(company=r["company"], error=r["reason"])
            for r in log["items"]
            if r["status"] in ("failed", "partial")
        ]
        sync_state.update(
            status="completed",
            collected=log["jobs_written"],
            errors=errors,
            sync_id=log["verification_id"],
            updated_at=log["finished_at"],
            failure_count=log["failure_count"],
            partial_count=log["partial_count"],
        )
    except Exception as exc:
        error = directory.short_error(exc)
        directory.atomic_log(
            LOG_DIR / ("sync_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_error.json"),
            dict(finished_at=directory.now(), status="failed", errors=[error]),
        )
        sync_state.update(status="failed", errors=[error], updated_at=directory.now())


# Only serve the public application, never the SQLite database, logs or Python source.
@app.get("/", include_in_schema=False)
@app.get("/{asset}", include_in_schema=False)
def frontend(asset: str = "index.html"):
    if asset not in {
        "index.html",
        "app.js",
        "styles.css",
        "companies.html",
        "companies.js",
        "directory.css",
        "sync-logs.html",
        "logs.js",
        "directory-ui.js",
    }:
        raise HTTPException(404)
    return FileResponse(ROOT.parent / asset)
