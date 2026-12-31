# 变更记录(CHANGELOG)

格式: Keep a Changelog 风格; 版本号遵循主.次.修订数(见 `jushuitan/__init__.py`)。

> 归档说明（2026-12-29）：本仓库首次进行 Git 版本化时，只保留了 v1.1.6 的完整源码快照。下面完整记录了 v1.0.0 至 v1.1.6 的变更，但早期源码与二进制未留存，无法为历史版本还原真实的 commit/tag。自本次归档起，新版本（v1.1.7 起）按版本号打 tag 并在此记录。

## v1.1.7 — 2026-12-31

### 修复
- **DOM 兜底抓取的异步表格竞态**：`jushuitan/web/scraper.py` 的 `WebScraper.dom_pull` 过去只在页面跳转后固定等待 `page_wait_ms` 就读取首屏表格。若页面先返回框架、表格数据稍后才由异步请求填充，可能读到 0 行；翻页时也可能在旧表格尚未替换前取数而出现重复或漏行。现改为每 80ms 轮询，等首屏表格出现数据后再抓取（最多等待 `ready_timeout_ms=8000`）；点击下一页后先等表格内容签名变化，再等页面稳定后取数；新增 `_take_table_rows` 集中去重。函数签名新增可选参数 `ready_timeout_ms`，原有调用方式兼容。
- **回归验证**：`jst_web.py selftest` 的 DOM 用例由失败恢复为全部通过（51/51，1217 行；25 屏满页 + 第 26 屏空）。`dashboard/test_dashboard.py` 549/549、开放平台准确性 30/30 通过；逐文件 AST 检查和打包载荷审计见交付记录。

### 版本与打包
- 版本 1.1.7（源码元数据、看板 UI、`version_info` 与安装程序回退版本同步）；重新构建 Windows 安装程序、绿色版 zip 与 dist 绿色目录。修复未改变既有数据格式、配置或成本口径，可直接覆盖升级，保留 Daily IO、web_profiles 与配置。

## v1.1.6 — 2026-12-24

### 变更
- **商品成本价改为固定文件名, 每次抓取成功后直接替换**: 不再按日期生成 `商品成本价_<时间>.xlsx`, 统一输出 `Daily IO/商品成本价.xlsx`。`export_rows(..., fixed_filename=...)` 先写同目录临时文件再 `os.replace` 原子替换, 写入失败保留旧表、不留临时文件; 成功后自动清理旧版严格日期命名的 `商品成本价_*.xlsx`(不误删其它文件)。看板「商品成本价」抓取命令去掉 `--keep-name`; 所有抓取入口(看板/CLI)都走固定文件。
- **读取成本只认固定文件**: `Store.cost_lookup()` 只读取数据目录里第一个存在的 `商品成本价.xlsx`(不再扫描/合并所有含「成本/cost」的表与 sqlite), 缓存签名含文件 size/mtime_ns, 同名覆盖后自动重读新值; 销售日报自动读取固定表, 删除「成本数据源」手选下拉; CLI `daily_report.py` 不传 `--cost` 时自动读取订单同目录的 `商品成本价.xlsx`(`--cost` 仍可显式指定自定义表)。看板利润列(`成本/利润/利润率`)与销售日报都使用最新固定成本表。

### 文档/测试
- 新增 [30] 成本表固定文件名回归 27 项(固定导出/覆盖替换/旧日期文件清理/原子失败不损坏/缓存重读/日报自动读取/CLI 默认读表); 自测基线 看板 549 项 + 网页版 51 项; 版本 1.1.6; README-DASHBOARD.md / README-WEB.md / README.md / ARCHITECTURE.md / packaging/使用说明.txt 同步; 产物 `dist/聚水潭数据看板_v1.1.6_win64.zip`、`dist/聚水潭数据看板_安装程序_v1.1.6.exe`。

## v1.1.5 — 2026-12-23

### 新增
- **成本价抓取完成后自动回填空置成本**: 新增 `jushuitan/web/cost_fill.py`。抓到商品后若成本价为空, 用空置商品的对应代码自动查找计算(只改本次导出, 不回写 ERP): 组合商品调用组合明细接口, 按 `Σ(子件成本价 × 用量 × per_unit)` 递归汇总(带循环保护); 普通/代发商品用商品资料里的供应商 ID 查供应商报价, 只有正数才采用。仍无来源时不写 0、不猜价, 成本价保持空。
- 成本表新增「成本来源」「成本说明」两列(共 22 列): 成本来源=ERP成本价 / 组合明细计算 / 供应商报价 / 未取到成本价; 成本说明列出计算式、报价, 或为空的原因(子件缺成本、供应商未配置有效报价、未设置供应商等)。看板任务日志同时打印回填汇总与原因。
- 缺成本提示补充: 看板 no_match 提示与销售日报说明增加「抓取时已自动回填, 仍缺请查成本来源/成本说明并在 ERP 补源」。

### 实测与边界
- 同一账号真实只读重抓: 1336 个商品 / 27 页 / 1332 个有成本价; 4 个空值自动回填 0 条(数据源里确无可用来源): 8yclsp-2 与 8yclsp-3 的组合子件 8yclsp 已不在当前商品资料(GetEditOrCreateItemSkuInfoV2 返回空骨架); 20jsplyj 的供应商「三步马」(supplier_id=35814942) 查询返回 costPrice=null; dd 没有供应商且未填写成本价。这 4 个需在 ERP 补子件/补成本价/配供应商报价后重抓。
- 合成测试已验证组合单/多子件/嵌套组合/换算、供应商报价回填、幂等、原值不覆盖以及异常不写 0。

### 文档/版本
- 版本 1.1.5; 自测基线 522 项(新增 [30] 空成本价自动回填 59 项); README-DASHBOARD.md / README-WEB.md / README.md / ARCHITECTURE.md / packaging/使用说明.txt 补充自动回填与 22 列成本表说明; 产物 `dist/聚水潭数据看板_v1.1.5_win64.zip`、`dist/聚水潭数据看板_安装程序_v1.1.5.exe`。
## v1.1.4 — 2026-12-22

### 修复
- **商品成本价漏抓组合商品/停用商品**: 商品资料页的 GetPageListV2 请求默认只查 启用 + 普通商品(sku_type=1, enabled="1"), 之前原样重放导致只抓到 ~518 条, 漏掉 800 个组合商品(如 xxx-2/-3/-5)和停用商品, 订单里这些商品成本价为空。新增 prepare_costs_body(): 去掉 sku_type 限制、enabled 置空, 抓取全部商品(普通 + 组合 + 停用, 实测 1336 条/27 页)。成本表「商品类型」显示为 普通商品/组合商品。
- **下拉默认成本源选中旧成本表**: 看板销售日报的「成本数据源」默认匹配改为按 mtime 选最新的成本价表, 避免选到旧版漏组合商品的成本表。
- 缺成本说明更明确: 销售日报「说明」sheet 列出缺成本商品编码及常见原因(旧版成本表漏组合商品 / 订单商品未建档或未关联 sku_correspond=0); 看板提示同样补充。实测某账号订单缺失商品项从 146 次降到 60 次(33 个 SKU 均为 sku_correspond=0 未建档/未关联, 脚本无法取成本, 需在 ERP 关联商品或补成本价; 另有 4 个商品成本价本身为空)。

### 文档/版本
- 版本 1.1.4; 自测基线 463 项(新增 [29] 成本价全量商品与缺成本说明 14 项); packaging/使用说明.txt 补充成本抓取范围说明; 产物 dist/聚水潭数据看板_v1.1.4_win64.zip、dist/聚水潭数据看板_安装程序_v1.1.4.exe。

## v1.1.3 — 2026-12-20

### 修复
- **卸载程序双击打开成安装程序**: 之前只有带 `--uninstall` 参数才进入卸载, 双击安装目录里的 `卸载.exe` 或点开始菜单卸载快捷方式会误进安装界面。新增 `_invoked_as_uninstaller()`: 冻结后 exe 名为 `卸载.exe` / `聚水潭数据看板_卸载.exe` / `*卸载.exe` 时自动进入卸载模式(仍兼容 `--uninstall`; `--install` 仅开发用强制安装)。`detect_install_dir()` 对卸载程序始终返回自身所在目录, 卸载向导也接收 `--dir`。
- **卸载删不干净程序文件**: 卸载改为 `_clean_app_dir()` 通用清理 —— 保留数据模式只留下 `Daily IO`、`out`、`web_profiles`、`config.ini`、`web_config.ini`, 其余程序文件(`_internal`、两个 exe、`使用说明.txt`、`runtime_tmp`、`dashboard.log` 及目录里其它非数据条目)全部删除; 彻底卸载删除目录下全部内容。正在运行的 `卸载.exe` 自身由退出后的后台脚本定时删除并尝试移除空目录; 删除失败(仍被占用)会列出失败条目提示用户手动清理。
- 修复旧 `卸载.exe` 自身无法被替换的问题: 覆盖升级时若旧卸载程序被占用会先改名为 `卸载.exe.old_<时间>` 并在退出后删除, 然后复制新版安装程序作为新的 `卸载.exe`。

### 新增/改进
- **安装程序支持覆盖升级**: 安装界面与静默安装默认使用已安装位置(注册表 `InstallLocation`, 没有则默认目录); 检测到旧版本时界面显示「检测到已安装 vX：直接点开始安装即覆盖升级」并在点击开始安装时二次确认; 静默安装不带 `--dir` 时自动升级原目录。升级前停止正在运行的看板进程, 替换全部程序文件并保留用户数据与配置; 升级写入新版本号到注册表。
- 卸载程序后台清理脚本改为按进程号区分文件名(`jst_uninstall_cleanup_<pid>.cmd`), 避免并发冲突。

### 文档/版本
- 版本 1.1.3; 自测基线 449 项(新增 [28] 安装程序覆盖升级与卸载 22 项); README-DASHBOARD.md / README.md / ARCHITECTURE.md / packaging/使用说明.txt 更新安装、覆盖升级、卸载说明; 产物 `dist/聚水潭数据看板_v1.1.3_win64.zip`、`dist/聚水潭数据看板_安装程序_v1.1.3.exe`。

## v1.1.2 — 2026-12-20

### 新增
- 成本 / 利润 / 利润率派生字段(参考 `2026.7三步马 微店 -.xlsx` 利润表口径, 采用有数据支撑的简化口径): 读入订单等数据时自动追加 `成本`、`利润`、`利润率` 列, 并进入明细表与「金额字段」下拉(成本 / 利润为金额类, 利润率为比率类)
  - 收入: 逐行按 实付金额 → 应付金额 → 实际支付金额 → 商品总金额 → 总销售额 → 当日全商品总销售额 等列取第一个有值的数
  - 成本: 优先用行内已有的 成本合计/当日总成本/商品成本(全为 0 时视为未填, 不采用)/成本, 否则解析「商品明细」的每一项: 数量 × 成本价; 成本价按 商品编码 → 款式编码 → 商品名称 匹配 Daily IO 中的「商品成本价 / 商品资料」表(自动扫描文件名含 成本 / 商品资料 / cost / sku / goods 的 Excel 与 SQLite 表)
  - 利润 = 收入 − 成本, 利润率 = 利润 ÷ 收入; 取消/作废订单三项留空; 缺成本价的行三项留空(不用 0 充数), 顶部提示条会说明「还有 N 行缺成本价」或提示先抓「商品成本价」
  - 口径说明: 参考利润表里的 1% 平台费、税费 1.3 点、人工耗材、快递费、刷单店铺费用、客服/运营工资 在当前订单数据里没有对应字段, 不自动扣除; 需要更细口径时可在成本价表补列后再扩展
  - 金额字段选 `利润率` 时: KPI 显示「平均利润率」(按收入加权 Σ(利润率×收入)/Σ收入)与「有效记录」, 趋势线、店铺/分类横条、明细表都按百分比显示; 空值以 `—` 或留空表示, 不参与加权
  - 新增 `dashboard/profit.py`; `dashboard/store.py` 增加成本价表扫描/匹配缓存、比率型加权聚合与百分比格式化; 前端 `trendSvgHtml`/`drawBars`/`kpiItems` 支持比率与空值

### 文档/版本
- README-DASHBOARD.md / README.md / ARCHITECTURE.md / packaging/使用说明.txt 补充成本/利润/利润率说明与口径, 自测数 427; 版本号 1.1.2; 产物 `dist/聚水潭数据看板_v1.1.2_win64.zip`、`dist/聚水潭数据看板_安装程序_v1.1.2.exe`

### 测试
- 看板自测 427/427(新增 [27] 成本/利润/利润率派生字段与加权聚合 52 项), 网页版自测 51/51

## v1.1.1 — 2026-12-20

### 修复
- 打包版/受限环境下抓取前自检「接口实测」失败: Playwright 的 node 驱动在系统 %TEMP% 创建临时目录报 `EPERM: operation not permitted, mkdtemp ... playwright-artifacts-XXXXXX`; 新增 `jushuitan/runtime.py`, 按 `JST_RUNTIME_TMP` → `<程序目录>/runtime_tmp` → `%LOCALAPPDATA%/JushuitanDashboard/tmp` → `~/.jushuitan/tmp` 选择可写临时目录并切换 TEMP/TMP/TMPDIR, Session 启动浏览器前自动准备, 登录/录制/抓取子进程也注入同一套环境变量, 顺手清理超过 24 小时的旧 playwright-artifacts

### 新增
- 抓取自检「自动修复」: POST /api/scrape/preflight 先执行修复再检查, 返回体增加 `repairs`, checks 增加 `repair` 项; 修复内容: 可写浏览器临时目录、创建缺失的数据目录与登录目录、清理登录态备份中的过期/无效 Cookie(损坏的备份改名为 `.broken.bak` 并重置), 保留原 mtime 不刷新登录时间; 通过时 summary 附「已自动修复 N 项」

### 文档/版本
- README-DASHBOARD.md / README.md / ARCHITECTURE.md / packaging/使用说明.txt 更新自动修复与临时目录说明, 自测数 375; 版本号 1.1.1; 产物 `dist/聚水潭数据看板_v1.1.1_win64.zip`、`dist/聚水潭数据看板_安装程序_v1.1.1.exe`

### 测试
- 看板自测 375/375(新增 [26] 抓取自检的自动修复 25 项), 网页版自测 51/51

## v1.1.0 — 2026-12-20

### 新增
- 大屏展示: 过滤条「重置」前加「大屏展示」按钮, 把当前筛选后的数据以深色大屏全屏展示(5 个 KPI / 按日期趋势 / 收货地分布地图(可切饼图) / 分类占比 / 金额贡献); 以 1920×1080 设计稿等比缩放适配任意分辨率(宽屏留边居中); Esc 或「退出大屏」关闭, 自动尝试浏览器全屏; 主界面与大屏的图表由同一套渲染函数绘制, 地图/饼图切换同步

### 改动
- 主页图表区布局: 删除按 `nth-child(3)` 强制把分类占比放右列的规则; 金额贡献(左宽列)与分类占比(右窄列)改为同一行并排, 金额贡献不再被换到单独一行留下无用空白; 金额贡献卡片与同行卡片等高、条形在卡片内均匀分布

### 修复
- 金额贡献标题显示 `[object Object],...`: 取字段名时误用了数据数组 `data.category2`, 改为字段名 `fields.category2`(主界面与大屏均修正)

### 文档/版本
- README-DASHBOARD.md / README.md / ARCHITECTURE.md / packaging/使用说明.txt 补大屏展示与布局说明, 自测数 350; 版本号 1.1.0; 产物 `dist/聚水潭数据看板_v1.1.0_win64.zip`、`dist/聚水潭数据看板_安装程序_v1.1.0.exe`

### 测试
- 看板自测 350/350(新增 [25] 金额贡献排版与大屏展示 13 项), 网页版自测 51/51

## v1.0.0 正式版 — 2026-12-17

首个正式版; 版本号规则从此按正式版维护(见 `jushuitan/__init__.py`)。

### 新增
- 数据源「打开」: 左上角数据源列表每项加「打开」按钮 + 目录行可点击, 在资源管理器里定位对应文件/打开数据目录(API `POST /api/open-path`、`POST /api/open-dir`)
- 抓取前自检: 看板里点「开始抓取」前自动跑只读自检(运行环境 / 凭证或登录态 / 数据集 / 浏览器 / 接口实测), 不通过不开始并提示原因; 也可单独点「抓取前自检」; 命令行 `python jst_web.py check <数据集>` 等价
- 安装程序: `build_exe.py` 在 zip 之后生成 `聚水潭数据看板_安装程序_v1.0.0.exe`(tkinter 向导: 选目录、快捷方式、安装/卸载; 静默参数 `--silent --dir --no-shortcuts --no-launch`; `--uninstall --remove-data`); 安装到 `%LOCALAPPDATA%\Programs\聚水潭数据看板`, 桌面+开始菜单快捷方式, 注册 HKCU 卸载项; 升级保留 `Daily IO/`、`web_profiles/`、配置; 卸载默认保留数据

### 文档
- README.md / README-DASHBOARD.md / README-WEB.md / ARCHITECTURE.md / 使用说明.txt 更新到正式版 1.0.0; 新增 CHANGELOG v1.0.0

### 测试
- 看板自测 337/337(新增 [23] 打开路径、[24] 抓取前自检)、网页版自测 51/51; 真实 ERP 只读自检/抓取 E2E 通过
- 版本号 1.0.0; 打包产物 `dist/聚水潭数据看板_v1.0.0_win64.zip`、`dist/聚水潭数据看板_安装程序_v1.0.0.exe`

## v2.1.2 — 2026-12-16

### 修复
- 修复 v2.0.0 重构拆分模块时遗漏的 import, 导致打包版点「开始抓取」时核心命令崩溃(NameError: name '_profile_dir' is not defined 等):
  订单列表(jushuitan/web/orders.py)、商品成本价(jushuitan/web/costs.py)、登录(jushuitan/web/login.py)、
  录制(jushuitan/web/scraper.py)、导出(jushuitan/export.py)、开放平台服务/命令(jushuitan/openapi/)。

### 测试
- 新增 [22] 模块完整性回归 12 项: 全部模块无未导入名字(AST 扫描)、cmd_orders/cmd_costs 冒烟(假 Session 验证不再 NameError 且导出路径正确); 看板自测 284/284, 网页版自测 51/51。
- 真实 ERP 只读验证: 订单列表 1 页 50 条、商品成本价 3 条, 均退出码 0。
- 版本号 2.1.2; 打包产物 `dist/聚水潭数据看板_v2.1.2_win64.zip`。

## v2.1.1 — 2026-12-16

### 修复
- 收货地分布: 空省份(如合并源里销售日报的行没有省份列)不再归入「(未知)」并显示为地图/饼图第二大项, 改为不计入地图与饼图, 仅在标题旁提示「无省份信息 N 条未计入」; 非空但未识别的值(如「海外」)仍保留原样参与统计。
- 全部行都没有省份值时自动隐藏「收货地分布」卡片。
- 地图/饼图中占比的分母改为实际计入省份的订单数, 与图例和饼图中心数保持一致。

### 测试
- 看板自测 272/272(新增空省份计数、空省份不再成条目、前端提示文案断言)。
- 版本号 2.1.1; 打包产物 `dist/聚水潭数据看板_v2.1.1_win64.zip`。

## v2.1.0 — 2026-12-16

### 新增
- **收货地分布地图/饼图**(`dashboard/`): 统计各订单的收货省份数量, 在中国省级地图上用颜色深浅标出, 可一键切换成环形饼图; 支持「省/收货省/省份/receiver_state/province」列自动识别, 全称(广东省)与英文(Guangdong)自动归一成短名; 无省份列时自动隐藏该卡片。
- `dashboard/static/china-map.js`: 中国省级 SVG 路径数据(DataV 阿里云 GeoJSON 简化生成, 约 37KB, 离线可用, 不依赖任何外网地图服务)。
- `dashboard/common.py`: `normalize_province` / `PROVINCE_*` 归一化映射; `dashboard/store.py` 的 `build_overview` 新增 `province` 分布(数量/金额/占比/未匹配计数)。
- 看板自测新增 [21] 收货地分布 33 项, 基线 237 → 270 项。

### 变更
- 版本号 2.1.0; 打包产物 `dist/聚水潭数据看板_v2.1.0_win64.zip`。

## v2.0.0 — 2026-12-16

### 重构(行为不变, 为长期维护铺路)
- 核心代码从三个单文件(jst.py / jst_web.py / daily_report.py)拆成 `jushuitan` 包:
  - `jushuitan.openapi`(endpoints / client / service / cli)
  - `jushuitan.web`(config / session / recorder / profiles / scraper / login / commands / orders / costs / registry / cli)
  - `jushuitan.report.daily`、`jushuitan.export`、`jushuitan.config`、`jushuitan.fields`、`jushuitan.common`、`jushuitan.errors`
- 看板 `dashboard/app.py` 拆分为门面 + 模块: `common.py`(字段/金额校验)、`store.py`(数据源/分析)、`webctl.py`(网页版子进程控制)、`scrape.py`(抓取选项/命令/任务)、`reports.py`(销售日报)、`server.py`(HTTP, 依赖注入)。
- `jst.py` / `jst_web.py` / `daily_report.py` 保留为兼容入口(shim), 命令行与旧用法不变; 看板门面保留全部旧全局变量与函数名。
- 版本号唯一来源: `jushuitan/__init__.py` 的 `__version__`; `build_exe.py` 动态生成 zip 名; `packaging/version_info.txt` 同步为 2.0.0; `/api/health` 返回 2.0.0。
- 打包 spec: `collect_submodules("jushuitan")` 自动收集新模块, 不再手写清单; 打包前自测提示同步为看板 237 项 + 网页版 51 项。
- 新增 `ARCHITECTURE.md`(模块/接口/扩展点/升级策略) 与本文件。
- 修复 `jst_web.py` shim 漏导出下划线函数的问题(`_parse_date_arg`、`_orders_parse`、`_costs_parse` 等)。

### 验证
- 看板自测 237/237; 网页版 selftest 51/51; 开放平台准确性 30/30; 打包后 exe 与 worker 复验。
- 用户数据(Daily IO、web_profiles、config.ini、web_config.ini)升级后保留。

## v1.0.0 — 2026-12-12 ~ 2026-12-15

### 功能
- 开放平台版 `jst.py`: 签名/请求/7 天切片/去重/增量断点/CSV·Excel·SQLite·JSONL 导出; 数据集: 订单、销售出库、售后、库存、商品、采购、采购入库、调拨、其它出入库、店铺、仓库、供应商等。
- 网页版 `jst_web.py`: 官方登录(账号密码/扫码/短信/手动)、Cookie 持久化+备份、录制 XHR 列表、重放翻页抓取、DOM 兜底。
- 内置一键数据(不用录制): 订单列表(jTable `LoadDataToJSON`)、商品成本价(`ItemSku/GetPageListV2`, 只保留 17 个常用列)。
- 本地数据看板 `dashboard/`: 扫描 Daily IO Excel/SQLite、合并去重、KPI/趋势/环形/条形图、分页搜索、CSV 导出、抓取插件(登录/录制/抓取任务)、销售日报。
- 销售日报 `daily_report.py`: 日报汇总/商品明细/商品汇总/说明 4 个 sheet; 按店铺+日期聚合销售额、成本、利润、毛利率; 缺成本时留空并标「否(缺成本价)」, 默认排除取消单。
- Excel 字段中文化(156 项映射), 金额字段非法选择自动回退; 输出默认 `Daily IO/<时间>.xlsx`。
- PyInstaller 打包: 双 exe(窗口看板 + `jushuitan-worker`), 升级保留用户数据; 生成 zip。

### 修复
- 录制界面黑边点击偏移(object-fit:contain 坐标换算); 有头窗口被屏幕裁切(最大化+不固定 viewport); 合并去重把低基数字段当主键导致数据被压缩; 非 JSON 接口录制失败(新增内置 orders/costs); 登录误判; Cookie 备份覆盖新会话; sqlite 空表插入崩溃; 金额列误算; 打包清空用户数据目录等。
