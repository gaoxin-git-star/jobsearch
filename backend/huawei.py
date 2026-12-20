"""Public Huawei Careers listings, with one record per hiring requirement."""
from __future__ import annotations

import re
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx

from collectors import (
    HEADERS, CollectedJob, JobBatch, classify_error, clean, detail_text,
    infer_category, infer_experience, normalize_city, request_with_retries,
)

SITE = "https://career.huawei.com"
API = "https://apigw-dgg-b0.huawei.com/api/apig/channelhw/recruitmentPosition/pub"
# Public app identifier and tenant used by the career.huawei.com list components.
APP_ID = "app_000000035886"
LEGACY = SITE + "/reccampportal/services/portal/portalpub/getJob/newHr/page"
PAGE_SIZE = 100
CITY_NAMES = {
    "Sao Paulo": "圣保罗", "Kuala Lumpur": "吉隆坡", "Singapore": "新加坡",
    "Buenos Aires": "布宜诺斯艾利斯", "Lima": "利马", "Mexico City": "墨西哥城",
    "Dubai": "迪拜", "Cairo": "开罗", "Global": "全球",
}


def _api(client, locale, action, body):
    headers = {
        "Origin": SITE, "Referer": SITE + "/", "X-HW-ID": APP_ID,
        "x-jalor-tenantAlias": "hcm", "x-language": locale, "x-alb-gray": "prod",
        "x-Referer": SITE + ("/cn" if locale == "zh_CN" else "/en"),
    }
    response = request_with_retries(
        client, "POST", f"{API}/{action}", headers=headers,
        params={"X-HW-ID": APP_ID}, json=body,
    )
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError(f"{action} 未返回 JSON 对象")
    if payload.get("status") != "SUCCESS" or "data" not in payload:
        raise ValueError(f"{action} 返回异常 {str(payload.get('errors'))[:180]}")
    return payload["data"]


def _page(client, locale, campus, legacy, page):
    params = {"curPage": page, "pageSize": PAGE_SIZE}
    if not legacy:
        params["jobType"] = "CR" if campus else "SR"
        if campus:
            # Omitting CAMPUS drops an entire recruitment scenario.
            params["recruitScenarioTag"] = "CAMPUS"
        return _api(client, locale, "getJobPage", params)

    section = "campus" if campus else "social"
    params.update(language=locale, jobType="0" if campus else "1",
                  orderBy="ISS_STARTDATE_DESC_AND_IS_HOT_JOB" if campus else "P_COUNT_DESC")
    if not campus:
        params["searchType"] = 1
    return request_with_retries(
        client, "GET", f"{LEGACY}/{PAGE_SIZE}/{page}", params=params,
        headers={"Referer": f"{SITE}/reccampportal/portal5/{section}-recruitment.html"},
    ).json()


def _pages(client, locale, campus, legacy, stats):
    page = 1
    seen_ads = set()
    while True:
        payload = _page(client, locale, campus, legacy, page)
        if not isinstance(payload, dict) or not {"pageVO", "result"} <= payload.keys():
            raise ValueError("列表缺少分页或职位字段")
        meta, rows = payload["pageVO"], payload["result"]
        if page == 1 and meta is None and rows is None:
            stats["total"] = 0
            return
        if not isinstance(meta, dict) or not isinstance(rows, list):
            raise ValueError("分页数据无效")
        total, pages = int(meta["totalRows"]), int(meta["totalPages"])
        if page == 1:
            stats["total"] = total
        if total != stats["total"] or int(meta["curPage"]) != page:
            raise ValueError(f"第 {page} 页的页码或总数发生变化")
        stats["pages"] += 1
        stats["fetched"] += len(rows)
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"第 {page} 页的职位格式无效")
            ad = row.get("jobId" if legacy else "advertisementId")
            if not ad:
                raise ValueError(f"第 {page} 页缺少广告编号")
            if str(ad) not in seen_ads:
                seen_ads.add(str(ad))
                yield row
        if page >= pages or not rows or len(seen_ads) == total:
            break
        if page >= total:
            raise ValueError(f"第 {page} 页的分页信息异常")
        page += 1
    if len(seen_ads) != stats["total"]:
        raise ValueError(f"官网 {stats['total']} 条，实际读取 {len(seen_ads)} 个广告编号")


def _locations(row, locale):
    place = clean(row.get("workPlace") or row.get("jobCity") or row.get("jobArea"))
    if place:
        parts = re.split(r"[,，;；、]", place)
        if locale == "zh_CN":
            parts = [c for part in parts for c in part.split("/") if c.strip() != "中国"]
        else:
            parts = [part.rsplit("/", 1)[-1] for part in parts]
    else:
        parts = [s.rsplit("-", 1)[-1] for s in re.split("[,;]", row.get("jobAddress") or "")]
    cities = [normalize_city(CITY_NAMES.get(c.strip(), c.strip())) for c in parts if c.strip()]
    return list(dict.fromkeys(cities)) or ["待确认"]


def _experience(row, campus):
    if campus:
        return "应届/实习"
    value = str(row.get("workYear") or "")
    if value.isdigit():
        for minimum, label in [(10, "10年以上"), (5, "5-10年"), (3, "3-5年"), (1, "1-3年")]:
            if int(value) >= minimum:
                return label
    return infer_experience(row.get("jobRequire") or "")


def _text(value):
    text = detail_text(value)
    if text in ("/", "-", "暂无") or text.startswith(("请您详见岗位意向", "详见岗位意向")):
        return ""
    return re.sub(r"(?m)^(?:JOB_RESPONSIBILITIES|SUPPLEMENTAL_ROLES)_LABEL\s*", "", text)


def _enrich(client, locale, ad, requirement, job, stats):
    # Many campus listings publish the actual text only under position intentions.
    if not job.responsibilities or not job.requirements:
        if "校招" in job.tags and locale == "zh_CN":
            options = _api(client, locale, "getPositionIntentionList", {"jobId": int(requirement)})
            if not isinstance(options, list) or not options:
                raise ValueError("未返回岗位意向")
            duties, demands = [], []
            for option in options:
                if not isinstance(option, dict):
                    raise ValueError("岗位意向格式无效")
                name = clean(option.get("positionIntention"))
                location = clean(option.get("jobPlaceName"))
                heading = f"【{name}】" + (f" {location}" if location else "")
                for lines, key in [(duties, "jobResponsibilities"), (demands, "jobDemand")]:
                    text = _text(option.get(key))
                    if text:
                        lines.append(f"{heading}\n{text}")
            job.responsibilities = "\n\n".join(duties) or job.responsibilities
            job.requirements = "\n\n".join(demands) or job.requirements
            stats["intentions"] += len(options)
        else:
            data = _api(client, locale, "getRecruitmentPositionDetail", {"advertisementId": int(ad)})
            if not isinstance(data, dict) or str(data.get("jobId")) != requirement:
                raise ValueError("职位详情与列表编号不符")
            job.responsibilities = _text(data.get("mainBusiness")) or job.responsibilities
            job.requirements = _text(data.get("jobRequire")) or job.requirements
        if not job.responsibilities or not job.requirements:
            raise ValueError("官网详情缺少岗位职责或任职要求")
        stats["enriched"] += 1


def _record_error(batch, label, exc):
    batch.errors.append({"company": "华为", "failure_type": classify_error(exc),
                         "error": f"{label} · {type(exc).__name__} {exc}"[:420]})


def collect() -> JobBatch:
    batch = JobBatch()
    report = batch.report
    report.update(channels=[], events=[], duplicates=0, enriched=0, intentions=0)
    by_id = {}
    counts = Counter()
    today = datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    with httpx.Client(headers={**HEADERS, "Accept": "application/json"},
                      timeout=httpx.Timeout(30, connect=10), follow_redirects=True) as client:
        # Prefer Chinese copy, then the current site within each language.
        for locale in ("zh_CN", "en_US"):
            for legacy in (False, True):
                for campus in (False, True):
                    kind = "校招" if campus else "社招"
                    lang = "cn" if locale == "zh_CN" else "en"
                    label = ("旧版" if legacy else "新版") + ("中文" if lang == "cn" else "英文") + kind
                    stats = dict(name=label, total=None, pages=0, fetched=0, kept=0, duplicates=0, excluded=0)
                    report["channels"].append(stats)
                    try:
                        for row in _pages(client, locale, campus, legacy, stats):
                            # Legacy jobId == new advertisementId. The requirement ID
                            # stays the same across advertisements and translations.
                            ad = str(row["jobId" if legacy else "advertisementId"])
                            req = row.get("jobRequirementId" if legacy else "jobId")
                            title = clean(row.get("jobName") or row.get("jobname") or row.get("nameCn"))
                            if not req or not title or not ad.isdigit() or not str(req).isdigit():
                                _record_error(batch, label, ValueError(f"广告 {ad} 缺少有效编号或标题"))
                                continue
                            req = str(req)
                            source = f"{SITE}/{lang}/job-details?advertisementId={ad}"
                            scenario = clean(row.get("scenarioName"))
                            if campus and (scenario == "夏令营/冬令营" or str(row.get("scenarioCode")) == "2"):
                                report["events"].append({"title": title, "source": source})
                                stats["excluded"] += 1
                                continue
                            if (row.get("validStatus") in (0, "0")
                                    or (row.get("expirationDate") or "9999-12-31")[:10] < today
                                    or (row.get("effectiveDate") or "")[:10] > today):
                                stats["excluded"] += 1
                                continue
                            if req in by_id:
                                stats["duplicates"] += 1
                                report["duplicates"] += 1
                                continue
                            cities = _locations(row, locale)
                            tags = [kind]
                            if campus and scenario:
                                tags.append({"Fresh Graduates": "应届生", "Interns": "实习生"}.get(scenario, scenario))
                            if lang == "en":
                                tags.append("英文")
                            published = row.get("releaseDate") or row.get("issuanceStartDate")
                            date = published or row.get("lastUpdateDate") or ""
                            job = CollectedJob(
                                "华为", title, cities[0],
                                clean(row.get("categoryName") or row.get("jobFamilyName")) or infer_category(title),
                                _experience(row, campus), tags, date[:10], source,
                                responsibilities=_text(row.get("mainBusiness")),
                                requirements=_text(row.get("jobRequire")),
                                external_id=req, cities=cities,
                                date_kind="更新" if date and not published else "",
                            )
                            try:
                                _enrich(client, locale, ad, req, job, report)
                            except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                                _record_error(batch, f"{label} 广告 {ad} 详情", exc)
                            job.description = "\n\n".join(filter(None, (job.responsibilities, job.requirements)))
                            by_id[req] = job
                            stats["kept"] += 1
                            counts[kind] += 1
                            if campus:
                                counts[tags[1] if scenario else "校招未细分"] += 1
                    except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
                        _record_error(batch, f"{label} 第 {stats['pages'] + 1} 页", exc)
    batch.extend(by_id.values())
    report["counts"] = dict(counts)
    if not batch and not batch.errors:
        _record_error(batch, "华为", ValueError("所有入口均未返回在招岗位，请核实官网"))
    return batch
