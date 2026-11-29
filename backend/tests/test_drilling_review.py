"""回归测试：钻探日志按孔定位、审阅回执范围、迟到补交与终孔核验。

不依赖 pytest/httpx，用标准库直接调用领域服务，便于在没有额外依赖的
环境里运行：``cd backend && .venv/bin/python tests/test_drilling_review.py``。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
_DB = Path(tempfile.mkdtemp()) / "review.sqlite3"
os.environ["WORKBENCH_DB"] = str(_DB)

from app.services import drilling_review as review  # noqa: E402
from app.services.drilling_log import DrillingLogService  # noqa: E402
from app.services.borehole_record import BoreholeRecordService  # noqa: E402
from app.store import store  # noqa: E402

logs = DrillingLogService()
holes = BoreholeRecordService()


def reset():
    with store.edit("drilling_log", "borehole_record", review.REVIEW_MODULE,
                    review.FINAL_HOLE_MODULE, review.META_MODULE):
        for module in ("drilling_log", "borehole_record", review.REVIEW_MODULE,
                       review.FINAL_HOLE_MODULE, review.META_MODULE):
            store.rows(module).clear()


def make_hole(number: str, project: str, depth: str = "5", start: bool = True) -> dict:
    entry, missing = holes.create_entry({
        "钻孔编号": number, "所属项目": project, "钻孔深度": depth})
    assert entry is not None, missing
    if start:
        entry, message, _ = holes.run_action(entry["id"], "开始钻进")
        assert entry is not None, message
    return entry


def submit_log(project: str, number: str, round_no: str, depth: str) -> dict:
    entry, missing = logs.create_entry({
        "所属项目": project, "钻孔编号": number,
        "钻进回次": round_no, "进尺深度": depth, "status": "已填写"})
    assert entry is not None, missing
    assert entry["status"] == review.LOG_SUBMITTED
    return entry


def _reload(session: dict) -> dict:
    """事务外拿到的是快照副本，实际操作前按 id 重新读取当前记录。"""
    return next(row for row in store.rows(review.REVIEW_MODULE)
                if row["id"] == session["id"])


def select(session: dict, rounds: list[str]) -> dict:
    with store.edit(review.REVIEW_MODULE, review.META_MODULE):
        current = _reload(session)
        borehole = review.resolve_borehole(current["所属项目"], current["钻孔编号"])
        return review.select_session(borehole, current, {"回次": rounds, "mode": "add"})


def confirm(session: dict) -> dict:
    with store.edit(review.REVIEW_MODULE, "drilling_log", "borehole_record",
                    review.FINAL_HOLE_MODULE, review.META_MODULE):
        current = _reload(session)
        borehole = review.resolve_borehole(current["所属项目"], current["钻孔编号"])
        return review.confirm_session(borehole, current)


def open_session(project: str, number: str, size: int = 1) -> dict:
    borehole = review.resolve_borehole(project, number, required=True)
    with store.edit(review.REVIEW_MODULE, review.META_MODULE):
        return review.open_session(borehole, page_size=size)


def test_project_scoping_and_round_exactness():
    reset()
    alpha = make_hole("ZK-3", "项目甲")
    beta = make_hole("ZK-3", "项目乙", depth="3")
    submit_log("项目甲", "ZK-3", "1", "0-1")
    submit_log("项目甲", "ZK-3", "2", "1-2")
    submit_log("项目甲", "ZK-3", "10", "2-3")
    submit_log("项目乙", "ZK-3", "1", "0-1")

    rows, total = logs.list_entries(filters={"所属项目": "项目甲", "钻孔编号": "ZK-3",
                                              "钻进回次": "1"})
    assert total == 1 and rows[0]["所属项目"] == "项目甲", rows
    rows, total = logs.list_entries(filters={"所属项目": "项目甲", "钻孔编号": "ZK-3",
                                              "钻进回次": "10"})
    assert total == 1 and rows[0]["钻进回次"] == "10", rows

    # 只给孔号时提示歧义，而不是把两个项目混在一起
    try:
        review.resolve_borehole(None, "ZK-3")
    except review.DomainError as error:
        assert "多个项目" in str(error)
    else:
        raise AssertionError("跨项目重号应当报歧义")
    assert review.resolve_borehole("项目乙", "ZK-3")["id"] == beta["id"]
    assert review.resolve_borehole("项目甲", "ZK-3")["id"] == alpha["id"]


def test_receipt_only_covers_confirmed_selection():
    reset()
    hole = make_hole("ZK-3", "项目甲", depth="5")
    submit_log("项目甲", "ZK-3", "1", "0-1")
    submit_log("项目甲", "ZK-3", "2", "1-2")
    session = open_session("项目甲", "ZK-3", size=1)

    select(session, ["1"])
    select(session, ["2"])
    # 迟到补交 3 已在会话打开后受理
    late = submit_log("项目甲", "ZK-3", "3", "2-3")
    with store.edit(review.REVIEW_MODULE):
        view = review.session_view(
            review.resolve_borehole("项目甲", "ZK-3"), _reload(session), page=1)
    assert [item["回次"] for item in view["items"]] == ["1"]
    assert [item["回次"] for item in view["过程中补交"]] == ["3"]

    receipt = confirm(session)
    assert receipt["覆盖回次"] == ["1", "2"], receipt
    assert [item["回次"] for item in receipt["当时已有"]] == ["1", "2"]
    assert receipt["过程中补交"] == []
    assert [item["回次"] for item in receipt["补交回次"]] == ["3"]
    assert [item["回次"] for item in receipt["未纳入补交"]] == ["3"]
    assert late["status"] == review.LOG_SUBMITTED


def test_final_hole_keeps_unreviewed_rounds_and_gaps():
    reset()
    hole = make_hole("ZK-3", "项目甲", depth="5")
    submit_log("项目甲", "ZK-3", "1", "0-1")
    submit_log("项目甲", "ZK-3", "2", "1-2")
    session = open_session("项目甲", "ZK-3")
    select(session, ["1", "2"])
    confirm(session)

    entry, message, extra = holes.run_action(hole["id"], "确认终孔", request_id="REQ-1")
    assert entry is not None and extra["outcome"] == "待补审", message
    assert extra["request_id"] == "REQ-1"
    assert extra["missing_segments"] == [{"起": 2, "止": 5}], extra
    assert hole["status"] == "钻进中"

    # 补交 3 已受理但未审：终孔不能凭补交前的回执生效
    submit_log("项目甲", "ZK-3", "3", "2-3")
    _, message, extra = holes.run_action(hole["id"], "确认终孔", request_id="REQ-1")
    assert extra["outcome"] == "待补审", message
    assert [item["回次"] for item in extra["pending_rounds"]] == ["3"], extra
    assert hole["status"] == "钻进中"

    # 中断后重投原申请取回同一受理结果
    _, _, replay = holes.run_action(hole["id"], "确认终孔", request_id="REQ-1")
    assert replay["request_id"] == "REQ-1"
    assert [item["回次"] for item in replay["pending_rounds"]] == ["3"]

    # 补齐 3、4 后仍需显式由孔档重投核验
    session2 = open_session("项目甲", "ZK-3")
    select(session2, ["3"])
    confirm(session2)
    submit_log("项目甲", "ZK-3", "4", "3-5")
    session3 = open_session("项目甲", "ZK-3")
    select(session3, ["4"])
    confirm(session3)
    assert hole["status"] == "钻进中"

    entry, message, extra = holes.run_action(hole["id"], "确认终孔", request_id="REQ-1")
    assert entry is not None and extra["outcome"] == "已终孔", message
    assert extra["pending_rounds"] == [] and extra["missing_segments"] == []
    hole = store.find("borehole_record", hole["id"])
    assert hole["status"] == "已终孔"

    # 已生效申请重投取回原结果
    entry, _, replay = holes.run_action(hole["id"], "确认终孔", request_id="REQ-1")
    assert entry is not None and replay["outcome"] == "已终孔"


def test_revoked_receipt_cannot_unlock_final_hole():
    reset()
    hole = make_hole("ZK-3", "项目甲", depth="2")
    submit_log("项目甲", "ZK-3", "1", "0-2")
    session = open_session("项目甲", "ZK-3")
    select(session, ["1"])
    receipt = confirm(session)
    assert receipt["覆盖回次"] == ["1"]

    # 日志被退回补充后，原回执失效，终孔必须重新看到未审
    _, message, extra = logs.run_action(
        int(receipt["覆盖日志"][0]), "退回补充")
    assert extra == {} and "退回补充" in message
    state = review.pending_state(hole)
    assert state["pending_rounds"], state
    assert not state["ready"]

    _, _, blocked = holes.run_action(hole["id"], "确认终孔", request_id="REQ-9")
    assert blocked["outcome"] == "待补审"
    assert [item["回次"] for item in blocked["pending_rounds"]] == ["1"]
    assert hole["status"] == "钻进中"


def test_seal_requires_no_pending():
    reset()
    hole = make_hole("ZK-3", "项目甲", depth="1")
    submit_log("项目甲", "ZK-3", "1", "0-1")
    session = open_session("项目甲", "ZK-3")
    select(session, ["1"])
    confirm(session)
    holes.run_action(hole["id"], "确认终孔")
    entry, message, _ = holes.run_action(hole["id"], "执行封孔")
    assert entry is not None, message
    assert store.find("borehole_record", hole["id"])["status"] == "已封孔"

    reset()
    locked = make_hole("ZK-4", "项目甲", depth="3")
    submit_log("项目甲", "ZK-4", "1", "0-1")
    _, message, _ = holes.run_action(locked["id"], "执行封孔")
    assert "只有已终孔" in message


def main():
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)} tests passed")


if __name__ == "__main__":
    main()
