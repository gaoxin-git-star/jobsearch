# 职位雷达 2.0

按企业、城市、岗位、经验和关键词查找公开招聘职位。企业库列出两期榜单中的全部企业，含尚未取得岗位的企业。网页与 API 由同一个 FastAPI 服务提供。

## 技术架构

[![职位雷达 2.0 技术架构，绿色表示查询与读取，橙色表示同步与写入](docs/architecture.png)](docs/architecture.svg)

浏览职位和企业概况时，服务直接读取本地数据。网页和命令行共用同一套采集逻辑，按企业写入职位、核实状态和日志。

[架构说明与同步时序](docs/architecture.md) · [高清 PNG](docs/architecture.png) · [可编辑 SVG](docs/architecture.svg)

## 启动

在项目根目录运行以下命令。首次运行安装依赖，SQLite 数据库在启动时自动创建。新数据库不写入模拟职位。

```powershell
Set-Location backend
python -m pip install -r requirements.txt
python -m uvicorn main:app --host 127.0.0.1 --port 8080
```

- [发现职位](http://localhost:8080/) 可手动同步整个企业库。查询结果按需加载。
- [企业库](http://localhost:8080/companies.html) 支持切换榜单、搜索、排序和筛选。展开企业后可以按地点、岗位类别进入职位列表。
- [同步日志](http://localhost:8080/sync-logs.html) 中可选择历史批次，展开查看各入口、耗时、分页、采集数与失败原因。

## 榜单与统计

企业名录存储在 backend/company_sources.json。使用[《财富》2026 年中国500强](https://www.fortunechina.com/fortune500/c/2026-07/21/content_475181.htm)作为默认榜单，同时保留[2025 年榜单](https://www.fortunechina.com/fortune500/c/2025-07/22/content_467056.htm)。两期按企业合并共 544 家，另保留字节跳动、滴滴两家原有企业。排名字段分别为 rank 和 rank_2025。

| 状态 | 含义 |
| --- | --- |
| 已采集 | 本次入口取得有效岗位 |
| 部分采集 | 已采到岗位，有入口或分页失败，或存在统计范围限制 |
| 接口返回零条 | 查询的公开接口明确返回零条，其他渠道可能仍有岗位 |
| 核实失败 | 访问失败或无法核实有效职位，不能据此判断企业停招 |
| 待核实 | 本地尚未执行核实 |

同一职位在多个城市招聘只计一次。岗位范围以公开入口为限，集团子公司、共享招聘站以及未标注截止时间的页面可能存在覆盖偏差。公开接口或网页格式变化会影响采集。投递前请核对页面所列官方来源。

## 运行与维护

在 backend 目录执行下列命令可单独核实企业、运行完整同步或执行离线测试。定时任务也可调用同一脚本。请避免 CLI 与网页并行启动同步。

```powershell
python verify_companies.py 华为 腾讯
python verify_companies.py
python -m unittest discover -v
```

本地库和同步日志不随源代码提交。详见[接口与日志说明](backend/README.md)。
