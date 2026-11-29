<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <!-- 钻探日志：按“项目 + 孔号”定位待审回次，分页勾选与回查 -->
    <section v-if="isDrillingLog" class="review-panel" data-testid="review-panel">
      <header class="review-head">
        <h3>按孔定位待审回次</h3>
        <p class="page-desc">同一孔号可能出现在多个项目，必须同时指定所属项目，回次按整数精确匹配。</p>
      </header>
      <form class="filter-bar" @submit.prevent="openReview">
        <label class="filter-item">
          <span>所属项目</span>
          <input v-model="reviewFilters.project" data-testid="review-project" placeholder="例如 项目甲" />
        </label>
        <label class="filter-item">
          <span>钻孔编号</span>
          <input v-model="reviewFilters.number" data-testid="review-number" placeholder="例如 ZK-3" />
        </label>
        <label class="filter-item">
          <span>每页条数</span>
          <input v-model.number="reviewFilters.size" data-testid="review-size" type="number" min="1" max="200" />
        </label>
        <button class="btn primary" data-testid="review-open" type="submit">打开审阅清单</button>
      </form>
      <p v-if="reviewError" class="error-text" data-testid="review-error">{{ reviewError }}</p>

      <div v-if="review" data-testid="review-session" class="review-body">
        <p class="review-meta">
          <strong>{{ review.所属项目 }} · {{ review.钻孔编号 }}</strong>
          <span data-testid="review-status">审阅状态：{{ review.status }}</span>
          <span>待审 {{ review.total }} 条</span>
        </p>
        <table class="data-table review-table">
          <thead>
            <tr>
              <th>勾选</th><th>回次</th><th>进尺深度</th><th>状态</th><th>来源</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="item in review.items"
              :key="item.日志id"
              :data-testid="`review-row-${item.回次}`"
            >
              <td>
                <input
                  type="checkbox"
                  :checked="isSelected(item.回次)"
                  :data-testid="`review-pick-${item.回次}`"
                  :disabled="review.status === '已确认'"
                  @change="toggleRound(item.回次, ($event.target as HTMLInputElement).checked)"
                />
              </td>
              <td>{{ item.回次 }}</td>
              <td>{{ item.进尺深度 }}</td>
              <td>{{ item.状态 }}</td>
              <td>{{ item.来源 ?? '当时已有' }}</td>
            </tr>
            <tr v-if="!review.items.length">
              <td colspan="5" class="empty-state">本页没有待审回次</td>
            </tr>
          </tbody>
        </table>

        <div class="pager">
          <button class="btn" data-testid="review-prev" type="button"
                  :disabled="review.page <= 1" @click="goPage(review.page - 1)">上一页</button>
          <span data-testid="review-page">第 {{ review.page }} / {{ pageCount }} 页</span>
          <button class="btn" data-testid="review-next" type="button"
                  :disabled="review.page >= pageCount" @click="goPage(review.page + 1)">下一页</button>
        </div>

        <div class="selection-box" data-testid="review-selection">
          <span>已选回次：</span>
          <template v-if="review.已选回次.length">
            <span v-for="item in review.已选回次" :key="item.日志id" class="chip" :data-testid="`review-selected-${item.回次}`">
              {{ item.回次 }}
            </span>
          </template>
          <span v-else class="muted">尚未勾选</span>
          <button class="btn" data-testid="review-lookup" type="button"
                  :disabled="!review.已选回次.length" @click="lookupSelections">回查已选</button>
          <button class="btn primary" data-testid="review-confirm" type="button"
                  :disabled="!review.已选回次.length || review.status === '已确认'" @click="confirmReview">
            确认审阅清单
          </button>
        </div>
        <p v-if="lookupResult" class="lookup-result" data-testid="review-lookup-result">
          回查命中：{{ lookupResult.items.map((row) => `${row['钻进回次']}（${row['进尺深度']}）`).join('、') }}
        </p>

        <div v-if="review.过程中补交.length" class="late-box" data-testid="review-late">
          <h4>过程中补交（已受理，未进入当前页）</h4>
          <ul>
            <li v-for="item in review.过程中补交" :key="item.日志id"
                :data-testid="`review-late-${item.回次}`">
              回次 {{ item.回次 }} · {{ item.进尺深度 }} · 受理序号 {{ item.受理序号 ?? '—' }}
            </li>
          </ul>
        </div>
      </div>

      <div v-if="receipt" class="receipt-box" data-testid="review-receipt">
        <h4>审阅回执 {{ receipt.回执编号 }}</h4>
        <p>覆盖回次：{{ receipt.覆盖回次.join('、') }}<span v-if="receipt.累计进尺 != null">（累计进尺 {{ receipt.累计进尺 }} 米）</span></p>
        <p data-testid="receipt-baseline">
          当时已有：{{ describeLogs(receipt.当时已有) }}
        </p>
        <p data-testid="receipt-late">
          过程中补交：{{ receipt.过程中补交?.length ? describeLogs(receipt.过程中补交) : '未纳入本次回执' }}
        </p>
        <p v-if="receipt.补交回次?.length" class="muted" data-testid="receipt-late-submitted">
          受理中的补交回次：{{ describeLogs(receipt.补交回次) }}
        </p>
      </div>
    </section>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="actionResult" class="action-result" data-testid="action-result">
      <h4>{{ actionResult.message }}</h4>
      <p v-if="actionResult.request_id" data-testid="action-request-id">申请编号：{{ actionResult.request_id }}</p>
      <div v-if="actionResult.pending_rounds?.length" class="pending-box" data-testid="action-pending">
        <h5>未审回次（保留待处理）</h5>
        <ul>
          <li v-for="item in actionResult.pending_rounds" :key="`${item.日志id}-${item.回次}`"
              :data-testid="`action-pending-${item.回次}`">
            回次 {{ item.回次 }} · 进尺 {{ item.进尺深度 }} · {{ item.原因 }}
          </li>
        </ul>
      </div>
      <div v-if="actionResult.missing_segments?.length" class="pending-box" data-testid="action-missing">
        <h5>缺段</h5>
        <ul>
          <li v-for="seg in actionResult.missing_segments" :key="`${seg.起}-${seg.止}`"
              :data-testid="`action-missing-${seg.起}-${seg.止}`">
            {{ seg.起 }} 至 {{ seg.止 }} 米
          </li>
        </ul>
      </div>
    </div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  confirmReviewSession,
  createEntry,
  downloadEntries,
  listEntries,
  loadReviewSession,
  lookupSelectedRounds,
  moduleMeta,
  runAction as applyAction,
  selectReviewRounds,
  startReviewSession,
} from '@/api/backend-service'
import type {
  ActionResult,
  EntryRow,
  ReviewReceipt,
  ReviewSession,
} from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const isDrillingLog = meta.key === 'drilling_log'
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const actionResult = ref<ActionResult | null>(null)

const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

// ---- 钻探日志审阅清单 ----
const reviewFilters = ref({ project: '', number: '', size: 1 })
const review = ref<ReviewSession | null>(null)
const reviewError = ref('')
const receipt = ref<ReviewReceipt | null>(null)
const lookupResult = ref<{ items: EntryRow[]; 回次: string[] } | null>(null)
const pageCount = computed(() => {
  if (!review.value) return 1
  return Math.max(1, Math.ceil(review.value.total / review.value.size))
})

function isSelected(round: string): boolean {
  return Boolean(review.value?.已选回次.some((item) => item.回次 === String(round)))
}

async function openReview() {
  reviewError.value = ''
  actionResult.value = null
  try {
    review.value = await startReviewSession(
      reviewFilters.value.project.trim(),
      reviewFilters.value.number.trim(),
      Math.max(1, Number(reviewFilters.value.size) || 1),
    )
    receipt.value = review.value.receipt ?? null
    lookupResult.value = null
  } catch (error) {
    reviewError.value = error instanceof Error ? error.message : '审阅清单打开失败'
  }
}

async function goPage(page: number) {
  if (!review.value) return
  reviewError.value = ''
  try {
    review.value = await loadReviewSession(review.value.审阅会话, page, review.value.size)
    receipt.value = review.value.receipt ?? null
  } catch (error) {
    reviewError.value = error instanceof Error ? error.message : '翻页失败'
  }
}

async function toggleRound(round: string, checked: boolean) {
  if (!review.value) return
  reviewError.value = ''
  try {
    review.value = await selectReviewRounds(
      review.value.审阅会话,
      [String(round)],
      checked ? 'add' : 'remove',
    )
  } catch (error) {
    reviewError.value = error instanceof Error ? error.message : '勾选失败'
  }
}

async function lookupSelections() {
  if (!review.value) return
  reviewError.value = ''
  try {
    lookupResult.value = await lookupSelectedRounds(
      review.value.所属项目,
      review.value.钻孔编号,
      review.value.已选回次.map((item) => item.回次),
    )
  } catch (error) {
    reviewError.value = error instanceof Error ? error.message : '回查失败'
  }
}

async function confirmReview() {
  if (!review.value) return
  reviewError.value = ''
  try {
    const result = await confirmReviewSession(review.value.审阅会话)
    if (!result.ok) throw new Error(result.message)
    receipt.value = result.receipt ?? null
    review.value = await loadReviewSession(review.value.审阅会话, review.value.page, review.value.size)
    await reload()
  } catch (error) {
    reviewError.value = error instanceof Error ? error.message : '确认审阅失败'
  }
}

function describeLogs(items?: { 回次: string; 进尺深度?: string }[]): string {
  if (!items?.length) return '无'
  return items.map((item) => `${item.回次}（${item.进尺深度 ?? '进尺未填'}）`).join('、')
}

// ---- 通用列表 ----
function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  actionResult.value = null
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    actionResult.value = result
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
