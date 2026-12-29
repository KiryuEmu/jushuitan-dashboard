"""聚水潭数据抓取与看板 · 核心包。

模块边界:
    jushuitan.common   公共常量/日志/时间解析
    jushuitan.config   配置(Config/DEFAULTS)
    jushuitan.fields   英文字段 -> 中文列名
    jushuitan.export   导出(CSV/Excel/JSONL/SQLite)与命名规则
    jushuitan.openapi  开放平台接口(签名/客户端/分页/CLI)
    jushuitan.web      网页版接口(浏览器会话/录制/内置订单与成本价/CLI)
    jushuitan.report   销售日报聚合
"""
__version__ = "1.1.6"
APP_ID = "jushuitan-dashboard"
