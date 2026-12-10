"""市场状态与风险预警流水线。

链路：行情序列（market.db）→ 任务队列（state.db）→ 特征计算 → 状态识别
→ 预警生成 → REST / WebSocket 推送 → 前端展示。

不引入 Kafka/Flink：当前为单机日频数据、单表数万行，流式框架的部署与状态
管理成本远高于收益，理由见 README「数据链路」。
"""

__all__ = ["features", "regime", "alerts", "store", "source", "worker", "demo"]
