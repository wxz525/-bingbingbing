"""经济日历数据导入入口。

用法（在 backend 目录下执行）：
    .venv\\Scripts\\python.exe -m app.scripts.import_calendar --db <临时数据库路径>

数据库路径必须显式提供，不允许默认指向 data/.news-index/news.db。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from app.calendar_repository import CalendarRepository

# 默认原始 Excel：backend/app/scripts -> backend -> 项目根 -> data
_DEFAULT_EXCEL = Path(__file__).resolve().parents[3] / "data" / "日历数据.xlsx"


def _is_news_index_db(db_path: Path) -> bool:
    resolved = db_path.resolve()
    return resolved.name == "news.db" and resolved.parent.name == ".news-index"


def main() -> int:
    parser = argparse.ArgumentParser(description="导入经济日历数据到 SQLite")
    parser.add_argument("--db", required=True, help="目标 SQLite 数据库路径（必须显式提供）")
    parser.add_argument("--excel", default=str(_DEFAULT_EXCEL), help="日历 Excel 路径")
    args = parser.parse_args()

    db_path = Path(args.db)
    if _is_news_index_db(db_path):
        print(f"拒绝写入现有新闻索引库：{db_path}")
        return 1

    repository = CalendarRepository(db_path)
    repository.init_schema()
    stats = repository.import_from_excel(args.excel)

    vs = stats["value_stats"]

    def _cat(field: str, category: str) -> int:
        return vs[field].get(category, 0)

    print("========== 经济日历导入结果 ==========")
    print(f"数据库          : {db_path}")
    print(f"Excel           : {stats['excel_path']}")
    print(f"Sheet           : {stats['sheet_name']}")
    print(f"Excel 原始行数  : {stats['excel_rows']}")
    print(f"实际写入(新增)  : {stats['inserted']}")
    print(f"更新(已存在)    : {stats['updated']}")
    print(f"跳过            : {stats['skipped']}")
    print(f"无效日期        : {stats['invalid_date']}")
    print(f"无效时间        : {stats['invalid_time']}")
    print(f"耗时(秒)        : {stats['elapsed_seconds']}")
    print("\n各数值字段质量统计（分类互斥，不重复相加）：")
    print(f"{'字段':<10}{'数值成功':>10}{'区间':>8}{'注释':>8}{'未公布':>8}{'空值':>8}{'畸形':>8}")
    for field, label in (("former", "Former"), ("forecast", "Forecast"), ("fact", "Fact")):
        print(
            f"{label:<10}{_cat(field, 'numeric'):>10}{_cat(field, 'range'):>8}"
            f"{_cat(field, 'note'):>8}{_cat(field, 'not_published'):>8}"
            f"{_cat(field, 'empty'):>8}{_cat(field, 'malformed'):>8}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
