"""Offline checks for the directory, shared sync path and public API."""

from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import directory
import main
from recruitment import Collector


class DirectoryTests(unittest.TestCase):
    def test_rosters(self):
        items = directory.sources()
        for key in ("rank", "rank_2025"):
            self.assertEqual(sorted(c[key] for c in items if c[key]), list(range(1, 501)))
        self.assertEqual(len(items), len(set(r["company"] for r in items)))
        self.assertTrue(
            all(c["enabled"] and c["source_url"].startswith(("https://", "http://")) for c in items)
        )

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.config = directory.sources()[0]

    def sample(self, state):
        c = Collector(self.config, None)

        def fetch(page, count):
            if state == "failed" or (state == "partial" and page == 1):
                raise httpx.ReadTimeout("request timeout")
            if state == "empty":
                return 0, []
            return 3 if state == "partial" else 2, [
                {"id": "1", "title": "搜索算法工程师"},
                {"id": "2", "title": "测试岗位（勿投递）"},
            ]

        def parse(row):
            c.put(row["id"], row["title"], ["深圳市", "北京市"], "https://example.com/position/1")

        c.attempt("测试入口", self.config["source_url"], lambda _: c.paginate(fetch, parse, "id"))
        return c

    def test_v1_history(self):
        log = self.folder / "verification_old.json"
        log.write_text('{"results":[{"company":"A","status":"error"}]}', encoding="utf8")
        with patch.object(main, "LOG_DIR", self.folder):
            item = main.verification_logs(1, True)["items"][0]["items"][0]
            self.assertEqual(item["status"], "failed")

    def test_repeated_pages_are_partial(self):
        c = Collector(self.config, None)
        c.attempt(
            "测试入口",
            self.config["source_url"],
            lambda _: c.paginate(
                lambda p, n: (3, [{"id": "1"}]),
                lambda row: c.put("1", "产品经理", "上海", "https://example.com/1"),
                "id",
            ),
        )
        self.assertEqual(c.summary()["status"], "partial")
        self.assertIn("分页结果重复", c.summary()["reason"])

    def test_sync_and_directory(self):
        company = self.config["company"]
        with (
            patch.object(main, "DB_PATH", self.folder / "test.db"),
            patch.object(main, "LOG_DIR", self.folder),
            patch.object(main, "sync_state", {"status": "idle"}),
            TestClient(main.app) as client,
        ):
            self.assertEqual(client.get("/api/health").json()["active_jobs"], 0)
            self.assertEqual(
                client.post("/api/sync", json={"companies": ["错误名称"]}).status_code, 400
            )
            self.assertEqual(client.get("/backend/jobs.db").status_code, 404)
            for status, active in [("success", 1), ("partial", 1), ("failed", 1), ("empty", 0)]:
                with patch.object(directory, "collect_source", return_value=self.sample(status)):
                    start = client.post("/api/sync", json={"companies": [company]})
                self.assertEqual(start.json()["status"], "queued")
                self.assertEqual(client.get("/api/sync/status").json()["status"], "completed")
                overview = client.get("/api/companies").json()["items"][0]
                self.assertEqual(overview["active_count"], active)
                self.assertEqual(overview["status"], status)
                self.assertEqual(overview["city_count"], active * 2)
                jobs = client.get(
                    "/api/jobs", params={"company": company, "city": "北京", "sort": "newest"}
                ).json()
                self.assertEqual(jobs["total"], active)
                if active:
                    self.assertEqual(client.get("/api/job-filters").json()["city"]["北京"], 1)
                    self.assertEqual(jobs["items"][0]["title"], "搜索算法工程师")
            logs = client.get("/api/verification/logs?summary=true").json()["items"]
            self.assertEqual(len(logs), 4)
            self.assertTrue(all("ids" not in log["items"][0] for log in logs))
            self.assertEqual(len(client.get("/api/sync/logs").json()["items"]), 4)
            self.assertFalse(list(self.folder.glob("*.jsonl")))
            with closing(sqlite3.connect(main.DB_PATH)) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)


if __name__ == "__main__":
    unittest.main()
