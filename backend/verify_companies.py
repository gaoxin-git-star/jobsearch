"""Run a live verification pass and persist an auditable JSON log."""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from collectors import COLLECTORS, CollectedJob, clean, get_html, links_from_html, normalize_city, normalize_experience

ROOT = Path(__file__).parent
LOG_DIR = ROOT / "logs"
DB_PATH = ROOT / "jobs.db"
SOURCES_PATH = ROOT / "company_sources.json"


def classify_failure(exc: Exception) -> str:
    """Map network failures to a stable label shown in the web log."""
    text = str(exc).lower()
    if isinstance(exc, TimeoutError) or "timeout" in text or "timed out" in text:
        return "timeout"
    if "403" in text or "captcha" in text or "waf" in text or "forbidden" in text:
        return "waf"
    if "502" in text or "bad gateway" in text:
        return "502"
    if "ssl" in text or "tls" in text or "certificate" in text or "legacy renegotiation" in text:
        return "ssl"
    if "connecterror" in text or "network" in text or "dns" in text:
        return "network"
    return "other"


def upsert(jobs: list[CollectedJob]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with sqlite3.connect(DB_PATH) as conn:
        for job in jobs:
            job.city = normalize_city(job.city)
            job.experience = normalize_experience(job.experience)
            conn.execute(
                """INSERT INTO jobs
                (id, company, title, city, category, experience, tags, date, description, responsibilities, requirements, benefits, source, first_seen_at, last_seen_at, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(id) DO UPDATE SET city=excluded.city, category=excluded.category,
                experience=excluded.experience, tags=excluded.tags, date=excluded.date,
                description=excluded.description, responsibilities=excluded.responsibilities,
                requirements=excluded.requirements, benefits=excluded.benefits,
                source=excluded.source, last_seen_at=excluded.last_seen_at, is_active=1""",
                (job.stable_id, job.company, job.title, job.city, job.category, job.experience,
                 json.dumps(job.tags, ensure_ascii=False), job.date, job.description,
                 job.responsibilities, job.requirements, job.benefits, job.source, now, now),
            )
        conn.commit()


def main() -> None:
    started = datetime.now(timezone.utc)
    started_perf = time.perf_counter()
    sources = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    records = []
    jobs_written = 0
    for source in sources:
        company = source["company"]
        item = {
            "rank": source.get("rank"),
            "company": company,
            "source_url": source.get("source_url", ""),
            "careers_url": source.get("careers_url", ""),
            "status": "skipped",
            "http_status": None,
            "job_count": 0,
            "reason": "未配置已核实公开招聘接口",
        }
        try:
            if company in COLLECTORS:
                jobs = COLLECTORS[company]()
                upsert(jobs)
                jobs_written += len(jobs)
                item.update({"status": "success" if jobs else "empty", "job_count": len(jobs), "reason": "官方结构化接口返回" if jobs else "官方接口返回空列表"})
            elif source.get("careers_url"):
                response_html = get_html(source["careers_url"])
                jobs = links_from_html(response_html, company, source["careers_url"])
                upsert(jobs)
                jobs_written += len(jobs)
                item.update({"status": "success" if jobs else "empty", "job_count": len(jobs), "reason": "页面结构化职位或招聘链接" if jobs else "页面未发现可确认职位"})
            else:
                records.append(item)
                continue
        except Exception as exc:
            item.update({"status": "failed", "failure_type": classify_failure(exc), "reason": f"{type(exc).__name__}: {exc}"})
        records.append(item)
    finished = datetime.now(timezone.utc)
    summary = {
        "verification_id": started.strftime("%Y%m%dT%H%M%SZ"),
        "started_at": started.isoformat(),
        "finished_at": finished.isoformat(),
        "duration_ms": round((time.perf_counter() - started_perf) * 1000),
        "source_count": len(sources),
        "checked_count": len(records),
        "success_count": sum(item["status"] == "success" for item in records),
        "empty_count": sum(item["status"] == "empty" for item in records),
        "failure_count": sum(item["status"] == "failed" for item in records),
        "skipped_count": sum(item["status"] == "skipped" for item in records),
        "jobs_written": jobs_written,
        "items": records,
    }
    path = LOG_DIR / f"verification_{summary['verification_id']}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: summary[k] for k in summary if k != "items"}, ensure_ascii=False, indent=2))
    print(path)


if __name__ == "__main__":
    main()
