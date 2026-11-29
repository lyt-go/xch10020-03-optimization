# 岩土工程勘察数据管理系统

岩土工程师、钻探技师和试验员共同管理勘察钻孔数据，记录岩土样品试验结果，核验地层分层后按勘察规范编制报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 项目登记 | `project_register` | 勘察项目 | 项目编号、项目名称、工程地点 |
| 钻孔记录 | `borehole_record` | 钻孔档案 | 钻孔编号、所属项目、钻孔深度 |
| 地层划分 | `stratum_layer` | 地层记录 | 所属钻孔、层序编号、层底深度 |
| 土样采集 | `soil_sample` | 土样档案 | 样品编号、取样钻孔、取样深度 |
| 室内试验 | `lab_test` | 试验记录 | 试验编号、样品编号、试验项目 |
| 原位测试 | `in_situ_test` | 测试记录 | 测试编号、测试钻孔、测试类型 |
| 岩样鉴定 | `rock_sample` | 岩样档案 | 岩样编号、取样钻孔、岩石名称 |
| 水文观测 | `groundwater_obs` | 水文记录 | 钻孔编号、初见水位、稳定水位 |
| 钻探日志 | `drilling_log` | 钻探记录 | 所属项目、钻孔编号、钻进回次、进尺深度 |
| 测绘布点 | `survey_point` | 测点档案 | 测点编号、所属项目、坐标X |
| 剖面图编绘 | `profile_section` | 剖面资料 | 剖面编号、所属项目、剖面起点 |
| 承载力分析 | `bearing_capacity` | 分析结果 | 分析对象、持力层深度、承载力特征值 |
| 物探测试 | `seismic_survey` | 物探数据 | 测线编号、测试方法、测线长度 |
| 参数统计 | `parameter_stat` | 统计成果 | 统计范围、参数名称、样本数量 |
| 勘察报告 | `survey_report` | 报告编制 | 报告编号、所属项目、报告章节 |
| 质量审查 | `quality_check` | 审查记录 | 审查对象、审查类型、审查标准 |
| 仪器标定 | `equipment_calib` | 标定记录 | 仪器名称、仪器编号、标定日期 |
| 数据归档 | `data_archive` | 归档档案 | 归档对象、归档类型、数据量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 钻探日志审阅与终孔核验

钻探日志按**所属项目 + 钻孔编号**定位，不能只凭孔号猜测；`钻进回次` 按整数
精确匹配，筛选回次 1 不会命中回次 10。

- `GET /api/drilling_log?所属项目=…&钻孔编号=…&钻进回次=…`：筛选；只给孔号但跨项目
  重号时，每行返回 `所属项目` 以便区分。
- `POST /api/drilling_log/review-sessions?project=…&number=…&size=1`：按孔打开
  审阅清单，`size` 控制每页条数（默认一条一页）。
- `GET /api/drilling_log/review-sessions/{id}?page=&size=`：翻页查看待审回次；
  会话打开后才受理的补交回次放在 `过程中补交`，不会混进技术员正在看的页。
- `POST /api/drilling_log/review-sessions/{id}/selections`：`values.回次` 为要勾选
  的回次（`mode` 支持 `add/remove/replace`）。
- `GET /api/drilling_log/review-queue/selected?project=…&number=…&rounds=1&rounds=2`：
  按已选回次回查，跨分页也能取回当时勾选的日志。
- `POST /api/drilling_log/review-sessions/{id}/confirm`：确认审阅清单，生成**只覆盖
  实际勾选范围**的回执，回执里用 `当时已有` / `过程中补交` 区分来源，`未纳入补交`
  列出本次没有覆盖的迟到回次。
- `POST /api/borehole_record/{id}/actions`（`确认终孔`）：跨模块对照有效回执与
  实际回次。未审回次（`pending_rounds`，含编号与进尺）和孔深范围内的缺段
  （`missing_segments`）保留待处理，孔档停在 `钻进中`；带同一 `request_id`
  重投可取回原受理结果。回执被退回补充、或补交在终孔受理后到达，都必须重新
  核验，不能只凭补交前的回执生效。未审回次与缺段全部核销后，孔档才进入 `已终孔`，
  之后才允许执行封孔。

回归测试（不依赖 pytest/httpx）：

```bash
cd backend
.venv/bin/python tests/test_drilling_review.py
.venv/bin/python tests/test_drilling_race.py   # 终孔核验与迟到补交并发
```
