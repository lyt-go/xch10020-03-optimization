"""钻探日志领域服务：按项目孔号定位回次，提交日志时给出受理回执。

与通用模块的差别集中在三处：

* 日志必须关联到唯一的钻孔档案（所属项目 + 钻孔编号），不能只凭孔号猜测；
* ``钻进回次`` 按整数精确匹配，筛选回次 1 不会命中回次 10；
* 提交日志会生成受理回执和受理序号，迟到的补交会通知同孔上打开的审阅会话。
"""
from __future__ import annotations

from typing import Any

from app.services import drilling_review as review
from app.services.base import BaseModuleService
from app.store import store


class DrillingLogService(BaseModuleService):
    MODULE = "drilling_log"
    ENTITY = "钻探记录"
    OPERATION_TERM = "提交日志"
    ACTION_HOLD = None
    LIST_FIELDS = ["所属项目", "钻孔编号", "钻进回次", "进尺深度", "岩芯采取率", "钻进异常", "记录人", "记录时间", "备注说明"]
    EXTRA_FIELDS = ["钻孔档案", "受理序号", "受理时间", "受理回执", "审阅回执", "审阅会话"]
    REQUIRED_FIELDS = ["钻孔编号", "钻进回次", "进尺深度"]
    STATUS_ORDER = ["待填写", "已填写", "已审阅", "需补充"]
    ACTION_RULES = {"提交日志": "已填写", "审阅通过": "已审阅", "退回补充": "需补充"}
    NEGATIVE_ACTIONS = []

    # ---------- 查询 ----------

    def matches_filter(self, row: dict[str, Any], field: str, expected: str) -> bool:
        if field == "钻进回次":
            try:
                return review.parse_round(row.get(field)) == review.parse_round(expected)
            except review.DomainError:
                return False
        if field in ("所属项目", "钻孔编号"):
            return review.norm(row.get(field)) == review.norm(expected)
        return super().matches_filter(row, field, expected)

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(self.MODULE))
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [row for row in rows if self.matches_filter(row, field, expected)]
        if keyword and self.LIST_FIELDS:
            needle = keyword.casefold()
            rows = [
                row for row in rows
                if any(needle in str(row.get(field, "")).casefold() for field in self.LIST_FIELDS)
            ]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        rows.sort(key=review._round_sort_key)
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    # ---------- 登记与提交 ----------

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        try:
            borehole = review.resolve_borehole(
                values.get("所属项目"), values.get("钻孔编号"), values.get("钻孔档案"),
                required=True)
            self._ensure_loggable(borehole)
            round_no = review.parse_round(values.get("钻进回次"))
        except review.DomainError as error:
            return None, [str(error)]
        if any(
            review.parse_round(row.get("钻进回次")) == round_no
            for row in review.logs_for(borehole)
        ):
            return None, [
                f"钻孔 {borehole.get('钻孔编号')} 已存在回次 {round_no} 的日志"
            ]

        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({
            field: values.get(field)
            for field in [*self.LIST_FIELDS, *self.EXTRA_FIELDS]
            if values.get(field) is not None
        })
        entry.update(review.borehole_identity(borehole))
        entry["钻进回次"] = str(round_no)
        entry["受理序号"] = None
        entry["status"] = review.LOG_DRAFT
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)

        requested = str(values.get("status") or values.get("状态") or "").strip()
        if requested == review.LOG_SUBMITTED or values.get("submit") is True:
            self._submit(entry)
        return entry, []

    def _run_action(
        self,
        entry_id: int,
        action: str,
        *,
        request_id: str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档", {}
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围", {}
        if action == "提交日志":
            if entry.get("status") == review.LOG_REVIEWED and entry.get("审阅回执"):
                return None, "该回次已由有效回执覆盖，无需重复提交", {}
            borehole = self._borehole_of(entry)
            if borehole is not None:
                try:
                    self._ensure_loggable(borehole)
                except review.DomainError as error:
                    return None, str(error), {}
            receipt = self._submit(entry)
            return entry, f"{self.ENTITY}已提交，受理回执 {receipt['回执编号']}", {
                "receipt": receipt,
                "request_id": receipt["回执编号"],
                "outcome": "已受理",
            }
        if action == "审阅通过":
            if entry.get("status") != review.LOG_SUBMITTED:
                return None, "只有已提交且待审阅的回次才能审阅通过", {}
            borehole = self._borehole_of(entry)
            if borehole is None:
                return None, "该日志关联的钻孔档案不存在，无法生成审阅回执", {}
            receipt = review.review_single_log(borehole, entry)
            return entry, f"{self.ENTITY}已审阅，审阅回执 {receipt['回执编号']}", {
                "receipt": receipt,
                "request_id": receipt["回执编号"],
                "outcome": "已审阅",
            }
        if action == "退回补充":
            entry["status"] = review.LOG_SUPPLEMENT
            entry["pending"] = True
            entry["abnormal"] = True
            entry["审阅回执"] = None
            return entry, f"{self.ENTITY}已退回补充，原审阅回执失效", {}
        return super()._run_action(entry_id, action, request_id=request_id, values=values)

    def _submit(self, entry: dict[str, Any]) -> dict[str, Any]:
        sequence = review.next_sequence()
        receipt = {
            "回执编号": f"LS-{sequence:06d}",
            "回执序号": sequence,
            "类型": "受理回执",
            "日志id": int(entry.get("id")),
            "钻孔档案": entry.get(review.BOREHOLE_FIELD),
            "所属项目": entry.get("所属项目"),
            "钻孔编号": entry.get("钻孔编号"),
            "钻进回次": entry.get(review.ROUND_FIELD),
            "进尺深度": entry.get(review.DEPTH_FIELD),
            "受理时间": review.now_iso(),
        }
        entry["status"] = review.LOG_SUBMITTED
        entry["pending"] = True
        entry["abnormal"] = False
        entry["受理序号"] = sequence
        entry["受理时间"] = receipt["受理时间"]
        entry["受理回执"] = receipt
        entry["审阅回执"] = None
        borehole = self._borehole_of(entry)
        if borehole is not None:
            review.note_late_submission(entry, borehole)
        return receipt

    def _borehole_of(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        linked = entry.get(review.BOREHOLE_FIELD)
        if linked not in (None, ""):
            for row in store.rows("borehole_record"):
                if str(row.get("id")) == str(linked):
                    return row
        try:
            return review.resolve_borehole(entry.get("所属项目"), entry.get("钻孔编号"))
        except review.DomainError:
            return None

    def _ensure_loggable(self, borehole: dict[str, Any]) -> None:
        if borehole.get("status") in ("已终孔", "已封孔"):
            raise review.DomainError(
                f"钻孔 {borehole.get('钻孔编号')} 已终孔，不能再受理新的钻进回次"
            )

    # ---------- 待审阅清单 ----------

    def review_queue(
        self,
        *,
        project: str | None = None,
        number: str | None = None,
        borehole_id: int | None = None,
        round_no: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], int]:
        borehole = review.resolve_borehole(project, number, borehole_id, required=True)
        rows = review.logs_for(borehole)
        if round_no not in (None, ""):
            wanted = review.parse_round(round_no)
            rows = [row for row in rows if review.parse_round(row.get("钻进回次")) == wanted]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        rows.sort(key=review._round_sort_key)
        total = len(rows)
        start = (page - 1) * size
        return borehole, rows[start:start + size], total

    def pending_review(self, borehole: dict[str, Any]) -> dict[str, Any]:
        state = review.pending_state(borehole)
        state["待审回次"] = [
            {"回次": item["回次"], "进尺深度": item["进尺深度"], "日志id": item["日志id"]}
            for item in state["pending_rounds"]
        ]
        return state

    # ---------- 审阅会话 ----------

    def _session_bundle(self, session_id: int) -> tuple[dict[str, Any], dict[str, Any]]:
        session = next(
            (row for row in store.rows(review.REVIEW_MODULE)
             if str(row.get("id")) == str(session_id)),
            None,
        )
        if session is None:
            raise review.DomainError(f"审阅会话 {session_id} 不存在")
        borehole = review.resolve_borehole(None, None, session.get(review.BOREHOLE_FIELD))
        if borehole is None:
            raise review.DomainError(f"审阅会话 {session_id} 关联的钻孔已不存在")
        return borehole, session

    def start_review(
        self,
        *,
        project: str | None = None,
        number: str | None = None,
        borehole_id: int | None = None,
        size: int = 1,
    ) -> dict[str, Any]:
        with store.edit(review.REVIEW_MODULE, "drilling_log", "borehole_record", review.META_MODULE):
            borehole = review.resolve_borehole(project, number, borehole_id, required=True)
            session = review.open_session(borehole, page_size=size)
            return review.session_view(borehole, session)

    def review_session(
        self,
        session_id: int,
        *,
        page: int = 1,
        size: int | None = None,
        include_late: bool = False,
    ) -> dict[str, Any]:
        with store.edit(review.REVIEW_MODULE, "drilling_log", "borehole_record"):
            borehole, session = self._session_bundle(session_id)
            return review.session_view(
                borehole, session, page=page, size=size, include_late=include_late)

    def select_review(
        self,
        session_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        with store.edit(review.REVIEW_MODULE, "drilling_log", "borehole_record", review.META_MODULE):
            borehole, session = self._session_bundle(session_id)
            return review.select_session(borehole, session, payload)

    def confirm_review(
        self,
        session_id: int,
        payload: dict[str, Any] | None = None,
        *,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        with store.edit(
            review.REVIEW_MODULE, "drilling_log",
            "borehole_record", review.FINAL_HOLE_MODULE, review.META_MODULE,
        ):
            borehole, session = self._session_bundle(session_id)
            return review.confirm_session(
                borehole, session, payload, request_id=request_id)
