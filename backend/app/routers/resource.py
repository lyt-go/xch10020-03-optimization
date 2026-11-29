"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for
from app.services import drilling_review as review
from app.services.drilling_log import DrillingLogService

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


def build_action_result(
    entry: dict[str, Any] | None,
    message: str,
    extra: dict[str, Any] | None = None,
) -> ActionResult:
    payload = dict(extra or {})
    return ActionResult(ok=entry is not None, message=message, entry=entry, **payload)


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/drilling_log/review-queue")
def drilling_review_queue(
    request: Request,
    project: str | None = Query(default=None),
    number: str | None = Query(default=None),
    borehole_id: int | None = Query(default=None),
    round_no: str | None = Query(default=None, alias="round"),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> dict[str, Any]:
    service = service_for("drilling_log")
    assert isinstance(service, DrillingLogService)
    try:
        borehole, rows, total = service.review_queue(
            project=project, number=number, borehole_id=borehole_id,
            round_no=round_no, status=status, page=page, size=size,
        )
    except review.DomainError as error:
        raise HTTPException(status_code=422, detail=str(error))
    return {
        "钻孔档案": borehole.get("id"),
        "所属项目": borehole.get("所属项目"),
        "钻孔编号": borehole.get("钻孔编号"),
        "钻孔状态": borehole.get("status"),
        "items": rows,
        "total": total,
        "page": page,
        "size": size,
        "pending": service.pending_review(borehole),
    }


@router.get("/drilling_log/review-queue/selected")
def drilling_review_selected(
    project: str | None = Query(default=None),
    number: str | None = Query(default=None),
    borehole_id: int | None = Query(default=None),
    rounds: list[str] = Query(default=[]),
) -> dict[str, Any]:
    """按已选回次回查：分页浏览后仍能取回当时勾选的回次。"""
    service = service_for("drilling_log")
    assert isinstance(service, DrillingLogService)
    try:
        borehole = review.resolve_borehole(project, number, borehole_id)
        if borehole is None:
            raise review.DomainError("请指定所属项目和钻孔编号")
        wanted = [review.parse_round(value) for value in rounds]
        logs = [
            log for log in review.logs_for(borehole)
            if review.parse_round(log.get("钻进回次")) in wanted
        ]
    except review.DomainError as error:
        raise HTTPException(status_code=422, detail=str(error))
    return {
        "钻孔档案": borehole.get("id"),
        "所属项目": borehole.get("所属项目"),
        "钻孔编号": borehole.get("钻孔编号"),
        "items": sorted(logs, key=review._round_sort_key),
        "回次": [str(value) for value in sorted(wanted)],
    }


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if entry is None:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    extra: dict[str, Any] = {}
    if payload.request_id:
        extra["request_id"] = payload.request_id
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry, **extra)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message, extra = service.run_action(
        entry_id, payload.action.strip(),
        request_id=payload.request_id, values=payload.values,
    )
    return build_action_result(entry, message, extra)


# ---------------------------------------------------------------------------
# 钻探日志审阅清单：按孔定位、分页勾选、确认回执
# ---------------------------------------------------------------------------


@router.post("/drilling_log/review-sessions", response_model=dict)
def start_review_session(
    project: str | None = Query(default=None),
    number: str | None = Query(default=None),
    borehole_id: int | None = Query(default=None),
    size: int = Query(default=1, ge=1, le=200),
) -> dict[str, Any]:
    service = service_for("drilling_log")
    assert isinstance(service, DrillingLogService)
    try:
        return service.start_review(project=project, number=number, borehole_id=borehole_id, size=size)
    except review.DomainError as error:
        raise HTTPException(status_code=422, detail=str(error))


@router.get("/drilling_log/review-sessions/{session_id}", response_model=dict)
def get_review_session(
    session_id: int,
    page: int = Query(default=1, ge=1),
    size: int | None = Query(default=None, ge=1, le=200),
    include_late: bool = Query(default=False),
) -> dict[str, Any]:
    service = service_for("drilling_log")
    assert isinstance(service, DrillingLogService)
    try:
        return service.review_session(session_id, page=page, size=size, include_late=include_late)
    except review.DomainError as error:
        raise HTTPException(status_code=404, detail=str(error))


@router.post("/drilling_log/review-sessions/{session_id}/selections", response_model=dict)
def select_review_rounds(session_id: int, payload: EntryPayload) -> dict[str, Any]:
    service = service_for("drilling_log")
    assert isinstance(service, DrillingLogService)
    try:
        return service.select_review(session_id, payload.values)
    except review.DomainError as error:
        raise HTTPException(status_code=422, detail=str(error))


@router.post("/drilling_log/review-sessions/{session_id}/confirm", response_model=ActionResult)
def confirm_review_session(session_id: int, payload: ActionPayload) -> ActionResult:
    service = service_for("drilling_log")
    assert isinstance(service, DrillingLogService)
    try:
        receipt = service.confirm_review(
            session_id, payload.values, request_id=payload.request_id)
    except review.DomainError as error:
        return ActionResult(ok=False, message=str(error))
    return ActionResult(
        ok=True,
        message=f"审阅回执 {receipt['回执编号']} 已确认，覆盖回次 {'、'.join(receipt['覆盖回次'])}",
        request_id=receipt["回执编号"],
        outcome="已确认",
        receipt=receipt,
    )
