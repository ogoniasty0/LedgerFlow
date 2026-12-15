import queue
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from database import DEFAULT_DB_PATH

_STOP = object()


class BatchTransactionWriter:
    def __init__(
        self,
        db_path: str | Path = DEFAULT_DB_PATH,
        batch_size: int = 5,
        flush_every: float = 0.2,
    ) -> None:
        self._db_path = str(db_path)
        self._batch_size = max(1, int(batch_size))
        self._flush_every = float(flush_every)
        self._queue: queue.Queue[Any] = queue.Queue()
        self._lock = threading.Lock()
        self._saved_count = 0
        self._flush_count = 0
        self._thread = threading.Thread(
            target=self._run,
            name="batch-transaction-writer",
            daemon=False,
        )

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def submit(self, tx_row: tuple[Any, ...]) -> None:
        self._queue.put(tx_row)

    def stop(self) -> None:
        if self._thread.is_alive():
            self._queue.put(_STOP)
            self._queue.join()
            self._thread.join(timeout=3.0)

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "saved_count": self._saved_count,
                "flush_count": self._flush_count,
            }

    def _run(self) -> None:
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        conn.execute("PRAGMA foreign_keys = ON;")
        batch: list[tuple[Any, ...]] = []

        try:
            while True:
                try:
                    item = self._queue.get(timeout=self._flush_every)
                except queue.Empty:
                    if batch:
                        self._flush(conn, batch)
                    continue

                try:
                    if item is _STOP:
                        if batch:
                            self._flush(conn, batch)
                        return
                    batch.append(item)
                    if len(batch) >= self._batch_size:
                        self._flush(conn, batch)
                finally:
                    self._queue.task_done()
        finally:
            conn.close()

    def _flush(self, conn: sqlite3.Connection, batch: list[tuple[Any, ...]]) -> None:
        if not batch:
            return
        with conn:
            conn.executemany(
                "INSERT INTO transactions "
                "(account_id, tx_date, category, amount_pln, tx_type, operator_fee, source, tax_pct) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
                batch,
            )
        with self._lock:
            self._saved_count += len(batch)
            self._flush_count += 1
        batch.clear()


class RecurringPaymentScheduler:
    def __init__(
        self,
        name: str,
        payments: list[dict[str, Any]],
        pipeline: "LedgerPipeline",
        submit_timeout: float = 1.0,
    ) -> None:
        self.name = name
        self._payments = list(payments)
        self._pipeline = pipeline
        self._submit_timeout = float(submit_timeout)
        self._thread = threading.Thread(
            target=self._produce,
            name=f"scheduler-{name}",
            daemon=False,
        )

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def join(self, timeout: float = 3.0) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        return self._thread.is_alive()

    def _produce(self) -> None:
        for payment in self._payments:
            accepted = self._pipeline.submit_payment(payment, timeout=self._submit_timeout)
            if not accepted:
                self._pipeline.record_rejected_full(self.name, payment)


class LedgerPipeline:
    def __init__(
        self,
        db_path: str | Path = DEFAULT_DB_PATH,
        max_queue_size: int = 10,
        processors: int = 1,
        batch_size: int = 4,
        flush_every: float = 0.2,
    ) -> None:
        self._db_path = str(db_path)
        self._inbox: queue.Queue[Any] = queue.Queue(maxsize=max(1, int(max_queue_size)))
        self._alerts: queue.Queue[str] = queue.Queue(maxsize=200)
        self._lock = threading.RLock()

        self._account_balances: dict[int, float] = {}
        self._produced_count = 0
        self._accepted_count = 0
        self._error_count = 0
        self._rejected_full_count = 0
        self._is_shutdown = False

        self._writer = BatchTransactionWriter(
            db_path=self._db_path,
            batch_size=batch_size,
            flush_every=flush_every,
        )
        self._processors = [
            threading.Thread(
                target=self._process_loop,
                name=f"payment-processor-{idx}",
                daemon=False,
            )
            for idx in range(1, max(1, int(processors)) + 1)
        ]
        self._active_schedulers: list[RecurringPaymentScheduler] = []

    def start(self) -> None:
        self._is_shutdown = False
        self._writer.start()
        for proc in self._processors:
            if not proc.is_alive():
                proc.start()

    def submit_payment(self, payment: dict[str, Any], timeout: float = 0.5) -> bool:
        try:
            self._inbox.put(payment, timeout=timeout)
            with self._lock:
                self._produced_count += 1
            return True
        except queue.Full:
            return False

    def record_rejected_full(self, source_name: str, payment: dict[str, Any]) -> None:
        with self._lock:
            self._rejected_full_count += 1
        self._push_alert(
            f"[KOLEJKA PEŁNA] Producent '{source_name}' odrzucił płatność '{payment.get('category', '?')}'."
        )

    def start_schedulers(self, schedules_by_name: dict[str, list[dict[str, Any]]]) -> list[RecurringPaymentScheduler]:
        started: list[RecurringPaymentScheduler] = []
        for sched_name, items in schedules_by_name.items():
            scheduler = RecurringPaymentScheduler(sched_name, items, self)
            scheduler.start()
            started.append(scheduler)
            with self._lock:
                self._active_schedulers.append(scheduler)
        return started

    def refresh_balances(self) -> None:
        with self._lock:
            self._account_balances.clear()

    def drain_alerts(self) -> list[str]:
        items: list[str] = []
        while True:
            try:
                items.append(self._alerts.get_nowait())
            except queue.Empty:
                break
        return items

    def get_stats(self) -> dict[str, Any]:
        writer_stats = self._writer.stats()
        with self._lock:
            return {
                "produced_count": self._produced_count,
                "accepted_count": self._accepted_count,
                "saved_count": writer_stats["saved_count"],
                "flush_count": writer_stats["flush_count"],
                "error_count": self._error_count,
                "rejected_full_count": self._rejected_full_count,
                "processors_alive": any(p.is_alive() for p in self._processors),
                "writer_alive": self._writer.is_alive(),
            }

    def shutdown(self) -> None:
        with self._lock:
            if self._is_shutdown:
                return
            self._is_shutdown = True
            schedulers = list(self._active_schedulers)
            self._active_schedulers.clear()

        for sched in schedulers:
            sched.join(timeout=3.0)

        alive_processors = [p for p in self._processors if p.is_alive()]
        for _ in alive_processors:
            self._inbox.put(_STOP)

        if alive_processors:
            self._inbox.join()
            for proc in alive_processors:
                proc.join(timeout=3.0)

        self._writer.stop()

    def _push_alert(self, message: str) -> None:
        try:
            self._alerts.put_nowait(message)
        except queue.Full:
            pass

    def _load_account_balance_from_db(self, account_id: int) -> float:
        conn = sqlite3.connect(self._db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            row = conn.execute(
                "SELECT a.initial_balance_pln "
                "+ COALESCE(SUM(CASE WHEN t.tx_type = 'PRZYCHOD' THEN t.amount_pln * (1.0 - t.tax_pct / 100.0) ELSE 0.0 END), 0.0) "
                "- COALESCE(SUM(CASE WHEN t.tx_type = 'WYDATEK' THEN (t.amount_pln + t.operator_fee) ELSE 0.0 END), 0.0) AS bal "
                "FROM accounts AS a "
                "LEFT JOIN transactions AS t ON a.account_id = t.account_id "
                "WHERE a.account_id = ? "
                "GROUP BY a.account_id, a.initial_balance_pln;",
                (account_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"Nieznane konto docelowe o ID {account_id}.")
            return round(float(row["bal"]), 2)
        finally:
            conn.close()

    def _validate_and_prepare(self, payment: dict[str, Any]) -> tuple[Any, ...]:
        if not isinstance(payment, dict):
            raise ValueError("Niepoprawny format zlecenia płatności.")

        account_id = int(payment["account_id"])
        category = str(payment.get("category", "")).strip()
        if not category:
            raise ValueError("Kategoria płatności nie może być pusta.")

        amount_pln = round(float(payment["amount_pln"]), 2)
        operator_fee = round(float(payment.get("operator_fee", 0.0)), 2)
        if amount_pln <= 0.0:
            raise ValueError(f"Kwota płatności musi być dodatnia (podano: {amount_pln}).")
        if operator_fee < 0.0:
            raise ValueError("Prowizja operatora nie może być ujemna.")

        tx_date = str(payment.get("tx_date") or datetime.now().strftime("%Y-%m-%d"))
        total_cost = round(amount_pln + operator_fee, 2)

        with self._lock:
            if account_id not in self._account_balances:
                self._account_balances[account_id] = self._load_account_balance_from_db(account_id)

            available = self._account_balances[account_id]
            if available < total_cost:
                raise ValueError(
                    f"Brak pokrycia na koncie #{account_id} dla '{category}' "
                    f"(wymagane: {total_cost:.2f} PLN, dostępne: {available:.2f} PLN)."
                )

            self._account_balances[account_id] = round(available - total_cost, 2)
            self._accepted_count += 1

        return (account_id, tx_date, category, amount_pln, "WYDATEK", operator_fee, "Inne", 0.0)

    def _process_loop(self) -> None:
        while True:
            item = self._inbox.get()
            try:
                if item is _STOP:
                    return
                tx_row = self._validate_and_prepare(item)
                self._writer.submit(tx_row)
            except Exception as exc:
                with self._lock:
                    self._error_count += 1
                self._push_alert(f"[BŁĄD POTOKU] Odrzucono płatność {item!r}: {exc}")
            finally:
                self._inbox.task_done()