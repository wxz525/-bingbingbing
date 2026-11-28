"""微信公众号文章数据导入入口。

用法（在 backend 目录下执行）：
    .venv\\Scripts\\python.exe -m app.scripts.import_wechat --db <临时数据库路径>

数据库路径必须显式提供，不允许默认指向 data/.news-index/news.db。
"""
from __future__ import annotations

import argparse
from pathlib import Path

from app.wechat_repository import WechatRepository

# 默认原始 Excel：backend/app/scripts -> backend -> 项目根 -> data
_DEFAULT_EXCEL = Path(__file__).resolve().parents[3] / "data" / "公众号.xlsx"


def _is_news_index_db(db_path: Path) -> bool:
    resolved = db_path.resolve()
    return resolved.name == "news.db" and resolved.parent.name == ".news-index"


def main() -> int:
    parser = argparse.ArgumentParser(description="导入微信公众号文章数据到 SQLite")
    parser.add_argument("--db", required=True, help="目标 SQLite 数据库路径（必须显式提供）")
    parser.add_argument("--excel", default=str(_DEFAULT_EXCEL), help="公众号.xlsx 路径")
    args = parser.parse_args()

    db_path = Path(args.db)
    if _is_news_index_db(db_path):
        print(f"拒绝写入现有新闻索引库：{db_path}")
        return 1

    repository = WechatRepository(db_path)
    repository.init_schema()
    stats = repository.import_from_excel(args.excel)

    print("========== 微信公众号导入结果 ==========")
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
            print(f"  reasons={sample['reasons']} url={sample['url']} title={sample['title']}")

    integrity = repository.check_integrity()
    print("\n========== 完整性检查 ==========")
    print(f"总记录数        : {integrity['total_rows']}")
    print(f"重复 URL        : {integrity['duplicate_url']}")
    print(f"空 URL          : {integrity['null_url']}")
    print(f"空 发布日期     : {integrity['null_publish_date']}")
    print(f"空 标题         : {integrity['null_title']}")
    print(f"空 相关方       : {integrity['null_related_party']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
