"""One auditable pass over the company directory, shared by the API and CLI."""

import json
import os
import sqlite3
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from collectors import COLLECTORS
from job_store import write_jobs, ensure_job_columns
from recruitment import collect_source, short_error

ROOT = Path(__file__).parent
LOG_DIR = ROOT / "logs"
DB_PATH = ROOT / "jobs.db"


def now():
    return datetime.now(timezone.utc).isoformat()


def sources():
    return json.loads((ROOT / "company_sources.json").read_text(encoding="utf-8"))


def initialize(conn):
    ensure_job_columns(conn)
    conn.execute("""CREATE TABLE IF NOT EXISTS source_status(
        company TEXT PRIMARY KEY, checked_at TEXT NOT NULL, report TEXT NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_company_active ON jobs(company, is_active)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_jobs_active_date ON jobs(is_active, date DESC, id DESC)"
    )


def retire_legacy(conn):
    """Hide the original demo rows and old unstructured navigation/news imports, reversibly."""
    companies = [
        "中国人寿保险集团",
        "中国农业银行",
        "中国建筑集团",
        "中国铁路工程集团",
        "中国银行",
        "京东集团",
        "百度",
    ]
    marks = ",".join("?" for _ in companies)
    rows = conn.execute(
        f"""SELECT id,company,title FROM jobs WHERE is_active=1 AND COALESCE(external_id,'')=''
        AND (company IN ({marks}) OR
        source IN ('https://jobs.bytedance.com/zh/position/','https://careers.tencent.com/',
                   'https://talent.alibaba.com/','https://zhaopin.meituan.com/'))""",
        companies,
    ).fetchall()
    conn.executemany("UPDATE jobs SET is_active=0 WHERE id=?", ((r[0],) for r in rows))
    return [dict(id=r[0], company=r[1], title=r[2]) for r in rows]


def atomic_log(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf8")
    os.replace(temp, path)


def verify(names=None, progress=None, db_path=DB_PATH, log_dir=LOG_DIR):
    configs = sources()
    if names:
        chosen = set(names)
        configs = [r for r in configs if r["company"] in chosen]
        missing = chosen - {c["company"] for c in configs}
        if missing:
            raise ValueError("未知企业 " + ",".join(sorted(missing)))
    # Start longer, paginated integrations early. All configured entries are visited.
    configs.sort(
        key=lambda r: 0
        if r["company"] in COLLECTORS
        or any(
            k in str(r["entrypoints"])
            for k in ("hotjob.cn", "zhiye.com", "feishu.cn", "jd.com", "midea.com")
        )
        else 1
    )
    log_dir.mkdir(exist_ok=True, parents=True)
    started = datetime.now(timezone.utc)
    tick = time.monotonic()
    run = started.strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:6]
    path = log_dir / f"verification_{run}.json"
    log = dict(verification_id=run, started_at=started.isoformat(), source_count=len(configs), items=[])
    journal = path.with_suffix(".jsonl")
    total = added = 0
    with closing(sqlite3.connect(db_path, timeout=30)) as conn:
        with conn:
            initialize(conn)
            if not names:
                log["legacy_hidden"] = retire_legacy(conn)
        existing = set(r[0] for r in conn.execute("SELECT id FROM jobs"))
        with ThreadPoolExecutor(max_workers=10) as pool, journal.open("w", encoding="utf8") as stream:
            tasks = {pool.submit(collect_source, conf): conf for conf in configs}
            for future in as_completed(tasks):
                conf = tasks[future]
                name = conf["company"]
                jobs = []
                try:
                    collector = future.result()
                    item = collector.summary()
                    jobs = list(collector.jobs.values())
                except Exception as exc:
                    item = dict(
                        company=name,
                        rank=conf["rank"],
                        rank_2025=conf["rank_2025"],
                        status="failed",
                        reason=short_error(exc),
                        careers_url=conf["careers_url"],
                        source_url=conf["source_url"],
                        job_count=0,
                        attempts=[],
                        checked_at=now(),
                    )
                item.update(run=run, new_count=0, updated_count=0, retired_count=0)
                with conn:
                    if jobs:
                        ids, new = write_jobs(conn, jobs, item["checked_at"], existing=existing)
                        item.update(new_count=new[name], updated_count=len(ids) - new[name], ids=ids)
                        total += len(ids)
                        added += new[name]
                    if jobs or item["status"] == "empty":
                        # Only advertise jobs present in the most recent usable snapshot.
                        # Leave history intact when a site is inaccessible.
                        item["retired_count"] = conn.execute(
                            """UPDATE jobs SET is_active=0 WHERE
                            company=? AND is_active=1 AND COALESCE(last_seen_at,'')<>?""",
                            (name, item["checked_at"]),
                        ).rowcount
                    small = {k: v for k, v in item.items() if k != "ids"}
                    conn.execute(
                        "INSERT OR REPLACE INTO source_status VALUES(?,?,?)",
                        (name, item["checked_at"], json.dumps(small, ensure_ascii=False)),
                    )
                tasks.pop(future)  # Release completed batches while the remaining portals run.
                log["items"].append(item)
                stream.write(json.dumps(item, ensure_ascii=False) + "\n")
                stream.flush()
                if progress:
                    progress(len(log["items"]), len(configs), total, item)
    counts = Counter(x["status"] for x in log["items"])
    log.update(
        finished_at=now(),
        duration_ms=round((time.monotonic() - tick) * 1000),
        checked_count=len(log["items"]),
        success_count=counts["success"],
        partial_count=counts["partial"],
        failure_count=counts["failed"],
        empty_count=counts["empty"],
        skipped_count=0,
        jobs_written=total,
        new_count=added,
        updated_count=total - added,
    )
    log["items"].sort(key=lambda r: r.get("rank") or 500 + (r.get("rank_2025") or 501))
    atomic_log(path, log)
    sync_history(log, log_dir)
    journal.unlink(missing_ok=True)
    return log


def sync_history(log, log_dir=LOG_DIR):
    """Provide the v1 sync summary without duplicating the large verification log."""
    reports = []
    errors = []
    for item in log["items"]:
        reasons = [] if item["status"] not in ("failed", "partial") else [item["reason"]]
        report = next((a["report"] for a in item["attempts"] if a.get("report")), {})
        reports.append(
            dict(
                company=item["company"],
                success_count=item["job_count"],
                status=item["status"],
                new_count=item["new_count"],
                updated_count=item["updated_count"],
                failure_reasons=reasons,
                report=report,
            )
        )
        if reasons:
            errors.append(dict(company=item["company"], error=item["reason"]))
    summary = {k: v for k, v in log.items() if k not in ("items", "legacy_hidden")}
    summary.update(
        sync_id=log["verification_id"],
        success_count=log["jobs_written"],
        company_summary=reports,
        errors=errors,
    )
    atomic_log(log_dir / ("sync_" + log["verification_id"] + ".json"), summary)


def overview(conn):
    """Aggregate the same active rows and locations used by the search API."""
    reports = {
        name: json.loads(report)
        for name, report in conn.execute("SELECT company,report FROM source_status")
    }
    counts = Counter()
    categories = defaultdict(Counter)
    cities = defaultdict(Counter)
    latest = defaultdict(list)
    last_seen = {}
    example_titles = defaultdict(set)
    for name, city, places, category, title, date, seen in conn.execute("""
            SELECT company,city,cities,category,title,date,last_seen_at
            FROM jobs WHERE is_active=1 ORDER BY date DESC, id DESC"""):
        counts[name] += 1
        last_seen[name] = max(last_seen.get(name, ""), seen or "")
        if category:
            categories[name][category] += 1
        locations = json.loads(places) if places and places != "[]" else [city]
        cities[name].update(c for c in set(locations) if c and c != "待确认")
        if len(latest[name]) < 3 and title not in example_titles[name]:
            example_titles[name].add(title)
            latest[name].append(dict(title=title, date=date, city=city))

    def leaders(counter):
        return [dict(name=k, count=v) for k, v in counter.most_common(4)]

    items = []
    for conf in sources():
        name = conf["company"]
        report = reports.get(name, {})
        row = {
            **conf,
            **{k: v for k, v in report.items() if k not in ("attempts", "ids", "rank", "rank_2025")},
        }
        row.update(
            active_count=counts[name],
            last_seen_at=last_seen.get(name),
            status=report.get("status", "pending"),
            city_count=len(cities[name]),
            top_cities=leaders(cities[name]),
            top_categories=leaders(categories[name]),
            recent=latest[name],
        )
        items.append(row)
    return dict(items=items, total=len(items), year=2026)


def facets(conn):
    result = {}
    for column in ("company", "category"):
        result[column] = dict(
            conn.execute(f"""SELECT {column}, COUNT(*) FROM jobs
            WHERE is_active=1 AND {column}<>'' GROUP BY {column} ORDER BY COUNT(*) DESC""")
        )
    result["city"] = dict(
        conn.execute("""SELECT value, COUNT(DISTINCT j.id) FROM jobs j,
        json_each(CASE WHEN json_array_length(j.cities)>0 THEN j.cities ELSE json_array(j.city) END)
        WHERE is_active=1 AND value IS NOT NULL AND value<>'' GROUP BY value ORDER BY 2 DESC""")
    )
    return result
