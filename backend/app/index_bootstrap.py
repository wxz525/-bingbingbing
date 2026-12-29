"""索引库自动初始化：缺少索引库时从 ``data/`` 原始表格重建。

新环境首次启动（或索引目录被清理）时，各业务接口会因为库文件不存在直接 500。
应用启动后由后台线程调用 :func:`ensure_indexes`：已存在的索引跳过，缺失的从
``data/`` 原始表格重建，单个数据源失败不影响其它数据源。

多 worker 部署（docker compose 默认 4 个 worker）时每个进程都会调用本函数，
用 ``<db>.build.lock`` 文件锁保证同一索引只由一个进程构建。
"""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.calendar_repository import CalendarRepository
from app.futures_turnover_repository import FuturesTurnoverRepository
from app.indicator_repository import IndicatorRepository
from app.scripts.import_market import import_market
from app.scripts.import_reports import import_reports
from app.twitter_repository import TwitterRepository
from app.wechat_repository import WechatRepository

logger = logging.getLogger(__name__)

# 锁文件超过该时长视为进程崩溃留下的陈旧锁，允许接管
_LOCK_STALE_SECONDS = 30 * 60


@dataclass(frozen=True)
class IndexSource:
    """一个索引库及其原始数据来源。"""

    name: str
    db_path: Path
    source: Path
    builder: Callable[[Path, Path], None]


def _build_indicator(db_path: Path, excel: Path) -> None:
    repository = IndicatorRepository(db_path)
    repository.init_schema()
    repository.import_from_excel(excel)


def _build_calendar(db_path: Path, excel: Path) -> None:
    repository = CalendarRepository(db_path)
    repository.init_schema()
    repository.import_from_excel(excel)


def _build_wechat(db_path: Path, excel: Path) -> None:
    repository = WechatRepository(db_path)
    repository.init_schema()
    repository.import_from_excel(excel)


def _build_futures(db_path: Path, excel: Path) -> None:
    repository = FuturesTurnoverRepository(db_path)
    repository.init_schema()
    repository.import_from_excel(excel)


def _build_twitter(db_path: Path, csv_path: Path) -> None:
    repository = TwitterRepository(db_path)
    repository.init_schema()
    repository.import_csv(csv_path)


def index_sources(settings) -> list[IndexSource]:
    """按当前配置列出所有可自动重建的索引；数据目录不可用时返回空列表。"""
    data_root = getattr(settings, "data_root_path", None)
    if data_root is None:
        return []
    root = Path(data_root)
    return [
        IndexSource(
            "market",
            settings.market_db_path,
            settings.market_data_path,
            import_market,
        ),
        IndexSource("indicator", settings.indicator_db_path, root / "指标集1_数据.xlsx", _build_indicator),
        IndexSource("calendar", settings.calendar_db_path, root / "日历数据.xlsx", _build_calendar),
        IndexSource("wechat", settings.wechat_db_path, root / "公众号.xlsx", _build_wechat),
        IndexSource("futures", settings.futures_db_path, root / "商品期货日成交额.xlsx", _build_futures),
        IndexSource("twitter", settings.twitter_db_path, root / "科技.csv", _build_twitter),
        IndexSource("reports", settings.reports_db_path, root / "全球资金信息摘要", import_reports),
    ]


def _build(item: IndexSource) -> None:
    # 直接写入目标路径：Windows 上导入函数持有的 SQLite 连接会让临时文件无法原子替换；
    # 先 init_schema 再逐行写入，构建期间的读请求只会看到空表，不会 500。
    try:
        item.db_path.parent.mkdir(parents=True, exist_ok=True)
        logger.info("索引 %s 缺失，开始从 %s 构建……", item.name, item.source)
        item.builder(item.db_path, item.source)
        logger.info("索引 %s 构建完成：%s", item.name, item.db_path)
    except Exception:  # noqa: BLE001 - 后台线程需兜底，避免单个数据源中断其它索引
        logger.exception("索引 %s 自动构建失败，对应页面暂时为空：%s", item.name, item.db_path)
        # 删掉半成品，下次启动重试；删不掉就保留，避免误删正常数据
        try:
            if item.db_path.exists():
                item.db_path.unlink()
        except OSError:
            pass


def _acquire_lock(db_path: Path) -> Path | None:
    """原子创建构建锁；已被其它进程持有时返回 None。"""
    lock_path = db_path.with_name(f"{db_path.name}.build.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        try:
            age = time.time() - lock_path.stat().st_mtime
        except OSError:
            return None
        if age < _LOCK_STALE_SECONDS:
            return None
        try:
            lock_path.unlink()
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except OSError:
            return None
    try:
        os.write(fd, str(os.getpid()).encode("utf-8"))
    finally:
        os.close(fd)
    return lock_path


def _release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except OSError:
        pass


def ensure_indexes(settings) -> None:
    """补齐所有缺失的索引库；已存在的一律跳过，重复启动无副作用。"""
    try:
        sources = index_sources(settings)
    except AttributeError:
        logger.debug("当前配置缺少数据目录信息，跳过索引自动构建")
        return
    for item in sources:
        if item.db_path.exists():
            continue
        if not item.source.exists():
            logger.warning("索引 %s 缺少原始数据：%s，跳过自动构建", item.name, item.source)
            continue
        lock_path = _acquire_lock(item.db_path)
        if lock_path is None:
            logger.info("索引 %s 正在被其它进程构建，跳过", item.name)
            continue
        try:
            _build(item)
        finally:
            _release_lock(lock_path)
