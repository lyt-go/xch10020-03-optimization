"""钻探审阅与终孔的跨模块领域逻辑。

这里集中三件共享事实，供钻探日志服务和钻孔档案服务复用：

1. 钻孔按“所属项目 + 钻孔编号”定位，回次按整数精确比较；
2. 审阅回执只覆盖技术员实际勾选并确认过的回次，并区分会话开始时已存在
   与过程中补交的回次；
3. 终孔核验必须把“有效回执覆盖范围”和“孔内实际回次”放在同一个写事务里
   对照，未审回次和缺段都保留为待处理项。

内部工作流数据（审阅会话、终孔申请、序号计数器）落库但不出现在对外的
18 个业务模块清单里。
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
import uuid
from typing import Any, Iterable

from app.store import store

REVIEW_MODULE = "drilling_review_session"
FINAL_HOLE_MODULE = "drilling_final_hole"
META_MODULE = "drilling_workflow_meta"

REVIEW_OPEN = "待确认"
REVIEW_CONFIRMED = "已确认"

APPLICATION_PENDING = "待补审"
APPLICATION_ACTIVE = "已生效"
APPLICATION_REJECTED = "已驳回"
APPLICATION_PROCESSING = "处理中"

LOG_DRAFT = "待填写"
LOG_SUBMITTED = "已填写"
LOG_REVIEWED = "已审阅"
LOG_SUPPLEMENT = "需补充"
REVIEWABLE_STATUSES = (LOG_SUBMITTED,)
COVERING_STATUSES = (LOG_SUBMITTED, LOG_REVIEWED, LOG_SUPPLEMENT)

ROUND_FIELD = "钻进回次"
DEPTH_FIELD = "进尺深度"
BOREHOLE_FIELD = "钻孔档案"


class DomainError(Exception):
    """可以直接回给调用方的业务校验失败。"""


def norm(value: Any) -> str:
    return str(value or "").strip().casefold()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def next_sequence() -> int:
    """在调用方已开启的事务内取一个递增序号。"""
    rows = store.rows(META_MODULE)
    current = int(rows[0].get("sequence", 0)) if rows else 0
    sequence = current + 1
    if rows:
        rows[0]["sequence"] = sequence
        rows[0]["updated_at"] = now_iso()
    else:
        rows.append({"id": 1, "sequence": sequence, "updated_at": now_iso()})
    return sequence


def parse_round(value: Any) -> int:
    """回次必须按整数解析，避免 1 与 10 在筛选时互相命中。"""
    text = str(value or "").strip()
    text = re.sub(r"^(第)?\s*(回次|回)?\s*", "", text)
    text = re.sub(r"\s*(回次|回)$", "", text)
    if not re.fullmatch(r"\d+", text):
        raise DomainError(f"钻进回次必须是整数，当前值：{value!r}")
    round_no = int(text)
    if round_no <= 0:
        raise DomainError("钻进回次必须大于 0")
    return round_no


def parse_depth(value: Any) -> tuple[float, float] | None:
    """解析进尺深度。

    支持 ``3-4``、``3~4``、``3 至 4`` 这样的区间，也支持单个累计孔深
    ``4``。单个值时起点留待按回次顺序补全。
    """
    text = str(value or "").strip()
    if not text:
        return None
    text = re.sub(r"\s*(至|到|—|–|~|～)\s*", "-", text)
    match = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)", text)
    if match:
        start, end = float(match.group(1)), float(match.group(2))
        if start > end:
            start, end = end, start
        return start, end
    match = re.fullmatch(r"-?\d+(?:\.\d+)?", text)
    if match:
        return float(text), float(text)
    return None


def borehole_depth(row: dict[str, Any]) -> float | None:
    match = re.search(r"-?\d+(?:\.\d+)?", str(row.get("钻孔深度") or ""))
    if not match:
        return None
    depth = float(match.group(0))
    return depth if depth > 0 else None


def _round_sort_key(log: dict[str, Any]) -> tuple[int, int]:
    try:
        return parse_round(log.get(ROUND_FIELD)), int(log.get("id") or 0)
    except DomainError:
        return 10**9, int(log.get("id") or 0)


def is_legacy_log(log: dict[str, Any]) -> bool:
    return not log.get(BOREHOLE_FIELD) and not log.get("所属项目")


def resolve_borehole(
    project: Any,
    number: Any,
    borehole_id: Any = None,
    *,
    required: bool = False,
) -> dict[str, Any] | None:
    """按内部 id 或“项目 + 孔号”定位唯一钻孔。

    指定了孔号或项目却找不到对应档案时直接报错，避免把“另一个项目恰好
    同名”的孔误当成目标。
    """
    rows = store.rows("borehole_record")
    if borehole_id not in (None, ""):
        for row in rows:
            if str(row.get("id")) == str(borehole_id):
                return row
        raise DomainError(f"钻孔档案 {borehole_id} 不存在")
    number_text = norm(number)
    project_text = norm(project)
    if not number_text and not project_text:
        if required:
            raise DomainError("请指定所属项目和钻孔编号，按孔定位")
        return None
    matches = [
        row for row in rows
        if (not number_text or norm(row.get("钻孔编号")) == number_text)
        and (not project_text or norm(row.get("所属项目")) == project_text)
    ]
    if not matches:
        label = f"{project or '任意项目'} 的钻孔 {number or '（未给孔号）'}"
        raise DomainError(f"未找到{label}的钻孔档案，请先登记钻孔或核对项目与孔号")
    if len(matches) > 1:
        if number_text and not project_text:
            raise DomainError(
                f"孔号 {number} 在多个项目下存在，请同时指定所属项目"
            )
        if project_text and not number_text:
            raise DomainError("同一项目存在多个钻孔，请指定钻孔编号")
    return matches[0]


def borehole_identity(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "所属项目": row.get("所属项目", ""),
        "钻孔编号": row.get("钻孔编号", ""),
        BOREHOLE_FIELD: row.get("id"),
    }


def logs_for(borehole: dict[str, Any]) -> list[dict[str, Any]]:
    """返回属于该钻孔的全部日志。

    新日志用内部 ``钻孔档案`` id 关联；早期无关联的示例数据按“项目 + 孔号”
    兜底匹配，避免历史数据直接消失。
    """
    project = norm(borehole.get("所属项目"))
    number = norm(borehole.get("钻孔编号"))
    rows = []
    for log in store.rows("drilling_log"):
        linked = log.get(BOREHOLE_FIELD)
        if linked not in (None, ""):
            if str(linked) == str(borehole.get("id")):
                rows.append(log)
            continue
        if (not log.get("所属项目") or norm(log.get("所属项目")) == project) \
                and norm(log.get("钻孔编号")) == number:
            rows.append(log)
    return rows


def normalize_log_depth(logs: Iterable[dict[str, Any]]) -> dict[int, tuple[float, float]]:
    """把每条日志的进尺深度规范成区间。

    单值按回次顺序解释为累计孔深：起点取上一回次终点，首回次从 0 起。
    """
    decided: dict[int, tuple[float, float]] = {}
    ordered = sorted(logs, key=_round_sort_key)
    previous_end = 0.0
    for log in ordered:
        parsed = parse_depth(log.get(DEPTH_FIELD))
        if parsed is None:
            continue
        start, end = parsed
        if start == end:
            start = previous_end if end >= previous_end else 0.0
        if start > end:
            start, end = end, start
        decided[int(log.get("id"))] = (start, end)
        previous_end = max(previous_end, end)
    return decided


def merge_intervals(intervals: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    ordered = sorted((min(a, b), max(a, b)) for a, b in intervals)
    merged: list[tuple[float, float]] = []
    for start, end in ordered:
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(value, 2)


def missing_segments(
    borehole: dict[str, Any],
    logs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按实际已受理回次覆盖范围，计算孔深范围内未被记录的缺段。"""
    depth = borehole_depth(borehole)
    if depth is None:
        return []
    intervals = normalize_log_depth(logs)
    covered = [
        (max(0.0, start), min(depth, end))
        for log in logs
        if log.get("status") in COVERING_STATUSES
        for start, end in [intervals.get(int(log.get("id")), (0.0, 0.0))]
        if end > start and min(depth, end) > max(0.0, start)
    ]
    gaps: list[dict[str, Any]] = []
    cursor = 0.0
    for start, end in merge_intervals(covered):
        if start > cursor:
            gaps.append({"起": _number(cursor), "止": _number(start)})
        cursor = max(cursor, end)
    if cursor < depth:
        gaps.append({"起": _number(cursor), "止": _number(depth)})
    return gaps


def valid_receipts(borehole: dict[str, Any]) -> list[dict[str, Any]]:
    """返回该孔当前仍然有效的审阅回执。

    回执有效的前提是：它覆盖的每条日志仍处于“已审阅”，且仍指向同一张回执。
    日志后来被退回补充时，旧回执自动失效。
    """
    logs = {int(row.get("id")): row for row in logs_for(borehole)}
    receipts: list[dict[str, Any]] = []
    for session in store.rows(REVIEW_MODULE):
        if str(session.get(BOREHOLE_FIELD)) != str(borehole.get("id")):
            continue
        if session.get("status") != REVIEW_CONFIRMED or not session.get("receipt"):
            continue
        receipt = session["receipt"]
        covered = [int(value) for value in receipt.get("覆盖日志", [])]
        if not covered:
            continue
        valid = True
        for log_id in covered:
            log = logs.get(log_id)
            if log is None or log.get("status") != LOG_REVIEWED:
                valid = False
                break
            if str(log.get("审阅回执")) != str(receipt.get("回执编号")):
                valid = False
                break
        if valid:
            receipts.append(receipt)
    return receipts


def reviewed_log_ids(receipts: Iterable[dict[str, Any]]) -> set[int]:
    covered: set[int] = set()
    for receipt in receipts:
        covered.update(int(value) for value in receipt.get("覆盖日志", []))
    return covered


def pending_state(borehole: dict[str, Any]) -> dict[str, Any]:
    """汇总终孔前必须核销的内容：未审回次与缺段。"""
    logs = logs_for(borehole)
    receipts = valid_receipts(borehole)
    reviewed = reviewed_log_ids(receipts)
    receipt_no_by_log = {
        int(log_id): receipt.get("回执编号")
        for receipt in receipts
        for log_id in (int(value) for value in receipt.get("覆盖日志", []))
    }
    pending_rounds: list[dict[str, Any]] = []
    for log in sorted(logs, key=_round_sort_key):
        log_id = int(log.get("id"))
        if log.get("status") == LOG_REVIEWED and log_id in reviewed:
            continue
        reason = "未审阅"
        if log.get("status") == LOG_REVIEWED:
            reason = "审阅回执已失效"
        elif log.get("status") == LOG_DRAFT:
            reason = "未提交日志"
        elif log.get("status") == LOG_SUPPLEMENT:
            reason = "需补充后重新提交"
        pending_rounds.append({
            "日志id": log_id,
            "回次": log.get(ROUND_FIELD),
            "进尺深度": log.get(DEPTH_FIELD),
            "状态": log.get("status"),
            "原因": reason,
            "受理序号": log.get("受理序号"),
        })
    segments = missing_segments(borehole, logs)
    return {
        "钻孔档案": borehole.get("id"),
        "所属项目": borehole.get("所属项目"),
        "钻孔编号": borehole.get("钻孔编号"),
        "pending_rounds": pending_rounds,
        "missing_segments": segments,
        "receipts": [
            {
                "回执编号": receipt.get("回执编号"),
                "回执序号": receipt.get("回执序号"),
                "覆盖回次": receipt.get("覆盖回次", []),
                "覆盖日志": receipt.get("覆盖日志", []),
                "累计进尺": receipt.get("累计进尺"),
                "确认时间": receipt.get("确认时间"),
            }
            for receipt in receipts
        ],
        "actual_rounds": [
            {
                "日志id": int(log.get("id")),
                "回次": log.get(ROUND_FIELD),
                "进尺深度": log.get(DEPTH_FIELD),
                "状态": log.get("status"),
                "已审阅": log.get("status") == LOG_REVIEWED and int(log.get("id")) in reviewed,
                "回执编号": receipt_no_by_log.get(int(log.get("id"))),
                "受理序号": log.get("受理序号"),
            }
            for log in sorted(logs, key=_round_sort_key)
        ],
        "ready": not pending_rounds and not segments,
    }


def log_by_id(log_id: Any) -> dict[str, Any] | None:
    for row in store.rows("drilling_log"):
        if str(row.get("id")) == str(log_id):
            return row
    return None


def open_sessions_for(borehole: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        session for session in store.rows(REVIEW_MODULE)
        if str(session.get(BOREHOLE_FIELD)) == str(borehole.get("id"))
        and session.get("status") == REVIEW_OPEN
    ]


def note_late_submission(log: dict[str, Any], borehole: dict[str, Any] | None) -> None:
    """迟到补交受理后，记进打开的审阅会话，并标记处理中的终孔申请。"""
    if borehole is None:
        return
    log_id = int(log.get("id"))
    accepted_seq = int(log.get("受理序号") or 0)
    for session in open_sessions_for(borehole):
        baseline = {int(value) for value in session.get("baseline_log_ids", [])}
        late = session.setdefault("late_ids", [])
        if log_id not in baseline and log_id not in late:
            late.append(log_id)
    for application in store.rows(FINAL_HOLE_MODULE):
        if str(application.get(BOREHOLE_FIELD)) != str(borehole.get("id")):
            continue
        if application.get("status") not in (APPLICATION_PENDING, APPLICATION_PROCESSING):
            continue
        if accepted_seq <= int(application.get("watermark_seq") or 0):
            continue
        late_after = application.setdefault("late_after_apply", [])
        entry = {
            "日志id": log_id,
            "回次": log.get(ROUND_FIELD),
            "进尺深度": log.get(DEPTH_FIELD),
            "受理序号": accepted_seq,
        }
        if entry not in late_after:
            late_after.append(entry)
        application["stale"] = True
        application["stale_reason"] = "补交回次在终孔受理之后到达，需重新核验"
        application["updated_at"] = now_iso()


def recheck_open_applications(borehole: dict[str, Any]) -> list[dict[str, Any]]:
    """审阅回执确认后刷新同孔待补审终孔申请的待处理明细。

    这里只刷新快照，不直接放行：终孔是否生效由钻孔档案在``确认终孔``时
    跨模块重新核验，避免“回执一确认就顺带终孔”而绕过调用方对缺段的检查。
    """
    refreshed: list[dict[str, Any]] = []
    for application in store.rows(FINAL_HOLE_MODULE):
        if str(application.get(BOREHOLE_FIELD)) != str(borehole.get("id")):
            continue
        if application.get("status") != APPLICATION_PENDING:
            continue
        state = pending_state(borehole)
        application["pending_rounds"] = state["pending_rounds"]
        application["missing_segments"] = state["missing_segments"]
        application["receipt_snapshot"] = state["receipts"]
        application["updated_seq"] = next_sequence()
        application["updated_at"] = now_iso()
        refreshed.append(application)
    return refreshed


def application_view(application: dict[str, Any]) -> dict[str, Any]:
    return {
        "申请id": application.get("id"),
        "request_id": application.get("request_id"),
        "钻孔档案": application.get(BOREHOLE_FIELD),
        "所属项目": application.get("所属项目"),
        "钻孔编号": application.get("钻孔编号"),
        "status": application.get("status"),
        "申请序号": application.get("apply_seq"),
        "申请时间": application.get("applied_at"),
        "更新序号": application.get("updated_seq"),
        "更新原因": application.get("stale_reason"),
        "补交后到达": application.get("late_after_apply", []),
        "pending_rounds": application.get("pending_rounds", []),
        "missing_segments": application.get("missing_segments", []),
        "receipt_snapshot": application.get("receipt_snapshot", []),
        "result": application.get("result"),
    }


def new_request_id() -> str:
    return f"FH-{uuid.uuid4().hex}"


def _next_id(module: str) -> int:
    return max((int(row.get("id", 0)) for row in store.rows(module)), default=0) + 1


# ---------------------------------------------------------------------------
# 审阅会话：技术员按页查看待审回次、勾选、确认，生成只覆盖实际勾选范围的回执
# ---------------------------------------------------------------------------


def _session_by_id(session_id: Any) -> dict[str, Any] | None:
    for row in store.rows(REVIEW_MODULE):
        if str(row.get("id")) == str(session_id):
            return row
    return None


def _round_text(log: dict[str, Any]) -> str:
    try:
        return str(parse_round(log.get(ROUND_FIELD)))
    except DomainError:
        return str(log.get(ROUND_FIELD) or "")


def _log_brief(log: dict[str, Any]) -> dict[str, Any]:
    return {
        "日志id": int(log.get("id")),
        "回次": _round_text(log),
        "进尺深度": log.get(DEPTH_FIELD),
        "状态": log.get("status"),
        "受理序号": log.get("受理序号"),
        "审阅回执": log.get("审阅回执"),
    }


def _covered_log_ids(borehole: dict[str, Any]) -> set[int]:
    return reviewed_log_ids(valid_receipts(borehole))


def open_session(
    borehole: dict[str, Any],
    *,
    page_size: int = 1,
) -> dict[str, Any]:
    """打开一个审阅会话，冻结当时已有的日志作为基线。

    基线之外、会话打开后受理的补交回次进入 ``late_ids``，默认不出现在
    技术员正在翻的页里，也不会被确认回执顺带覆盖。
    """
    baseline = [int(log.get("id")) for log in logs_for(borehole)]
    session = {
        "id": _next_id(REVIEW_MODULE),
        BOREHOLE_FIELD: borehole.get("id"),
        "所属项目": borehole.get("所属项目"),
        "钻孔编号": borehole.get("钻孔编号"),
        "status": REVIEW_OPEN,
        "opened_at": now_iso(),
        "opened_seq": next_sequence(),
        "baseline_log_ids": baseline,
        "late_ids": [],
        "selections": [],
        "receipt": None,
        "page_size": max(1, int(page_size or 1)),
    }
    store.rows(REVIEW_MODULE).append(session)
    return session


def _session_reviewable_logs(borehole: dict[str, Any], session: dict[str, Any]) -> list[dict[str, Any]]:
    baseline = {int(value) for value in session.get("baseline_log_ids", [])}
    rows = [
        log for log in logs_for(borehole)
        if int(log.get("id")) in baseline and log.get("status") == LOG_SUBMITTED
    ]
    return sorted(rows, key=_round_sort_key)


def _session_late_logs(borehole: dict[str, Any], session: dict[str, Any]) -> list[dict[str, Any]]:
    late = {int(value) for value in session.get("late_ids", [])}
    return sorted(
        [log for log in logs_for(borehole) if int(log.get("id")) in late],
        key=_round_sort_key,
    )


def session_view(
    borehole: dict[str, Any],
    session: dict[str, Any],
    *,
    page: int = 1,
    size: int | None = None,
    include_late: bool = False,
) -> dict[str, Any]:
    page_size = max(1, int(size or session.get("page_size") or 1))
    selected_ids = {int(item.get("日志id")) for item in session.get("selections", [])}
    rows = _session_reviewable_logs(borehole, session)
    if include_late:
        late_rows = [log for log in _session_late_logs(borehole, session)
                     if log.get("status") == LOG_SUBMITTED]
        seen = {int(log.get("id")) for log in rows}
        rows.extend(log for log in late_rows if int(log.get("id")) not in seen)
        rows.sort(key=_round_sort_key)
    total = len(rows)
    start = (max(1, page) - 1) * page_size
    items = [
        {
            **_log_brief(log),
            "已选中": int(log.get("id")) in selected_ids,
            "来源": "过程中补交" if int(log.get("id")) in {
                int(value) for value in session.get("late_ids", [])
            } else "当时已有",
        }
        for log in rows[start:start + page_size]
    ]
    late_items = [
        {**_log_brief(log), "已选中": int(log.get("id")) in selected_ids, "来源": "过程中补交"}
        for log in _session_late_logs(borehole, session)
    ]
    return {
        "审阅会话": session.get("id"),
        "status": session.get("status"),
        "钻孔档案": borehole.get("id"),
        "所属项目": borehole.get("所属项目"),
        "钻孔编号": borehole.get("钻孔编号"),
        "items": items,
        "total": total,
        "page": max(1, page),
        "size": page_size,
        "已选回次": selection_view(session),
        "过程中补交": late_items,
        "receipt": session.get("receipt"),
    }


def _normalize_selection_payload(borehole: dict[str, Any], payload: dict[str, Any]) -> list[dict[str, Any]]:
    logs = logs_for(borehole)
    by_id = {int(log.get("id")): log for log in logs}
    by_round: dict[int, list[dict[str, Any]]] = {}
    for log in logs:
        try:
            by_round.setdefault(parse_round(log.get(ROUND_FIELD)), []).append(log)
        except DomainError:
            continue
    wanted: list[dict[str, Any]] = []
    for raw_id in payload.get("日志id") or payload.get("log_ids") or []:
        log = by_id.get(int(raw_id))
        if log is None:
            raise DomainError(f"日志 {raw_id} 不属于钻孔 {borehole.get('钻孔编号')}")
        wanted.append(log)
    round_values = payload.get("回次") or payload.get("rounds") or []
    if isinstance(round_values, (str, int)):
        round_values = [round_values]
    for raw_round in round_values:
        round_no = parse_round(raw_round)
        candidates = by_round.get(round_no, [])
        if not candidates:
            raise DomainError(f"钻孔 {borehole.get('钻孔编号')} 没有回次 {round_no}")
        if len(candidates) > 1:
            raise DomainError(f"回次 {round_no} 在本孔存在多条日志，请用日志id指定")
        wanted.append(candidates[0])
    unique: list[dict[str, Any]] = []
    seen: set[int] = set()
    for log in wanted:
        log_id = int(log.get("id"))
        if log_id in seen:
            continue
        if log.get("status") != LOG_SUBMITTED:
            raise DomainError(
                f"回次 {_round_text(log)} 当前状态为 {log.get('status')}，只有已提交的回次才能选入审阅清单"
            )
        seen.add(log_id)
        unique.append(log)
    return unique


def select_session(
    borehole: dict[str, Any],
    session: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    if session.get("status") == REVIEW_CONFIRMED:
        raise DomainError("审阅回执已确认，不能再修改勾选范围")
    selected = _normalize_selection_payload(borehole, payload)
    mode = str(payload.get("mode") or "add").strip()
    existing = {int(item.get("日志id")): item for item in session.get("selections", [])}
    if mode == "replace":
        existing = {}
    for log in selected:
        log_id = int(log.get("id"))
        if mode == "remove":
            existing.pop(log_id, None)
            continue
        existing[log_id] = {"日志id": log_id, "回次": _round_text(log)}
    session["selections"] = sorted(
        existing.values(),
        key=lambda item: (parse_round(item.get("回次")), int(item.get("日志id"))),
    )
    session["updated_at"] = now_iso()
    return session_view(borehole, session)


def selection_view(session: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"日志id": int(item.get("日志id")), "回次": str(item.get("回次"))}
        for item in sorted(
            session.get("selections", []),
            key=lambda entry: (parse_round(entry.get("回次")), int(entry.get("日志id"))),
        )
    ]


def confirm_session(
    borehole: dict[str, Any],
    session: dict[str, Any],
    payload: dict[str, Any] | None = None,
    *,
    request_id: str | None = None,
) -> dict[str, Any]:
    """确认审阅清单，只有实际勾选的回次进入回执覆盖范围。"""
    payload = payload or {}
    if session.get("status") == REVIEW_CONFIRMED and session.get("receipt"):
        receipt = session["receipt"]
        if request_id in (None, "") or str(request_id) == str(receipt.get("回执编号")):
            return receipt
        raise DomainError("审阅会话已经确认，不能重复生成回执")
    if payload.get("日志id") or payload.get("回次") or payload.get("log_ids") or payload.get("rounds"):
        select_session(borehole, session, {**payload, "mode": "replace"})
    selections = selection_view(session)
    if not selections:
        raise DomainError("审阅清单还没有勾选任何回次，回执不能凭空确认")
    selected_ids = [int(item["日志id"]) for item in selections]
    logs = {int(log.get("id")): log for log in logs_for(borehole)}
    baseline = {int(value) for value in session.get("baseline_log_ids", [])}
    late = {int(value) for value in session.get("late_ids", [])}
    covered: list[dict[str, Any]] = []
    for log_id in selected_ids:
        log = logs.get(log_id)
        if log is None or log.get("status") != LOG_SUBMITTED:
            raise DomainError(f"日志 {log_id} 已不处于待审阅状态，回执不能覆盖")
        covered.append(log)
    sequence = next_sequence()
    receipt_no = f"RV-{sequence:06d}"
    covered_baseline = [_log_brief(log) for log in covered if int(log.get("id")) in baseline]
    covered_late = [_log_brief(log) for log in covered if int(log.get("id")) in late]
    excluded_late = [
        _log_brief(log) for log in _session_late_logs(borehole, session)
        if int(log.get("id")) not in {int(value) for value in selected_ids}
    ]
    intervals = normalize_log_depth(logs.values())
    covered_ranges = [
        intervals.get(int(log.get("id")))
        for log in covered
        if intervals.get(int(log.get("id")))
    ]
    max_depth = max((end for _, end in covered_ranges), default=None)
    receipt = {
        "回执编号": receipt_no,
        "回执序号": sequence,
        "类型": "审阅回执",
        "审阅会话": session.get("id"),
        "钻孔档案": borehole.get("id"),
        "所属项目": borehole.get("所属项目"),
        "钻孔编号": borehole.get("钻孔编号"),
        "覆盖日志": [int(log.get("id")) for log in covered],
        "覆盖回次": [_round_text(log) for log in covered],
        "当时已有": covered_baseline,
        "过程中补交": covered_late,
        "未纳入补交": excluded_late,
        "补交回次": [
            _log_brief(log) for log in _session_late_logs(borehole, session)
        ],
        "累计进尺": _number(max_depth) if max_depth is not None else None,
        "确认时间": now_iso(),
    }
    for log in covered:
        log["status"] = LOG_REVIEWED
        log["pending"] = False
        log["abnormal"] = False
        log["审阅回执"] = receipt_no
        log["审阅时间"] = receipt["确认时间"]
        log["审阅会话"] = session.get("id")
    session["status"] = REVIEW_CONFIRMED
    session["confirmed_at"] = receipt["确认时间"]
    session["receipt"] = receipt
    session["updated_at"] = receipt["确认时间"]
    recheck_open_applications(borehole)
    return receipt


# ---------------------------------------------------------------------------
# 终孔申请：受理即落库，可凭 request_id 重投取回结果；核验始终读取当前事务快照
# ---------------------------------------------------------------------------


def _applications_for(borehole: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        row for row in store.rows(FINAL_HOLE_MODULE)
        if str(row.get(BOREHOLE_FIELD)) == str(borehole.get("id"))
    ]


def find_application(borehole: dict[str, Any], request_id: str | None) -> dict[str, Any] | None:
    return _find_application(borehole, request_id)


def _find_application(borehole: dict[str, Any], request_id: str | None) -> dict[str, Any] | None:
    for application in _applications_for(borehole):
        if request_id not in (None, "") and str(application.get("request_id")) == str(request_id):
            return application
    return None


def _latest_open_application(borehole: dict[str, Any]) -> dict[str, Any] | None:
    application = None
    for row in _applications_for(borehole):
        if row.get("status") in (APPLICATION_PENDING, APPLICATION_PROCESSING):
            application = row
    return application


def _accepted_watermark(borehole: dict[str, Any]) -> int:
    return max(
        (int(log.get("受理序号") or 0) for log in logs_for(borehole)),
        default=0,
    )


def _activate_application(borehole: dict[str, Any], application: dict[str, Any]) -> None:
    application["status"] = APPLICATION_ACTIVE
    application["activated_seq"] = next_sequence()
    application["activated_at"] = now_iso()
    application["result"] = {
        "ok": True,
        "message": "终孔申请已核验通过，钻孔档案已进入已终孔",
    }
    borehole["status"] = "已终孔"
    borehole["pending"] = False
    borehole["终孔申请"] = application.get("request_id")
    borehole["终孔时间"] = application["activated_at"]


def apply_final_hole(
    borehole: dict[str, Any],
    *,
    request_id: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """提交/重投终孔申请。

    返回 ``(application, replayed)``。同一 request_id 重投直接取回已落库的受理
    结果；没有 request_id 时优先复用同孔尚未结案的申请，保证重复点击也幂等。
    """
    existing = _find_application(borehole, request_id)
    if existing is None and request_id in (None, ""):
        existing = _latest_open_application(borehole)
    if existing is not None:
        if existing.get("status") == APPLICATION_PENDING:
            state = pending_state(borehole)
            existing["pending_rounds"] = state["pending_rounds"]
            existing["missing_segments"] = state["missing_segments"]
            existing["receipt_snapshot"] = state["receipts"]
            existing["updated_seq"] = next_sequence()
            existing["updated_at"] = now_iso()
            if state["ready"]:
                _activate_application(borehole, existing)
            else:
                existing["result"] = {
                    "ok": False,
                    "message": (
                        f"终孔申请仍待补审：{len(state['pending_rounds'])} 个未审阅回次"
                        f"、{len(state['missing_segments'])} 段缺段"
                    ),
                }
        return existing, True

    if borehole.get("status") in ("已终孔", "已封孔"):
        raise DomainError(f"钻孔 {borehole.get('钻孔编号')} 已经是{borehole.get('status')}状态")

    state = pending_state(borehole)
    sequence = next_sequence()
    application = {
        "id": _next_id(FINAL_HOLE_MODULE),
        "request_id": request_id or new_request_id(),
        BOREHOLE_FIELD: borehole.get("id"),
        "所属项目": borehole.get("所属项目"),
        "钻孔编号": borehole.get("钻孔编号"),
        "status": APPLICATION_PENDING,
        "apply_seq": sequence,
        "watermark_seq": _accepted_watermark(borehole),
        "applied_at": now_iso(),
        "updated_seq": sequence,
        "pending_rounds": state["pending_rounds"],
        "missing_segments": state["missing_segments"],
        "receipt_snapshot": state["receipts"],
        "late_after_apply": [],
        "stale": False,
        "stale_reason": None,
        "result": None,
    }
    if state["ready"]:
        _activate_application(borehole, application)
    else:
        reasons = []
        if state["pending_rounds"]:
            reasons.append(f"仍有 {len(state['pending_rounds'])} 个未审阅回次待补审")
        if state["missing_segments"]:
            gaps = "、".join(
                f"{_number(seg['起'])}~{_number(seg['止'])} 米"
                for seg in state["missing_segments"]
            )
            reasons.append(f"孔深范围内存在缺段 {gaps}")
        application["result"] = {
            "ok": False,
            "message": (
                "终孔申请已受理，" + "，".join(reasons)
                + "；钻孔档案暂不能进入已终孔"
            ),
        }
    store.rows(FINAL_HOLE_MODULE).append(application)
    return application, False


def final_hole_result(borehole: dict[str, Any], application: dict[str, Any]) -> dict[str, Any]:
    """把终孔申请转换成动作接口可直接返回的结构。"""
    state = pending_state(borehole)
    payload = application_view(application)
    payload.update({
        "ok": application.get("status") == APPLICATION_ACTIVE,
        "message": (application.get("result") or {}).get("message")
        or ("终孔申请已受理，等待补审" if application.get("status") != APPLICATION_ACTIVE
            else "终孔申请已核验通过"),
        "pending_rounds": state["pending_rounds"],
        "missing_segments": state["missing_segments"],
        "actual_rounds": state["actual_rounds"],
        "receipt_snapshot": state["receipts"],
        "ready": state["ready"],
        "钻孔状态": borehole.get("status"),
    })
    return payload


def review_single_log(borehole: dict[str, Any], log: dict[str, Any]) -> dict[str, Any]:
    """单条“审阅通过”也生成一份独立回执，保证终孔核验能追溯到覆盖来源。"""
    sequence = next_sequence()
    receipt_no = f"RV-{sequence:06d}"
    receipt = {
        "回执编号": receipt_no,
        "回执序号": sequence,
        "类型": "审阅回执",
        "审阅会话": None,
        "钻孔档案": borehole.get("id"),
        "所属项目": borehole.get("所属项目"),
        "钻孔编号": borehole.get("钻孔编号"),
        "覆盖日志": [int(log.get("id"))],
        "覆盖回次": [_round_text(log)],
        "当时已有": [_log_brief(log)],
        "过程中补交": [],
        "未纳入补交": [],
        "补交回次": [],
        "累计进尺": _number(parse_depth(log.get(DEPTH_FIELD))[1])
        if parse_depth(log.get(DEPTH_FIELD)) else None,
        "确认时间": now_iso(),
    }
    log["status"] = LOG_REVIEWED
    log["pending"] = False
    log["abnormal"] = False
    log["审阅回执"] = receipt_no
    log["审阅时间"] = receipt["确认时间"]
    log["审阅会话"] = None
    recheck_open_applications(borehole)
    return receipt
