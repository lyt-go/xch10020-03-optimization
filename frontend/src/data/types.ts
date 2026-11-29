/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  request_id?: string | null
  outcome?: string | null
  receipt?: ReviewReceipt | ReviewAcceptance | Record<string, unknown> | null
  pending_rounds?: PendingRound[] | null
  missing_segments?: MissingSegment[] | null
  review?: ReviewCheck | null
}

export type PendingRound = {
  日志id: number
  回次: string | number
  进尺深度: string
  状态?: string
  原因?: string
  受理序号?: number | null
}

export type MissingSegment = {
  起: number
  止: number
}

export type ReviewedLog = {
  日志id: number
  回次: string
  进尺深度?: string
  来源?: string
}

export type ReviewAcceptance = {
  回执编号: string
  回执序号?: number
  生成时间?: string
  来源?: string
  日志id?: number
  回次?: string
}

export type ReviewReceipt = {
  回执编号: string
  回执序号: number
  类型: string
  审阅会话?: number
  钻孔档案?: number
  所属项目?: string
  钻孔编号?: string
  覆盖日志: number[]
  覆盖回次: string[]
  当时已有?: ReviewedLog[]
  过程中补交?: ReviewedLog[]
  未纳入补交?: ReviewedLog[]
  补交回次?: ReviewedLog[]
  累计进尺?: number | null
  确认时间?: string
}

export type ReviewCheck = {
  ok?: boolean
  message?: string
  status?: string
  pending_rounds?: PendingRound[]
  missing_segments?: MissingSegment[]
  actual_rounds?: {
    日志id: number
    回次: string
    进尺深度: string
    状态: string
    已审阅: boolean
    回执编号?: string | null
  }[]
  receipt_snapshot?: ReviewReceipt[]
  钻孔状态?: string
}

export type ReviewCandidate = {
  日志id: number
  回次: string
  进尺深度: string
  状态: string
  受理序号?: number | null
  审阅回执?: string | null
  已选中?: boolean
  来源?: string
}

export type ReviewSession = {
  审阅会话: number
  status: string
  钻孔档案: number
  所属项目: string
  钻孔编号: string
  items: ReviewCandidate[]
  total: number
  page: number
  size: number
  已选回次: { 日志id: number; 回次: string }[]
  过程中补交: ReviewCandidate[]
  receipt?: ReviewReceipt | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
