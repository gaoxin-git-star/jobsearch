"""Offline regression tests for Huawei's public list, detail and storage contracts."""
import sqlite3
import unittest
from unittest.mock import patch

import httpx
import huawei
from job_store import write_jobs


def listing(rows, page=1, pages=1, total=None):
    return {"pageVO": {"totalRows": len(rows) if total is None else total,
                       "totalPages": pages, "curPage": page}, "result": rows}


def position(ad, req, **fields):
    return dict({"advertisementId": ad, "jobId": req, "jobName": "算法工程师",
                 "workPlace": "深圳/杭州", "lastUpdateDate": "2026-01-02",
                 "mainBusiness": "负责算法设计", "jobRequire": "熟悉 Python"}, **fields)


class HuaweiTests(unittest.TestCase):
    @patch("huawei._api")
    def test_current_site_request(self, api):
        huawei._page(None, "zh_CN", False, False, 6)
        api.assert_called_with(None, "zh_CN", "getJobPage",
                               {"curPage": 6, "pageSize": 100, "jobType": "SR"})
        huawei._page(None, "zh_CN", True, False, 2)
        api.assert_called_with(None, "zh_CN", "getJobPage",
                               {"curPage": 2, "pageSize": 100, "jobType": "CR",
                                "recruitScenarioTag": "CAMPUS"})

    @patch("huawei._api")
    @patch("huawei._page")
    def test_pagination_duplicates_events_and_intentions(self, page, api):
        def responses(client, locale, campus, legacy, number):
            if legacy:
                if campus:
                    return {"pageVO": None, "result": None}
                return listing([position(42, 42, jobRequirementId=102)])
            if locale == "en_US":
                return listing([] if campus else [position(33, 101)])
            if not campus:
                return listing([position(number, 99 + number)], number, 2, 2)
            return listing([position(40, 103, scenarioName="实习生", mainBusiness="请您详见岗位意向"),
                            position(41, 104, scenarioCode="2"),
                            position(43, 105, expirationDate="2001-01-01")])
        page.side_effect = responses
        api.return_value = [{"positionIntention": "推理优化", "jobPlaceName": "深圳",
                             "jobResponsibilities": "性能调优", "jobDemand": "熟悉算子开发"}]
        jobs = huawei.collect()
        self.assertEqual(jobs.errors, [])
        self.assertEqual(len(jobs.report["channels"]), 8)
        self.assertEqual(jobs.report["channels"][0]["pages"], 2)
        self.assertEqual(jobs.report["duplicates"], 2)
        self.assertEqual(len(jobs.report["events"]), 1)
        self.assertEqual(jobs.report["counts"], {"社招": 3, "校招": 1, "实习生": 1})
        self.assertEqual({j.external_id for j in jobs}, {"100", "101", "102", "103"})
        self.assertEqual(jobs[0].cities, ["深圳", "杭州"])
        self.assertEqual(jobs[0].date_kind, "更新")
        self.assertIn("推理优化", jobs[2].responsibilities)
        self.assertIn("熟悉算子开发", jobs[2].requirements)
        api.assert_called_once_with(unittest.mock.ANY, "zh_CN", "getPositionIntentionList", {"jobId": 103})

    @patch("huawei._page")
    def test_partial_failure_preserves_jobs_and_records_page(self, page):
        page.side_effect = [listing([position(1, 100)], 1, 2, 2), httpx.ReadTimeout("timed out"),
                            listing([position(2, 101)], total=2)] + [listing([])] * 6
        jobs = huawei.collect()
        self.assertEqual(len(jobs), 2)
        self.assertEqual(len(jobs.errors), 2)
        self.assertIn("新版中文社招 第 2 页", jobs.errors[0]["error"])
        self.assertEqual(jobs.errors[0]["failure_type"], "timeout")
        self.assertIn("实际读取 1", jobs.errors[1]["error"])

    def test_storage_preserves_legacy_ids_and_first_seen(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("""CREATE TABLE jobs (id INTEGER PRIMARY KEY, company, title, city,
                   category, experience, tags, date, source, first_seen_at, last_seen_at, is_active)""")
        db.execute("""INSERT INTO jobs (id,company,source,first_seen_at)
                   VALUES (27,'华为','https://career.huawei.com/portal5/detail?jobId=300','old')""")
        job = huawei.CollectedJob("华为", "算法", "杭州", "研发", "不限制", [], "2026-01-01",
                                  "https://career.huawei.com/cn/job-details?advertisementId=300",
                                  cities=["杭州", "深圳"], external_id="400")
        ids, added = write_jobs(db, [job], "first")
        self.assertEqual((ids, added["华为"]), ([27], 0))
        job.title = "新标题"
        job.source = job.source.replace("300", "301")
        ids, added = write_jobs(db, [job], "second")
        self.assertEqual((ids, added["华为"]), ([27], 0))
        self.assertEqual(db.execute("SELECT id,title,first_seen_at,last_seen_at FROM jobs").fetchall(),
                         [(27, "新标题", "old", "second")])


if __name__ == "__main__":
    unittest.main()
