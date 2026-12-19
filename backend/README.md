# 后端 API

## 启动

```bash
cd backend
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

接口地址：

- `GET /api/health`
- `GET /api/jobs?q=算法&city=深圳`
- `POST /api/sync`

首次启动会创建 `jobs.db`，并写入少量种子职位。`/api/sync` 是后续接入四家公司公开招聘接口或合规页面采集器的入口。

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

## 当前官方采集器

- 字节跳动、腾讯、阿里巴巴、美团
- 滴滴：`talent.didiglobal.com/recruit-portal-service/api/job/front/list`
- 比亚迪：`job.byd.com/portal/api/portal-api/position/queryList`
- 网易：`hr.163.com/api/hr163/position/queryPage`
- 携程：`job.ctrip.com/api/hrrecruit/getJobAd`
- 联想：`jobs.lenovo.com` 公开分页招聘页

动态接口使用独立连接超时、HTTPS/HTTP 回退和有限重试，日志会记录 SSL、超时、WAF、502 等失败类型。

本轮新增职位及失败原因会写入 `backend/logs/sync_*.json` 和 `backend/logs/verification_*.json`。
