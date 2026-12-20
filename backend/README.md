# 后端 API

## 启动

```bash
cd backend
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt
python -m uvicorn main:app --host 127.0.0.1 --port 8080
```

接口地址：

- `GET /api/health`
- `GET /api/jobs?q=算法&city=深圳`
- `POST /api/sync`

首次启动会创建 `jobs.db`，并写入少量种子职位。网页和 API 共用 http://localhost:8080/ 。

`POST /api/sync` 接收 JSON 请求体，例如：

```json
{"companies":["腾讯","美团"]}
```

不传公司列表时会同步全部已接入的官方采集器。

## 同步历史日志

每次同步都会在 `backend/logs/` 生成一个独立 JSON 文件，包含：

- `started_at`、`finished_at`、`duration_ms`
- 总成功数量和失败数量
- 每家公司成功数量
- 每家公司失败原因
- 本次采集到的职位及官方链接

也可以通过 `GET /api/sync/logs` 查看最近的同步记录。

## 华为定向同步

向 `POST /api/sync` 提交 `{"companies":["华为"]}`，通过 `GET /api/sync/status` 查看进度。打开 [同步日志](http://localhost:8080/sync-logs.html) 查看每个入口的分页、去重和入库数。日志接口 `GET /api/sync/logs?summary=true` 可省略逐条职位明细。

- 新版官网通过 `getJobPage` 遍历中英文社招（SR）和校招（CR，场景 CAMPUS），并补查旧版中英文列表。
- 按招聘需求编号去重，优先保留中文。校招意向归入职位详情，冬夏令营和已过期广告不计入职位。多地点可分别筛选，职位仅计一次。
- 仅提供最后更新时间的职位带有 `date_kind=更新`。请求某个入口或详情失败时会记录原因并保留已成功读取的职位。
- `GET /api/jobs?company=华为&q=校招&city=深圳&limit=100&offset=0` 可组合检索。根据返回的 `total` 分页读取。
- 在 backend 目录运行 `python -m unittest -v test_huawei` 可离线测试。

## 当前官方采集器

- 华为：[社会招聘](https://career.huawei.com/cn/social-recruitment-job-list)、[校园招聘](https://career.huawei.com/cn/campus-recruitment-job-list)

- 字节跳动、腾讯、阿里巴巴、美团
- 滴滴：`talent.didiglobal.com/recruit-portal-service/api/job/front/list`
- 比亚迪：`job.byd.com/portal/api/portal-api/position/queryList`
- 网易：`hr.163.com/api/hr163/position/queryPage`
- 携程：`job.ctrip.com/api/hrrecruit/getJobAd`
- 联想：`jobs.lenovo.com` 公开分页招聘页

动态接口使用独立连接超时、HTTPS/HTTP 回退和有限重试，日志会记录 SSL、超时、WAF、502 等失败类型。

本轮新增职位及失败原因会写入 `backend/logs/sync_*.json` 和 `backend/logs/verification_*.json`。
