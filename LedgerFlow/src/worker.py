import queue
import threading
from typing import Any


class BudgetMonitorWorker:

    def __init__(
        self,
        interval: float = 1.0,
        initial_balance: float = 0.0,
        low_balance_threshold: float = 500.0,
    ) -> None:
        self._interval: float = float(interval)
        self._current_balance: float = round(float(initial_balance), 2)
        self._low_balance_threshold: float = round(float(low_balance_threshold), 2)

        # Struktury współdzielone chronione przez Lock
        self._lock = threading.Lock()
        self._scheduled_payments: list[dict[str, Any]] = []
        self._processed_payments: set[str] = set()
        self._low_balance_alerted: bool = False
        self._ticks_count: int = 0

        # Bezpieczna wątkowo kolejka powiadomień FIFO
        self._alerts: queue.Queue[str] = queue.Queue(maxsize=100)

        # Zdarzenie sygnalizujące łagodne i natychmiastowe zatrzymanie pętli
        self._stop_event = threading.Event()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="budget-monitor-worker",
            daemon=False,
        )

    def start(self) -> None:
        """Uruchamia wątek monitorujący w tle."""
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self, timeout: float = 1.0) -> None:
        """Natychmiastowo wybudza pętlę tła i czeka na bezpieczne domknięcie wątku."""
        self._stop_event.set()
        if self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def is_alive(self) -> bool:
        """Zwraca informację, czy wątek roboczy jest aktualnie aktywny."""
        return self._thread.is_alive()

    def add_scheduled_payment(self, payment_id: str, title: str, amount_pln: float) -> None:
        """Bezpiecznie rejestruje zaplanowaną płatność cykliczną do wykonania w tle."""
        if amount_pln <= 0.0:
            raise ValueError("Kwota płatności cyklicznej musi być większa od zera.")
        with self._lock:
            self._scheduled_payments.append(
                {
                    "payment_id": str(payment_id),
                    "title": str(title),
                    "amount_pln": round(float(amount_pln), 2),
                }
            )

    def update_balance(self, new_balance: float) -> None:
        """Aktualizuje bieżące saldo w pamięci monitora po operacjach w menu głównym."""
        with self._lock:
            self._current_balance = round(float(new_balance), 2)

    def get_status_snapshot(self) -> dict[str, Any]:
        """Zwraca spójną migawkę stanu monitora pod ochroną threading.Lock."""
        with self._lock:
            return {
                "current_balance": self._current_balance,
                "low_balance_threshold": self._low_balance_threshold,
                "low_balance_alerted": self._low_balance_alerted,
                "processed_payments": sorted(self._processed_payments),
                "scheduled_count": len(self._scheduled_payments),
                "ticks_count": self._ticks_count,
            }

    def drain_alerts(self) -> list[str]:
        """Opróżnia kolejkę powiadomień bez blokowania wątku głównego CLI."""
        collected: list[str] = []
        while True:
            try:
                collected.append(self._alerts.get_nowait())
            except queue.Empty:
                break
        return collected

    def _run_loop(self) -> None:
        """Główna pętla wątku tła reagująca natychmiast na stop_event."""
        while not self._stop_event.is_set():
            self._evaluate_budget_state()
            if self._stop_event.wait(timeout=self._interval):
                break

    def _evaluate_budget_state(self) -> None:
        """Sprawdza płatności cykliczne oraz próg salda wewnątrz sekcji krytycznej."""
        new_alerts: list[str] = []

        with self._lock:
            self._ticks_count += 1

            # 1. Realizacja nieprzetworzonych jeszcze płatności cyklicznych (bez duplikatów)
            for payment in self._scheduled_payments:
                pid = payment["payment_id"]
                if pid not in self._processed_payments:
                    self._processed_payments.add(pid)
                    amount = payment["amount_pln"]
                    self._current_balance = round(self._current_balance - amount, 2)
                    new_alerts.append(
                        f"[PŁATNOŚĆ CYKLICZNA] Pobrano '{payment['title']}' (-{amount:.2f} PLN). "
                        f"Saldo monitora: {self._current_balance:.2f} PLN"
                    )

            # 2. Kontrola progu budżetowego (flaga zapobiega zalewaniu kolejki przy każdym ticku)
            if self._current_balance < self._low_balance_threshold:
                if not self._low_balance_alerted:
                    self._low_balance_alerted = True
                    new_alerts.append(
                        f"[ALERT BUDŻETOWY] Uwaga! Saldo ({self._current_balance:.2f} PLN) "
                        f"spadło poniżej progu {self._low_balance_threshold:.2f} PLN!"
                    )
            else:
                self._low_balance_alerted = False

        # Odkładanie gotowych komunikatów do queue.Queue poza sekcją krytyczną Lock
        for msg in new_alerts:
            try:
                self._alerts.put_nowait(msg)
            except queue.Full:
                break