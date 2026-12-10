import { ref } from 'vue'

/**
 * 异动悬浮窗与行情走势图之间的共享状态。
 * 模块级单例：不引入新的路由或全局状态管理框架，仅在两个组件间同步当前选中的异动。
 */

export type AlertTypeKey = 'price' | 'volatility' | 'drawdown' | 'state'

/** 异动来源内部风险等级（仅使用系统已有的真实等级，不新增、不虚构）。 */
export type AlertLevel = 'watch' | 'elevated' | 'high' | 'warning'

/** 统一异动记录：聚合落库预警、WebSocket 价格异动与滚动波动率异常。 */
export interface MarketAlertRecord {
  id: string
  source: 'socket' | 'risk' | 'backend'
  assetName: string
  windCode: string | null
  category: string | null
  typeKey: AlertTypeKey
  typeLabel: string
  level: AlertLevel
  levelLabel: string
  /** 实际触发数值：价格异动为涨跌幅%，波动率异常为波动率%（小数×100）。 */
  triggerValue: number
  triggerValueLabel: string
  threshold: number
  thresholdLabel: string
  triggerDate: string
  /** 触发原因（真实算法给出的 message，不虚构）。 */
  message: string
  startDate?: string
  endDate?: string
  days?: number
  /** 市场级事件（scope=MARKET）没有对应资产，不能定位到行情图。 */
  isMarket?: boolean
}

/** 走势图联动所需的最小字段集，从 MarketAlertRecord 派生。 */
export interface SelectedAlert {
  id: string
  assetName: string
  windCode: string | null
  triggerDate: string
  typeKey: AlertTypeKey
  triggerValue: number
  threshold: number
}

/** 行情定位状态，供悬浮窗展示定位结果反馈。 */
export type LocateStatus = 'idle' | 'locating' | 'located' | 'not-found' | 'load-error'

const selectedAlert = ref<SelectedAlert | null>(null)
const locateStatus = ref<LocateStatus>('idle')
const locateMessage = ref('')

export function useMarketAlertLink() {
  function selectAlert(record: MarketAlertRecord | SelectedAlert | null): void {
    if (!record) {
      selectedAlert.value = null
      return
    }
    selectedAlert.value = {
      id: record.id,
      assetName: record.assetName,
      windCode: record.windCode,
      triggerDate: record.triggerDate,
      typeKey: record.typeKey,
      triggerValue: record.triggerValue,
      threshold: record.threshold,
    }
  }

  function clearAlert(): void {
    selectedAlert.value = null
    locateStatus.value = 'idle'
    locateMessage.value = ''
  }

  function setLocate(status: LocateStatus, message = ''): void {
    locateStatus.value = status
    locateMessage.value = message
  }

  return {
    selectedAlert,
    locateStatus,
    locateMessage,
    selectAlert,
    clearAlert,
    setLocate,
  }
}
