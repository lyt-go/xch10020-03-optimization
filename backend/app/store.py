"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    """SQLite 支撑的模块仓库。

    一个 ``edit`` 事务会对 SQLite 执行 ``BEGIN IMMEDIATE``，因此在终端上拿到的是
    唯一写锁。事务里通过 ``rows`` 读到的模块会登记在同一份快照中，提交时一起写回，
    这样钻孔档案确认终孔时读取审阅回执、钻进回次和写入终孔状态处在同一原子快照中，
    不会出现“按补交前的回执放行终孔、随后补交才落库”的竞态。

    事务可重入：服务方法之间互相调用时，内层 ``edit`` 复用外层事务，避免在同一个
    连接上重复加锁。
    """

    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        self.public_modules = frozenset(SEED_ROWS)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def edit(self, *modules):
        """在单个写事务中读写一个或多个模块，成功时一起提交。"""
        active = self.active.get()
        if active is not None:
            db, records = active
            for module in modules:
                if module not in records:
                    records[module] = self.read(db, module)
            yield
            return

        names = [module for module in modules if module]
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = {name: self.read(db, name) for name in names}
            token = self.active.set((db, records))
            try:
                yield
                for name, rows in records.items():
                    # INSERT OR REPLACE 让内部工作流模块（审阅会话、终孔申请等）
                    # 也能落库，而不必出现在对外公开的 18 个业务模块清单里。
                    db.execute(
                        "INSERT INTO modules (name, records) VALUES (?,?) "
                        "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                        (name, json.dumps(rows, ensure_ascii=False)),
                    )
            finally:
                self.active.reset(token)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(self.public_modules)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, records = active
            if module not in records:
                records[module] = self.read(db, module)
            return records[module]
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row.get("id") == entry_id), None)

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                # 只统计对外公开的业务模块，内部工作流数据不占看板。
                if key not in self.public_modules:
                    continue
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
