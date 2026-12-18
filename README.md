# 职位雷达 MVP

这是一个可直接打开的前端 MVP，聚合字节跳动、腾讯、阿里巴巴和美团的中文招聘岗位展示。页面默认带演示数据，启动后端时会优先读取 `/api/jobs`，接口不可用则自动降级。

## 运行

直接双击 `index.html`，或在本目录启动任意静态服务器，例如：

```bash
python -m http.server 8080
```

然后访问 `http://localhost:8080`。

## 已实现

- 四家公司职位卡片和官方招聘入口
- 关键词搜索
- 公司、城市、职能、经验筛选
- 最新、公司、职位名称排序
- 收藏职位，保存在浏览器本地
- 移动端响应式布局
- 加载更多和空结果状态

## 真实采集与 API 接入

已加入四家公司独立采集器，位置在 `backend/collectors.py`。采集器访问官方招聘页，尝试从页面链接和文本中提取职位，并统一为 `company/title/city/category/experience/tags/date/source`。

启动后端后，前端会请求 `/api/jobs`。同步任务可调用 `POST /api/sync`，也可以传递公司列表，例如 `{"companies":["腾讯","美团"]}`。

采集器受招聘站点页面结构、地区、登录状态和反爬策略影响，页面结构变化时需要更新对应适配器。当前实现没有绕过登录或反爬，也没有声称已经覆盖所有职位。申请动作始终回到公司官网。



## 当前完善

- 前端通过 `http://127.0.0.1:8000/api/jobs` 读取后端数据
- 新增“同步职位”按钮，可调用 `POST /api/sync`
- 后端不可用时仍保留本地演示数据
## 启动方式

现在使用单服务模式，FastAPI 同时提供网页和 API：

```powershell
powershell -ExecutionPolicy Bypass -File .\start-dev.ps1
```

访问 `http://localhost:8080`。健康检查地址是 `http://localhost:8080/api/health`。

## 企业来源扩展

`backend/company_sources.json` 建立了中国企业500强来源登记格式，已录入当前榜单前25家企业的公司入口和招聘入口状态。`enabled` 仅对已核实有公开招聘入口的企业开启，避免把公司官网误当成招聘接口。后续企业可以按同一格式扩展，采集器会记录未配置入口的状态。

当前已接入并经过官方接口验证的来源包括字节跳动、腾讯、阿里巴巴、美团、滴滴、比亚迪、网易和携程。可使用 `python backend/run_full_sync.py` 执行全量同步，使用 `python backend/verify_companies.py` 对500强来源逐家核实。两项任务都会把结果写入 `backend/logs/`，网页的“同步日志”页面会读取这些历史记录。

企业500强名单来源于商务部开放数据平台，平台提供 2025 年中国500强企业 CSV/XLSX 数据下载。[商务部中国500强企业数据](https://opendata.mofcom.gov.cn/front/data/detail?id=NM014)

## 企业核实日志

企业核实记录可在网页日志页查看，也可直接访问 `GET /api/verification/logs`。日志文件保存在 `backend/logs/verification_*.json`，记录每家企业的入口、HTTP 状态、职位数量和失败原因。
