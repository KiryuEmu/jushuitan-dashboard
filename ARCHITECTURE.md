# 架构说明(ARCHITECTURE)

> 适用版本: v2.0.0 起。目标: 长期维护(1 年以上)时, 代码边界清楚、接口稳定、数据与程序分离、升级不动用户数据。

## 一、总体分层

```
jushuitan-scraper/
├── jushuitan/                 # 核心 Python 包(无界面、可被 CLI/看板/worker 复用)
│   ├── __init__.py            # __version__(版本号唯一来源)、APP_ID
│   ├── common.py              # 路径(HERE)、时间/真值/日志工具、DAILY_DIR 等常量
│   ├── config.py              # config.ini 读取 + JST_* 环境变量覆盖 + DEFAULTS
│   ├── errors.py              # JstApiError / WebError
│   ├── fields.py              # 英文字段 → 中文表头 FIELD_LABELS(156 项)
│   ├── export.py              # csv/xlsx/sqlite/jsonl 导出、时间文件命名、去重/flatten
│   ├── runtime.py             # 可写临时目录 runtime_tmp: 切换 TEMP/TMP、清理过期 playwright-artifacts、替子进程注入 env
│   ├── openapi/               # 开放平台版
│   │   ├── endpoints.py       # ENDPOINTS 数据集清单(新增数据集改这里)
│   │   ├── client.py          # 签名、JstClient、分页解包、7 天切片、请求体构造
│   │   ├── service.py         # pull_endpoint 增量/断点
│   │   └── cli.py             # init/selftest/endpoints/test/raw/pull
│   ├── web/                   # 网页版(Playwright)
│   │   ├── config.py          # WebConfig、web_profiles 路径、取路径工具
│   │   ├── session.py         # Session(持久化 profile + Cookie 备份/恢复、有头/无头)
│   │   ├── recorder.py        # 录制 XHR JSON → profile、分页识别
│   │   ├── profiles.py        # profile 读写与校验
│   │   ├── scraper.py         # 重放抓取、去重、导出(export_rows)、DOM 兜底
│   │   ├── login.py           # 官方登录(账号密码/扫码/短信/手动)与状态查询
│   │   ├── commands.py        # record/test/pull/dom 命令实现
│   │   ├── orders.py          # 内置订单列表(jTable API 直连)
│   │   ├── costs.py           # 内置商品成本价(GetPageListV2)
│   │   ├── cost_fill.py       # 空成本价自动回填(组合明细递归汇总 / 供应商报价)
│   │   ├── registry.py        # 内置数据集注册表(BUILTIN_DATASETS)
│   │   └── cli.py             # 子命令装配 + selftest
│   └── report/
│       ├── daily.py           # 销售日报计算 + xlsx 输出
│       └── __init__.py
├── jst.py / jst_web.py / daily_report.py   # 兼容入口(shim): 旧命令原样可用
├── dashboard/                 # 本地 Web 看板
│   ├── app.py                 # 门面: 配置/全局状态/兼容函数 + main()
│   ├── common.py              # 常量、字段中文化、金额列识别与校验
│   ├── store.py               # 数据源扫描、Excel/SQLite 读取、合并去重、字段识别、KPI/分页/查询
│   ├── webctl.py              # 网页版子进程控制: 登录/录制开关、profile 过滤、状态
│   ├── scrape.py              # 抓取选项构建、命令拼装(build_cmd)、任务管理 JobManager
│   ├── reports.py             # 销售日报(调 jushuitan.report)
│   ├── profit.py              # 成本/利润/利润率派生字段(成本价表匹配、加权聚合辅助)
│   ├── server.py              # HTTP 路由/静态服务/导出(纯 api 注入, 无全局状态)
│   ├── preflight.py           # 抓取前自检(自动修复 + 浏览器检测/接口探测/结果汇总, 只读)
│   ├── static/                # 前端(原生 JS + 手写 SVG, 无构建步骤)
│   └── test_dashboard.py      # 看板自测(549 项)
├── launcher.py                # 打包入口: exe 名区分看板主程序 / worker
├── build_exe.py + packaging/  # PyInstaller 一键打包、安装程序、图标/版本信息/说明、安装界面回归 test_installer_gui.py
├── run*.bat                   # 源码运行的 Windows 包装
└── Daily IO/、web_profiles/   # 用户数据(不在代码内, 升级保留)
```

## 二、数据流与调用关系

1. **看板 HTTP 请求** → `dashboard/server.py:make_handler(api)` → `dashboard/app.py` 里的包装函数 → 对应模块:
   - 数据源/KPI/明细: `store.Store`(扫描 `DATA_DIRS` → 读 Excel/SQLite → `localize_dataset` 中文化 → 缓存)
   - 抓取: `scrape.build_options` / `scrape.build_cmd` / `JobManager` → 子进程:
     - 源码: `python jst.py|jst_web.py ...`
     - 冻结: `jushuitan-worker.exe jst|jst_web|daily_report ...`
   - 网页版登录/录制: `webctl.WebControl` 起子进程(jst_web login/record), 日志经 stdout 管道回传
   - 销售日报: `reports.generate` → `jushuitan.report.daily`
2. **命令行** → `jst.py` / `jst_web.py` / `daily_report.py`(以及 `python -m jushuitan...` 可选) → `jushuitan` 包。
3. **worker**(冻结) → `launcher.py` 按 exe 名进入 worker → `import jst|jst_web|daily_report` → 调 `main(args)`。

## 三、对外稳定契约

长期维护时, 这些约定尽量只加不改:

### 1. 命令行
- `jst.py`: init / selftest / endpoints / test / raw / pull; 全局 `--config`, 子命令参数见 README.md。
- `jst_web.py`: login / status / profiles / record / test / pull / dom / orders / costs / check / selftest。
- `daily_report.py`: `--input`(必填)、`--cost`、`--date`、`--all-dates`、`--include-cancelled`、`--out-dir`。
- 退出码: 0 成功; 2 参数/业务失败(或 --fail-fast 中止); 130 Ctrl+C。

### 2. HTTP API(看板)
全部 JSON; 错误 `{ok:false,error}` + 400/404/500。

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/health` | `{ok, version, app:"jushuitan-dashboard"}` |
| GET | `/api/sources` | 数据源列表 |
| GET | `/api/overview` | KPI/趋势/分类/明细列(参数: source, start, end, date, amount, category, category2) |
| GET | `/api/rows` | 分页/搜索/排序 |
| GET | `/api/export` | CSV 导出 |
| GET | `/api/scrape/options` | 引擎/数据集/登录状态 |
| POST | `/api/scrape/preflight` | 抓取前只读自检(环境/凭证或登录态/数据集/浏览器/接口实测) |
| POST | `/api/scrape` | 启动抓取任务(202) |
| POST | `/api/open-path` | 在资源管理器中定位数据源文件 |
| POST | `/api/open-dir` | 打开数据目录 |
| GET | `/api/jobs`、`/api/jobs/<id>` | 任务列表/日志 |
| POST | `/api/jobs/<id>/cancel` | 取消任务 |
| GET | `/api/web/status` | 官方登录状态 |
| POST | `/api/web/login`、`/api/web/login/confirm`、`/api/web/login/cancel` | 官方登录 |
| GET | `/api/web/record` | 录制状态/已录制数据集 |
| POST | `/api/web/record`、`/api/web/record/confirm`、`/api/web/record/cancel` | 录制列表 |
| POST | `/api/report` | 生成销售日报 |

### 3. 文件格式
- 配置: `config.ini`(`[auth]` `[api]` `[output]`), `web_config.ini`(`[browser]` `[output]` `[pull]`); 兼容 BOM/环境变量 `JST_PARTNERID/KEY/TOKEN`、`JST_WEB_USER/PASS`。
- 网页版 profile: `web_profiles/<name>.json`(含 `request`/`paging`/`dedupe_keys` 等; 没有 `request` 的文件会被跳过, `_` 开头和 `*.state.json` 视为内部文件)。
- 登录态: `web_profiles/_chrome/`(持久化浏览器用户目录) + `web_profiles/_chrome.state.json`(Cookie 备份, 仅补缺失/不过期的 Cookie)。
- 输出: 默认 `Daily IO/<YYYY-MM-DD_HH-MM-SS>.xlsx`(可 `--keep-name`/`--name-by-time` 调整), `sqlite_file` 默认同目录 `jst.db`; 销售日报 `Daily IO/销售日报_<日期>_<时间>.xlsx`(4 个 sheet: 日报汇总/商品明细/商品汇总/说明)。
- 固定成本表: `Daily IO/商品成本价.xlsx` 不按日期命名; `jushuitan.web.scraper.export_rows(..., fixed_filename=COST_FILENAME)` 写临时文件后 `os.replace` 原子替换并清理旧版日期成本表; `dashboard.store.Store.cost_lookup()` 只读第一个数据目录里的这一份文件(缓存签名含 size/mtime_ns), 看板利润列/销售日报/`daily_report.py`(不传 `--cost` 时读订单同目录)自动读取, 不再手动选成本源。

## 四、扩展点(升级时按这些位置改)

| 想加什么 | 改哪里 | 备注 |
|---|---|---|
| 开放平台新数据集 | `jushuitan/openapi/endpoints.py` 的 `ENDPOINTS` | 看板下拉自动出现; 字段中文名加到 `jushuitan/fields.py` |
| 网页版新的内置一键数据集 | `jushuitan/web/<新模块>.py` + `registry.py` 的 `BUILTIN_DATASETS` + `cli.py` 子命令 + `dashboard/scrape.py` `build_cmd` 分支 | 看板加常量 `WEB_BUILTIN_*` |
| 字段中文映射 | `jushuitan/fields.py` | 看板读旧 Excel 时也会用 |
| 导出新格式 | `jushuitan/export.py` | CSV/XLSX/SQLite/JSONL 已齐 |
| 报表新指标/sheet | `jushuitan/report/daily.py` | 注意缺成本时利润/毛利率留空, 不能用 0 充数 |
| 看板新 API | `dashboard/server.py` 路由 + `app.py` 包装 + `_API` 属性 | 保持 JSON 约定与状态码; 自检项在 `dashboard/preflight.py` 加 `_mk(...)` |
| 新的内置网页版数据集自检 | `jushuitan/web/check.py` 的 `_check_*` | 子进程输出最后一行 `__PREFLIGHT__ {json}` |
| 前端新面板 | `dashboard/static/index.html` + `app.js` + `style.css` | 无构建步骤, 直接刷新即可(记得 `Cache-Control: no-store` 已由 server 设) |
| 打包新增入口脚本 | `launcher.py` `SCRIPTS` + `packaging/dashboard.spec` hiddenimports | `jushuitan` 子模块已用 `collect_submodules` 自动收集 |
| 安装程序行为 | `packaging/installer.py` + `installer.spec` + `version_info_installer.txt` | 由 `build_exe.py` 在 zip 之后构建; 升级保留用户数据 |

## 五、兼容性与升级冗余设计

- **版本号唯一来源**: `jushuitan/__init__.py` 的 `__version__`(当前版本 1.1.8); `build_exe.py` 读取它生成 `聚水潭数据看板_v<版本>_win64.zip` 和 `聚水潭数据看板_安装程序_v<版本>.exe`; `packaging/version_info.txt`、`version_info_installer.txt` 同步维护。看板 `/api/health` 与安装程序 `--version` 返回同一版本。
- **旧入口全部保留**: `jst.py` / `jst_web.py` / `daily_report.py` 只是 shim, 旧命令、旧批处理、旧测试无需改动; 新代码请直接 import `jushuitan.*`。
- **看板 app.py 门面**: 旧全局变量与函数名(如 `DATA_DIRS`、`SOURCE_CACHE`、`WEB_LOGIN`、`build_scrape_cmd`、`DashboardHandler`)保留为可读写包装, `test_dashboard.py` 仍按路径加载 `dashboard/app.py` 并能注入配置。
- **升级不动用户数据**: `build_exe.py` 先构建到 `build/dist`(干净), 发布 zip 只从那里打包; 合并到 `dist/聚水潭数据看板/` 时只替换程序目录(`_internal`/exe/说明), `config.ini`、`web_config.ini` 已存在则保留, `Daily IO/`、`web_profiles/`、`dashboard.log` 完全不动。
  安装程序(`packaging/installer.py`)升级时同样保留 `Daily IO/`、`out/`、`web_profiles/`、`config.ini`、`web_config.ini`; 卸载默认保留数据, 加 `--remove-data` 才一起删。
- **冻结路径语义**: `jushuitan.common.HERE` 在冻结时 = exe 目录, 源码时 = 项目根; 可写数据都相对它 / 配置解析; 只读资源(static/模板)在 `_MEIPASS`。
- **运行临时目录**: Playwright 驱动(node)需要可写 TEMP, 受限环境/部分打包环境写系统 %TEMP% 会 EPERM; `jushuitan.runtime.prepare_runtime_temp()` 按 `JST_RUNTIME_TMP` → `<HERE>/runtime_tmp` → `%LOCALAPPDATA%/JushuitanDashboard/tmp` → `~/.jushuitan/tmp` 顺序选可写目录并切换 TEMP/TMP/TMPDIR, 所有子进程经 `runtime_env()` 继承。
- **依赖面很小**: 核心标准库; 仅 Excel 读写需要 openpyxl, 网页版需要 playwright + 本机 Chrome/Edge。
- **测试基线**: 看板 549 项 + 网页版 51 项 + 安装界面 13 项 + 开放平台准确性 30 项; 每次打包前自动跑看板+网页版+安装界面三组。

## 六、测试与质量

```bat
python -X utf8 dashboard/test_dashboard.py   # 看板 549 项
python -X utf8 jst_web.py selftest           # 网页版 51 项(自动跑 web_test.py)
python -X utf8 packaging/test_installer_gui.py  # 安装界面 13 项(高 DPI 按钮可见性, 不实际安装)
python -X utf8 accuracy_test.py              # 开放平台 30 项(模拟服务端)
python -X utf8 jst.py selftest               # 签名算法自检
```

回归约定: 新增/修改功能必须同步更新对应测试并跑全量; 打包前 `build_exe.py` 默认会跑看板+网页版+安装界面自测(可用 `--skip-tests` 跳过, 不推荐)。

## 七、已知边界

- 只做本地单用户, 仅监听 `127.0.0.1`。
- 网页版依赖聚水潭前端页面结构/接口名(如订单列表 `jTable.Call('LoadDataToJSON')`、商品资料 `ItemSku/GetPageListV2`); 聚水潭改版时只需更新 `jushuitan/web/orders.py` / `costs.py` 的常量与解析函数, 有错误信息提示。
- 商品成本价抓取全量商品(普通 + 组合 + 停用; `prepare_costs_body` 去掉页面默认的 sku_type/enabled 限制); 抓完会自动回填空成本价(`cost_fill.fill_blank_costs`: 组合按组合明细递归汇总、普通/代发查供应商报价), 并导出 成本来源/成本说明 两列；ERP 无可用来源(子件缺成本/供应商报价为空/未设供应商且未填成本)时不写 0 并在成本说明写明原因。订单商品未建档/未关联(`sku_correspond=0`)或成本价本身为空时仍会缺成本, 日报中利润/毛利率留空并标记「否(缺成本价)」, 「说明」sheet 列出缺成本商品编码。
- SQLite 每次整表重建; 历史累积靠多个 Excel/合并源。