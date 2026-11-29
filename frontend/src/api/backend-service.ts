import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  EntryRow,
  OverviewResult,
  PageResult,
  ReviewReceipt,
  ReviewSession,
} from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

/** 分页读取一页，用于“每页一条”浏览待审回次。 */
export async function listEntriesPage(
  key: string,
  filters: Record<string, string> = {},
  page = 1,
  size = 20,
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('page', String(page))
  query.set('size', String(size))
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  options: { requestId?: string; values?: Record<string, unknown> } = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({
      action,
      request_id: options.requestId,
      values: options.values ?? {},
    }),
  })
  return await response.json()
}

export async function startReviewSession(
  project: string,
  number: string,
  size = 1,
): Promise<ReviewSession> {
  const query = new URLSearchParams({ project, number, size: String(size) })
  const response = await request(`/api/drilling_log/review-sessions?${query}`, {
    method: 'POST',
  })
  if (!response.ok) throw new Error(await detailOf(response, '审阅清单打开失败'))
  return await response.json()
}

export async function loadReviewSession(
  sessionId: number,
  page = 1,
  size = 1,
  includeLate = false,
): Promise<ReviewSession> {
  const query = new URLSearchParams({
    page: String(page),
    size: String(size),
    include_late: String(includeLate),
  })
  const response = await request(`/api/drilling_log/review-sessions/${sessionId}?${query}`)
  if (!response.ok) throw new Error(await detailOf(response, '审阅清单读取失败'))
  return await response.json()
}

export async function selectReviewRounds(
  sessionId: number,
  rounds: string[],
  mode: 'add' | 'remove' | 'replace' = 'add',
): Promise<ReviewSession> {
  const response = await request(`/api/drilling_log/review-sessions/${sessionId}/selections`, {
    method: 'POST',
    body: JSON.stringify({ values: { 回次: rounds, mode } }),
  })
  if (!response.ok) throw new Error(await detailOf(response, '勾选回次失败'))
  return await response.json()
}

export async function confirmReviewSession(
  sessionId: number,
): Promise<{ ok: boolean; message: string; receipt?: ReviewReceipt }> {
  const response = await request(`/api/drilling_log/review-sessions/${sessionId}/confirm`, {
    method: 'POST',
    body: JSON.stringify({ action: '确认审阅', values: {} }),
  })
  return await response.json()
}

/** 按已选回次回查，跨分页仍能取回当时勾选的日志。 */
export async function lookupSelectedRounds(
  project: string,
  number: string,
  rounds: string[],
): Promise<{ items: EntryRow[]; 回次: string[] }> {
  const query = new URLSearchParams({ project, number })
  for (const round of rounds) query.append('rounds', round)
  const response = await request(`/api/drilling_log/review-queue/selected?${query}`)
  if (!response.ok) throw new Error(await detailOf(response, '已选回次回查失败'))
  return await response.json()
}

export async function loadReviewQueue(
  project: string,
  number: string,
): Promise<{ pending: { pending_rounds: unknown[]; missing_segments: unknown[] } }> {
  const query = new URLSearchParams({ project, number })
  const response = await request(`/api/drilling_log/review-queue?${query}`)
  if (!response.ok) throw new Error(await detailOf(response, '待审回次读取失败'))
  return await response.json()
}

async function detailOf(response: Response, fallback: string): Promise<string> {
  try {
    const payload = await response.json()
    if (payload && typeof payload.detail === 'string') return payload.detail
  } catch {
    // 保持原始提示
  }
  return fallback
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
