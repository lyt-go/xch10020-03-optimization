"""并发验证：终孔核验与迟到补交同时提交时，不能出现“按旧回执放行终孔”。"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
os.environ["WORKBENCH_DB"] = str(Path(tempfile.mkdtemp()) / "race.sqlite3")

from app.services import drilling_review as review  # noqa: E402
from app.services.drilling_log import DrillingLogService  # noqa: E402
from app.services.borehole_record import BoreholeRecordService  # noqa: E402
from app.store import store  # noqa: E402

logs = DrillingLogService()
holes = BoreholeRecordService()


def seed():
    with store.edit("drilling_log", "borehole_record", review.REVIEW_MODULE,
                    review.FINAL_HOLE_MODULE, review.META_MODULE):
        for module in ("drilling_log", "borehole_record", review.REVIEW_MODULE,
                       review.FINAL_HOLE_MODULE, review.META_MODULE):
            store.rows(module).clear()
    hole, _ = holes.create_entry({"钻孔编号": "ZK-1", "所属项目": "P", "钻孔深度": "3"})
    holes.run_action(hole["id"], "开始钻进")
    for round_no, depth in [("1", "0-1"), ("2", "1-2")]:
        logs.create_entry({"所属项目": "P", "钻孔编号": "ZK-1", "钻进回次": round_no,
                           "进尺深度": depth, "status": "已填写"})
    return store.find("borehole_record", hole["id"])


def review_two_rounds():
    borehole = review.resolve_borehole("P", "ZK-1")
    with store.edit(review.REVIEW_MODULE, "drilling_log", "borehole_record",
                    review.FINAL_HOLE_MODULE, review.META_MODULE):
        session = review.open_session(borehole)
        review.select_session(borehole, session, {"回次": ["1", "2"]})
        review.confirm_session(borehole, session)


def worker_apply(results, barrier):
    barrier.wait()
    try:
        _, message, extra = holes.run_action(
            store.find("borehole_record", results["hole_id"])["id"],
            "确认终孔", request_id="REQ-RACE")
        results["apply"] = (message, extra)
    except Exception as error:  # pragma: no cover
        results["apply"] = ("error", str(error))


def worker_late(results, barrier):
    barrier.wait()
    try:
        entry, message = logs.create_entry({
            "所属项目": "P", "钻孔编号": "ZK-1", "钻进回次": "3",
            "进尺深度": "2-3", "status": "已填写"})
        results["late"] = (entry is not None, message)
    except Exception as error:  # pragma: no cover
        results["late"] = ("error", str(error))


def main():
    hole = seed()
    review_two_rounds()
    results = {"hole_id": hole["id"]}
    barrier = threading.Barrier(2)
    threads = [
        threading.Thread(target=worker_apply, args=(results, barrier)),
        threading.Thread(target=worker_late, args=(results, barrier)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    _, extra = results["apply"]
    late_ok, late_message = results["late"]
    assert late_ok is True, late_message
    final = store.find("borehole_record", hole["id"])["status"]
    if extra.get("outcome") == "已终孔":
        # 若终孔先落库，迟到补交必须被拒（孔已终孔）；若补交先落库，终孔
        # 必须看到回次 3 并停在待补审。两种顺序都不能出现“终孔生效但
        # 回次 3 未审”的状态。
        state = review.pending_state(store.find("borehole_record", hole["id"]))
        assert state["ready"] is True, state
        assert final == "已终孔"
    else:
        assert extra.get("outcome") == "待补审", extra
        assert final == "钻进中"
        assert any(str(item["回次"]) == "3" for item in extra["pending_rounds"]), extra
    print("PASS race:", extra.get("outcome"), "late:", late_ok, "status:", final)


if __name__ == "__main__":
    main()
