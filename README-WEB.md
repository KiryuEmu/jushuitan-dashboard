# 聚水潭 ERP 网页版抓取工具（jst_web.py）

不做开放平台对接，直接用**你平时的浏览器登录态**抓网页版 ERP 里的数据：
打开浏览器登录一次 → "录制"列表页背后的数据接口 → 之后脚本自己翻页、抓全量、导出表格。

- 不需要申请 partnerid / partnerkey / token
- 不需要逆向加密参数，也不破解任何验证码：登录是你本人在真浏览器里完成的
- 录一次，以后长期复用（接口地址、请求体、分页字段都固化在 `web_profiles/<名字>.json` 里）

---

## 一、和 jst.py（开放平台版）怎么选

| | jst.py 开放平台版 | jst_web.py 网页版（本文件） |
|---|---|---|
| 前提 | 要申请 partnerid/partnerkey/token，接口权限要开通 | 有 ERP 账号能登录网页版即可 |
| 稳定性 | 官方接口，字段/分页规范，最稳 | 网页改版或接口签名变了可能要重新 `record` |
| 数据范围 | 只有开放平台开放的那批接口 | 网页上能看到、能点出来的列表，基本都能抓 |
| 抓取速度 | 快（直连 API） | 稍慢（每页一次请求 + 少量等待） |
| 适合 | 长期定时同步、上生产 | 临时取数、开放平台没开的报表、对账 |

两个脚本共用同一套导出逻辑，输出格式、中文表头、SQLite 建表完全一样。

---

## 二、工作原理

```
 login   ── 弹出一个真 Chrome 窗口, 你手动登录(账号密码/扫码/短信验证码都行)
           登录态写进 web_profiles/_chrome(浏览器用户数据目录) + _chrome.state.json(Cookie 备份)

 record  ── 还是那个浏览器窗口, 你打开要抓的列表页、点查询、翻两页
           脚本监听所有 XHR/fetch 响应, 自动认出"哪一次请求返回的是列表数据"

 pull    ── 不带窗口, 复用登录态, 按识别出的页码字段一页页重放请求
           抓到 总数/空页/不足一页/重复页 就停, 按 o_id 等主键去重, 导出 csv/xlsx/jsonl/sqlite

 dom     ── 接口不是 JSON(老页面、服务端渲染)时的兜底: 直接读页面表格 + 点"下一页"
```

关键点：**录制的结果是一份纯 JSON 配置**，不是代码。接口变了，重新 `record` 一次就行。

---

## 三、环境准备

### 3.1 Python

Python 3.9+（Windows 安装时勾选 "Add Python to PATH"）。
本机验证版本：

```
python --version
```

### 3.2 装 playwright（只有这一个依赖）

```
python -m pip install playwright -i https://pypi.tuna.tsinghua.edu.cn/simple
```

浏览器**不用** `playwright install chromium`：脚本默认驱动本机已装的 Chrome
（`channel = chrome`）。没有 Chrome 就改成 Edge：把 `web_config.ini` 里 `channel` 改成 `msedge`，
或者删掉这一行让 playwright 用自带的 chromium（那时才需要 `python -m playwright install chromium`）。

> 国内如果 `pip` 卡在下载大文件，可以只装这两个 wheel：
> `playwright-1.66.0-py3-none-win_amd64.whl`、`greenlet-3.5.6-cp3xx-cp3xx-win_amd64.whl`，
> 然后 `python -m pip install --no-deps 两个whl`。本工具在 playwright 1.66 + Chrome 上实测通过。

### 3.3 配置文件 web_config.ini

```ini
[browser]
channel = chrome            # chrome / msedge / 留空=自带 chromium
headless = 1                # pull 时无头(1=不弹窗); login 和 record 一定弹窗
profile_dir = web_profiles/_chrome   # 登录态目录, 里面是 Cookie, 不要外传
login_url = https://www.erp321.com/
timeout = 45                # 单步超时(秒)

[output]
dir = Daily IO               # 默认输出到脚本目录下的 Daily IO
format = xlsx               # 默认只出 Excel; 想要别的写 csv,xlsx,jsonl,sqlite
cn_headers = 1              # 1=中文表头
name_by_time = 1            # 1=文件名只用抓取时间(到秒)
; sqlite_file = jst_web.db  # 不填=输出目录/jst_web.db

[pull]
max_pages = 200             # 单个数据集最多翻多少页(防死循环)
```

命令行参数优先于配置文件。

---

## 四、三步跑通

> 想少打字可以用 `run_web.bat` 包一层：`run_web.bat login`、`run_web.bat orders --days 7`、`run_web.bat pull orders --days 30`。
> **只抓订单列表不用录制**：登录一次(`jst_web.py login`)后直接 `python jst_web.py orders --days 7`（见 4.6）。

### 4.1 第一次：登录一次

```
python jst_web.py login
```

会弹出聚水潭官方登录页（https://www.erp321.com/login.aspx）。默认是**手动模式**：
你在窗口里自己登录（账号密码 / 扫码 / 短信验证码都行），登录进 ERP 首页后回到命令行按回车。

> 看板的「网页版接口」里也有同样的「打开登录窗口 / 打开录制窗口」按钮（见 `README-DASHBOARD.md` 三.2），
> 同样弹出 Chrome 窗口完成登录与录制，登录后就在同一个 `web_profiles\_chrome` 里存 Cookie，和这里的命令行登录/录制/抓取完全共用一份登录态。
> 登录态就是浏览器 Cookie：登录写入 `web_profiles\_chrome`（持久化浏览器目录）+ `_chrome.state.json`（会话 Cookie 备份），
> 之后的录制、抓取、看板登录/录制都复用同一份，不用反复登录。

也可以直接用某种官方登录方式，省掉手动点：

| 命令 | 说明 |
|---|---|
| `python jst_web.py login` | 手动：自己操作，登录完按回车 |
| `python jst_web.py login --mode password` | 账号密码：自动填账号密码 → 勾协议 → 点「立即登录」 |
| `python jst_web.py login --mode qr` | 扫码：自动切到微信/钉钉扫码页 |
| `python jst_web.py login --mode sms` | 短信：自动切到短信验证登录页 |
| `python jst_web.py login --mode manual` | 手动：只开窗口，你自己点（等同默认行为） |
| `--auto` | 登录成功后自动检测并保存登录态，不用按回车（最长等 `--wait-login` 秒，默认 300） |

账号密码的三种来源（按优先级）：`--user/--password` 参数 → 环境变量 `JST_WEB_USER`/`JST_WEB_PASS` →
`web_config.ini` 的 `[browser] login_user/login_password`（明文，注意保管）。推荐用环境变量，避免命令里露密码：

```bat
set JST_WEB_USER=your@account.com
set JST_WEB_PASS=your-password
python jst_web.py login --mode password --auto
```

```
[14:20:01] INFO  已打开浏览器: https://www.erp321.com/login.aspx
[14:20:03] INFO  已填入账号密码并点「立即登录」: your@account.com(如需短信验证码/滑块, 请在窗口里完成)
[14:20:37] INFO  登录态已保存到: ...\web_profiles\_chrome (共 2 个域名、9 个 Cookie)
```

登录成功后浏览器窗口自动关闭。之后想看有没有登录态、存了多久：

```
python jst_web.py status          :: 人看
python jst_web.py status --json   :: 给脚本/看板用
```

> 官方登录页若要求短信验证码或滑块验证，脚本不会绕过：页面会停在原处，你在窗口里补完验证码即可，
> 登录成功后同样会自动检测（`--auto`）或等你按回车。

登录页示意截图见 [产品汇总 PDF](docs/聚水潭数据看板_产品汇总_v1.1.6.pdf) 的登录章节（文档只使用演示或合成数据截图）。

登录态会复用。**只有**下面几种情况需要重新 login：换了账号、清了 `web_profiles`、ERP 那边把会话踢下线、很久没用过期了。

> 有些站点把 Cookie 设成"会话级"（关浏览器就没）。这种 Cookie 不会进浏览器用户数据目录，
> 所以脚本额外存了一份 `web_profiles/_chrome.state.json`，下次启动时补回去。
> 这个文件等于你的登录凭证，**别发给别人**。

### 4.2 录制你要抓的列表

```
python jst_web.py record orders --start-url https://www.erp321.com/
```

浏览器打开后，做三件事：

1. 如果没登录就先登录；
2. 进你要抓的那个列表页（订单 / 售后 / 库存 / 出库单 / 对账单……都行）；
3. 选好时间、状态等筛选条件，**点一次查询**，数据出来后**再翻一两页**确认能翻。

然后回到命令行按回车结束录制。成功时输出：

```
[14:25:10] INFO  已保存: ...\web_profiles\orders.json
[14:25:10] INFO  识别为列表请求: POST https://xxx.erp321.com/api/order/list
[14:25:10] INFO  数据字段在: data.rows (50 条)
[14:25:10] INFO  分页方式: body 页码字段=page_index 每页字段=page_size
[14:25:10] INFO  下一步: python jst_web.py test orders
```

- 数据集名字自己起，同名会覆盖：`orders`、`refunds`、`inventory`、`saleout`……
- 想抓多个列表，就 `record` 多次，各存一个 JSON。`python jst_web.py profiles` 可以看到已录了哪些。
- 不想碰命令行：看板「网页版接口」卡片里有「录制列表」，按钮流程完全一样(点「打开录制窗口」→ 在弹出的 Chrome 窗口里点开列表翻一页 → 回看板点「完成录制」)。
- 目录里的 `_chrome.state.json` 是登录态备份，不是数据集；`profiles`、看板和 `load_profile` 都会跳过它。
- **录制时怎么筛，抓的时候就只抓什么**（脚本重放的是同一个请求体）。
  所以录"要全量"时不加筛选条件；只想抓最近 30 天，就录一个带时间的，pull 时再用 `--days` 覆盖。

### 4.3 先验一眼字段（强烈建议）

```
python jst_web.py test orders
```

只抓第一页，打印条数 + 第一条记录的完整 JSON，并告诉你服务端报的总数。
字段名对不对、时间范围是不是你以为的那个，这一步就能看出来。

### 4.4 正式抓 + 导出

```
python jst_web.py pull orders --days 30
```

```
[14:30:02] INFO  第 1 页: 50 条(新增 50)
[14:30:05] INFO  第 2 页: 50 条(新增 50)
...
[14:31:40] INFO  抓取完成: 4832 条, 翻了 97 页, 去重 0 条, 停止原因: 已抓满 total
[14:31:40] INFO  服务端报告总数: 4832
[14:31:40] INFO  已导出: Daily IO\2026-12-13_14-31-40.xlsx (912.7 KB)
```

常用变体：

| 想要的效果 | 命令 |
|---|---|
| 只要最近 7 天 | `python jst_web.py pull orders --days 7` |
| 只抓某个状态 | `python jst_web.py pull orders --days 7 --extra status=Sent` |
| 只抓某个店铺 | `python jst_web.py pull orders --extra shop_id=102 --days 30` |
| 先试水（只翻 3 页、不写文件） | `python jst_web.py pull orders --max-pages 3 --dry-run -v` |
| 每页多抓点 | `python jst_web.py pull orders --page-size 100` |
| 抓的时候看浏览器在干什么 | `python jst_web.py pull orders --show` |
| 存一份 SQLite 方便 SQL 查 | `python jst_web.py pull orders --format sqlite --sqlite-file "Daily IO/orders.db"` |

`--extra` 可以重复给多次，值会被当成 JSON 解析（`status=Sent` 是字符串，`shop_id=102` 是数字，`days=7` 也是数字）。

### 4.5 销售日报（抓完订单后）

看板左侧「销售日报」面板选订单数据源（成本表自动读取固定文件 商品成本价.xlsx）点「生成销售日报」最省事；命令行等价写法：

```bat
python daily_report.py --input "Daily IO\2026-12-14_19-57-03.xlsx" --all-dates
python daily_report.py --input "Daily IO\2026-12-14_19-57-03.xlsx" --cost "D:\成本表\自定义成本表.xlsx" --all-dates
```

输出 `Daily IO\销售日报_<起止日期>_<时间>.xlsx`（日报汇总 / 商品明细 / 商品汇总 / 说明 四个 sheet）。
默认自动读取订单文件同目录的固定成本表 `商品成本价.xlsx`；`--cost` 仅在要指定别的成本表时使用。
字段与成本口径见 `README-DASHBOARD.md` 三.3：缺成本价时利润/毛利率留空，不用 0 充数；默认排除取消单。

### 4.6 商品成本价：内置一键抓（不用录制）

销售日报算利润/毛利率需要商品成本。不用手工做成本表，网页版内置了商品成本价抓取：

```bat
python jst_web.py costs
python jst_web.py costs --out-dir "Daily IO" --format xlsx,sqlite --cn-headers
```

- 前置条件：已登录（登录态在 `web_profiles/_chrome`）。无头打开商品资料页（商品 → 商品及库存管理），
  等页面自己发出 `ItemSku/GetPageListV2` 请求后复用它的 URL 和请求体，逐页拉取全部商品（去掉页面默认的「启用 + 普通商品」限制）。
- 导出 22 列：商品编码(sku_id) / 款式编码(i_id) / 商品名称(name) / 品牌 / 标签 / 供应商名称 /
  成本价(cost_price) / 成本来源(cost_source) / 成本说明(cost_note) / 商品状态 / 库存同步 / 商品类型 / 创建时间 /
  修改时间 / 创建人 / 基本售价 / 商品简称 / 颜色及规格 / 虚拟分类 / 体积 / 采购价 / 重量；接口里那堆库存分析数字不导出。
- **空成本价自动回填**：抓完后若有成本价为空的商品，按空置商品的对应代码查找计算（只改本次导出，不回写 ERP）：
  组合商品调用 `ItemApi/CombineSku/GetEditOrCreateCombineSku` 读组合明细，按 `Σ(子件成本价 × 数量 × 换算)` 递归汇总
  （支持嵌套组合，带循环保护）；普通/代发商品用商品资料上的 `supplier_id` 调 `ItemApi/SupplierSku/GetSupplierSkuPirce` 查供应商报价，
  只有正数才采用。回填结果写在「成本价」，「成本来源」标 组合明细计算 / 供应商报价 / ERP成本价，「成本说明」给出计算式或报价。
  找不到有效来源时不写 0、不猜价：成本价保持空，成本说明写明原因（如子件缺成本、供应商未配置有效报价、未设置供应商）。
- 实测账号共 1336 个商品（普通 536 + 组合 800，含停用 20），27 页约 6 秒，1332 个有成本价；4 个空值未能自动取价：
  8yclsp-2 / 8yclsp-3（子件 8yclsp 已不在商品资料）、20jsplyj（供应商「三步马」报价为空）、dd（无供应商且未填成本价）。
  这 4 个需在 ERP 补成本价 / 补子件 / 配供应商报价后重新抓取。
- 输出文件名固定为 `Daily IO\商品成本价.xlsx`：每次抓取成功后原子替换旧文件（先写临时文件再替换，失败保留旧表），并自动清理旧版日期命名的 `商品成本价_*.xlsx`；看板利润列与销售日报（命令行默认读订单同目录）自动读取该文件，无需再按日期找或手选成本源。
  同时更新 `jst.db` 的 `商品成本价` 表；`--max-pages/--max-rows/--dry-run` 可用。
- 看板里：数据集选「商品成本价(内置一键, 不用录制)」点「开始抓取」即可。

### 4.7 订单列表：内置一键抓（不用录制）

聚水潭网页版的订单列表数据走的是 `text/html` 表单回包（`0|{json}`），录制只认标准 JSON 所以录不到；
好在订单页自带全局 `jTable` 对象，可以直接调它的分页接口取数，于是订单列表做成了内置命令：

```bat
python jst_web.py orders --days 7
python jst_web.py orders --days 1 --max-pages 200 --out-dir "Daily IO"
python jst_web.py orders --start 2026-12-01 --end 2026-12-14
```

- 前置条件只有一条：已经登录过（`jst_web.py login` 或看板「聚水潭官方登录」），登录态在 `web_profiles/_chrome`。
- 无头打开 `https://www.erp321.com/app/order/order/list.aspx?_c=jst-epaas&epaas=true`，按订单日期倒序从今天往前翻页，
  翻到 `--days` 算出的开始时间之前自动停止；每页 50 条，日志会打印每页条数和日期范围。
- `--days` 含今天（默认 7）；也可用 `--start/--end` 指定日期（`YYYY-MM-DD`）；`--max-pages` 默认 200，`--max-rows` 可限制总条数。
- 导出与 `pull` 完全一样：`Daily IO\<抓取时间>.xlsx` + `jst.db`，`--format/--cn-headers/--dry-run` 同样可用。
- 实测：2026-12-14 当天 153 单，4 页约 4 秒。
- 看板里不用敲命令：选「网页版接口」后数据集默认就是「订单列表(内置一键, 不用录制)」，设好天数点「开始抓取」即可。
- 其它列表（出库单 / 售后单等）目前仍需按 4.2 录制；如果那个列表也是 `text/html` 回包，可改用 `dom` 兜底（见第八节）。

---

## 五、命令速查

| 命令 | 作用 |
|---|---|
| `orders --days 7` | 内置一键抓订单列表（不用录制，需已登录） |
| `costs` | 内置一键抓商品成本价（不用录制，需已登录；给销售日报算利润） |
| `python jst_web.py check <数据集>` | 抓取前只读自检（环境/登录态/数据集/浏览器/接口实测）；看板点「开始抓取」前会自动跑，并在自检前自动修复可写临时目录/数据目录/过期或损坏的登录态备份（见下文「浏览器临时目录」） |
| `python jst_web.py login [--mode password\|qr\|sms] [--auto]` | 打开官方登录页登录一次，保存登录态 |
| `python jst_web.py status [--json] [--probe]` | 查看登录态是否还在、存了多久（`--probe` 真访问一次接口） |
| `python jst_web.py profiles` | 列出已录制的数据集 |
| `python jst_web.py record <名字> [--start-url URL]` | 录制列表接口 |
| `python jst_web.py test <名字> [--page N] [--dump]` | 抓一页看看字段 |
| `python jst_web.py pull <名字> [选项]` | 翻页抓全量并导出 |
| `python jst_web.py dom --url URL --table 选择器 --next 选择器` | 直接扒页面表格（兜底） |
| `python jst_web.py selftest` | 离线自测（模拟 ERP + 真浏览器，不需要账号） |

全局参数：`--config 配置文件`、`--profiles-dir 数据集目录`、`-v 详细日志`。
各命令还支持 `--channel chrome/msedge`、`--profile-dir 登录态目录`（多账号时给每个账号一个目录）。

**浏览器临时目录（避免 EPERM）**：Playwright 的 node 驱动启动浏览器时要在 TEMP 下创建
`playwright-artifacts-*` 临时目录；在受限环境或某些打包环境里，系统 %TEMP% 不可写会报
`EPERM: operation not permitted, mkdtemp ...`。现在每次启动浏览器前会按
`JST_RUNTIME_TMP` 环境变量 → 程序目录 `runtime_tmp` → `%LOCALAPPDATA%\JushuitanDashboard\tmp`
→ `~/.jushuitan/tmp` → 系统临时目录的顺序找可写目录并切换 TEMP/TMP/TMPDIR，同时清理 24 小时前的旧
`playwright-artifacts-*`。看板的自检还会自动补建缺失的数据/登录目录、清理登录态备份里的过期或
无效 Cookie（损坏文件改名为 `.broken.bak`），结果里以「自动修复」一项展示。

---

## 六、输出

默认写到脚本目录下的 `Daily IO/`，每次抓取生成**一个 Excel**，文件名就是抓取时间（精确到秒）；**商品成本价是例外**：固定为 `商品成本价.xlsx`，每次抓取成功后直接替换旧文件：

```
Daily IO/
└── 2026-12-13_14-31-40.xlsx
```

- 表头中文、冻结首行、自动筛选、列宽已调好；目录不存在自动创建。
- 同一秒导出两次会自动加 `_2`，不会覆盖同一个文件。
- `--keep-name` 可切回旧命名 `<数据集>_<时间戳>.<后缀>`（商品成本价不适用：始终固定 `商品成本价.xlsx`，成功时原子替换，失败保留旧表）。

| 格式 | 说明 |
|---|---|
| XLSX（默认） | 需要 `pip install openpyxl`；没装会跳过并提示 |
| CSV | UTF-8 **带 BOM**，Excel 双击不乱码；表头中文 |
| JSONL | 一行一条，保留完整原始 JSON（含嵌套明细），适合喂给别的程序 |
| SQLite | 一个数据集一张表，表名=数据集名，字段自动按第一行建 |

**嵌套字段怎么处理**：对象会展开成 `items.0.sku_id` 这样的列；
数组里是对象的（比如 `items` 明细）在 CSV/XLSX 里存成一格 JSON 字符串，
要拆明细请看 JSONL，或者直接抓"明细列表"那个页面（比如销售出库单明细）。

---

## 七、web_profiles/*.json 长什么样，哪能手改

```json
{
  "name": "orders",
  "request": {
    "url": "https://xxx.erp321.com/api/order/list",
    "method": "POST",
    "headers": {"Content-Type": "application/json", "...": "..."},
    "body": {"page_index": 1, "page_size": 50, "start_time": "2026-11-01 00:00:00"},
    "body_is_json": true
  },
  "list_path": "data.rows",
  "total_path": "data.total",
  "paging": {"style": "body", "page_field": "page_index", "size_field": "page_size",
             "page_start": 1, "size": 50},
  "dedupe_keys": ["o_id", "so_id"]
}
```

常见手改：

- `list_path` 指错了 → 改成真正的数组路径（`test --dump` 能看到整个响应结构）；
- `paging.style` 识别成 `none`，但其实是 URL 参数分页 → 改成
  `{"style": "url", "url_param": "page", "size_field": "pageSize", "page_start": 1}`；
- 页码从 0 开始 → `page_start: 0`；
- 去重键不合适（比如明细行）→ 改 `dedupe_keys`，比如 `["i_id"]`；
- 有些接口要额外请求头（`X-Tenant`、`Authorization`）→ 录制时已经带了，别乱删。

---

## 八、接口不是 JSON 怎么办（DOM 兜底）

有些老页面是服务端渲染的 HTML 表格，录制看不到 JSON 请求。这时直接扒表格：

```
python jst_web.py dom --url "https://xxx.erp321.com/report/sale" ^
    --table "table.el-table__body" --next ".el-pagination .btn-next" ^
    --name sale_report --show
```

- `--table`：表格的 CSS 选择器（浏览器 F12 → 右键"复制选择器"）
- `--next`：下一页按钮选择器；不写就只抓当前一屏
- `--max-pages`：最多点多少屏（默认 60），`--wait-ms` 每屏等待毫秒（网络慢就调大）
- 表头从 `thead` 读，没有 thead 就用 `col1..colN`

DOM 方式比较脆（改版就失效），能用接口就用接口。

---

## 九、常见问题

| 现象 | 原因 / 处理 |
|---|---|
| `HTTP 401 / 403 —— 登录态失效或没有权限` | 跑一次 `python jst_web.py login`；或当前账号没这个页面的权限 |
| `没有捕捉到任何 JSON 列表请求` | 录制时没点查询 / 数据是服务端渲染 / 你停在登录页。重录，记得点一次"查询"并翻页；确实是 HTML → 用 `dom` |
| 只能抓到第一页 | `paging.style` 是 `none`。打开 `web_profiles/xxx.json` 按第七节手改 |
| 抓到的条数比页面显示的少 | 录制的请求带了筛选条件（比如只录了某状态）；或服务端总量接口不返回 total，看看"停止原因"是哪一个：已抓满 total / 本页不足一页 / 空页 / 达到 max_pages / 达到 max_rows |
| 抓的字段和页面列不一致 | 页面列是从接口字段拼出来的，`test --dump` 对照字段名即可 |
| 翻页翻不到底 / 死循环 | `max_pages` 有限制；如果每页返回都一样说明页码字段没改对，检查 `page_field` / `url_param` |
| `无法启动浏览器` | 本机没装 Chrome → `channel = msedge` 或 `python -m playwright install chromium` |
| 浏览器窗口被关掉后卡住 | Ctrl+C 结束，重跑；`record` 是交互式的，别在关窗口后继续等 |
| 登录/录制窗口底部被屏幕裁掉、看不到翻页条 | 有头窗口已改为跟随屏幕并最大化(不再固定 1440×900 视口, 125%/150% 缩放的屏幕也不会把窗口底边顶出屏幕); 仍显示不全时双击标题栏最大化或 Ctrl+- 缩小页面缩放 |
| 中文乱码 | 脚本已强制 UTF-8 输出；CSV 是 BOM 版，Excel 直接开；命令行看 JSONL 建议 `chcp 65001` |
| 时间范围不生效 | `--days` 改的是 `start_time`/`end_time` 字段名，某些接口叫 `create_begin`/`create_end`，用 `--extra create_begin=2026-11-01` 手工指定 |
| 想换账号 | `--profile-dir web_profiles/账号B`，再 `login` + `record` 一套新数据集 |

调试三板斧：`test <名字> --dump` 看响应结构 → 看 `web_profiles/<名字>.json` → `pull --max-pages 1 --dry-run -v`。

---

## 十、离线自测（不需要真实账号）

`fake_erp.py` 是一个会"讲真话"的模拟 ERP：真的登录页、真的 SPA、真的分页接口、真的 7 天/31 天跨度限制，
外加一个 `/api/_truth` 接口返回标准答案。

```
python jst_web.py selftest
```

会启动模拟服务 + 真 Chrome，把 登录 → 录制 → 翻页 → 筛选 → 登录失效恢复 → 增量 → 导出 → DOM → 命令行端到端
全部跑一遍，并逐项和标准答案核对：

```
  [PASS] 登录后进入业务页
  [PASS] 录到了 JSON 列表请求
  [PASS] 识别出列表字段路径  data.rows
  ...
  [PASS] 金额合计一致(276317.5)
  [PASS] 导出了 4 种格式
  [PASS] CLI 翻 2 页共 100 行数据
通过 45/45
```

也可以只起模拟服务自己玩：

```
python fake_erp.py --port 18811          # 浏览器打开 http://127.0.0.1:18811, 账号 demo / demo123
python fake_erp.py --help                # 看全部参数
```

---

## 十一、注意事项

1. **只抓你有权限的数据**。这是给"自己账号里有权限的报表"取数用的，别拿去扫别人的库。
2. **脚本不绕过登录**：没有登录态就跑不动，也不会替你解验证码。
3. **登录态文件要保密**：`web_profiles/_chrome/` 和 `_chrome.state.json` 等于账号凭证，别提交到 git。
   团队协作就各自 `login` 各自的。
4. **控制频率**：脚本默认每次请求之间有小延时，别把 `--max-pages` 调很大又反复跑；ERP 一般有访问频控。
5. **网页改版就会失效**：接口路径/参数变了，`record` 一次即可，不需要改代码。
6. **不要长时间无人值守狂抓**：网页版接口没有开放平台那种配额约定，抓多了可能触发风控。
7. 抓下来的数据里可能有买家手机号/地址等个人信息，导出文件按公司规定存放与销毁。

---

## 十二、文件清单

| 文件 | 作用 |
|---|---|
| `jst_web.py` | 兼容入口（旧命令不变；实现已拆到 `jushuitan/web/` 包，见 ARCHITECTURE.md） |
| `web_config.ini` | 配置 |
| `run_web.bat` | Windows 一键启动（找不到参数时打印用法） |
| `fake_erp.py` | 模拟 ERP 服务端（自测用） |
| `web_test.py` | 51 项端到端自测 |
| `jst.py` / `README.md` | 开放平台版，与网页版共用导出逻辑 |
| `web_profiles/` | 登录态 + 录制的数据集（自动生成） |
| `Daily IO/` | 导出结果（自动生成，默认只保留每次一个 Excel） |
