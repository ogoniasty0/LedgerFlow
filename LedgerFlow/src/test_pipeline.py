import queue
import tempfile
import unittest
from pathlib import Path

from database import LedgerRepository, get_connection
from pipeline import LedgerPipeline


class TestLedgerPipeline(unittest.TestCase):

    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "pipeline_test.db"
        conn = get_connection(self.db_path)
        try:
            repo = LedgerRepository(conn)
            self.account_id = repo.create_account("Konto Główne", initial_balance_pln=2000.0)
        finally:
            conn.close()
        self.pipeline: LedgerPipeline | None = None

    def tearDown(self) -> None:
        if self.pipeline is not None:
            self.pipeline.shutdown()
        self.tmp_dir.cleanup()

    def test_01_producers_batch_writer_and_exact_balance(self) -> None:
        self.pipeline = LedgerPipeline(
            db_path=self.db_path,
            max_queue_size=6,
            processors=1,
            batch_size=3,
            flush_every=0.05,
        )
        self.pipeline.start()

        schedules = {
            "Harmonogram-A": [
                {"account_id": self.account_id, "category": f"Rachunek-{i}", "amount_pln": 50.0, "tx_date": "2026-12-08"}
                for i in range(1, 6)
            ],
            "Harmonogram-B": [
                {"account_id": self.account_id, "category": f"Subskrypcja-{i}", "amount_pln": 30.0, "tx_date": "2026-12-08"}
                for i in range(1, 6)
            ],
        }
        schedulers = self.pipeline.start_schedulers(schedules)
        for s in schedulers:
            s.join(timeout=3.0)

        self.pipeline.shutdown()
        stats = self.pipeline.get_stats()

        self.assertEqual(stats["produced_count"], 10)
        self.assertEqual(stats["saved_count"], 10)
        self.assertEqual(stats["error_count"], 0)
        self.assertGreaterEqual(stats["flush_count"], 3)

        conn = get_connection(self.db_path)
        try:
            repo = LedgerRepository(conn)
            self.assertEqual(repo.count_transactions(), 10)
            acc = repo.get_account(self.account_id)
            assert acc is not None
            self.assertEqual(acc.calculate_total_balance(), 1600.0)
        finally:
            conn.close()
        print("1. Potok 2 producentów, zapis paczkami SQLite i bilans N=N - OK")

    def test_02_bounded_queue_full_backpressure(self) -> None:
        # Tworzymy potok z pojemnością kolejki maxsize=2 bez uruchamiania konsumenta, aby sprawdzić queue.Full
        self.pipeline = LedgerPipeline(db_path=self.db_path, max_queue_size=2)
        p = {"account_id": self.account_id, "category": "Test", "amount_pln": 10.0}

        self.assertTrue(self.pipeline.submit_payment(p, timeout=0.05))
        self.assertTrue(self.pipeline.submit_payment(p, timeout=0.05))
        self.assertFalse(self.pipeline.submit_payment(p, timeout=0.05))

        with self.assertRaises(queue.Full):
            self.pipeline._inbox.put_nowait(p)
        print("2. Kolejka ograniczona Queue(maxsize=2) i obsługa queue.Full - OK")

    def test_03_resilience_against_overdraft_and_invalid_account(self) -> None:
        self.pipeline = LedgerPipeline(
            db_path=self.db_path,
            max_queue_size=10,
            processors=1,
            batch_size=2,
            flush_every=0.05,
        )
        self.pipeline.start()

        # 1. Poprawna płatność (zostaje 1700 PLN)
        self.assertTrue(self.pipeline.submit_payment(
            {"account_id": self.account_id, "category": "Czynsz", "amount_pln": 300.0, "tx_date": "2026-12-08"}
        ))
        # 2. Płatność bez pokrycia (5000 PLN > 1700 PLN) -> ValueError, procesor nie ginie!
        self.assertTrue(self.pipeline.submit_payment(
            {"account_id": self.account_id, "category": "Luksus", "amount_pln": 5000.0, "tx_date": "2026-12-08"}
        ))
        # 3. Nieznane konto (ID 9999) -> ValueError, procesor działa dalej!
        self.assertTrue(self.pipeline.submit_payment(
            {"account_id": 9999, "category": "Widmo", "amount_pln": 20.0, "tx_date": "2026-12-08"}
        ))
        # 4. Kolejna poprawna płatność po dwóch błędach (zostaje 1600 PLN)
        self.assertTrue(self.pipeline.submit_payment(
            {"account_id": self.account_id, "category": "Prąd", "amount_pln": 100.0, "tx_date": "2026-12-08"}
        ))

        self.pipeline.shutdown()
        stats = self.pipeline.get_stats()
        alerts = self.pipeline.drain_alerts()

        self.assertEqual(stats["produced_count"], 4)
        self.assertEqual(stats["saved_count"], 2)
        self.assertEqual(stats["error_count"], 2)
        self.assertEqual(len(alerts), 2)
        self.assertIn("Brak pokrycia", alerts[0])
        self.assertIn("Nieznane konto", alerts[1])

        conn = get_connection(self.db_path)
        try:
            repo = LedgerRepository(conn)
            self.assertEqual(repo.count_transactions(), 2)
        finally:
            conn.close()
        print("3. Odporność wątku na brak pokrycia i nieznane konto (try/except + Lock) - OK")

    def test_04_clean_shutdown_all_threads_stopped(self) -> None:
        self.pipeline = LedgerPipeline(db_path=self.db_path, max_queue_size=8, processors=2, batch_size=3)
        self.pipeline.start()
        schedulers = self.pipeline.start_schedulers({
            "S1": [{"account_id": self.account_id, "category": "Gaz", "amount_pln": 40.0, "tx_date": "2026-12-08"}],
            "S2": [{"account_id": self.account_id, "category": "Woda", "amount_pln": 35.0, "tx_date": "2026-12-08"}],
        })

        self.pipeline.shutdown()
        stats = self.pipeline.get_stats()

        self.assertTrue(all(not s.is_alive() for s in schedulers))
        self.assertFalse(stats["processors_alive"])
        self.assertFalse(stats["writer_alive"])
        self.assertEqual(stats["saved_count"], 2)
        print("4. Wygaszenie wszystkich wątków od źródła do ujścia (_STOP) - OK")


if __name__ == "__main__":
    unittest.main(verbosity=2)