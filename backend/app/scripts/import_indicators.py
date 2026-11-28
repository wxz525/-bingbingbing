"""指标数据导入入口。

用法（在 backend 目录下执行）：
    .venv\\Scripts\\python.exe -m app.scripts.import_indicators --db <临时数据库路径>

数据库路径必须显式提供，不允许默认指向 data/.news-index/news.db。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.indicator_repository import IndicatorRepository

# 默认原始 Excel：backend/app/scripts -> backend -> 项目根 -> data
_DEFAULT_EXCEL = Path(__file__).resolve().parents[3] / "data" / "指标集1_数据.xlsx"


def _is_news_index_db(db_path: Path) -> bool:
    resolved = db_path.resolve()
    return resolved.name == "news.db" and resolved.parent.name == ".news-index"


def main() -> int:
    parser = argparse.ArgumentParser(description="导入宏观指标数据到 SQLite")
    parser.add_argument("--db", required=True, help="目标 SQLite 数据库路径（必须显式提供）")
    parser.add_argument("--excel", default=str(_DEFAULT_EXCEL), help="指标 Excel 路径")
    args = parser.parse_args()

    db_path = Path(args.db)
    if _is_news_index_db(db_path):
        print(f"拒绝写入现有新闻索引库：{db_path}")
        return 1

    repository = IndicatorRepository(db_path)
    repository.init_schema()
    stats = repository.import_from_excel(args.excel)

    print("========== 指标导入结果 ==========")
    print(f"数据库        : {db_path}")
    print(f"Excel         : {stats['excel_path']}")
    print(f"Sheet 数      : {stats['sheet_count']}")
    print(f"指标数        : {stats['indicator_count']}")
    print(f"观测记录(转换) : {stats['observation_records']}")
    print(f"空值跳过      : {stats['null_skipped']}")
    print(f"无效日期      : {stats['invalid_date']}")
    print(f"非数值        : {stats['non_numeric']}")
    print(f"转换内重复    : {stats['duplicate_in_conversion']}")
    print(f"实际写入      : {stats['inserted']}")
    print(f"跳过(已存在)  : {stats['skipped_existing']}")
    print(f"耗时(秒)      : {stats['elapsed_seconds']}")
    print("\n逐 Sheet 统计：")
    for s in stats["sheets"]:
        print(
            f"  {s['sheet_code']:<6} 宽表行={s['input_rows']:>6} 指标列={s['indicator_column_count']} "
            f"长表行={s['valid_records']:>7} 空值={s['null_count']:>6}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
