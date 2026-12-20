"""Additional public job boards which expose different pagination formats."""

import re
from datetime import datetime
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup


def baidu(c, url):
    root = "https://talent.baidu.com"
    for code, label in [("SOCIAL", "社会招聘"), ("GRADUATE", "校园招聘"), ("INTERN", "实习招聘")]:

        def fetch(index, count):
            payload = c.request(
                root + "/httservice/getPostListNew",
                headers={"Referer": url},
                data=dict(recruitType=code, curPage=index + 1, pageSize=10, keyWord="", projectType=""),
            ).json()
            if payload.get("status") != "ok":
                raise ValueError(payload.get("message", "百度职位列表异常"))
            return payload["data"]["total"], payload["data"]["list"] or []

        def parse(d):
            c.put(
                "bd:" + d["postId"],
                d.get("name"),
                d.get("workPlace"),
                root + "/jobs/detail/" + code + "/" + d["postId"],
                d.get("publishDate"),
                d.get("postType"),
                label,
                d.get("workContent"),
                d.get("serviceCondition"),
                d.get("bgShortName"),
            )

        c.attempt(label, url, lambda _: c.paginate(fetch, parse, "postId"))


def tencent(c, url):
    root = "https://careers.tencent.com"

    def fetch(index, count):
        d = c.request(
            root + "/tencentcareer/api/post/Query",
            params=dict(pageIndex=index + 1, pageSize=100, language="zh-cn", area="cn", keyword=""),
        ).json()["Data"]
        return d["Count"], d["Posts"]

    def parse(d):
        c.put(
            "tx:" + str(d["PostId"]),
            d["RecruitPostName"],
            d.get("LocationName"),
            d.get("PostURL") or root + "/jobdesc.html?postId=" + str(d["PostId"]),
            d.get("LastUpdateTime"),
            d.get("CategoryName"),
            "社会招聘",
            d.get("Responsibility"),
            d.get("Requirement"),
            experience=d.get("RequireWorkYearsName"),
        )

    c.paginate(fetch, parse, "PostId")


def alibaba(c, url):
    root = "https://talent.alibaba.com"
    c.request(url)
    headers = {"Origin": root, "Referer": url, "X-XSRF-TOKEN": c.client.cookies["XSRF-TOKEN"]}

    def fetch(index, count):
        d = c.request(
            root + "/position/search",
            headers=headers,
            json=dict(
                channel="group_official_site", language="zh-CN", pageIndex=index + 1, pageSize=100
            ),
        ).json()["content"]
        return d["totalCount"], d["datas"]

    def parse(d):
        c.put(
            "ali:" + str(d["id"]),
            d.get("name"),
            d.get("workLocations"),
            root + "/off-campus/position-detail?positionId=" + str(d["id"]),
            d.get("publishTime"),
            d.get("categoryName"),
            "社会招聘",
            d.get("description"),
            d.get("requirement"),
            d.get("department"),
        )

    c.paginate(fetch, parse, "id")


def workday(c, url):
    parts = urlsplit(url)
    tenant = parts.hostname.split(".")[0]
    path = parts.path.strip("/").split("/")[-1]
    api = "https://" + parts.netloc + "/wday/cxs/" + tenant + "/" + path + "/jobs"

    def fetch(index, count):
        response = c.request(
            api, json=dict(appliedFacets={}, limit=20, offset=index * 20, searchText="")
        ).json()
        if index == 0:
            c.current["total"] = response["total"]
        return c.current["total"], response["jobPostings"]

    def parse(d):
        loc = d.get("locationsText", "")
        if re.search(r"^\d+ [Ll]ocations?", loc):
            loc = ""
        if tenant == "hkex" and loc.startswith("HK"):
            loc = "香港"
        c.put(
            "wd:" + d["externalPath"].split("/")[-1].split("_")[-1],
            d.get("title"),
            loc,
            url.rstrip("/") + d["externalPath"],
            kind="公开招聘",
        )

    c.paginate(fetch, parse, "externalPath")


def sap(c, url):
    def fetch(index, count):
        soup = BeautifulSoup(c.request(url, params={"startrow": count}).content, "html.parser")
        total = soup.select_one(".paginationLabel")
        if not total:
            raise ValueError("未找到公开职位分页")
        items = []
        for row in soup.select("tr.data-row"):
            link = row.select_one("a.jobTitle-link[href]")
            city = row.select_one("td.colLocation")
            date = row.select_one("td.colDate")
            if not link:
                continue
            items.append(
                dict(
                    link=urljoin(url, link["href"]),
                    title=link.get_text(strip=True),
                    city=city.get_text(strip=True) if city else "",
                    date=date.get_text(strip=True) if date else "",
                )
            )
        return int(re.findall(r"\d+", total.get_text().replace(",", ""))[-1]), items

    def parse(d):
        city = d["city"].split(",")[0].strip()
        if "hong kong" in city.lower():
            city = "香港"
        if "mygalaxycareer" in url:
            city = "澳门" if "Taipa" in city or "Macau" in city else city
        try:
            date = datetime.strptime(d["date"], "%b %d, %Y").date().isoformat()
        except ValueError:
            date = ""
        c.put("sap:" + d["link"].rstrip("/").split("/")[-1], d["title"], city, d["link"], date)

    c.paginate(fetch, parse, "link")


def old_dayee(c, url):
    host = urlsplit(url).netloc
    tenant = url.split("/wt/")[1].split("/")[0]
    for code, channel in [(2, "社招"), (1, "校招"), (12, "实习")]:

        def fetch(index, count):
            payload = c.request(
                f"https://{host}/wt/{tenant}/web/json/position/list",
                params={
                    "brandCode": 1,
                    "trademark": 1,
                    "recruitType": code,
                    "lanType": 1,
                    "page": index + 1,
                },
            ).json()
            return payload["rowCount"], payload["postList"]

        def parse(d):
            c.put(
                "wt:" + str(d["postId"]),
                d.get("postName"),
                d.get("workPlace"),
                url,
                d.get("publishDate"),
                d.get("postType"),
                channel,
                d.get("workContent"),
                d.get("serviceCondition"),
                d.get("orgName"),
                d.get("workYears"),
                expires=d.get("endDate"),
            )

        c.attempt("大易旧版 · " + channel, url, lambda _: c.paginate(fetch, parse, "postId"))


def industrial(c, url):
    def fetch(index, count):
        data = c.request(
            "https://www.giihg.com/prod-api/api/recruit/list",
            params={"type": 0, "pageNum": index + 1, "pageSize": 20},
        ).json()
        return data["total"], data["rows"]

    def parse(d):
        if str(d.get("isDisplay")) == "1" and not int(d.get("isDel") or 0):
            place = d.get("address", "").replace("湖南株洲", "株洲").replace("广州市荔湾区", "广州")
            c.put(
                "gg:" + str(d["id"]),
                d["jobName"],
                place,
                url,
                d.get("publishTime"),
                duties=d.get("jobContent"),
                demand=d.get("jobDesc"),
                org=d.get("companyName"),
            )

    c.paginate(fetch, parse, "id")


def posted(c, url):
    """Named employers publish complete postings in static lists without IDs."""
    soup = BeautifulSoup(c.request(url).content, "html.parser")
    code = c.config["rank_2025"]

    def add(title, location="", duties="", requires="", date="", org="", link=url):
        if title and (duties or requires):
            c.put(
                "page:" + title + "@" + location,
                title,
                location,
                link,
                date,
                duties=duties,
                demand=requires,
                org=org,
            )

    if code == 432:
        for tr in soup.select("tbody tr"):
            cells = [td.get_text(strip=True) for td in tr.select("td")]
            a = tr.select_one("a[href]")
            if len(cells) == 9 and a and urlsplit(a["href"]).hostname == "www.zhaopin.com":
                add(
                    cells[1],
                    cells[0],
                    requires="学历要求 " + cells[5] + "\n专业 " + cells[7],
                    link=a["href"],
                )
    elif code == 420:
        for row in soup.select("ul.table > li"):
            vals = [x.get_text(strip=True) for x in row.select("div.item")]
            parts = [x.get_text("\n", strip=True) for x in row.select(".con .bb")]
            if len(vals) >= 4 and len(parts) >= 2:
                add(vals[0], vals[1], parts[1], parts[0], vals[3])
    elif code == 476:
        for row in soup.select("ul.ite > li"):
            title = row.select_one(".zwtit")
            description = row.select_one(".requirement")
            if title and description:
                duties, _, demand = description.get_text("\n", strip=True).partition("任职要求")
                add(title.get_text(strip=True), duties=duties, requires=demand)
    elif code == 391:
        for row in soup.select("li:has(> h2)"):
            title = row.h2.get_text(strip=True)
            content = row.get_text("\n", strip=True)
            place = re.search(r"工作地点[：:]\s*([\u4e00-\u9fff]{2,5})", content)
            if "岗位" in content and "要求" in content:
                duties, _, demand = content[len(title) :].partition("任职资格")
                add(title, place[1] if place else "", duties, demand)
    elif code == 358:
        body = soup.select_one(".ir-content").get_text(" ", strip=True)
        for part in body.split("招聘企业全称：")[1:]:
            org = part.split(" 所属行业")[0][:43]
            for title, requirements in re.findall(
                r"计划招用的岗位：(.{1,26}?) 岗位需求：(.*?)计划招用的人数", part
            ):
                add(title, "深圳" if "深圳" in org else "", requires=requirements, org=org)
    c.current.update(read=len(c.jobs), pages=1)
    if not c.jobs:
        raise ValueError("招聘页面缺少匹配的岗位描述")
    c.warnings.append("官网公开岗位页未提供可核实的统一截止日期，请以投递入口为准")


def didi(c, url):
    """Keep verified pages if the next page times out."""
    import time

    started = time.monotonic()

    def fetch(index, count):
        if time.monotonic() - started > 240:
            raise TimeoutError("滴滴分页累计超过 240 秒，保留已成功的页面")
        d = c.request(
            url.rstrip("/") + "/recruit-portal-service/api/job/front/list",
            headers={"Referer": url},
            timeout=18,
            params={"page": index + 1, "size": 100},
        ).json()["data"]
        return d["total"], d["items"] or []

    def parse(row):
        c.put(
            "dd:" + str(row["jdId"]),
            row["jobName"],
            row.get("workArea"),
            url + "job/" + str(row["jdId"]),
            row.get("refreshTime"),
            row.get("jobTypeName"),
            "社会招聘",
            row.get("jobDuty"),
            row.get("jobQualification"),
        )

    c.paginate(fetch, parse, "jdId")


def manufacturing(c, url):
    soup = BeautifulSoup(c.request(url).content, "html.parser")
    rows = soup.select('a[href^="/cn/hr/v"]:has(.t1), a[href^="/job/show-"]')
    for link in rows:
        address = urljoin(url, link["href"])
        if link.select_one(".t1"):
            title = link.select_one(".t1").get_text(strip=True)
            category = link.select_one(".t2").get_text(strip=True).split("类别：")[-1]
            c.put("hr:" + link["href"], title, "", address, category=category)
        else:
            row = link.find_parent("tr")
            if not row or not row.select_one('a[href*="job_apply-"]'):
                continue
            values = [x.get_text(strip=True) for x in row.select("td")]
            c.put(
                "hr:" + link["href"],
                values[0],
                values[2] if values[2] != "驻外省办事处" else "",
                address,
                date=values[3],
                org=values[1],
            )
    c.current.update(read=len(rows), pages=1)
    if not c.jobs:
        raise ValueError("官网未找到有效的应聘或职位详情链接")
    c.warnings.append("仅统计官网列出的应聘入口，页面未标注申请截止日期")


def adapter(conf, url):
    if conf["company"] in ("山东魏桥创业集团有限公司", "中天科技集团有限公司"):
        return manufacturing
    if conf["company"] == "滴滴":
        return didi
    if conf["company"] == "百度":
        return baidu
    if conf["company"] == "腾讯":
        return tencent
    if conf["company"] == "阿里巴巴":
        return alibaba
    if ".myworkdayjobs.com/" in url:
        return workday
    if conf["rank_2025"] in (356, 402):
        return sap
    if conf["rank_2025"] == 97:
        return industrial
    if conf["rank_2025"] in (358, 391, 420, 432, 476):
        return posted
