# 职位雷达 2.0 技术架构

[![查询与采集的数据流](architecture.png)](architecture.svg)

绿色箭头表示查询和读取，橙色箭头表示同步、采集和写入。浏览器通过同一地址加载网页和访问 JSON API。后端由 Uvicorn 启动 FastAPI，按默认启动命令运行在单个进程内。

## 查询路径

| 网页 | 数据来源 | 交互方式 |
| --- | --- | --- |
| [发现职位](../app.js) | `/api/jobs`、`/api/job-filters`、`/api/health` | 后端组合筛选、排序和分页。浏览器展示已返回的职位详情，收藏 ID 保存在 localStorage |
| [企业库](../companies.js) | `/api/companies` | 后端将名录、最新核实状态与在招岗位聚合。前端切换榜单、搜索和排序，按企业、城市或类别跳转到职位页 |
| [同步日志](../logs.js) | `/api/verification/logs`、`/api/sync/logs` | 合并核实明细与历史摘要，按批次 ID 去重，展开企业可查看具体入口与失败原因 |

企业库以[企业名录](../backend/company_sources.json)为基础，保留未核实和未取得职位的企业。职位数量按启用记录统计，多地点职位在企业总数中只算一次，在每个对应地点各算一次。当前网页请求不会实时访问外部招聘站点。

## 一次同步如何执行

```mermaid
sequenceDiagram
    participant UI as 浏览器
    participant API as FastAPI
    participant V as directory.verify
    participant C as 采集器
    participant Site as 公开招聘入口
    participant DB as SQLite
    participant F as 日志文件
    UI->>API: POST /api/sync
    API-->>UI: queued
    API->>V: BackgroundTasks 执行 run_sync
    V->>V: 读取名录并筛选目标企业
    par 核实各家企业
        loop 最多 10 家企业并发，按完成顺序处理
            V->>C: collect_source(config)
            C->>Site: 请求职位列表或招聘网页
            Site-->>C: 响应、空列表或错误
            C-->>V: 去重岗位、核实状态、访问记录
            V->>DB: 逐家提交职位变更与 source_status
            V->>F: 追加并刷新 JSONL
            V-->>API: 进度回调
        end
    and 浏览器查询进度
        loop 同步期间
            UI->>API: GET /api/sync/status
            API-->>UI: 已核实企业数和已采集职位数
        end
    end
    V->>F: 生成核实明细与同步摘要，移除临时 JSONL
    V-->>API: 返回批次结果
    API-->>UI: 下次轮询返回 completed
    UI->>API: 刷新职位列表、统计与筛选项
```

上图展示网页启动并完成一个批次的流程。命令行入口 [verify_companies.py](../backend/verify_companies.py) 初始化数据库后直接调用 [directory.verify](../backend/directory.py)，无需启动 Web 服务。

## 采集与数据更新

1. [recruitment.py](../backend/recruitment.py) 根据企业和站点选择采集器。专用逻辑分布在 [extra_sources.py](../backend/extra_sources.py)、[collectors.py](../backend/collectors.py) 和 [huawei.py](../backend/huawei.py)。通用入口使用 HTTPX 请求公开数据，用 Beautiful Soup 解析网页，并检查结构化职位和详情链接。
2. 采集器规范化岗位字段并按来源去重。优先使用企业名和外部职位编号生成稳定 ID，缺少编号时使用企业、标题、城市和来源链接。[job_store.py](../backend/job_store.py) 负责插入或更新，兼容已有华为岗位编号。
3. [directory.py](../backend/directory.py) 在单个 SQLite 连接中逐家提交。成功和部分成功都用本次取得的岗位更新展示范围。接口明确返回零条时归档历史岗位。核实失败时保留上次可用结果，更新企业状态和失败原因。
4. 运行中每家企业的明细追加到 `backend/logs/verification_*.jsonl`。完成时生成 `verification_*.json` 和 `sync_*.json`，前者记录逐企明细和岗位 ID，后者提供同步摘要。两者共享批次编号。字段口径见[接口与日志说明](../backend/README.md)。

## 运行边界

- [main.py](../backend/main.py) 的任务锁和进度状态属于当前进程。重启后可查数据库和已完成批次的日志，正在执行的任务不会自动续跑。
- 定时采集需要外部计划任务调用脚本。命令行与网页不共享进程锁，部署时应避免重叠运行。
- SQLite 文件和日志留在运行主机。新环境首次启动会创建空库，完成同步后才有真实职位。

[返回项目首页](../README.md) · [高清 PNG](architecture.png) · [编辑 SVG](architecture.svg)
