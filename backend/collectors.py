"""Official career-site collectors.

The sites are independently implemented and can change their markup. Each collector
returns normalized records and raises a useful error instead of silently inventing data.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import time
import uuid
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Iterable

import httpx
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "JobRadarMVP/0.1 (+official-career-site-aggregator)"}
TIMEOUT = httpx.Timeout(12.0, connect=5.0)

@dataclass
class CollectedJob:
    company: str
    title: str
    city: str
    category: str
    experience: str
    tags: list[str]
    date: str
    source: str
    description: str = ""
    responsibilities: str = ""
    requirements: str = ""
    benefits: str = ""

    def __post_init__(self):
        self.city = normalize_city(self.city)
        self.experience = normalize_experience(self.experience)

    @property
    def stable_id(self) -> int:
        key = f"{self.company}|{self.title}|{self.city}|{self.source}"
        return int(hashlib.sha1(key.encode()).hexdigest()[:12], 16)


def get_html(url: str) -> str:
    last_error = None
    for attempt in range(3):
        try:
            with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
                response = client.get(url)
                response.raise_for_status()
                return response.text
        except (httpx.TimeoutException, httpx.NetworkError, httpx.ProtocolError, httpx.HTTPStatusError) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(0.75 * (attempt + 1))
    raise last_error or RuntimeError(f"unable to fetch {url}")


def request_with_retries(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    """Request a public career page with bounded retries for transient failures."""
    last_error = None
    for attempt in range(4):
        try:
            response = client.request(method, url, **kwargs)
            if response.status_code in (502, 503, 504) and attempt < 3:
                time.sleep(0.8 * (attempt + 1))
                continue
            response.raise_for_status()
            return response
        except (httpx.TimeoutException, httpx.NetworkError, httpx.ProtocolError, httpx.HTTPStatusError) as exc:
            last_error = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if attempt < 3 and (status is None or status in (429, 500, 502, 503, 504)):
                time.sleep(0.8 * (attempt + 1))
                continue
            raise
    raise last_error or RuntimeError(f"unable to fetch {url}")


def classify_error(exc: Exception) -> str:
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


def clean(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def detail_text(value) -> str:
    """Convert an official rich-text field into readable plain text."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = "\n".join(detail_text(item) for item in value)
    elif isinstance(value, dict):
        value = "\n".join(detail_text(item) for item in value.values())
    soup = BeautifulSoup(str(value), "html.parser")
    text = soup.get_text("\n")
    text = text.replace("\\\\n", "\n").replace("\\n", "\n")
    lines = []
    for line in text.replace("\r", "").split("\n"):
        line = re.sub(r"[ \t]+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def split_detail_sections(description: str = "", responsibilities: str = "", requirements: str = "", benefits: str = "") -> tuple[str, str, str]:
    """Fill missing sections from labels in an official job description."""
    text = detail_text(description)
    responsibilities = detail_text(responsibilities)
    requirements = detail_text(requirements)
    benefits = detail_text(benefits)
    if not responsibilities:
        match = re.search(r"(?:岗位职责|工作职责|职位职责|职责)[:：]?\s*(.*?)(?=(?:岗位要求|任职要求|职位要求|任职资格|福利|薪资|我们提供)[:：]?|$)", text, re.S | re.I)
        responsibilities = match.group(1).strip() if match else text
    if not requirements:
        match = re.search(r"(?:岗位要求|任职要求|职位要求|任职资格)[:：]?\s*(.*?)(?=(?:福利|薪资|我们提供|薪酬待遇)[:：]?|$)", text, re.S | re.I)
        requirements = match.group(1).strip() if match else ""
    if not benefits:
        match = re.search(r"(?:福利待遇|薪资福利|福利|薪资|我们提供|薪酬待遇)[:：]?\s*(.*)$", text, re.S | re.I)
        benefits = match.group(1).strip() if match else ""
    return responsibilities, requirements, benefits


def extract_benefits_from_page(url: str) -> str:
    """Extract the public benefits section embedded in ByteDance's page."""
    try:
        response = get_html(url)
    except Exception:
        return ""
    # The page embeds escaped JSON with cardListDescText entries. Decode the
    # surrounding HTML entities and collect only the benefits card copy.
    text = html.unescape(response)
    matches = re.findall(r"cardListDescText\\?\"\s*:\s*\\?\"(.*?)(?=\\?\"[,}])", text, re.S)
    values = []
    for value in matches:
        value = bytes(value, "utf-8").decode("unicode_escape", errors="ignore") if "\\u" in value else value
        value = detail_text(value)
        if value and value not in values:
            values.append(value)
    # The first card group is the company's benefits group. Later groups are
    # culture and management principles, so exclude them from the benefits UI.
    return "\n".join(values[:6])


# A few career APIs return a city name with its final character treated as an
# administrative suffix.  The old parser removed ``州`` unconditionally, so
# 杭州 became 杭 and 广州 became 广.  Keep these corrections in one place so
# existing rows and newly collected rows use the same canonical value.
CITY_ALIASES = {
    "Beijing": "北京", "北京市": "北京",
    "Shanghai": "上海", "上海市": "上海",
    "Guangzhou": "广州", "广州市": "广州", "广": "广州",
    "Shenzhen": "深圳", "深圳市": "深圳",
    "Tianjin": "天津", "天津市": "天津",
    "Chengdu": "成都", "成都市": "成都",
    "Hangzhou": "杭州", "杭州市": "杭州", "杭": "杭州",
    "Nanjing": "南京", "南京市": "南京",
    "Wuhan": "武汉", "武汉市": "武汉",
    "Chongqing": "重庆", "重庆市": "重庆",
    "Hong Kong": "香港", "HongKong": "香港", "香港特别行政区": "香港",
    # English labels returned by Ctrip and Lenovo career APIs.
    "Changsha": "长沙", "Guilin": "桂林", "Haikou": "海口", "Hefei": "合肥",
    "Hohhot": "呼和浩特", "Kunming": "昆明", "Lijiang": "丽江", "Nanchang": "南昌",
    "Nantong": "南通", "Qingdao": "青岛", "Sanya": "三亚", "Shenyang": "沈阳",
    "Shijiazhuang": "石家庄", "Suzhou": "苏州", "Zhengzhou": "郑州", "Zhuhai": "珠海",
    "Xishuangbanna": "西双版纳", "Nanning": "南宁", "Ningbo": "宁波",
    "Taiyuan": "太原", "Xian": "西安", "Xi'an": "西安", "Wuxi": "无锡",
    "Fuzhou": "福州", "Wenzhou": "温州", "Lanzhou": "兰州", "Xuzhou": "徐州",
    "Jinan": "济南", "Shijiazhuang": "石家庄", "Harbin": "哈尔滨", "Dalian": "大连",
    "Changchun": "长春", "Kunshan": "昆山", "Dongguan": "东莞", "Foshan": "佛山",
    "Zhongshan": "中山", "Zhuhai": "珠海", "Nanchang": "南昌", "Changzhou": "常州",
    "Guangdong": "广东", "Fujian": "福建", "Qinghai": "青海", "Sichuan": "四川",
    "Xinjiang": "新疆", "China": "中国",
    # Values already written by the previous suffix-stripping migration.
    "兰": "兰州", "台": "台州", "常": "常州", "徐": "徐州",
    "惠": "惠州", "扬": "扬州", "抚": "抚州", "梧": "梧州",
    "沧": "沧州", "泉": "泉州", "泰": "泰州", "泸": "泸州",
    "温": "温州", "湖": "湖州", "滁": "滁州", "滨": "滨州",
    "漳": "漳州", "福": "福州", "苏": "苏州", "荆": "荆州",
    "赣": "赣州", "郑": "郑州",
}


def normalize_city(value: str | None) -> str:
    """Keep one usable city when a source returns a multi-location string."""
    text = clean(value).replace("；", ";").replace("，", ",").replace("、", ",").replace("/", ",").replace("|", ",")
    if not text:
        return "待确认"
    text = re.sub(r"^(?:中国|全国|国内)\s*,?\s*", "", text, flags=re.I)
    parts = [clean(part) for part in re.split(r"[,;]+", text) if clean(part)]
    if not parts:
        return "待确认"
    # Prefer the last concrete city token. Parenthesized English translations
    # are removed before aliases and the ordinary 市 suffix is applied.  州 is
    # part of many actual city names, such as 杭州 and 广州, and must be kept.
    cleaned_parts = []
    for part in parts:
        candidate = re.sub(r"[（(][^（）()]*[）)]", "", part).strip()
        candidate = CITY_ALIASES.get(candidate, candidate)
        candidate = re.sub(r"(?:市|省|自治区|特别行政区)$", "", candidate)
        candidate = CITY_ALIASES.get(candidate, candidate)
        if candidate:
            cleaned_parts.append(candidate)
    for candidate in reversed(cleaned_parts):
        if candidate not in {"中国", "全国", "国内", "待确认"}:
            return candidate
    return cleaned_parts[0] if cleaned_parts and cleaned_parts[0] not in {"中国", "全国", "国内"} else "待确认"


def normalize_experience(value: str | None) -> str:
    """Map source-specific experience wording to the six UI buckets."""
    text = clean(value)
    if not text:
        return "不限制"
    if any(word in text for word in ("应届", "实习", "校招", "校园")):
        return "应届/实习"
    if any(word in text for word in ("不限", "不限制", "无经验", "经验不作要求")):
        return "不限制"
    if re.search(r"(?:5\s*[-至~]\s*(?:10|9)|5\s*年以上|五至十|五年以上)", text, re.I) or re.search(r"(?:六年|七年|八年|九年)", text):
        return "5-10年"
    if re.search(r"(?:^|[^\d])(?:10|十)\s*(?:年|年以上|年及以上)|10\s*\+", text, re.I):
        return "10年以上"
    if re.search(r"(?:3\s*[-至~]\s*5|3\s*年以上|三至五|三年以上)", text, re.I):
        return "3-5年"
    if re.search(r"(?:1\s*[-至~]\s*3|1\s*年以上|一至三|一年以上)", text, re.I):
        return "1-3年"
    return "不限制"


def infer_category(text: str) -> str:
    for category, words in (("研发", ("开发", "工程师", "算法", "技术", "研发", "软件")), ("产品", ("产品",)), ("设计", ("设计", "UX", "UI")), ("运营", ("运营", "内容")), ("市场", ("市场", "品牌")), ("销售", ("销售", "商务"))):
        if any(word.lower() in text.lower() for word in words):
            return category
    return "其他"


def infer_experience(text: str) -> str:
    return normalize_experience(text)


def date_label(value) -> str:
    try:
        return datetime.fromtimestamp(int(value) / 1000).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return "今天"


def links_from_html(html: str, company: str, base: str) -> list[CollectedJob]:
    soup = BeautifulSoup(html, "html.parser")
    found: list[CollectedJob] = []
    seen: set[str] = set()
    # Prefer schema.org JobPosting blocks when a career page exposes them.
    for block in soup.select('script[type="application/ld+json"]'):
        try:
            payload = __import__("json").loads(block.string or block.get_text())
        except Exception:
            continue
        records = payload if isinstance(payload, list) else [payload]
        for record in records:
            if not isinstance(record, dict) or record.get("@type") != "JobPosting":
                continue
            title = clean(record.get("title"))
            source = record.get("url") or base
            location = record.get("jobLocation") or {}
            if isinstance(location, list):
                location = location[0] if location else {}
            address = location.get("address", {}) if isinstance(location, dict) else {}
            city = clean(address.get("addressLocality") if isinstance(address, dict) else "") or "待确认"
            if title and source not in seen:
                seen.add(source)
                text = clean(record.get("description"))
                found.append(CollectedJob(company, title, city, infer_category(title), infer_experience(text), [], "今天", source, text))
    for anchor in soup.select("a[href]"):
        title = clean(anchor.get_text(" "))
        href = anchor.get("href", "")
        context = clean(anchor.parent.get_text(" ") if anchor.parent else title)
        if len(title) < 4 or len(title) > 100 or href.startswith("javascript:"):
            continue
        if not re.search(r"(job|position|career|recruit|zhaopin|detail)", href, re.I):
            continue
        if any(x in title.lower() for x in ("登录", "注册", "首页", "了解更多", "查看更多", "搜索")):
            continue
        if not any(x in context for x in ("职位", "招聘", "工作", "岗位", "工程师", "经理", "专员", "实习", "应聘", "申请")):
            continue
        source = href if href.startswith("http") else base.rstrip("/") + "/" + href.lstrip("/")
        if source in seen:
            continue
        seen.add(source)
        found.append(CollectedJob(company, title, "待确认", infer_category(title), infer_experience(context), [], "今天", source, context))
    return found


def collect_bytedance() -> list[CollectedJob]:
    headers = {**HEADERS, "Origin": "https://jobs.bytedance.com", "Referer": "https://jobs.bytedance.com/experienced/position"}
    with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True) as client:
        token_response = client.post("https://jobs.bytedance.com/api/v1/csrf/token", data={"portal_entrance": 1})
        token_response.raise_for_status()
        token = token_response.json().get("data", {}).get("token")
        if not token:
            raise RuntimeError("ByteDance CSRF token missing")
        headers["X-CSRF-Token"] = token
        response = client.post("https://jobs.bytedance.com/api/v1/search/job/posts", headers=headers, json={"portal_entrance": 1, "keyword": "", "limit": 100, "offset": 0, "job_category_id_list": [], "location_code_list": [], "subject_id_list": []})
        response.raise_for_status()
        posts = response.json().get("data", {}).get("job_post_list", [])
    result = []
    shared_benefits = ""
    for post in posts:
        city = (post.get("city_info") or {}).get("name") or "待确认"
        category = (post.get("job_category") or {}).get("name") or infer_category(post.get("title", ""))
        description = detail_text(post.get("description", ""))
        requirements = detail_text(post.get("requirement", ""))
        responsibilities, requirements, benefits = split_detail_sections(description, "", requirements)
        if not shared_benefits:
            shared_benefits = extract_benefits_from_page(f"https://jobs.bytedance.com/experienced/position/{post.get('id')}/detail")
        benefits = benefits or shared_benefits
        result.append(CollectedJob("字节跳动", clean(post.get("title")), city, category, infer_experience(f"{description} {requirements}"), [], "今天", f"https://jobs.bytedance.com/experienced/position/{post.get('id')}/detail", description, responsibilities, requirements, benefits))
    return [job for job in result if job.title]


def collect_tencent() -> list[CollectedJob]:
    urls = [
        "https://careers.tencent.com/tencentcareer/api/post/Query?pageIndex=1&pageSize=100&language=zh-cn&area=cn&keyword=",
        "http://careers.tencent.com/tencentcareer/api/post/Query?pageIndex=1&pageSize=100&language=zh-cn&area=cn&keyword=",
    ]
    dynamic_timeout = httpx.Timeout(30.0, connect=12.0)
    headers = {**HEADERS, "Accept": "application/json", "Connection": "close"}
    last_error = None
    with httpx.Client(headers=headers, timeout=dynamic_timeout, follow_redirects=True) as client:
        for url in urls:
            try:
                response = request_with_retries(client, "GET", url)
                break
            except (httpx.TimeoutException, httpx.NetworkError, httpx.ProtocolError, httpx.HTTPStatusError) as exc:
                last_error = exc
        else:
            raise last_error or RuntimeError("Tencent API unavailable")
    posts = response.json().get("Data", {}).get("Posts", [])
    result = []
    for post in posts:
        if not post.get("RecruitPostName"):
            continue
        responsibilities = detail_text(post.get("Responsibility"))
        requirements = detail_text(post.get("Requirement"))
        if not requirements and post.get("RequireWorkYearsName"):
            requirements = f"工作年限要求：{detail_text(post.get('RequireWorkYearsName'))}"
        description = detail_text(post.get("Description") or post.get("PostDescription"))
        result.append(CollectedJob("腾讯", clean(post.get("RecruitPostName")), clean(post.get("LocationName")) or "待确认", clean(post.get("CategoryName")) or infer_category(post.get("RecruitPostName", "")), infer_experience(f"{post.get('RequireWorkYearsName', '')} {requirements}"), [], clean(post.get("LastUpdateTime")) or "今天", post.get("PostURL") or f"https://careers.tencent.com/jobdesc.html?postId={post.get('PostId')}", description or responsibilities or requirements, responsibilities, requirements, ""))
    return result


def collect_alibaba() -> list[CollectedJob]:
    headers = {**HEADERS, "Referer": "https://talent.alibaba.com/off-campus/position-list", "Origin": "https://talent.alibaba.com"}
    with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True) as client:
        page = client.get("https://talent.alibaba.com/off-campus/position-list")
        page.raise_for_status()
        csrf = client.cookies.get("XSRF-TOKEN")
        if not csrf:
            raise RuntimeError("Alibaba XSRF-TOKEN missing")
        response = client.post("https://talent.alibaba.com/position/search", headers={"X-XSRF-TOKEN": csrf}, json={"channel": "group_official_site", "language": "zh-CN", "pageIndex": 1, "pageSize": 100})
        response.raise_for_status()
        content = response.json().get("content") or {}
        posts = content.get("datas") or []
    result = []
    for post in posts:
        city = ", ".join(post.get("workLocations") or []) or "待确认"
        description = detail_text(post.get("description", ""))
        requirements = detail_text(post.get("requirement", ""))
        text = f"{description}\n{requirements}"
        responsibilities, requirements, benefits = split_detail_sections(text, description, requirements)
        position_id = post.get("id")
        result.append(CollectedJob("阿里巴巴", clean(post.get("name")), city, clean(post.get("categoryName")) or infer_category(post.get("name", "")), infer_experience(text), post.get("tags") or [], "今天", f"https://talent.alibaba.com/off-campus/position-detail?positionId={position_id}", text, responsibilities, requirements, benefits))
    return [job for job in result if job.title]


def collect_meituan() -> list[CollectedJob]:
    url = "https://zhaopin.meituan.com/api/official/mobile/job/getJobList"
    headers = {**HEADERS, "Origin": "https://zhaopin.meituan.com", "Referer": "https://zhaopin.meituan.com/m/position"}
    query_ids = {"u_query_id": str(uuid.uuid4()), "r_query_id": str(uuid.uuid4())}
    result: list[CollectedJob] = []
    page_no = 1
    total_pages = 1
    with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True) as client:
        while page_no <= total_pages:
            payload = {"page": {"pageSize": 200, "pageNo": page_no}, "jobShareType": "1", **query_ids}
            response = client.post(url, json=payload)
            response.raise_for_status()
            data = response.json().get("data") or {}
            page = data.get("page") or {}
            total_pages = int(page.get("totalPage") or 1)
            rows = data.get("list") or []
            for row in rows:
                title = clean(row.get("name"))
                if not title:
                    continue
                cities = ", ".join(clean(city.get("name")) for city in (row.get("cityList") or []) if city.get("name")) or "待确认"
                detail = f"https://zhaopin.meituan.com/web/position/detail?jobUnionId={row.get('jobUnionId')}&highlightType=social"
                responsibilities = detail_text(row.get("jobDuty"))
                requirements = detail_text(row.get("jobRequirement"))
                benefits = detail_text(row.get("otherInfo") or row.get("departmentIntro"))
                text = "\n".join(value for value in (responsibilities, requirements, benefits) if value)
                result.append(CollectedJob("美团", title, cities, clean(row.get("jobFamily")) or infer_category(title), infer_experience(text), [], date_label(row.get("refreshTime")), detail, text, responsibilities, requirements, benefits))
            if not rows:
                break
            page_no += 1
    return result


def collect_didi() -> list[CollectedJob]:
    endpoints = [
        "https://talent.didiglobal.com/recruit-portal-service/api/job/front/list",
        "http://talent.didiglobal.com/recruit-portal-service/api/job/front/list",
    ]
    headers = {**HEADERS, "Referer": "https://talent.didiglobal.com/", "Connection": "close"}
    result: list[CollectedJob] = []
    page_no = 1
    total = None
    # This host occasionally stalls during TLS negotiation.  A longer connect
    # window and bounded retries avoid turning a transient handshake timeout
    # into a failed daily sync.
    didi_timeout = httpx.Timeout(30.0, connect=12.0)
    with httpx.Client(headers=headers, timeout=didi_timeout, follow_redirects=True) as client:
        while page_no <= 100:
            response = None
            last_error = None
            for endpoint in endpoints:
                try:
                    response = request_with_retries(client, "GET", endpoint, params={"pageNo": page_no, "pageSize": 20})
                    break
                except (httpx.TimeoutException, httpx.NetworkError, httpx.ProtocolError, httpx.HTTPStatusError) as exc:
                    last_error = exc
            if response is None:
                raise last_error or RuntimeError("Didi API unavailable")
            payload = response.json()
            data = payload.get("data") or {}
            rows = data.get("items") or []
            total = int(data.get("total") or total or 0)
            for row in rows:
                title = clean(row.get("jobName"))
                if title:
                    description = clean(row.get("jobDuty", ""))
                    result.append(CollectedJob("滴滴", title, clean(row.get("workArea")) or "待确认", clean(row.get("jobTypeName")) or infer_category(title), infer_experience(description), [], clean(row.get("refreshTime")) or "今天", f"https://talent.didiglobal.com/job/{row.get('jdId')}", description))
            if not rows or len(result) >= total:
                break
            page_no += 1
    return result


def collect_netease() -> list[CollectedJob]:
    endpoint = "https://hr.163.com/api/hr163/position/queryPage"
    headers = {**HEADERS, "Origin": "https://hr.163.com", "Referer": "https://hr.163.com/job-list.html", "Content-Type": "application/json"}
    result: list[CollectedJob] = []
    page = 1
    pages = 1
    dynamic_timeout = httpx.Timeout(30.0, connect=12.0)
    with httpx.Client(headers={**headers, "Connection": "close"}, timeout=dynamic_timeout, follow_redirects=True) as client:
        while page <= pages:
            response = request_with_retries(client, "POST", endpoint, json={"currentPage": page, "pageSize": 100, "positionName": "", "workPlace": "", "workType": ""})
            payload = response.json()
            if payload.get("code") != 200:
                raise RuntimeError(f"NetEase API returned code={payload.get('code')} msg={payload.get('msg')}")
            data = payload.get("data") or {}
            pages = min(int(data.get("pages") or 1), 30)
            for row in data.get("list") or []:
                title = clean(row.get("name"))
                if title:
                    place = ", ".join(clean(value) for value in (row.get("workPlaceNameList") or []) if clean(value)) or "待确认"
                    source = f"https://hr.163.com/job-detail.html?id={row.get('id')}"
                    text = f"{row.get('requirement', '')} {row.get('description', '')}"
                    result.append(CollectedJob("网易", title, place, clean(row.get("firstPostTypeName")) or infer_category(title), infer_experience(text), [], "今天", source, clean(text)))
            if not data.get("list"):
                break
            page += 1
    return result


def collect_ctrip() -> list[CollectedJob]:
    endpoint = "https://job.ctrip.com/api/hrrecruit/getJobAd"
    headers = {**HEADERS, "Origin": "https://job.ctrip.com", "Referer": "https://job.ctrip.com/experienced/jobList", "Content-Type": "application/json"}
    result: list[CollectedJob] = []
    with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True) as client:
        for category in (1, 2):
            first = client.post(endpoint, json={"condition": {"category": category}, "pager": {"index": "1", "size": "100"}})
            first.raise_for_status()
            payload = first.json()
            if payload.get("retCode") != "201":
                raise RuntimeError(f"Ctrip API returned retCode={payload.get('retCode')} msg={payload.get('retMessage')}")
            value = payload.get("retValue") or {}
            total = int(value.get("total") or 0)
            rows = value.get("recruitJobAdList") or []
            # The official endpoint uses a 1-based pager. One 100-row request is enough for current totals.
            for row in rows:
                title = clean(row.get("jobTitle"))
                if title:
                        description = clean(row.get("requirements", ""))
                        result.append(CollectedJob("携程", title, clean(row.get("cityName")) or "待确认", infer_category(title), infer_experience(description), [], clean(row.get("publishDate")) or "今天", f"https://job.ctrip.com/experienced/job-detail/{row.get('jobId')}", description))
            if len(rows) < total:
                for index in range(2, (total + 99) // 100 + 1):
                    response = client.post(endpoint, json={"condition": {"category": category}, "pager": {"index": str(index), "size": "100"}})
                    response.raise_for_status()
                    value = response.json().get("retValue") or {}
                    for row in value.get("recruitJobAdList") or []:
                        title = clean(row.get("jobTitle"))
                        if title:
                            result.append(CollectedJob("携程", title, clean(row.get("cityName")) or "待确认", infer_category(title), infer_experience(row.get("requirements", "")), [], clean(row.get("publishDate")) or "今天", f"https://job.ctrip.com/experienced/job-detail/{row.get('jobId')}"))
    return result


def collect_lenovo() -> list[CollectedJob]:
    """Read Lenovo's public Avature career search pages.

    The portal exposes ordinary HTML pages and a ``jobOffset`` cursor instead of
    a JSON endpoint.  We keep the first ten pages (the newest 100 postings) so a
    daily sync remains bounded while still covering current China openings.
    """
    base = "https://jobs.lenovo.com/en_US/careers/SearchJobs/"
    result: list[CollectedJob] = []
    seen: set[str] = set()
    headers = {**HEADERS, "Accept": "text/html,application/xhtml+xml"}
    with httpx.Client(headers=headers, timeout=TIMEOUT, follow_redirects=True) as client:
        for offset in range(0, 100, 10):
            response = request_with_retries(client, "GET", base, params={"jobRecordsPerPage": 10, "jobOffset": offset})
            soup = BeautifulSoup(response.text, "html.parser")
            links = soup.select("h3.article__header__text__title a[href*='/JobDetail/']")
            if not links:
                break
            for anchor in links:
                title = clean(anchor.get_text(" "))
                source = anchor.get("href") or ""
                if not title or not source or source in seen:
                    continue
                box = anchor.find_parent(class_="article__header__text")
                context = clean(box.get_text(" ") if box else "")
                # The China filter is intentionally conservative.  The portal's
                # location text contains both English and Chinese labels.
                if not re.search(r"\bChina\b|中国|Beijing|Shanghai|Shenzhen|Tianjin|Hong Kong", context, re.I):
                    continue
                seen.add(source)
                subtitle = box.select_one(".article__header__text__subtitle") if box else None
                location_text = clean(subtitle.select_one("span").get_text(" ") if subtitle and subtitle.select_one("span") else "")
                city = location_text or "中国"
                category_node = box.select_one(":scope > span.paragraph") if box else None
                category = clean(category_node.get_text(" ")) if category_node else infer_category(title)
                date_match = re.search(r"(?:Posted|已发布)\s+(.+)$", context, re.I)
                date = clean(date_match.group(1)) if date_match else "今天"
                result.append(CollectedJob("联想集团", title, city, category, infer_experience(context), [], date, source))
    return result


def collect_byd() -> list[CollectedJob]:
    url = "https://job.byd.com/portal/api/portal-api/position/queryList"
    headers = {**HEADERS, "Origin": "https://job.byd.com", "Referer": "https://job.byd.com/portal/pc/", "lang": "zh_CN"}
    result = []
    with httpx.Client(headers=headers, timeout=TIMEOUT) as client:
        for offset in range(0, 2100, 100):
            payload = {"positionTypeArr": [], "positionProvinceArr": [], "positionCityArr": [], "positionOrgArr": [], "vagueCondition": "", "searchType": 1, "zpType": "00251", "pageNum": offset, "pageSize": 100}
            response = client.post(url, json=payload)
            response.raise_for_status()
            data = response.json().get("data") or {}
            rows = data.get("data") or []
            for row in rows:
                title = clean(row.get("positionName"))
                code = row.get("positionCode")
                if title and code:
                    result.append(CollectedJob("比亚迪", title, clean(row.get("city")) or "待确认", infer_category(title), "不限", [], clean(row.get("publishTime")) or "今天", f"https://job.byd.com/portal/pc/#/social/detail?positionCode={code}"))
            if len(result) >= int(data.get("total") or len(result)) or not rows:
                break
    return result


def _huawei_city(value: str | None) -> str:
    """Normalize Huawei's ``China\\Province-City`` location format."""
    text = clean(value).replace("\\\\", "\\")
    if not text:
        return "待确认"
    # The API may return multiple locations separated by semicolons. Keep one
    # canonical city per record, matching the rest of the application.
    parts = [clean(part) for part in re.split(r"[;,；]+", text) if clean(part)]
    for part in reversed(parts):
        part = re.sub(r"^(?:China|中国)[\\/\\s]*", "", part, flags=re.I)
        token = part.rsplit("\\", 1)[-1]
        token = token.rsplit("/", 1)[-1]
        token = token.rsplit("-", 1)[-1].strip()
        city = normalize_city(token)
        if city != "待确认":
            return city
    return "待确认"


def _huawei_date(value) -> str:
    text = clean(str(value or ""))
    if not text:
        return "今天"
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return text[:10] if re.match(r"^\d{4}-\d{2}-\d{2}", text) else "今天"


def _huawei_experience(post: dict) -> str:
    raw = post.get("workYear")
    if raw not in (None, ""):
        value = clean(str(raw))
        if value.isdigit():
            years = int(value)
            if years >= 10:
                return "10年以上"
            if years >= 5:
                return "5-10年"
            if years >= 3:
                return "3-5年"
            if years >= 1:
                return "1-3年"
    return infer_experience(detail_text(post.get("jobRequire", "")))


def collect_huawei() -> list[CollectedJob]:
    """Collect current Chinese positions from Huawei's official career API."""
    endpoint = "https://career.huawei.com/reccampportal/services/portal/portalpub/getJob/newHr/page/{page_size}/{page}"
    headers = {
        **HEADERS,
        "Accept": "application/json",
        "Referer": "https://career.huawei.com/reccampportal/portal5/social-recruitment.html",
        "Connection": "close",
    }
    result: list[CollectedJob] = []
    seen: set[str] = set()
    timeout = httpx.Timeout(30.0, connect=12.0)
    with httpx.Client(headers=headers, timeout=timeout, follow_redirects=True) as client:
        first = request_with_retries(
            client,
            "GET",
            endpoint.format(page_size=100, page=1),
            params={
                "language": "zh_CN",
                "orderBy": "ISS_STARTDATE_DESC_AND_IS_HOT_JOB",
                "jobType": "1",
                "curPage": 1,
                "pageSize": 100,
            },
        )
        payload = first.json()
        page_vo = payload.get("pageVO") or {}
        total_pages = min(int(page_vo.get("totalPages") or 1), 10)
        pages = [payload]
        for page in range(2, total_pages + 1):
            response = request_with_retries(
                client,
                "GET",
                endpoint.format(page_size=100, page=page),
                params={
                    "language": "zh_CN",
                    "orderBy": "ISS_STARTDATE_DESC_AND_IS_HOT_JOB",
                    "jobType": "1",
                    "curPage": page,
                    "pageSize": 100,
                },
            )
            pages.append(response.json())

    for page_payload in pages:
        for post in page_payload.get("result") or []:
            job_id = post.get("jobId") or post.get("jobRequirementId")
            title = clean(post.get("jobname") or post.get("nameCn"))
            if not job_id or not title or str(job_id) in seen:
                continue
            seen.add(str(job_id))
            responsibilities = detail_text(post.get("mainBusiness") or post.get("mostlyDuty"))
            requirements = detail_text(post.get("jobRequire") or post.get("skillRequirements"))
            description = "\n\n".join(value for value in (responsibilities, requirements) if value)
            category = clean(post.get("categoryName") or post.get("jobFamilyName")) or infer_category(title)
            source = (
                "https://career.huawei.com/reccampportal/portal5/social-recruitment-detail.html"
                f"?jobId={job_id}&dataSource={post.get('dataSource') or 1}"
            )
            result.append(CollectedJob(
                "华为",
                title,
                _huawei_city(post.get("jobAddress") or post.get("jobArea")),
                category,
                _huawei_experience(post),
                [],
                _huawei_date(post.get("releaseDate") or post.get("issuanceStartDate") or post.get("creationDate")),
                source,
                description,
                responsibilities,
                requirements,
                detail_text(post.get("bonus") or post.get("bonusPoints")),
            ))
    return result

COLLECTORS = {
    "字节跳动": collect_bytedance,
    "腾讯": collect_tencent,
    "阿里巴巴": collect_alibaba,
    "美团": collect_meituan,
    "滴滴": collect_didi,
    "比亚迪": collect_byd,
    "网易": collect_netease,
    "携程": collect_ctrip,
    "联想集团": collect_lenovo,
    "华为": collect_huawei,
}


def collect_all(companies: Iterable[str] | None = None) -> tuple[list[CollectedJob], list[dict]]:
    names = list(companies or COLLECTORS)
    jobs: list[CollectedJob] = []
    errors: list[dict] = []
    # Dynamic career sites are sensitive to concurrent TLS handshakes. Three
    # workers keeps the full sync fast while preventing avoidable disconnects.
    with ThreadPoolExecutor(max_workers=min(3, max(1, len(names)))) as executor:
        pending = {executor.submit(COLLECTORS[name]): name for name in names if name in COLLECTORS}
        for future in as_completed(pending):
            name = pending[future]
            try:
                jobs.extend(future.result())
            except Exception as exc:
                errors.append({"company": name, "failure_type": classify_error(exc), "error": f"{type(exc).__name__}: {exc}"})
    for name in names:
        if name not in COLLECTORS:
            errors.append({"company": name, "error": "unknown company"})
    return jobs, errors

