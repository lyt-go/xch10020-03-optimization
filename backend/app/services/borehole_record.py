"""钻孔记录领域服务：钻孔档案的终孔核验由钻探日志的审阅回执驱动。"""
from __future__ import annotations

from typing import Any

from app.services import drilling_review as review
from app.services.base import BaseModuleService
from app.store import store


class BoreholeRecordService(BaseModuleService):
    MODULE = "borehole_record"
    ENTITY = "钻孔档案"
    OPERATION_TERM = "开始钻进"
    ACTION_HOLD = None
    LIST_FIELDS = ["钻孔编号", "所属项目", "钻孔深度", "孔口标高", "地下水水位", "钻探日期", "钻机型号", "备注说明"]
    EXTRA_FIELDS = ["终孔申请", "终孔时间"]
    REQUIRED_FIELDS = ["钻孔编号", "所属项目", "钻孔深度"]
    STATUS_ORDER = ["待开孔", "钻进中", "已终孔", "已封孔"]
    ACTION_RULES = {"开始钻进": "钻进中", "确认终孔": "已终孔", "执行封孔": "已封孔"}
    NEGATIVE_ACTIONS = []

    def _run_action(
        self,
        entry_id: int,
        action: str,
        *,
        request_id: str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        if action == "确认终孔":
            return self._confirm_final_hole(entry_id, request_id=request_id)
        if action == "执行封孔":
            return self._seal(entry_id)
        return super()._run_action(entry_id, action, request_id=request_id, values=values)

    def _confirm_final_hole(
        self,
        entry_id: int,
        *,
        request_id: str | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        """确认终孔：在同一个写事务里对照有效回执与实际回次。

        未审回的编号和进尺保留在终孔申请的待处理项里，回执只按当前实际有效的
        审阅回执计算；迟到补交会推进申请序号，迫使申请重新核验。
        """
        with store.edit(self.MODULE, review.FINAL_HOLE_MODULE, "drilling_log", review.REVIEW_MODULE):
            borehole = store.find(self.MODULE, entry_id)
            if borehole is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档", {}
            if borehole.get("status") in ("已终孔", "已封孔"):
                # 已生效的终孔申请被原样重投时，取回当时的受理结果而不是报状态错。
                existing = review.find_application(borehole, request_id)
                if existing is not None and existing.get("status") == review.APPLICATION_ACTIVE:
                    result = review.final_hole_result(borehole, existing)
                    return borehole, result["message"], {
                        "request_id": existing.get("request_id"),
                        "outcome": "已终孔",
                        "review": result,
                        "pending_rounds": [],
                        "missing_segments": [],
                    }
                return None, f"钻孔 {borehole.get('钻孔编号')} 已经是{borehole.get('status')}状态", {}
            try:
                application, _replayed = review.apply_final_hole(
                    borehole, request_id=request_id)
            except review.DomainError as error:
                return None, str(error), {}
            result = review.final_hole_result(borehole, application)
            if application.get("status") == review.APPLICATION_ACTIVE:
                return borehole, result["message"], {
                    "request_id": application.get("request_id"),
                    "outcome": "已终孔",
                    "review": result,
                    "pending_rounds": [],
                    "missing_segments": [],
                }
            pending = result["pending_rounds"]
            segments = result["missing_segments"]
            parts = []
            if pending:
                detail = "、".join(
                    f"回次 {item['回次']}（{item['进尺深度']}，{item['原因']}）"
                    for item in pending
                )
                parts.append(f"未审回次 {detail}")
            if segments:
                gaps = "、".join(
                    f"{_fmt(seg['起'])}~{_fmt(seg['止'])} 米" for seg in segments
                )
                parts.append(f"缺段 {gaps}")
            message = (
                f"终孔申请已受理（{application.get('request_id')}），"
                + "；".join(parts)
                + " 保留待处理，钻孔档案仍为钻进中"
            )
            return borehole, message, {
                "request_id": application.get("request_id"),
                "outcome": "待补审",
                "review": result,
                "pending_rounds": pending,
                "missing_segments": segments,
            }

    def _seal(self, entry_id: int) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        with store.edit(self.MODULE, review.FINAL_HOLE_MODULE, "drilling_log", review.REVIEW_MODULE):
            borehole = store.find(self.MODULE, entry_id)
            if borehole is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档", {}
            if borehole.get("status") != "已终孔":
                return None, "只有已终孔的钻孔才能执行封孔", {}
            state = review.pending_state(borehole)
            if state["pending_rounds"] or state["missing_segments"]:
                return None, "仍有未核销的回次或缺段，不能封孔", {}
            borehole["status"] = "已封孔"
            borehole["pending"] = False
            return borehole, f"{self.ENTITY}已封孔", {}

    def review_check(self, entry_id: int) -> dict[str, Any] | None:
        """给前端回查：当前孔实际有哪些回次、哪些已被有效回执覆盖。"""
        borehole = store.find(self.MODULE, entry_id)
        if borehole is None:
            return None
        return review.pending_state(borehole)


def _fmt(value: Any) -> str:
    number = float(value)
    return str(int(number)) if number.is_integer() else str(round(number, 2))
