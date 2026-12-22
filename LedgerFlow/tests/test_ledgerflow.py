import pytest

from manager import LedgerManager
from models import ExpenseTransaction, IncomeTransaction
from worker import BudgetMonitorWorker


@pytest.mark.parametrize(
    "initial_balance, items, expected_balance",
    [
        (1000.0, [("expense", 200.0, 5.0), ("expense", 94.5, 0.5)], 700.0),
        (500.0, [("income", 1000.0, 19.0), ("expense", 310.0, 0.0)], 1000.0),
    ],
    ids=[
        "two_expenses_with_fees",
        "income_with_tax_and_expense",
    ],
)
def test_calculate_total_balance_series(
    initial_balance: float,
    items: list[tuple[str, float, float]],
    expected_balance: float,
) -> None:
    manager = LedgerManager("Portfel Testowy", initial_balance=initial_balance)

    for idx, (kind, amount, extra) in enumerate(items, start=1):
        if kind == "expense":
            tx = ExpenseTransaction(idx, "Zakupy", amount, operator_fee=extra, tx_date="2026-12-15")
        else:
            tx = IncomeTransaction(idx, "Wynagrodzenie", amount, source="Etat", tax_pct=extra, tx_date="2026-12-15")
        manager.register_transaction(tx)

    assert manager.calculate_total_balance() == pytest.approx(expected_balance, rel=1e-6)


def test_non_positive_transaction_amount_raises() -> None:
    with pytest.raises(ValueError, match="większa od zera"):
        ExpenseTransaction(1, "Jedzenie", -50.0)


def test_overdraft_expense_raises_value_error() -> None:
    manager = LedgerManager("Portfel", initial_balance=100.0)
    too_expensive = ExpenseTransaction(1, "Elektronika", 95.0, operator_fee=5.01)

    with pytest.raises(ValueError, match="ujemne saldo"):
        manager.register_transaction(too_expensive)


def test_worker_scheduled_payments_and_threshold_with_monkeypatch(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = BudgetMonitorWorker(interval=10.0, initial_balance=650.0, low_balance_threshold=500.0)
    schedule = [
        {"payment_id": "2026-12-01-RENT", "title": "Czynsz", "amount_pln": 200.0},
        {"payment_id": "2026-12-15-NET", "title": "Internet", "amount_pln": 50.0},
    ]

    monkeypatch.setattr(worker, "_scheduled_payments", schedule)
    worker._evaluate_budget_state()
    alerts = worker.drain_alerts()
    snap = worker.get_status_snapshot()

    assert snap["current_balance"] == pytest.approx(400.0)
    assert snap["processed_payments"] == ["2026-12-01-RENT", "2026-12-15-NET"]
    assert len(alerts) == 3
    assert "ALERT BUDŻETOWY" in alerts[-1]