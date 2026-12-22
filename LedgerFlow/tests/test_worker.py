import threading
import time

import pytest

from worker import BudgetMonitorWorker


def test_worker_start_and_is_alive(monitor_worker: BudgetMonitorWorker) -> None:
    assert monitor_worker.is_alive() is False

    monitor_worker.start()
    assert monitor_worker.is_alive() is True

    monitor_worker.stop(timeout=0.5)
    assert monitor_worker.is_alive() is False


def test_worker_processes_payment_and_pushes_alerts() -> None:
    worker = BudgetMonitorWorker(interval=0.02, initial_balance=600.0, low_balance_threshold=500.0)
    worker.add_scheduled_payment("PAY-1", "Abonament TV", 150.0)
    worker.start()

    try:
        time.sleep(0.08)
        alerts = worker.drain_alerts()
        snap = worker.get_status_snapshot()
    finally:
        worker.stop(timeout=0.5)

    assert snap["current_balance"] == pytest.approx(450.0)
    assert "PAY-1" in snap["processed_payments"]
    assert len(alerts) == 2
    assert "Abonament TV" in alerts[0]
    assert "ALERT BUDŻETOWY" in alerts[1]


def test_worker_no_race_condition_under_concurrent_producers() -> None:
    worker = BudgetMonitorWorker(interval=0.01, initial_balance=10000.0, low_balance_threshold=100.0)
    worker.start()

    try:
        def producer(worker_idx: int) -> None:
            for i in range(25):
                worker.add_scheduled_payment(f"W{worker_idx}-P{i}", "Mikropłatność", 10.0)
                _ = worker.get_status_snapshot()

        threads = [threading.Thread(target=producer, args=(idx,)) for idx in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=2.0)

        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if len(worker.get_status_snapshot()["processed_payments"]) == 100:
                break
            time.sleep(0.01)

        snap = worker.get_status_snapshot()
    finally:
        worker.stop(timeout=0.5)

    assert len(snap["processed_payments"]) == 100
    assert snap["current_balance"] == pytest.approx(9000.0)


def test_worker_immediate_stop_with_long_interval() -> None:
    worker = BudgetMonitorWorker(interval=5.0, initial_balance=1000.0)
    worker.start()
    time.sleep(0.03)
    assert worker.is_alive() is True

    t0 = time.monotonic()
    worker.stop(timeout=1.0)
    elapsed = time.monotonic() - t0

    assert worker.is_alive() is False
    assert elapsed < 0.5