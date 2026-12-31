#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""聚水潭数据看板 —— 抓取 + 可视化一体化本地应用(零第三方依赖)。

- 内置抓取插件: 直接在页面上调用 jst.py(开放平台) 或 jst_web.py(网页版) 抓数,
  抓到的新文件自动出现在数据源列表里。
- 可视化: 读取 Daily IO 下的 Excel / SQLite, 自动识别日期、金额、分类字段,
  输出 KPI、趋势图、占比图、贡献图和数据表, 支持搜索、排序、分页和导出 CSV。

    python dashboard/app.py            # 启动并自动打开浏览器
    python dashboard/app.py --port 9000 --no-browser

接口全部绑定在 127.0.0.1, 不对外网开放。

本文件是门面: 保留原全局变量和函数名(兼容旧脚本/测试/打包), 具体实现拆在
dashboard/common.py(工具) / store.py(数据源与分析) / webctl.py(登录/录制进程)
/ scrape.py(抓取选项与任务) / reports.py(销售日报) / server.py(HTTP 路由)。
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple

VERSION = "1.1.7"
APP_ID = "jushuitan-dashboard"
FROZEN = bool(getattr(sys, "frozen", False))
if FROZEN:
    # 打包版: 代码/静态资源/模板在 _internal(sys._MEIPASS), 可写的配置/数据/登录态在 exe 旁边
    HERE = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent)) / "dashboard"
    ROOT = Path(sys.executable).resolve().parent
else:
    HERE = Path(__file__).resolve().parent
    ROOT = HERE.parent
RES_DIR = HERE.parent                # 资源根目录: 源码版等于项目目录, 打包版等于 _internal
STATIC = HERE / "static"
if str(RES_DIR) not in sys.path:
    sys.path.insert(0, str(RES_DIR))
try:
    from jushuitan import APP_ID as _APP_ID, __version__ as _VERSION
    VERSION, APP_ID = _VERSION, _APP_ID
except Exception:  # pragma: no cover - 极端情况下仍然能启动看板
    pass

from dashboard import common, preflight, reports, scrape, server  # noqa: E402
from dashboard.common import (  # noqa: E402
    AMOUNT_NAMES, CACHE_TTL, CATEGORY_NAMES, DATA_CACHE_SIZE, DATE_NAMES, KEY_NAMES,
    MAX_ROWS, MONEY_NAME_HINT, NON_MONEY_NAME, SKIP_COLUMNS, TABLE_COLUMN_LIMIT,
    TABLE_PRIORITY, amount_candidates, category_candidates, cell_text, display_path,
    jsonable, localize_dataset, log, looks_like_amount_name, parse_date, pick_amount,
    sid, table_columns, to_number,
)
from dashboard.store import Store  # noqa: E402
from dashboard.webctl import WebControl, looks_like_profile  # noqa: E402

DEFAULT_PORT = 8765

# 数据源目录: 环境变量 JST_DASH_DIRS(用 os.pathsep 分隔) 优先, 否则默认这两处
_env_dirs = [p for p in os.environ.get("JST_DASH_DIRS", "").split(os.pathsep) if p.strip()]
DATA_DIRS: List[Path] = [Path(p) for p in _env_dirs] or [ROOT / "Daily IO", ROOT / "out"]
SCRAPE_CMD_OVERRIDE: Optional[List[str]] = None   # 测试用: 替换真实抓取命令
PROFILES_DIR: Optional[Path] = None               # 网页版录制文件目录, 默认 <脚本目录>/web_profiles

SOURCE_CACHE: Dict[str, Any] = {"ts": 0.0, "items": [], "map": {}}
DATA_CACHE: Dict[str, Dict[str, Any]] = {}
JOBS: Dict[str, Dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()
JOB_LIMIT = 20

WEB_LOGIN_CMD_OVERRIDE: Optional[List[str]] = None   # 测试用: 替换真实登录命令
WEB_RECORD_CMD_OVERRIDE: Optional[List[str]] = None  # 测试用: 替换真实录制命令
OPEN_PATH_OVERRIDE: Optional[Callable[[Path], Any]] = None          # 测试用: 替换"在资源管理器打开路径"
PREFLIGHT_CMD_OVERRIDE: Optional[List[str]] = None                  # 测试用: 替换真实自检探测命令
PREFLIGHT_NET_CHECK: Optional[Callable[[str, int], Tuple[bool, str]]] = None  # 测试用
PREFLIGHT_BROWSER_CHECK: Optional[Callable[[], Optional[Path]]] = None       # 测试用

WEB_BUILTIN_ORDERS = {"id": "@orders", "label": "订单列表(内置一键, 不用录制)"}
WEB_BUILTIN_COSTS = {"id": "@costs", "label": "商品成本价(内置一键, 不用录制)"}

_ENDPOINT_CACHE: Optional[List[Dict[str, Any]]] = None
FIELD_LABELS_CACHE: Optional[Dict[str, str]] = None

# ---------------------------------------------------------------------------
# 兼容小工具(模块化后仍以原名暴露, 供旧脚本/测试/子模块回调使用)
# ---------------------------------------------------------------------------
_sid = sid
_display_path = lambda path: display_path(path, ROOT)  # noqa: E731
_parse_date = parse_date
_to_number = to_number
_cell_text = cell_text
_jsonable = jsonable
_looks_like_amount_name = looks_like_amount_name
_is_numeric_column = common.is_numeric_column
_pick_amount = pick_amount
_category_candidates = category_candidates
_table_columns = table_columns
_check_record_name = WebControl.check_record_name


def _field_labels() -> Dict[str, str]:
    global FIELD_LABELS_CACHE
    if FIELD_LABELS_CACHE is None:
        try:
            FIELD_LABELS_CACHE = dict(getattr(_load_jst_module(), "FIELD_LABELS", {}) or {})
        except Exception as exc:
            log("读取字段中文名失败: {}".format(exc))
            FIELD_LABELS_CACHE = {}
    return FIELD_LABELS_CACHE


def _localize_dataset(columns: List[str], rows: List[Dict[str, Any]]):
    return localize_dataset(columns, rows, _field_labels())


_STORE = Store(data_dirs=lambda: DATA_DIRS, source_cache=SOURCE_CACHE, data_cache=DATA_CACHE,
               labels=_field_labels, root=lambda: ROOT,
               display_path=lambda p: display_path(p, ROOT),
               cache_ttl=CACHE_TTL, cache_size=DATA_CACHE_SIZE, max_rows=MAX_ROWS)
_WEBCTL = WebControl(root=lambda: ROOT, res_dir=lambda: RES_DIR, frozen=lambda: FROZEN,
                     profiles_dir=lambda: PROFILES_DIR,
                     display_path=lambda p: display_path(p, ROOT))
WEB_LOGIN = _WEBCTL.login
WEB_LOGIN_LOCK = _WEBCTL.login_lock
WEB_RECORD = _WEBCTL.record
WEB_RECORD_LOCK = _WEBCTL.record_lock
_JOBS = scrape.JobManager(root=lambda: ROOT, frozen=lambda: FROZEN,
                          on_success=lambda: scan_sources(force=True), limit=JOB_LIMIT)
JOBS = _JOBS.jobs
JOBS_LOCK = _JOBS.lock


# ---------------------------------------------------------------------------
# 数据源 / 分析(委托给 Store)
# ---------------------------------------------------------------------------
def _xlsx_sheets(path: Path) -> List[str]:
    return _STORE.xlsx_sheets(path)


def _sqlite_tables(path: Path):
    return _STORE.sqlite_tables(path)


def scan_sources(force: bool = False) -> Dict[str, Any]:
    return _STORE.scan_sources(force=force)


def _read_xlsx(desc: Dict[str, Any]):
    return _STORE.read_xlsx(desc)


def _read_sqlite(desc: Dict[str, Any]):
    return _STORE.read_sqlite(desc)


def _read_merged(desc: Dict[str, Any]):
    return _STORE.read_merged(desc)


def _cache_key(desc: Dict[str, Any]) -> str:
    return _STORE.cache_key(desc)


def load_dataset(desc: Dict[str, Any]):
    return _STORE.load_dataset(desc)


def _find_named(columns, names, rows, test, ratio: float):
    return Store.find_named(columns, names, rows, test, ratio)


def detect_fields(columns, rows):
    return _STORE.detect_fields(columns, rows)


def _pick(columns, requested, fallback):
    return Store.pick(columns, requested, fallback)


def _filter_rows(rows, date_col, start, end):
    return Store.filter_rows(rows, date_col, start, end)


def build_overview(desc: Dict[str, Any], params: Dict[str, str]) -> Dict[str, Any]:
    return _STORE.build_overview(desc, params)


def build_page(desc: Dict[str, Any], params: Dict[str, str]) -> Dict[str, Any]:
    return _STORE.build_page(desc, params)


def query_rows(desc: Dict[str, Any], params: Dict[str, str],
               columns: Optional[List[str]] = None, rows: Optional[List[Dict[str, Any]]] = None):
    return _STORE.query_rows(desc, params, columns=columns, rows=rows)


# ---------------------------------------------------------------------------
# 抓取插件(开放平台 jst.py / 网页版 jst_web.py)
# ---------------------------------------------------------------------------
def _load_jst_module():
    if FROZEN:
        import jst
        return jst
    import importlib.util
    script = RES_DIR / "jst.py"
    spec = importlib.util.spec_from_file_location("jst_endpoints", str(script))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def _endpoints_info() -> List[Dict[str, Any]]:
    global _ENDPOINT_CACHE
    if _ENDPOINT_CACHE is not None:
        return _ENDPOINT_CACHE
    try:
        jst = _load_jst_module()
        _ENDPOINT_CACHE = [{"id": key, "label": value.get("label", key),
                            "time_mode": value.get("time_mode", "none"),
                            "status": bool(value.get("support_status"))}
                           for key, value in jst.ENDPOINTS.items()]
        return _ENDPOINT_CACHE
    except Exception as exc:
        log("读取 jst.py 接口清单失败: {}".format(exc))
        return [{"id": "orders", "label": "订单", "time_mode": "start_end", "status": True},
                {"id": "saleout", "label": "销售出库单", "time_mode": "start_end", "status": True},
                {"id": "refund", "label": "售后单", "time_mode": "start_end", "status": False},
                {"id": "inventory", "label": "库存", "time_mode": "modified", "status": False}]


def _looks_like_profile(path: Path) -> bool:
    return looks_like_profile(path)


def _web_profiles() -> List[Dict[str, Any]]:
    return _WEBCTL.web_profiles()


def _web_config_path() -> Path:
    return _WEBCTL.web_config_path()


def _web_profile_dir() -> Path:
    return _WEBCTL.web_profile_dir()


def _web_login_state() -> Dict[str, Any]:
    return _WEBCTL.web_login_state()


def web_login_status() -> Dict[str, Any]:
    return _WEBCTL.web_login_status()


def _worker_cmd(script: str, args: List[str]) -> List[str]:
    return _WEBCTL.worker_cmd(script, args)


def start_web_login(payload: Dict[str, Any]) -> Dict[str, Any]:
    return _WEBCTL.start_web_login(payload, override=WEB_LOGIN_CMD_OVERRIDE)


def confirm_web_login() -> Dict[str, Any]:
    return _WEBCTL.confirm_web_login()


def cancel_web_login() -> Dict[str, Any]:
    return _WEBCTL.cancel_web_login()


def web_record_status() -> Dict[str, Any]:
    return _WEBCTL.web_record_status()


def start_web_record(payload: Dict[str, Any]) -> Dict[str, Any]:
    return _WEBCTL.start_web_record(payload, override=WEB_RECORD_CMD_OVERRIDE)


def confirm_web_record() -> Dict[str, Any]:
    return _WEBCTL.confirm_web_record()


def cancel_web_record() -> Dict[str, Any]:
    return _WEBCTL.cancel_web_record()


def build_scrape_options() -> Dict[str, Any]:
    return scrape.build_options(profiles=_web_profiles(), api_ready=_config_ready(),
                                login=_web_login_state(), endpoints=_endpoints_info(),
                                frozen=FROZEN, root=ROOT, worker_python=sys.executable,
                                builtin_orders=WEB_BUILTIN_ORDERS,
                                builtin_costs=WEB_BUILTIN_COSTS)


def _load_daily_report():
    if FROZEN:
        import daily_report
        return daily_report
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import daily_report
    return daily_report


def _source_label(sources: Dict[str, Any], sid: str) -> str:
    for item in sources["items"]:
        if item["id"] == sid:
            return item.get("label") or sid
    return sid


def generate_daily_report(payload: Dict[str, Any]) -> Dict[str, Any]:
    return reports.generate(payload, scan_sources=scan_sources, load_dataset=load_dataset,
                            data_dirs=lambda: DATA_DIRS,
                            display_path=lambda p: display_path(p, ROOT),
                            load_report_module=_load_daily_report, root=ROOT,
                            refresh=scan_sources)


def _config_ready() -> bool:
    path = ROOT / "config.ini"
    if not path.exists():
        path = ROOT / "config.example.ini"
    if not path.exists():
        path = RES_DIR / "config.example.ini"
    try:
        import configparser
        parser = configparser.ConfigParser()
        parser.read(str(path), encoding="utf-8-sig")
        if not parser.has_section("auth"):
            return False
        return all((parser.get("auth", key, fallback="") or "").strip()
                   for key in ("partnerid", "partnerkey", "token"))
    except Exception:
        return False


def build_scrape_cmd(payload: Dict[str, Any]) -> Tuple[List[str], Dict[str, Any]]:
    return scrape.build_cmd(payload, endpoints=_endpoints_info(), profiles=_web_profiles(),
                            worker_cmd=_worker_cmd, data_dirs=DATA_DIRS, root=ROOT,
                            builtin_orders=WEB_BUILTIN_ORDERS, builtin_costs=WEB_BUILTIN_COSTS,
                            override=SCRAPE_CMD_OVERRIDE)


# ---------------------------------------------------------------------------
# 抓取任务(委托给 scrape.JobManager)
# ---------------------------------------------------------------------------
def _prune_jobs() -> None:
    _JOBS._prune()


def start_job(cmd: List[str], meta: Dict[str, Any]) -> Dict[str, Any]:
    return _JOBS.start(cmd, meta)


def snapshot_job(job: Dict[str, Any]) -> Dict[str, Any]:
    return _JOBS.snapshot(job)


def snapshot_job_unlocked(job: Dict[str, Any]) -> Dict[str, Any]:
    return scrape._snapshot(job)


def start_scrape_job(payload: Dict[str, Any]) -> Dict[str, Any]:
    running = _JOBS.running_job()
    if running:
        raise ValueError("已经有一个抓取任务在跑: {}, 等它结束再开始".format(running["label"]))
    cmd, meta = build_scrape_cmd(payload)
    return _JOBS.start(cmd, meta)


def _resolve_source(params: Dict[str, str]) -> Tuple[Dict[str, Any], str]:
    sources = scan_sources()
    wanted = params.get("src") or ""
    if not wanted:
        if not sources["items"]:
            raise LookupError("还没有数据: 先用上面的抓取面板抓一次, 或把 Excel 放进 Daily IO")
        wanted = sources["items"][0]["id"]
    desc = sources["map"].get(wanted)
    if not desc:
        raise LookupError("数据源不存在或已过期, 请刷新页面")
    label = ""
    for item in sources["items"]:
        if item["id"] == wanted:
            label = item["label"]
            break
    params = dict(params)
    params["_label"] = label
    return desc, label



# ---------------------------------------------------------------------------
# 打开数据源路径(在资源管理器里定位文件) / 抓取前自检
# ---------------------------------------------------------------------------
def open_source_path(payload: Dict[str, Any]) -> Dict[str, Any]:
    """在系统文件管理器里打开某个数据源所在位置并选中文件。"""
    wanted = payload.get("src") if isinstance(payload, dict) else ""
    if not isinstance(wanted, str) or not wanted.strip():
        raise ValueError("缺少数据源 id")
    wanted = wanted.strip()
    sources = scan_sources()
    desc = sources["map"].get(wanted)
    if not desc:
        raise LookupError("数据源不存在或已过期, 请刷新页面")
    kind = desc.get("kind")
    if kind == "merged":
        parts = desc.get("parts") or []
        if not parts:
            raise LookupError("合并数据源没有可打开的文件")
        target = Path(str(parts[0]).rsplit("#", 1)[0])
    elif kind in ("xlsx", "sqlite"):
        target = Path(str(desc.get("path") or ""))
    else:
        raise ValueError("不支持的数据源类型: {}".format(kind))
    if not target.is_file():
        raise LookupError("文件不存在(可能已被移动或删除): {}".format(display_path(target, ROOT)))
    if OPEN_PATH_OVERRIDE is not None:
        OPEN_PATH_OVERRIDE(target)
    else:
        common.reveal_in_explorer(target, select=True)
    return {"ok": True, "path": display_path(target, ROOT), "abs": str(target),
            "dir": display_path(target.parent, ROOT), "selected": True}


def open_data_dir(payload: Dict[str, Any]) -> Dict[str, Any]:
    """打开看板的数据目录(Daily IO / out); 只允许打开 DATA_DIRS 里的目录。"""
    wanted = payload.get("path") if isinstance(payload, dict) else ""
    dirs = [Path(d).expanduser().resolve() for d in DATA_DIRS]
    target = None
    if isinstance(wanted, str) and wanted.strip():
        cand = Path(wanted.strip())
        if not cand.is_absolute():
            cand = ROOT / cand
        cand = cand.resolve()
        target = next((d for d in dirs if d == cand), None)
        if target is None:
            raise LookupError("只能打开看板的数据目录")
    elif dirs:
        target = dirs[0]
    if target is None:
        raise LookupError("还没有配置数据目录")
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    if not target.is_dir():
        raise LookupError("目录不存在: {}".format(display_path(target, ROOT)))
    if OPEN_PATH_OVERRIDE is not None:
        OPEN_PATH_OVERRIDE(target)
    else:
        common.reveal_in_explorer(target, select=False)
    shown = display_path(target, ROOT)
    return {"ok": True, "path": shown, "abs": str(target), "dir": shown, "selected": False}


def _dataset_label(engine: str, dataset: str, profiles: List[Dict[str, Any]]) -> str:
    if engine == "web":
        if dataset == WEB_BUILTIN_ORDERS["id"]:
            return WEB_BUILTIN_ORDERS["label"]
        if dataset == WEB_BUILTIN_COSTS["id"]:
            return WEB_BUILTIN_COSTS["label"]
        for item in profiles:
            if str(item.get("id")) == dataset:
                return str(item.get("label") or dataset)
        return dataset
    for item in _endpoints_info():
        if str(item.get("id")) == dataset:
            return str(item.get("label") or dataset)
    return dataset


def scrape_preflight(payload: Dict[str, Any]) -> Dict[str, Any]:
    """抓取前自检: 检查环境/登录态/数据集, 网页版会用无头浏览器只读实测一次接口。"""
    payload = payload if isinstance(payload, dict) else {}
    engine = str(payload.get("engine") or "").strip()
    dataset = str(payload.get("dataset") or "").strip()
    if engine not in ("api", "web"):
        raise ValueError("未知抓取引擎: {}".format(engine or "(空)"))
    if not dataset:
        raise ValueError("请先选择要抓取的数据集")
    raw_days = payload.get("days")
    if raw_days is None or raw_days == "":
        raw_days = 7
    try:
        days = int(raw_days)
    except (TypeError, ValueError):
        raise ValueError("最近天数必须是整数")
    if days < 1:
        raise ValueError("最近天数必须大于等于 1")
    # 自检前先做自动修复: 临时目录不可写 / 数据目录缺失 / 登录态备份损坏或含过期 Cookie 等
    profile_dir = _web_profile_dir()
    state_file = profile_dir.parent / (profile_dir.name + ".state.json")
    try:
        repairs = preflight.self_repair(data_dirs=DATA_DIRS, profile_dir=profile_dir,
                                        state_file=state_file if engine == "web" else None)
    except Exception as exc:
        repairs = [{"id": "repair", "name": "自动修复", "status": "failed", "detail": str(exc)}]
    profiles = _web_profiles()
    browser_check = None
    if PREFLIGHT_BROWSER_CHECK is not None:
        browser_check = lambda: PREFLIGHT_BROWSER_CHECK()  # noqa: E731
    return preflight.run(payload, engine=engine, dataset=dataset, days=days,
                         label=_dataset_label(engine, dataset, profiles),
                         profiles=profiles, api_ready=_config_ready(),
                         login=_web_login_state(), endpoints=_endpoints_info(),
                         frozen=FROZEN, root=ROOT, worker_cmd=_worker_cmd,
                         browser_check=browser_check, net_check=PREFLIGHT_NET_CHECK,
                         probe_cmd_override=PREFLIGHT_CMD_OVERRIDE, repairs=repairs)


# ---------------------------------------------------------------------------
# HTTP 服务接口表(server.make_handler 使用)
# ---------------------------------------------------------------------------
_API = SimpleNamespace(
    app_id=APP_ID,
    scan_sources=scan_sources,
    display_path=lambda p: display_path(p, ROOT),
    data_dirs=lambda: DATA_DIRS,
    build_overview=build_overview,
    build_page=build_page,
    query_rows=query_rows,
    load_dataset=load_dataset,
    resolve_source=_resolve_source,
    build_scrape_options=build_scrape_options,
    start_scrape=start_scrape_job,
    jobs_list=lambda: _JOBS.list_jobs(),
    job_get=lambda job_id: _JOBS.get(job_id),
    job_cancel=lambda job_id: _JOBS.cancel(job_id),
    running_labels=lambda: _JOBS.running_labels(),
    web_login_status=web_login_status,
    start_web_login=start_web_login,
    confirm_web_login=confirm_web_login,
    cancel_web_login=cancel_web_login,
    web_record_status=web_record_status,
    start_web_record=start_web_record,
    confirm_web_record=confirm_web_record,
    cancel_web_record=cancel_web_record,
    generate_daily_report=generate_daily_report,
    open_source_path=open_source_path,
    open_data_dir=open_data_dir,
    scrape_preflight=scrape_preflight,
)
DashboardHandler = server.make_handler(_API, STATIC, VERSION)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def _open_browser(url: str) -> None:
    time.sleep(0.8)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _setup_console() -> None:
    """双击 .bat 时控制台默认是 GBK, 打印 ✓/中文会 UnicodeEncodeError, 这里统一切到 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def main(argv: Optional[List[str]] = None) -> int:
    _setup_console()
    # 看板进程一开始就把 TEMP/TMP 指向应用自己的可写目录(自检/抓取/登录子进程都会继承)
    try:
        from jushuitan.runtime import prepare_runtime_temp
        prepare_runtime_temp()
    except Exception:
        pass
    global DATA_DIRS
    parser = argparse.ArgumentParser(
        description="聚水潭数据看板: 内置抓取 + 可视化",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("--host", default="127.0.0.1", help="监听地址, 默认只允许本机")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--data-dir", action="append", default=[],
                        help="数据源目录, 可重复; 默认 jushuitan-scraper/Daily IO 与 out")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)

    if args.data_dir:
        DATA_DIRS = [Path(p).expanduser().resolve() for p in args.data_dir]
    if FROZEN:
        for folder in DATA_DIRS:
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except Exception:
                pass

    if not STATIC.exists():
        log("找不到前端目录: {}".format(STATIC))
        return 2

    httpd = None
    port = args.port
    for attempt in range(20):
        try:
            httpd = ThreadingHTTPServer((args.host, port), DashboardHandler)
            break
        except OSError as exc:
            if attempt == 0:
                log("端口 {} 不可用({}), 尝试 {}～{}".format(port, exc, port + 1, port + 19))
            port += 1
    if httpd is None:
        log("没有可用端口, 请用 --port 指定")
        return 2

    httpd.daemon_threads = True
    url = "http://{}:{}/".format("127.0.0.1" if args.host in ("0.0.0.0", "") else args.host, port)
    print("聚水潭数据看板 v{} 已启动".format(VERSION))
    print("  打开: {}".format(url))
    print("  数据源目录:")
    for folder in DATA_DIRS:
        print("    {} {}".format("✓" if folder.exists() else "✗ 不存在", folder))
    print("  按 Ctrl+C 停止")
    if not args.no_browser:
        threading.Thread(target=_open_browser, args=(url,), daemon=True).start()
    try:
        httpd.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
