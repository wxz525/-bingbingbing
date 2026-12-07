export interface CalendarEvent {
  event_id: string
  occur_date: string
  occur_time: string
  occur_datetime: string
  indicator_name: string
  home_country: number
  indicator_former: number | null
  indicator_forecast: number | null
  indicator_fact: number | null
  former_raw: string | null
  forecast_raw: string | null
  fact_raw: string | null
}

export interface CalendarEventsResponse {
  items: CalendarEvent[]
  total: number
  limit: number
  offset: number
}
