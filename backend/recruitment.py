"""Company directory collectors. Only configured public portals can contribute jobs."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup

import extra_sources
from collectors import (
    COLLECTORS,
    HEADERS,
    CollectedJob,
    JobBatch,
    clean,
    detail_text,
    infer_category,
    infer_experience,
    normalize_city,
    classify_error,
)

CN = timezone(timedelta(hours=8))
SPECIAL = {"京东集团", "美的集团"}
PORTALS = (".zhiye.com", ".hotjob.cn", ".jobs.feishu.cn")
NAV = re.compile(
    r"^.$|^[0-9]+$|请勿投|勿投递|人才库|内部测试|测试专用|^测试(?:岗位?|[0-9]+)?(?:$|[（(])|招聘公告|招聘简章|招聘启事|招聘动态|招聘流程|招聘计划|招聘信息|招聘帮助|岗位查询|招聘首页|点击|进入官网|查看更多|岗位列表|职位列表|宣讲会|录用公示|拟录用|投递简历|投递入口|^.{0,5}招聘$|^加入我们$|招聘会|求职指南|^搜索(?:岗位|职位)?$|专场招聘|内推码"
)
POSITION = re.compile(
    r"岗$|工程师|经理|设计师|管培生|专员|研究员|分析师|总监|实习生|开发|顾问|运维|技术员|会计|主管|助理|操作工|总裁|工程技术|负责人|工程管理|业务员|储备干部|培训生|销售|电工|技师|医师|行政|管理师|专家|工程岗|审计|采购员|Engineer|Analyst|Specialist|Manager|Intern\b",
    re.I,
)


def public_url(url):
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path.split(";jsessionid")[0], "", ""))


def short_error(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code} {exc.response.reason_phrase}"
    msg = re.sub(r"https?://\S+", "", str(exc).split("\n")[0])
    return f"{type(exc).__name__} {msg}".strip()[:220]


def location_label(part):
    label = {"CN-Shenzhen-HyQ": "深圳", "UK-London": "伦敦"}.get(part, part)
    label = re.sub(r"^(?:.+自治州|.+盟|海外国家)-", "", label)
    return label.removesuffix("-远程")


def cities(raw):
    items = raw if isinstance(raw, list) else [raw]
    result = []
    for label in items:
        for part in re.split("[,;，；、/|]", str(label or "")):
            if "..." in part or "…" in part:
                continue
            bits = [s.strip() for s in re.split(r"·|(?<=[省市区])-|(?<=国外)-", part) if s.strip()]
            if not bits:
                continue
            text = next((s for s in bits if s.endswith("市")), bits[1] if len(bits) > 1 else bits[0])
            text = re.sub(r"^(?:中国|国内)[- ]|^.{2,4}省(?=.{2,6}市)", "", text)
            city = location_label(normalize_city(text))
            if (
                city not in ("待确认", "不限", "其他", "全国", "全球不限", "无", "中国", "海外", "国外")
                and len(city) <= 36
                and re.fullmatch(r"[\u3400-\u9fffA-Za-z \-\.]+", city)
                and not re.search(
                    r"详见|为准|服从|工作地点|分公司|根据|具体|岗位|意向|待定|项目部", city
                )
            ):
                result.append(city)
    return list(dict.fromkeys(result)) or ["待确认"]


def date_of(value):
    if not value:
        return ""
    if isinstance(value, (int, float)) or str(value).isdigit() and len(str(value)) == 13:
        return datetime.fromtimestamp(int(value) / 1000, CN).date().isoformat()
    match = re.match(r"(20\d\d)[-./年](\d{1,2})[-./月](\d{1,2})", str(value))
    return "%04d-%02d-%02d" % tuple(map(int, match.groups())) if match else ""


def text(value):
    if not value:
        return ""
    if isinstance(value, list):
        return "、".join(map(str, value))
    return detail_text(value) if "<" in str(value) else str(value).strip()


class Collector:
    def __init__(self, config, client):
        self.config, self.client = config, client
        self.name = config["company"]
        self.jobs = {}
        self.attempts = []
        self.handled = set()
        self.seen_ads = set()
        self.warnings = []
        self.confirmed_empty = False
        self.complete = True
        self.today = datetime.now(CN).date().isoformat()
        self.rejected = 0

    def request(self, url, **kwargs):
        method = "POST" if "data" in kwargs or "json" in kwargs else "GET"
        if self.current.get("endpoint") != public_url(url):
            self.current["endpoint"] = public_url(url)
        for i in range(2):
            try:
                r = self.client.request(method, url, **kwargs)
                self.current["http_status"] = r.status_code
                r.raise_for_status()
                return r
            except httpx.HTTPError as exc:
                if i or getattr(getattr(exc, "response", None), "status_code", 0) in (
                    400,
                    401,
                    403,
                    404,
                    429,
                ):
                    raise
                self.current["retries"] = self.current.get("retries", 0) + 1
                time.sleep(0.6)

    def attempt(self, name, url, function, structured=True):
        current = self.current = dict(channel=name, url=public_url(url), pages=0, read=0)
        self.attempts.append(current)
        before = len(self.jobs)
        tick = time.monotonic()
        try:
            function(url)
            if current.get("total") == 0 and structured:
                self.confirmed_empty = True
                current["reason"] = "公开接口明确返回 0 条"
            elif len(self.jobs) == before and not current.get("reason"):
                current["reason"] = (
                    "仅有重复、失效或非职位记录" if current["read"] else "未解析到可核实的在招职位"
                )
        except Exception as exc:
            current["failure_type"] = classify_error(exc)
            current["reason"] = short_error(exc)
            if structured:
                self.complete = False
                self.warnings.append(
                    f"{name} {urlsplit(url).hostname} 第 {current['pages'] + 1} 页 · {current['reason']}"
                )
        if self.attempts[-1] is not current:
            self.attempts.remove(current)
            return
        current.update(
            kept=len(self.jobs) - before, duration_ms=round((time.monotonic() - tick) * 1000)
        )

    def put(
        self,
        identity,
        title,
        location,
        source,
        date="",
        category="",
        kind="",
        duties="",
        demand="",
        org="",
        experience="",
        benefits="",
        expires="",
    ):
        title = clean(str(title or ""))
        if (
            not identity
            or str(identity).endswith((":None", ":"))
            or not title
            or NAV.search(title)
            or urlsplit(source).scheme not in ("http", "https")
            or (date_of(expires) and date_of(expires) < self.today)
            or (date_of(date) and date_of(date) > self.today)
        ):
            self.rejected += 1
            return
        if self.name.startswith("TCL") and identity.startswith("dy:"):
            business = str(org or "")
            group = (
                "TCL科技"
                if re.search("TCL科技|华星|中环|工业研究院|格创东智", business)
                else (
                    "TCL实业"
                    if re.search(
                        "TCL实业|空调事业部|白家电|泛智屏|移动终端|茂佳|雷鸟|AIoT|光伏科技|通力股份",
                        business,
                    )
                    else ""
                )
            )
            if not group or not self.name.startswith(group):
                self.rejected += 1
                return
        if self.name.startswith("三一") and identity.startswith("bs:"):
            energy = bool(re.search("重能|风机|风电|风场", str(org or "") + title))
            if energy != self.name.startswith("三一重能"):
                self.rejected += 1
                return
        if identity.startswith(("tx:",)):
            if source in self.seen_ads:
                self.rejected += 1
                return
            self.seen_ads.add(source)
        if identity.startswith("bs:"):
            number = identity.split(":")[-1]
            if number in self.seen_ads:
                return
            self.seen_ads.add(number)
        if identity in self.jobs:
            return
        places = cities(location)
        category = clean(str(category or ""))
        if (
            not category
            or category.isdigit()
            or category in ("其他", "无", "不限")
            or len(category) > 32
        ):
            category = infer_category(title)
        tags = [str(t)[:45] for t in [kind, org] if t and isinstance(t, str)]
        exp = (
            "应届/实习"
            if re.search("实习|校园|校招|应届", str(kind) + title)
            else infer_experience(str(experience or demand or ""))
        )
        self.jobs[identity] = CollectedJob(
            self.name,
            title,
            places[0],
            category,
            exp,
            tags,
            date_of(date),
            source,
            responsibilities=text(duties),
            requirements=text(demand),
            benefits=text(benefits),
            external_id=identity,
            cities=places,
        )

    def paginate(self, fetch, parse, key):
        seen = set()
        page = 0
        while True:
            total, rows = fetch(page, len(seen))
            if not isinstance(rows, list) or total is None or int(total) < 0:
                raise ValueError("职位接口缺少总数或列表")
            total = int(total)
            self.current.update(total=total, pages=page + 1, read=self.current["read"] + len(rows))
            count = len(seen)
            for row in rows:
                ident = row.get(key)
                if not ident:
                    raise ValueError(f"第 {page + 1} 页缺少 {key}")
                seen.add(ident)
                parse(row)
            if len(seen) >= total:
                return
            if len(seen) == count or self.current["read"] >= total + len(rows) * 2:
                raise ValueError(f"分页结果重复或提前结束，官网 {total} 条，取得 {len(seen)} 条")
            page += 1
            time.sleep(0.12)

    def beisen(self, url):
        base = "https://" + urlsplit(url).netloc
        html = self.request(url).text
        match = re.search(r'"PortalId"\s*:\s*"([a-f0-9-]+)"', html, re.I)
        if not match:
            if "Not Found" in html[:500]:
                raise ValueError("北森站点已失效或已迁移")
            return self.legacy(url, html)
        tenant = urlsplit(url).hostname.partition(".")[0]
        if match[1] in self.handled:
            self.current["reason"] = "招聘站点编号重复，已合并"
            return
        self.handled.add(match[1])
        paths = dict(re.findall(r'"(/[\w-]+/detail)"\s*:\s*"(/[^"]+?)"', html.replace('\\"', '"')))

        def fetch(index, count):
            fields = "LocId LocNames Category Org PostDate EndTime ClassificationOne YearsOfWorking Welfare Degree Salary Duty Require".split()
            data = self.request(
                base + "/api/Jobad/GetJobAdPageList",
                json=dict(
                    PageIndex=index,
                    PageSize=100,
                    PortalId=match[1],
                    SpecialType=0,
                    KeyWords="",
                    DisplayFields=fields,
                ),
                headers={"Origin": base, "Referer": base + "/jobs"},
            ).json()
            if data.get("Code") != 200:
                raise ValueError(str(data.get("Message", "未正常返回职位"))[:90])
            return data["Count"], data["Data"] or []

        def parse(d):
            kind = {1: "social", 2: "campus", 3: "intern"}.get(d["CategoryId"], str(d["CategoryId"]))
            path = f"/{kind}/detail"
            dest = paths.get(path, "")
            link = (
                dest.replace("$" + "{jobAdId}", d["Id"])
                if "$" + "{jobAdId}" in dest and not dest.startswith("//")
                else path + "?jobAdId=" + d["Id"]
            )
            self.put(
                f"bs:{tenant}:{d['JobAdId']}",
                d["JobAdName"],
                d.get("LocNames"),
                base + link,
                d.get("PostDate"),
                d.get("ClassificationOne"),
                d.get("Category"),
                d.get("Duty"),
                d.get("Require"),
                d.get("Org"),
                d.get("YearsOfWorking"),
                d.get("Welfare"),
                d.get("EndTime"),
            )

        self.paginate(fetch, parse, "JobAdId")

    def dayee(self, url):
        domain = urlsplit(url).hostname
        if "/wt/" in url:
            return extra_sources.old_dayee(self, url)
        if domain != "wecruit.hotjob.cn":
            data = self.request(
                "https://" + domain + "/wecruit/common/getSLD", data={"sld": domain}
            ).json()
            url = ((data.get("data") or {}).get("linkData") or {}).get("link") or ""
            if not url:
                raise ValueError("大易未提供站点跳转，需核实新版入口")
        site = re.search(r"/(SU[a-z0-9]{24})/", url)
        if not site:
            raise ValueError("未能解析大易招聘站点编号")
        suite = site[1]
        if suite in self.handled:
            self.current["reason"] = "同一站点已采集"
            return
        self.handled.add(suite)
        base = "https://wecruit.hotjob.cn"
        for code, channel in [(2, "社会招聘"), (1, "校园招聘"), (12, "实习招聘")]:

            def fetch(index, count):
                data = self.request(
                    base
                    + "/wecruit/positionInfo/listPosition/"
                    + suite
                    + "?iSaJAx=isAjax&request_locale=zh_CN",
                    data=dict(isFrompb="true", recruitType=code, pageSize=50, currentPage=index + 1),
                    headers={"Referer": base + "/" + suite + "/pb/index.html"},
                ).json()
                if str(data.get("state")) != "200":
                    raise ValueError(str(data.get("msg", "大易列表返回异常"))[:100])
                page = data["data"]["pageForm"]
                return page["dataCount"], page["pageData"] or []

            def parse(d):
                self.put(
                    "dy:" + d["postId"],
                    d.get("postName"),
                    d.get("workPlaceStr"),
                    f"{base}/{suite}/pb/posDetail.html?postId={d['postId']}",
                    d.get("publishDate"),
                    d.get("postTypeName"),
                    channel,
                    d.get("postDuty"),
                    d.get("postRequire"),
                    d.get("company"),
                    d.get("workYearStr"),
                    expires=d.get("endDate"),
                )

            self.attempt(
                "大易 · " + channel,
                base + "/" + suite + "/pb/index.html",
                lambda _: self.paginate(fetch, parse, "postId"),
            )

    def feishu(self, url):
        base = "https://" + urlsplit(url).hostname
        path = urlsplit(url).path.strip("/").split("/")[0] or "index"
        headers = {"Referer": url, "Origin": base}
        token = self.request(
            base + "/api/v1/csrf/token", json={"portal_entrance": 1}, headers=headers
        ).json()["data"]["token"]
        headers["X-CSRF-Token"] = token

        def fetch(index, count):
            res = self.request(
                base + "/api/v1/search/job/posts",
                headers=headers,
                json=dict(
                    portal_entrance=1,
                    keyword="",
                    limit=50,
                    offset=index * 50,
                    job_category_id_list=[],
                    location_code_list=[],
                    subject_id_list=[],
                    portal_path=path,
                ),
            ).json()
            if res.get("code") != 0:
                raise ValueError(str(res.get("message", "官网返回错误"))[:100])
            return res["data"]["count"], res["data"]["job_post_list"] or []

        def parse(d):
            places = [c.get("name") for c in d.get("city_list") or []] or (
                d.get("city_info") or {}
            ).get("name")
            self.put(
                "fs:" + str(d["id"]),
                d.get("title"),
                places,
                f"{base}/{path}/position/{d['id']}/detail",
                d.get("publish_time"),
                (d.get("job_category") or {}).get("name"),
                (d.get("recruit_type") or {}).get("name"),
                d.get("description"),
                d.get("requirement"),
            )

        self.paginate(fetch, parse, "id")

    def jd(self, url):
        root = "https://zhaopin.jd.com/web/job/"
        body = dict(workCityJson="[]", jobTypeJson="[]", jobSearch="", depTypeJson="[]")
        headers = {"Referer": url}
        total = int(self.request(root + "job_count", data=body, headers=headers).text)

        def fetch(index, count):
            return total, self.request(
                root + "job_list", data=dict(body, pageIndex=index + 1, pageSize=50), headers=headers
            ).json()

        def parse(d):
            self.put(
                "jd:" + str(d["requirementId"]),
                d.get("positionNameOpen") or d.get("positionName"),
                d.get("workCity"),
                url,
                d.get("formatPublishTime"),
                d.get("jobType"),
                "社会招聘",
                d.get("workContent"),
                d.get("qualification"),
                d.get("positionDeptName"),
            )

        self.paginate(fetch, parse, "id")

    def midea(self, url):
        root = "https://recruit.midea.com"

        def fetch(index, count):
            d = self.request(
                root + "/backend/rec/home/out/official/position/list",
                data=dict(pageIndex=index + 1, pageSize=50),
            ).json()
            return d["total"], d["data"]

        def parse(d):
            link = (
                root
                + "/recruitOut/ihr/social/jobApplication?positionId="
                + str(d["positionId"])
                + "&recruitType=social"
            )
            self.put(
                "md:" + str(d["positionId"]),
                d.get("publicationName"),
                d.get("workingPlace"),
                link,
                d.get("releaseStartDate"),
                "",
                "社会招聘",
                d.get("postDuties"),
                d.get("qualification"),
                d.get("superiorUnitName"),
                str(d.get("minWorking") or "") + "年以上",
            )

        self.paginate(fetch, parse, "positionId")

    def legacy(self, url, html):
        site = urlsplit(url).hostname
        links = {
            "chinacdc": ["/allzw"],
            "newhope": ["/jtszzw", "/jtxzzw"],
            "avaryholding": ["/szsz?sub=sz", "/qhdsz?sub=qhd", "/hasz?sub=ha"],
            "itgholding": ["/gmkgszlb", "/gmkgxzlb", "/hyszlb", "/hyxzlb"],
            "gdh": ["/szzw", "/xzzw"],
            "smics": ["/social", "/campus", "/overseas"],
            "ctczhaopin": ["/Social", "/Campus", "/Intern"],
        }
        paths = links.get(site.split(".")[0], [])
        if not paths:
            paths = [
                a["href"]
                for a in BeautifulSoup(html, "html.parser").select("a[href]")
                if re.search(r"招聘|职位", a.get_text()) and a["href"].startswith("/")
            ]
        visited = set()
        for path in dict.fromkeys(paths):
            target = urljoin(url, path)
            while target not in visited and urlsplit(target).hostname == site:
                visited.add(target)
                soup = BeautifulSoup(self.request(target).content, "html.parser")
                self.current["pages"] += 1
                for a in soup.select("a[href],a[data-url]"):
                    href = a.get("data-url") or a.get("href", "")
                    code = re.search(r"(?i)(?:detail/|jobid=|jobadid=)(\d{6,})", href)
                    if not code or urlsplit(urljoin(target, href)).hostname != site:
                        continue
                    cells = [s.get_text(strip=True) for s in a.select("span")]
                    title = a.get_text(" ", strip=True)
                    city = category = date = kind = ""
                    if site.startswith("itgholding.") and a.h2:
                        title = a.h2.find(string=True).strip()
                        city = (
                            a.select_one(".icon9b").get_text(strip=True).split("：")[-1]
                            if a.select_one(".icon9b")
                            else ""
                        )
                        date = (
                            a.select_one(".icon9d").get_text(strip=True).split("：")[-1]
                            if a.select_one(".icon9d")
                            else ""
                        )
                    elif site.startswith("smics.") and len(cells) >= 4:
                        category, title, city = cells[0], cells[1], cells[3]
                    elif site.startswith("chinacdc.") and len(cells) >= 6:
                        title, kind, city, date = cells[0], cells[1], cells[3], cells[5]
                    elif a.find_parent("tr"):
                        cols = [s.get_text(strip=True) for s in a.find_parent("tr").select("td")]
                        if len(cols) >= 4:
                            category, city, date = cols[1:4]
                            if site.startswith("gdh."):
                                category = ""
                    if (
                        len(title) > 95
                        or title in ("详情", "查看", "立即申请")
                        or not re.search("[a-zA-Z\u3400-\u9fff]", re.sub(r"\(J\d+\)", "", title))
                    ):
                        continue
                    self.current["read"] += 1
                    self.put("old:" + code[1], title, city, urljoin(target, href), date, category, kind)
                for a in soup.select("li a[jobadid]"):
                    li = a.find_parent("li")
                    values = [x.get_text(strip=True) for x in li.select("h2 span")]
                    if len(values) < 5:
                        continue
                    detail = li.get_text("\n", strip=True)
                    self.current["read"] += 1
                    self.put(
                        "old:" + a["jobadid"],
                        values[0],
                        values[3],
                        target,
                        values[4],
                        values[2],
                        "校园招聘" if "xz" in path else "社会招聘",
                        detail.split("【岗位职责】")[-1].split("【任职要求】")[0],
                        detail.split("【任职要求】")[-1].split("立即申请")[0]
                        if "【任职要求】" in detail
                        else "",
                        values[1],
                    )
                next_link = soup.select_one("a.next[href]")
                if not next_link:
                    break
                target = urljoin(target, next_link["href"])
        if not self.current["read"]:
            raise ValueError("旧版北森网页未找到含职位编号的公开列表")

    def generic(self, url):
        response = self.request(url)
        content = response.content
        if len(content) > 6_000_000 or not (
            "html" in response.headers.get("content-type", "") or b"<html" in content[:800].lower()
        ):
            raise ValueError("非 HTML 网页，无法核对职位列表")
        soup = BeautifulSoup(content, "html.parser")
        base = str(response.url)
        title = soup.title.get_text(strip=True)[:72] if soup.title else ""
        self.current.update(title=title, pages=1)
        if re.search(
            r"访问验证|安全验证|访问受限|Just a moment|Access Denied|验证码|拦截|拒绝访问|防火墙|404 |403 ",
            title,
            re.I,
        ):
            raise ValueError("访问受限或页面失效 · " + title)
        for block in soup.select('script[type="application/ld+json"]'):
            try:
                records = json.loads(block.string or "")
            except ValueError:
                continue
            if isinstance(records, dict):
                records = records.get("@graph", [records])
            if not isinstance(records, list):
                continue
            for job in records:
                if not isinstance(job, dict) or job.get("@type") != "JobPosting":
                    continue
                loc = job.get("jobLocation") or []
                city = [
                    (s.get("address") or {}).get("addressLocality")
                    for s in (loc if isinstance(loc, list) else [loc])
                    if isinstance(s, dict) and isinstance(s.get("address"), dict)
                ]
                link = urljoin(base, job.get("url") or base)
                self.current["read"] += 1
                self.put(
                    "web:" + link,
                    job.get("title"),
                    city,
                    link,
                    job.get("datePosted"),
                    duties=job.get("description"),
                    expires=job.get("validThrough"),
                )
        for a in soup.select("a[href]"):
            label = clean(a.get_text(" "))
            dest = urljoin(base, a["href"])
            if (
                not 2 <= len(label) <= 75
                or not POSITION.search(label)
                or NAV.search(label)
                or urlsplit(dest).hostname != urlsplit(base).hostname
                or not re.search(
                    r"(?i)(?:/job/|/jobdetail/|/position/|/vacancy/|[?&](?:jobId|positionId|jobAdId)=)[^?#]*\d{4,}",
                    dest,
                )
            ):
                continue
            self.current["read"] += 1
            self.put("web:" + dest, label, "", dest)
        if self.current["read"]:
            return
        words = soup.get_text(" ", strip=True)
        if re.search(
            "暂无(?:在招|招聘|相关)?职位|暂无招聘岗位|没有符合条件的职位|No jobs found", words, re.I
        ):
            reason = "网页提示无匹配职位，未取得全站总数"
        elif re.search(
            "请勿投|勿投递|人才库|内部测试|测试专用|^测试(?:岗位?|[0-9]+)?(?:$|[（(])|招聘公告|招聘简章|招聘启事|招录公告|招聘通知|公示",
            words,
        ):
            reason = "仅识别到公告或公示，未取得有效岗位清单"
        elif not self.config["entrypoints"] and not re.search(
            "招[聘贤]|加入我们|Careers|Jobs|人才引进|職缺", words, re.I
        ):
            reason = "官网未找到公开招聘入口，已检查导航及结构化职位"
        elif re.search("登录后|请先登录|请登录|账号登录|Sign in to", words):
            reason = "页面要求登录或未公开职位数据"
        elif len(words) < 140 or re.search(
            'enable JavaScript|__NEXT_DATA__|id="(?:app|root)"', str(soup)[:65000], re.I
        ):
            reason = "动态网页未提供可解析的岗位数据，需接入专用接口"
        else:
            reason = "页面未提供可核实的职位编号、详情链接或结构化岗位"
        self.current["reason"] = reason

    def moka(self, url):
        site = re.search(r"/(?:social|campus)-recruitment/([^/]+)/(\d+)", url)
        if not site:
            raise ValueError("未能确认公开站点编号")
        api = "https://" + urlsplit(url).hostname + "/api/outer/ats-apply/website/jobs/v2"
        response = self.request(
            api,
            json=dict(orgId=site[1], siteId=int(site[2]), page=1, limit=20),
            headers={"Referer": url},
        )
        data = response.json().get("data")
        if isinstance(data, str):
            raise ValueError("Moka 列表返回编码数据，无法从公开响应核验明文职位")
        raise ValueError("Moka 公开响应未匹配职位列表结构")

    def run(self):
        conf = self.config
        plugin = extra_sources.adapter(conf, conf["careers_url"])
        if plugin:
            self.attempt(
                "官方招聘 · " + plugin.__name__, conf["careers_url"], lambda url: plugin(self, url)
            )
        elif self.name == "字节跳动":
            self.attempt("字节跳动 · 社会招聘", conf["careers_url"], self.feishu)
        elif self.name in COLLECTORS:

            def collect(_):
                result = COLLECTORS[self.name]()
                if isinstance(result, JobBatch):
                    self.current["report"] = result.report
                    self.warnings.extend(x["error"] for x in result.errors)
                self.current.update(
                    pages=sum(x["pages"] for x in result.report["channels"])
                    if isinstance(result, JobBatch)
                    else None,
                    read=len(result),
                )
                for j in result:
                    if (
                        j.title
                        and not NAV.search(j.title)
                        and j.source.startswith(("https://", "http://"))
                    ):
                        if j.date in ("今天", "昨天"):
                            j.date = ""  # Older adapters used a placeholder for missing dates.
                        self.jobs[j.stable_id if j.external_id else j.source] = j
                if not self.jobs:
                    raise ValueError("专用采集器没有返回有效职位，未能确认在招状态")

            self.attempt("专用采集器", conf["careers_url"], collect)
        elif self.name in SPECIAL:
            self.attempt(
                "官方职位列表", conf["careers_url"], self.jd if self.name == "京东集团" else self.midea
            )
        else:
            fallback = []
            for url in conf["entrypoints"]:
                host = urlsplit(url).hostname
                adapter = next(
                    (
                        (label, fn)
                        for suffix, label, fn in [
                            (".zhiye.com", "北森", self.beisen),
                            (".hotjob.cn", "大易招聘", self.dayee),
                            (".jobs.feishu.cn", "飞书招聘", self.feishu),
                            (".mokahr.com", "Moka", self.moka),
                        ]
                        if host.endswith(suffix)
                    ),
                    None,
                )
                if adapter:
                    self.attempt(adapter[0], url, adapter[1])
                else:
                    fallback.append(url)
            if not self.jobs:
                for url in dict.fromkeys(fallback + [conf["source_url"]]):
                    self.attempt(
                        "招聘网页" if url != conf["source_url"] else "企业官网",
                        url,
                        self.generic,
                        False,
                    )
        return self

    def summary(self):
        if not self.jobs and self.config.get("shared_with"):
            self.warnings.append(
                "与" + self.config["shared_with"] + "共用招聘渠道，未发现独立列表，避免重复计算"
            )
        if self.jobs:
            if self.name == "字节跳动" and self.current.get("total") == 10000:
                self.warnings.append("接口返回 10000 条上限，仅覆盖官网公开返回的社招列表")
            if self.config.get("scope"):
                self.warnings.append(self.config["scope"])
            status = "partial" if self.warnings else "success"
            reason = " · ".join(self.warnings) or "已获取公开岗位"
        elif self.confirmed_empty and not self.warnings and not self.rejected:
            status, reason = "empty", "已查询的公开职位接口返回 0 条"
        else:
            status = "failed"
            parts = list(dict.fromkeys(a.get("reason") for a in self.attempts if a.get("reason")))
            reason = " / ".join(self.warnings or parts[:3]) or "未取得有效岗位"
        return dict(
            company=self.name,
            rank=self.config["rank"],
            rank_2025=self.config.get("rank_2025"),
            source_url=self.config["source_url"],
            careers_url=self.config["careers_url"],
            status=status,
            reason=reason[:620],
            job_count=len(self.jobs),
            excluded=self.rejected,
            attempts=self.attempts,
            checked_at=datetime.now(timezone.utc).isoformat(),
        )


def collect_source(config):
    with httpx.Client(
        headers={**HEADERS, "Accept-Language": "zh-CN,zh;q=0.9"},
        timeout=httpx.Timeout(10, connect=5),
        follow_redirects=True,
        max_redirects=6,
    ) as client:
        return Collector(config, client).run()
