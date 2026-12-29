"""内置一键数据集注册表(看板/CLI 共用, 新增数据集只需在此登记)。"""
from __future__ import annotations
from typing import Dict, List

BUILTIN_ORDERS = {"id": "@orders", "label": "订单列表(内置一键, 不用录制)"}
BUILTIN_COSTS = {"id": "@costs", "label": "商品成本价(内置一键, 不用录制)"}

# id -> (中文名, CLI 子命令, 输出文件是否保留数据集名作为前缀)
BUILTIN_DATASETS: List[Dict[str, str]] = [
    {"id": "@orders", "label": "订单列表", "command": "orders", "keep_name": ""},
    {"id": "@costs", "label": "商品成本价", "command": "costs", "keep_name": ""},
]

if __name__ == "__main__":
    for item in BUILTIN_DATASETS:
        print(item["id"], item["label"])
