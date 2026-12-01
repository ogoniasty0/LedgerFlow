import threading
import time
import unittest

from worker import BudgetMonitorWorker


class TestBudgetMonitorWorker(unittest.TestCase):

    def setUp(self) -> None:
        self.worker: BudgetMonitorWorker | None = None

    def tearDown(self) -> None:
        if self.worker is not None and self.worker.is_alive():
            self.worker.stop(timeout=1.0)

    def test_01_start_and_is_alive(self) -> None:
        self.worker = BudgetMonitorWorker(interval=0.05, initial_balance=1000.0)
        self.assertFalse(self.worker.is_alive())

        self.worker.start()
        self.assertTrue(self.worker.is_alive())

        self.worker.stop(timeout=0.5)
        self.assertFalse(self.worker.is_alive())
        print("1. Start i aktywność wątku (is_alive) - OK")

    def test_02_background_work_and_alert_queue(self) -> None:
        self.worker = BudgetMonitorWorker(
            interval=0.02,
            initial_balance=600.0,
            low_balance_threshold=500.0,
        )
        self.worker.add_scheduled_payment("PAY-1", "Abonament TV", 150.0)
        self.worker.start()

        time.sleep(0.08)
        alerts = self.worker.drain_alerts()
        snap = self.worker.get_status_snapshot()

        self.assertEqual(snap["current_balance"], 450.0)
        self.assertIn("PAY-1", snap["processed_payments"])
        self.assertEqual(len(alerts), 2)
        self.assertIn("Abonament TV", alerts[0])
        self.assertIn("ALERT BUDŻETOWY", alerts[1])
        print("2. Praca w tle i kolejka powiadomień (queue.Queue) - OK")

    def test_03_no_race_condition_with_lock(self) -> None:
        self.worker = BudgetMonitorWorker(
            interval=0.01,
            initial_balance=10000.0,
            low_balance_threshold=100.0,
        )
        self.worker.start()

        def producer(worker_idx: int) -> None:
            for i in range(25):
                self.worker.add_scheduled_payment(f"W{worker_idx}-P{i}", "Mikropłatność", 10.0)
                _ = self.worker.get_status_snapshot()

        threads = [threading.Thread(target=producer, args=(idx,)) for idx in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=2.0)

        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if len(self.worker.get_status_snapshot()["processed_payments"]) == 100:
                break
            time.sleep(0.01)

        snap = self.worker.get_status_snapshot()
        self.assertEqual(len(snap["processed_payments"]), 100)
        self.assertEqual(snap["current_balance"], 9000.0)
        print("3. Brak wyścigów danych pod obciążeniem (threading.Lock) - OK")

    def test_04_immediate_stop_with_event(self) -> None:
        self.worker = BudgetMonitorWorker(interval=5.0, initial_balance=1000.0)
        self.worker.start()
        time.sleep(0.03)
        self.assertTrue(self.worker.is_alive())

        t0 = time.monotonic()
        self.worker.stop(timeout=1.0)
        elapsed = time.monotonic() - t0

        self.assertFalse(self.worker.is_alive())
        self.assertLess(elapsed, 0.5)
        print(f"4. Natychmiastowe zatrzymanie wątku przez Event ({elapsed:.4f}s < 0.5s) - OK")


if __name__ == "__main__":
    unittest.main(verbosity=2)