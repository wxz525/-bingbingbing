from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parent.parent
_PROJECT_DIR = _BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_PROJECT_DIR / ".env", _BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_user: str = Field(min_length=1)
    mysql_password: str = Field(min_length=1)
    mysql_database: str = "gy_meta"
    default_operator: str = "system"
    etl_system_operator: str = "etl-system"
    cors_allow_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    market_data_dir: str = ""
    data_dir: str = ""
    news_index_dir: str = ""
    indicator_db_path_override: str = Field(default="", alias="INDICATOR_DB_PATH")
    calendar_db_path_override: str = Field(default="", alias="CALENDAR_DB_PATH")
    annotation_db_path_override: str = Field(default="", alias="ANNOTATION_DB_PATH")
    twitter_db_path_override: str = Field(default="", alias="TWITTER_DB_PATH")
    wechat_db_path_override: str = Field(default="", alias="WECHAT_DB_PATH")
    futures_db_path_override: str = Field(default="", alias="FUTURES_DB_PATH")
    market_db_path_override: str = Field(default="", alias="MARKET_DB_PATH")
    reports_db_path_override: str = Field(default="", alias="REPORTS_DB_PATH")
    state_db_path_override: str = Field(default="", alias="STATE_DB_PATH")
    ark_api_key: str = ""
    ark_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    ark_model: str = ""
    ark_timeout: float = 30.0

    # ----- 认证 / 权限 -----
    # 默认关闭，保证本地与容器首次启动即可访问；开启后除 /health、/docs 与登录接口外均需 Bearer Token。
    auth_enabled: bool = False
    # 格式：用户名:密码:角色1|角色2,...（密码不可包含 ":" 或 ","）
    # 不在代码中提供任何默认账号，必须由环境变量 AUTH_USERS 注入
    auth_users: str = ""
    # 不在代码中提供默认签名密钥，必须由环境变量 JWT_SECRET 注入
    jwt_secret: str = ""
    jwt_algorithm: str = "HS256"
    jwt_issuer: str = "fund-archive-api"
    access_token_expire_minutes: int = Field(default=120, ge=1, le=10080)

    # ----- 内部工具开关（客户/生产默认关闭） -----
    # 宏观事件人工标注属内部研发/投研工具：默认不注册路由、不暴露入口。
    # 仅内部环境显式设置 INTERNAL_ANNOTATION_ENABLED=true 时开放（仍需 analyst/admin 角色）。
    # 关闭只影响接口与入口，不删除 annotation.db 中的标注、审核历史与模型产物。
    internal_annotation_enabled: bool = False

    # ----- 限流（令牌桶，按用户或客户端 IP） -----
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = Field(default=120, ge=1, le=100000)
    rate_limit_burst: int = Field(default=30, ge=1, le=100000)

    # ----- WebSocket 实时行情 -----
    ws_interval_seconds: int = Field(default=5, ge=1, le=60)
    ws_max_assets: int = Field(default=10, ge=1, le=50)
    ws_alert_threshold: float = Field(default=3.0, gt=0, le=100)
    ws_cache_ttl_seconds: float = Field(default=300.0, ge=5, le=3600)

    # ----- 市场状态识别与风险预警流水线 -----
    # 默认开启：后台线程轮询 state.db 中的任务表，不引入 Kafka/Flink（理由见 README）。
    pipeline_enabled: bool = True
    pipeline_worker_poll_seconds: float = Field(default=0.5, ge=0.05, le=60)
    pipeline_max_attempts: int = Field(default=3, ge=1, le=10)
    # 实时评估间隔（秒）：定期检查最新一根 bar 并生成/推送预警；0 表示关闭实时评估
    pipeline_live_interval_seconds: float = Field(default=60.0, ge=0, le=3600)
    # 参与市场状态投票的核心资产（逗号分隔），默认 6 个权益指数 + 4 个跨资产风险标的
    pipeline_core_assets: str = (
        "沪深300,中证500,创业板指,恒生指数,标普500,纳斯达克100,"
        "COMEX黄金期货,WTI原油,美元指数DXY,比特币BTC"
    )

    @property
    def ark_enabled(self) -> bool:
        return bool(self.ark_api_key.strip() and self.ark_model.strip())

    @property
    def cors_origins(self) -> list[str]:
        return [item.strip() for item in self.cors_allow_origins.split(",") if item.strip()]

    @property
    def data_root_path(self) -> Path:
        if self.data_dir.strip():
            return Path(self.data_dir.strip()).expanduser()
        return _PROJECT_DIR.parent / "data"

    @property
    def market_data_path(self) -> Path:
        if self.market_data_dir.strip():
            return Path(self.market_data_dir.strip()).expanduser()
        return self.data_root_path / "目标资产价格变量"

    @property
    def news_csv_path(self) -> Path:
        return self.data_root_path / "新闻" / "无标题.csv"

    @property
    def summary_data_path(self) -> Path:
        return self.data_root_path / "全球资金信息摘要"

    @property
    def news_index_path(self) -> Path:
        if self.news_index_dir.strip():
            return Path(self.news_index_dir.strip()).expanduser() / "news.db"
        return Path.home() / ".cache" / "fund-archive" / "news.db"

    def _resolve_db_path(self, override: str, index_name: str) -> Path:
        """解析某个 SQLite 数据源的数据库文件路径。

        - 环境变量给出绝对路径：直接使用。
        - 环境变量给出相对路径：相对于 data 根目录（data_root_path）解析。
        - 未设置：使用 data 根目录下的默认位置 `. {name}-index/{name}.db`。
        """
        if override.strip():
            candidate = Path(override.strip()).expanduser()
            return candidate if candidate.is_absolute() else self.data_root_path / candidate
        return self.data_root_path / f".{index_name}-index" / f"{index_name}.db"

    @property
    def indicator_db_path(self) -> Path:
        return self._resolve_db_path(self.indicator_db_path_override, "indicator")

    @property
    def calendar_db_path(self) -> Path:
        return self._resolve_db_path(self.calendar_db_path_override, "calendar")

    @property
    def annotation_db_path(self) -> Path:
        return self._resolve_db_path(self.annotation_db_path_override, "annotation")

    @property
    def twitter_db_path(self) -> Path:
        return self._resolve_db_path(self.twitter_db_path_override, "twitter")

    @property
    def wechat_db_path(self) -> Path:
        return self._resolve_db_path(self.wechat_db_path_override, "wechat")

    @property
    def futures_db_path(self) -> Path:
        return self._resolve_db_path(self.futures_db_path_override, "futures")

    @property
    def market_db_path(self) -> Path:
        return self._resolve_db_path(self.market_db_path_override, "market")

    @property
    def reports_db_path(self) -> Path:
        return self._resolve_db_path(self.reports_db_path_override, "reports")

    @property
    def state_db_path(self) -> Path:
        return self._resolve_db_path(self.state_db_path_override, "state")

    @property
    def pipeline_core_asset_list(self) -> list[str]:
        return [item.strip() for item in self.pipeline_core_assets.split(",") if item.strip()]

    @field_validator("default_operator", "etl_system_operator")
    @classmethod
    def validate_operator(cls, value: str) -> str:
        value = value.strip()
        if not value or len(value) > 64:
            raise ValueError("操作人标识长度必须为 1～64 个字符")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
