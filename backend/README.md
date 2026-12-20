# 职位雷达 API

按[项目说明](../README.md)启动单服务。打开 [API 文档](http://localhost:8080/docs)可以查看请求参数。

| 请求 | 用途 |
| --- | --- |
| GET /api/companies | 每家企业的最新核实状态、排名、在招数、主要城市、岗位类别和岗位示例 |
| GET /api/job-filters | 在招企业、岗位类别与工作地点的数量 |
| GET /api/jobs | 组合检索并按 limit 和 offset 分页。可选排序 newest、oldest、company、title |
| GET /api/health | 活跃岗位数和同步时间 |
| POST /api/sync | 空对象同步全部，传入 {"companies":["腾讯","美团"]} 可以定向同步 |
| GET /api/sync/status | 进度、已核实家数、采集数和异常信息 |
| GET /api/verification/logs | 各企业核实明细。summary=true 省略职位 ID，limit 控制批次数量 |
| GET /api/sync/logs | 历史同步摘要，含旧版记录 |

## 存储和日志

- jobs.db 中的 jobs 保存历史快照里的岗位，is_active=1 表示当前展示。一次成功或部分成功的采集仅展示该次核实的职位。明确返回零条会归档旧岗位。请求失败时保留上一次快照，企业库标记为历史。
- source_status 为每家企业保存最近的状态。升级时只归档演示数据、误抓和不再出现的旧记录，保留历史。
- logs/verification_*.json 记录查询时间、入口、可用的 HTTP 状态、各页统计、去重后 ID 与原因。运行中逐家追加到同名 .jsonl，结束后原子写入 JSON。
- logs/sync_*.json 记录同一批次的兼容摘要。核实日志 success_count 以企业计，jobs_written 以职位计。同步摘要 success_count 以职位计。
- kind 为 reconciliation 的记录是多个批次合并的复核快照。可按企业的 run 字段回查原批次。该记录的新增数对比升级前的库，其他批次的新增数按本次新插入的岗位 ID 统计。
- 定制入口在 recruitment.py、extra_sources.py、collectors.py 和 huawei.py 中。没有可用专用入口时，检查公开招聘页或官网的结构化职位和详情链接。公告、测试岗位、不可核实的分类页不作职位入库。

## 华为定向同步

向 `POST /api/sync` 提交 `{"companies":["华为"]}`，通过 `GET /api/sync/status` 查看进度。打开 [同步日志](http://localhost:8080/sync-logs.html) 查看每个入口的分页、去重和入库数。日志接口 `GET /api/sync/logs?summary=true` 可省略逐条职位明细。

- 新版官网通过 `getJobPage` 遍历中英文社招（SR）和校招（CR，场景 CAMPUS），并补查旧版中英文列表。
- 按招聘需求编号去重，优先保留中文。校招意向归入职位详情，冬夏令营和已过期广告不计入职位。多地点可分别筛选，职位仅计一次。
- 仅提供最后更新时间的职位带有 `date_kind=更新`。请求某个入口或详情失败时会记录原因并保留已成功读取的职位。
- `GET /api/jobs?company=华为&q=校招&city=深圳&limit=100&offset=0` 可组合检索。根据返回的 `total` 分页读取。
- 在 backend 目录运行 `python -m unittest -v test_huawei` 可离线测试。
