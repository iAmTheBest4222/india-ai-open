import asyncio
from types import SimpleNamespace

from app.workers import dispatch_worker


def test_worker_tasks_reuse_one_event_loop_and_dispose_engine(monkeypatch):
    monkeypatch.setattr(dispatch_worker, "_worker_loop", None)
    monkeypatch.setattr(dispatch_worker, "_worker_pid", None)
    task_loops = []
    dispose_calls = []

    async def dispose(*, close=True):
        dispose_calls.append(close)

    async def dispatch(_order_id):
        task_loops.append(asyncio.get_running_loop())
        return "offered"

    async def expire_and_recover():
        task_loops.append(asyncio.get_running_loop())
        return {"orders": [], "expired": 0}

    monkeypatch.setattr(dispatch_worker, "engine", SimpleNamespace(dispose=dispose))
    monkeypatch.setattr(dispatch_worker, "_dispatch", dispatch)
    monkeypatch.setattr(dispatch_worker, "_expire_and_recover", expire_and_recover)

    try:
        assert dispatch_worker.dispatch_order.run("00000000-0000-0000-0000-000000000001") == "offered"
        assert dispatch_worker.expire_and_recover() == {"expired": 0, "requeued": 0}
        assert task_loops[0] is task_loops[1]
        assert dispose_calls == [False]
    finally:
        dispatch_worker._close_worker_loop()

    assert dispose_calls == [False, True]
