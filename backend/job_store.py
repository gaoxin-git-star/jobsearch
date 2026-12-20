"""Shared SQLite writes for the sync API and the company verifier."""
import json
import sqlite3
from collections import Counter
from urllib.parse import parse_qs, urlsplit


def ensure_job_columns(conn: sqlite3.Connection):
    existing = {row[1] for row in conn.execute("PRAGMA table_info(jobs)")}
    for name in ("description", "responsibilities", "requirements", "benefits",
                 "external_id", "date_kind", "cities"):
        if name not in existing:
            default = "[]" if name == "cities" else ""
            conn.execute(f"ALTER TABLE jobs ADD COLUMN {name} TEXT DEFAULT '{default}'")


def _ad_id(url):
    # The old /portal5/ URLs use jobId for the advertisement identifier.
    query = parse_qs(urlsplit(url).query)
    return (query.get("advertisementId") or query.get("jobId") or [None])[0]


def write_jobs(conn, jobs, now, *, existing=None):
    """Return persisted IDs and new row counts, preserving bookmarks on upgrade."""
    ensure_job_columns(conn)
    if existing is None:
        existing = {r[0] for r in conn.execute("SELECT id FROM jobs")}
    requirements, legacy_ads = {}, {}
    if any(j.company == "华为" for j in jobs):
        for pk, external_id, url in conn.execute("SELECT id, external_id, source FROM jobs WHERE company='华为'"):
            if external_id:
                requirements[external_id] = pk
            elif ad := _ad_id(url):
                legacy_ads[ad] = pk
    new = Counter()
    ids = []
    for job in jobs:
        pk = job.stable_id
        if job.company == "华为" and job.external_id:
            pk = requirements.get(job.external_id, legacy_ads.get(_ad_id(job.source), pk))
            requirements[job.external_id] = pk
        if pk not in existing:
            new[job.company] += 1
            existing.add(pk)
        ids.append(pk)
        conn.execute("""
            INSERT INTO jobs
              (id, company, title, city, category, experience, tags, date, description,
               responsibilities, requirements, benefits, source, first_seen_at, last_seen_at,
               external_id, cities, date_kind, is_active)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            ON CONFLICT(id) DO UPDATE SET
              title=excluded.title, city=excluded.city, category=excluded.category,
              experience=excluded.experience, tags=excluded.tags, date=excluded.date,
              description=COALESCE(NULLIF(excluded.description, ''), jobs.description),
              responsibilities=COALESCE(NULLIF(excluded.responsibilities, ''), jobs.responsibilities),
              requirements=COALESCE(NULLIF(excluded.requirements, ''), jobs.requirements),
              benefits=COALESCE(NULLIF(excluded.benefits, ''), jobs.benefits),
              source=excluded.source, last_seen_at=excluded.last_seen_at, is_active=1,
              external_id=excluded.external_id, cities=excluded.cities, date_kind=excluded.date_kind
            """, (pk, job.company, job.title, job.city, job.category, job.experience,
                  json.dumps(job.tags, ensure_ascii=False), job.date, job.description,
                  job.responsibilities, job.requirements, job.benefits, job.source, now, now,
                  job.external_id, json.dumps(job.cities, ensure_ascii=False), job.date_kind))
    return ids, new
