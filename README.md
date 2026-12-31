# 聚水潭 ERP 数据抓取脚本

一个零依赖(核心只用 Python 标准库)的命令行工具, 通过聚水潭开放平台 OpenAPI 抓取订单、销售出库、售后、库存、商品、采购等数据, 导出为 CSV / Excel / SQLite / JSONL。

> 用的是聚水潭**开放平台接口**(open.erp321.com), 不是网页爬虫。需要先在开放平台申请到 `partnerid` / `partnerkey` / `token` 三个凭证。
>
> 不想申请凭证? 还有一版**直接抓网页版**的: `jst_web.py` —— 登录一次后, **订单一键抓取不用录制**(`orders` 命令), 其它列表用浏览器登录态录制接口再重放翻页, 见 [README-WEB.md](README-WEB.md)。
>
> 想要"点几下就把数据变成图表"? 有本地**数据看板**: `run_dashboard.bat` 启动, 内置上面两种抓取方式(网页版官方登录与录制从看板一键打开浏览器窗口, 登录 Cookie 自动保存复用; **登录后直接抓订单、抓商品成本价都不用录制**), 抓完自动可视化(**含中国收货地分布地图, 可切换省份饼图**), 并在抓完成本价后自动回填空置的成本价(组合明细汇总 / 供应商报价; 成本表固定为 `Daily IO/商品成本价.xlsx`, 每次抓取成功后直接替换, 看板利润列与销售日报自动读取), 按成本价算出订单的**成本 / 利润 / 利润率**(金额字段可切换, 利润率按收入加权), 还能一键生成**销售日报**(店铺 / 商品销售额、成本、利润、毛利率), 见 [README-DASHBOARD.md](README-DASHBOARD.md)。数据源列表点「打开」可定位到文件; 点「开始抓取」前会自动自检接口(并自动修复临时目录/数据目录/过期或损坏的登录态备份), 不通过就不启动。
>
> 要装到其他 Windows 电脑? 用**安装程序** `聚水潭数据看板_安装程序_v1.1.8.exe`(v1.1.8, 见 GitHub Releases 或本地 `dist/`), 双击安装到当前用户目录并创建快捷方式, 不需要装 Python; 已装过旧版直接运行新版即可覆盖升级(保留数据), 卸载双击 `卸载.exe` 即可, 详见 README-DASHBOARD.md 第十节。
>
> **源码仓库说明**：Git 仓库不含 `dist/` 构建产物、真实业务数据或登录态。GitHub Release 提供最新安装程序与绿色包（v1.1.8）；更早版本请见 [CHANGELOG.md](CHANGELOG.md)（首次归档前未保存旧版代码快照，v1.1.6 为首次归档版本）。目录结构见下。

---

## 一、目录结构

```
jushuitan-scraper/
├── jushuitan/          核心 Python 包(长期维护的主代码, 详见 ARCHITECTURE.md)
│   ├── openapi/        开放平台版: endpoints / client / service / cli
│   ├── web/            网页版: session / recorder / scraper / login / orders / costs / registry / cli
│   ├── report/         销售日报计算与输出
│   └── common.py / config.py / errors.py / fields.py / export.py
├── jst.py              开放平台版兼容入口(旧命令不变, 实现在 jushuitan 包)
├── config.ini          你的配置(填凭证); 由 jst.py init 生成
├── config.example.ini  配置模板
├── run.bat             Windows 双击/命令行包装(自动找 python)
├── mock_server.py      离线模拟服务端, 没有凭证时用来自测
├── accuracy_test.py    数据准确性自测(自动比对标准答案, 30 项检查)
├── requirements.txt    核心零依赖, 仅 Excel 导出需要 openpyxl
├── jst_web.py          网页版抓取工具(另一版, 见 README-WEB.md)
├── web_config.ini      网页版配置
├── run_web.bat         网页版启动包装
├── fake_erp.py         网页版自测用的模拟 ERP
├── web_test.py         网页版端到端自测
├── daily_report.py     销售日报兼容入口(看板 /api/report 与命令行共用)
├── dashboard/          数据看板(内置抓取插件 + 可视化, 见 README-DASHBOARD.md)
│   ├── app.py          门面: 配置/全局状态/兼容函数 + main()
│   ├── common.py       字段中文化、金额列识别校验
│   ├── store.py        数据源扫描/读取/合并去重/KPI/分页查询
│   ├── webctl.py       网页版登录/录制子进程控制
│   ├── scrape.py       抓取选项/命令拼装/任务管理
│   ├── reports.py      销售日报
│   ├── server.py       HTTP 路由/静态服务
│   ├── preflight.py    抓取前自检(浏览器/接口探测/结果汇总/自动修复)
│   ├── static/         前端页面(原生 JS + 手写 SVG)
│   ├── test_dashboard.py  看板 549 项自测
│   └── (安装界面回归见 packaging/test_installer_gui.py, 13 项)
│   ├── make_demo.py    生成演示数据
│   └── shots/          本地界面截图(可能含运行数据, 默认不入库; 见 docs 产品汇总)
├── run_dashboard.bat   双击启动看板(抓取+可视化+销售日报)
├── ARCHITECTURE.md     架构说明/扩展点/升级策略
├── CHANGELOG.md        变更记录
├── demo data/          演示数据(3 个 Excel + 1 个 SQLite)
└── Daily IO/           默认输出目录(每次抓取一个 Excel, 文件名=抓取时间; 成本表例外: 固定 商品成本价.xlsx)
```

> 当前为 v1.1.8(早前 2.x 为内部迭代版本): 核心代码在 `jushuitan/` 包, `jst.py` / `jst_web.py` / `daily_report.py` 保留为兼容入口, 原有命令行用法不变。
> 打包/安装脚本在 `build_exe.py` 与 `packaging/`(`installer.py` + `installer.spec` 生成安装程序 exe); `packaging/test_installer_gui.py` 是安装/卸载窗口在高 DPI 下的按钮可见性回归(13 项, 打包前自动运行)。

---

## 二、前置准备

### 1. Python

需要 **Python 3.8 或更高**。命令行执行 `python --version` 能显示版本即可。

如果提示"不是内部或外部命令", 到 <https://www.python.org/downloads/windows/> 安装, 安装时务必勾选 **Add python.exe to PATH**。

> 用 Microsoft Store 版 Python 有时会因为没有配置而无法运行, 建议装 python.org 的官方安装包。
> 看板的 `run_dashboard.bat` 会跳过这类占位符 Python, 依次尝试 `py -3`、常见安装目录。

### 2. 对接凭证

到 **聚水潭开放平台** 申请应用, 拿到三个值:

| 参数 | 说明 |
| --- | --- |
| `partnerid` | 应用编号 |
| `partnerkey` | 应用密钥(**只用于算签名, 不会发送到网络**) |
| `token` | 授权令牌, 有有效期, 续期后令牌本身不变 |

填写方式二选一(优先用环境变量, 避免密钥落盘):

**方式 A: 配置文件**
```bash
python jst.py init        # 生成 config.ini
# 然后编辑 config.ini, 填 [auth] 下的 partnerid / partnerkey / token
```

**方式 B: 环境变量**
```powershell
set JST_PARTNERID=你的partnerid
set JST_PARTNERKEY=你的partnerkey
set JST_TOKEN=你的token
```

---

## 三、三步开始

```bash
# 1. 校验签名算法(不联网, 用官方示例自检)
python jst.py selftest

# 2. 验证凭证是否可用(会拉一次店铺列表)
python jst.py test

# 3. 抓最近 7 天的订单, 自动整理成一个 Excel
python jst.py pull orders --days 7
#    结果在 Daily IO\2026-12-13_12-49-03.xlsx
```

Windows 下也可以直接: `run.bat pull orders --days 7`

---

## 四、命令参考

```
python jst.py <子命令> [参数]
```

| 子命令 | 作用 |
| --- | --- |
| `init` | 生成配置文件 `config.ini`(加 `--force` 覆盖) |
| `selftest` | 用官方示例校验 MD5 签名算法(纯离线) |
| `endpoints` | 列出内置数据集及其接口名 |
| `test` | 调 shops.query 验证凭证, 并打印店铺 |
| `raw --method X --body '{...}' ` | 直接调用任意接口并打印原始 JSON, 用来探查字段 |
| `pull <数据集>` | 抓取并导出(`<数据集>` 也可以是 `all`) |

### pull 常用参数

| 参数 | 说明 |
| --- | --- |
| `--days N` | 抓最近 N 天(默认 7) |
| `--since "2024-05-01 00:00:00"` | 指定开始时间 |
| `--until "..."` | 指定结束时间(默认当前时间) |
| `--incremental` | 从上次抓到的位置继续(断点记在 `Daily IO/state.json`) |
| `--overlap-minutes 10` | 增量时向前多抓几分钟, 防止边界漏单 |
| `--format csv,xlsx,sqlite,jsonl` | 导出格式, 可多选; 默认取配置里的 xlsx(只出 Excel) |
| `--cn-headers` | CSV/Excel 表头用中文(配置里默认已开) |
| `--out-dir "Daily IO"` | 输出目录, 默认脚本目录下的 `Daily IO` |
| `--keep-name` | 文件名同时带数据集名(默认只用抓取时间) |
| `--merge` / `--no-merge` | `pull all` 时多个数据集合并进一个 Excel(每个数据集一个 sheet), 默认合并 |
| `--page-size 50` | 每页条数(默认按接口上限) |
| `--max-pages N` | 每个时间片最多翻多少页(防失控) |
| `--max-rows N` | 本次最多抓多少行, 0 不限制 |
| `--window-days 7` | 时间切片天数(接口限制单次跨度, 默认 7 天自动切片) |
| `--date-type 0` | 时间字段: 订单 0 修改时间 / 2 下单时间 / 3 发货时间; 出库 0 修改 / 1 制单 / 2 出库 |
| `--status Sent` | 按单据状态过滤 |
| `--shop-id 123` | 只抓某个店铺 |
| `--wms-co-id 1` | 只抓某个分仓 |
| `--explode items` | 把明细数组展开成独立文件(如订单商品明细) |
| `--extra '{"key":"value"}'` | 追加任意接口参数 |
| `--fail-fast` | 任一数据集失败立即退出(默认跳过继续, 但只要有失败, 最终退出码仍为 2) |
| `--dry-run` | 只打印将要发送的请求, 不联网 |
| `-v` | 详细日志(每页进度) |
| `--config other.ini` | 指定别的配置文件 |
| `--base-url URL` | 覆盖接口地址(切换沙箱) |

---

## 五、内置数据集

| 数据集 | 说明 | 接口 method | 时间参数 |
| --- | --- | --- | --- |
| `orders` | 订单 | jushuitan.order.list.query | start_time/end_time |
| `saleout` | 销售出库单 | jushuitan.saleout.list.query | start_time/end_time |
| `refund` | 售后单 | jushuitan.refund.list.query | start_time/end_time |
| `inventory` | 库存 | inventory.query | modified_begin/end |
| `products` | 商品资料(SKU) | sku.query | modified_begin/end |
| `purchase` | 采购单 | purchase.query | modified_begin/end |
| `purchasein` | 采购入库单 | purchasein.query | modified_begin/end |
| `allocate` | 调拨单 | allocate.query | modified_begin/end |
| `otherinout` | 其它出入库 | other.inout.query | modified_begin/end |
| `shops` | 店铺 | shops.query | 无(只翻页) |
| `wms` | 仓库 | wms.partner.query | 无(只翻页) |
| `suppliers` | 供应商 | supplier.query | modified_begin/end |

不在表里的接口, 可以用 `raw` 直接调; 想长期用, 在 `jst.py` 顶部的 `ENDPOINTS` 字典里照格式加一条即可。

---

## 六、输出说明

默认每次抓取都会在 `Daily IO/` 下生成**一个 Excel 文件**, 文件名就是抓取时间(精确到秒):

```
Daily IO/
└── 2026-12-13_12-49-03.xlsx     # 文件名 = 抓取时间
```

- 目录不存在会自动创建; 相对路径按**脚本所在目录**解析, 双击 `run.bat`、计划任务都不会跑偏。
- 同一秒内导出两次, 第二个自动加 `_2`, 不会互相覆盖。
- 表头中文、冻结首行、带自动筛选、列宽按内容调好, 打开就能用。
- `pull all` 默认合并进同一个 Excel, 一个数据集一个 sheet; `--no-merge` 改为每个数据集一个文件。
- 想要别的格式: `--format csv,jsonl,sqlite`(可组合), 文件名同样用抓取时间。
- `--keep-name` 切回旧命名 `<数据集>_<起始日>_<时间>.xlsx`。
- 只有加 `--incremental` 才写断点 `Daily IO/state.json`; by-time 模式下不再生成 `manifest_*.json`。

| 格式 | 内容 |
| --- | --- |
| `2026-12-13_12-49-03.xlsx` | 主数据, 一行一条单据; 嵌套对象展开成 `items.0.sku_id` 这类列, 对象数组(如 `items`)存成一格 JSON 文本; 需安装 `openpyxl` |
| 同名 `.csv` | UTF-8 BOM, 双击不乱码; 字段压缩规则同上 |
| 同名 `.jsonl` | 原始 JSON, 一行一条, 字段最全(要拆明细用它) |
| `jst.db` | SQLite, 表名 = 数据集名, 按主键覆盖更新(配 `--format sqlite`) |

---

## 七、增量抓取

第一次全量, 之后每天只抓新增/变更:

```bash
# 首次: 抓最近 30 天
python jst.py pull orders --days 30

# 之后: 每天跑一次, 只抓上次结束时间(往前多回 10 分钟)之后的新增/变更
python jst.py pull orders --incremental
```

`Daily IO/state.json` 记录每个数据集上次抓到的时间点, 删掉它就会重新按 `--days` 全量抓。
配合 Windows 计划任务, 每天固定时间跑一次即可在 `Daily IO/` 里攒下按日期命名的 Excel。

---

## 八、常见场景

```bash
# 全部数据集抓最近一晚
python jst.py pull all --days 1 --format sqlite

# 只要待发货订单的商品明细
python jst.py pull orders --days 3 --status WaitConfirm --explode items --cn-headers

# 某店铺本月订单, Excel 交付
python jst.py pull orders --since "2024-12-01 00:00:00" --until "2024-12-31 23:59:59" --shop-id 123 --format xlsx --cn-headers

# 库存快照(按修改时间, 抓全量就指定一个很早的起点)
python jst.py pull inventory --since "2020-01-01 00:00:00" --format csv,xlsx --cn-headers

# 探查某个接口返回什么字段
python jst.py raw --method shops.query --body "{\"page_index\":1,\"page_size\":2}"
```

---

## 九、没有凭证时先离线自测

`mock_server.py` 会在本机起一个假的聚水潭服务端, 校验签名、返回分页数据, 用来确认脚本本身没问题:

```bash
# 终端 1
python mock_server.py 18765

# 终端 2
set JST_PARTNERID=test_partnerid
set JST_PARTNERKEY=test_partnerkey
set JST_TOKEN=test_token_123456

python jst.py test --base-url http://127.0.0.1:18765/api/open/query.aspx
python jst.py pull orders --days 1 --page-size 20 --format csv,xlsx,sqlite \
    --base-url http://127.0.0.1:18765/api/open/query.aspx
```

预期: 3 页共 47 条, 导出文件生成。

---

## 十、常见问题

| 现象 | 原因与处理 |
| --- | --- |
| `缺少对接凭证` | 没填 config.ini 或没设环境变量 |
| `code=102 / 101` 签名或令牌错误 | 检查 partnerid/partnerkey/token 是否成对; `partnerkey` 只参与签名, 别填成 token |
| `code=xx 时间间隔超过限制` | 单次跨度超限, 调小 `--window-days`(如 3) |
| 返回 0 条但明明有数据 | `--date-type` 选错(订单 0 修改 / 2 下单 / 3 发货); 或时间范围没覆盖 |
| token 过期 | 用 `refresh.token` 续期, 或去开放平台重新授权后更新配置 |
| 抓不全 | 接口有 `--max-pages` 限制、或 `page_size` 超上限被截断; 看日志每页条数 |
| 中文乱码 | 用 `run.bat`(自带 `chcp 65001`), 或 `chcp 65001` 后再运行 |

退出码: `0` 全部成功, `2` 有数据集失败或接口报错, `130` 手动中断。

## 十一、注意事项

- **限流**: 脚本默认每次请求间隔 0.15 秒, 遇到 429/5xx 自动退避重试 3 次; 大批量抓取建议放夜间, 并适当调大 `sleep`。
- **时间跨度**: 多数接口单次查询跨度不能超过 7 天, 脚本已自动切片, 一般不用管。
- **请求时间戳**: 系统参数 `ts` 与服务端误差需在 10 分钟内, 电脑时间要准。
- **数据合规**: 抓取的是你自己的店铺数据, 请遵守聚水潭开放平台协议, 不要超授权范围调用或对外分发。
- **密钥安全**: `config.ini` 里有 `partnerkey`, 不要提交到 Git / 发给他人; 也可只用环境变量。

---

## 十二、准确性自测(不用真实凭证)

`accuracy_test.py` 会在本机起一个"讲真话"的模拟服务端: 内置 1205 条订单(含嵌套商品明细、多状态、多店铺、正好落在时间片边界上的单据), 并按聚水潭的规则执行 7 天跨度限制、分页、状态/店铺/时间字段过滤, 然后真的调用 `jst.py` 抓取, 把结果和内存里的标准答案逐项比对。

```bash
python accuracy_test.py        # 跑全部 30 项检查
python accuracy_test.py -v     # 同时打印每一步的命令输出
```

覆盖的检查项:

| 组 | 检查内容 |
| --- | --- |
| 分页完整性 | 7 条/页与 50 条/页抓到的订单集合完全一致 |
| 时间范围 | 导出数据不越界, 区间内订单一条不少 |
| 去重 | o_id 唯一, 时间片重叠处不重复 |
| 边界值 | 正好落在切片点(11-08 / 11-15 / 11-22 ...)的订单只出现一次 |
| 导出一致性 | JSONL / CSV / SQLite 行数与金额合计三者相同, 且等于标准答案 |
| 嵌套明细 | CSV 中 items 明细完整保留 |
| 状态过滤 | 只返回指定状态, 条数一致 |
| 时间口径 | `date_type=0` 与 `date_type=2` 结果正确且确实不同 |
| 店铺过滤 | 只返回指定店铺, 条数一致 |
| 增量抓取 | 断点推进, 续抓不漏不重, 新产生的订单能抓上来 |
| 跨度超限 | 超过 7 天时脚本站错退出(退出码 2)且不产出半成品文件 |
| 中文表头 | UTF-8 BOM + 中文字段名 |
| 行数上限 | `--max-rows` 精确截断 |

当前结果: **30 项全部通过**(分页 7→1154 条、金额 164850.30 与标准答案一致; 增量续抓 64 条不漏不重)。

> 说明: 这套自测验证的是"脚本逻辑对不对"(翻页、去重、切片、导出、增量)。要和**真实店铺数据**对上, 还需要你的 `partnerid/partnerkey/token`, 拿真实账号跑一天的数据, 再和聚水潭后台的单量、金额核对。