"""商品期货日成交额数据导入入口。

用法（在 backend 目录下执行）：
    .venv\\Scripts\\python.exe -m app.scripts.import_futures_turnover --db <临时数据库路径>

数据库路径必须显式提供，不允许默认指向 data/.news-index/news.db。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from app.futures_turnover_repository import FuturesTurnoverRepository

# 默认原始 Excel：backend/app/scripts -> backend -> 项目根 -> data
_DEFAULT_EXCEL = Path(__file__).resolve().parents[3] / "data" / "商品期货日成交额.xlsx"


def _is_news_index_db(db_path: Path) -> bool:
    resolved = db_path.resolve()
    return resolved.name == "news.db" and resolved.parent.name == ".news-index"


def main() -> int:
    parser = argparse.ArgumentParser(description="导入商品期货日成交额数据到 SQLite")
    parser.add_argument(
        "--db", required=True, help="目标 SQLite 数据库路径（必须显式提供）"
    )
    parser.add_argument(
        "--excel", default=str(_DEFAULT_EXCEL), help="商品期货日成交额.xlsx 路径"
    )
    args = parser.parse_args()

    db_path = Path(args.db)
    if _is_news_index_db(db_path):
        print(f"拒绝写入现有新闻索引库：{db_path}")
        return 1

    repository = FuturesTurnoverRepository(db_path)
    repository.init_schema()
    stats = repository.import_from_excel(args.excel)

    print("========== 商品期货日成交额导入结果 ==========")
    print(f"数据库          : {db_path}")
    print(f"Excel           : {stats['excel_path']}")
    print(f"Sheet           : {stats['sheet_name']}")
    print(f"Excel 原始行数  : {stats['total_rows']}")
    print(f"成功写入(新增)  : {stats['inserted']}")
    print(f"更新(已存在)    : {stats['updated']}")
    print(f"跳过            : {stats['skipped']}")
    print(f"耗时(秒)        : {stats['elapsed_seconds']}")

    if stats["field_errors"]:
        print("\n字段异常统计（清洗后为空/非法，对应记录已跳过）：")
        for field, n in sorted(stats["field_errors"].items()):
            print(f"  {field}: {n}")
    else:
        print("\n字段异常统计：无")

    if stats["skipped_samples"]:
        print(f"\n跳过样例（最多 {len(stats['skipped_samples'])} 条）：")
        for sample in stats["skipped_samples"]:
            print(
                f"  reasons={sample['reasons']} "
                f"date={sample['trade_date_raw']} turnover={sample['turnover_raw']}"
            )

    integrity = repository.check_integrity()
    print("\n========== 完整性检查 ==========")
    print(f"总记录数        : {integrity['total_rows']}")
    print(f"重复日期        : {integrity['duplicate_trade_date']}")
    print(f"空 日期         : {integrity['null_trade_date']}")
    print(f"空 成交额       : {integrity['null_turnover']}")
    print(f"负 成交额       : {integrity['negative_turnover']}")
    print(f"单位不匹配      : {integrity['unit_mismatch']}")
    print(f"日期最小值      : {integrity['min_trade_date']}")
    print(f"日期最大值      : {integrity['max_trade_date']}")
    print(f"成交额最小值    : {integrity['min_turnover']}")
    print(f"成交额最大值    : {integrity['max_turnover']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
