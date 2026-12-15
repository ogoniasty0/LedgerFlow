from datetime import datetime
from unittest.mock import MagicMock

import pytest

import models
import services
from manager import LedgerManager
from models import ExpenseTransaction, IncomeTransaction, deserialize_transaction
from worker import BudgetMonitorWorker


@pytest.mark.parametrize(
    "initial_balance, items, expected_balance",
    [
        (1000.0, [("expense", 200.0, 5.0), ("expense", 94.5, 0.5)], 700.0),
        (500.0, [("income", 1000.0, 19.0), ("expense", 310.0, 0.0)], 1000.0),
        (0.0, [("income", 250.55, 0.0), ("income", 100.0, 10.0)], 340.55),
        (300.0, [("expense", 299.0, 1.0)], 0.0),
    ],
    ids=[
        "two_expenses_with_fees",
        "income_with_tax_and_expense",
        "only_incomes_from_zero",
        "exact_zero_balance_boundary",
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


@pytest.mark.parametrize(
    "gross_amount, tax_pct, expected_net",
    [
        (1000.0, 0.0, 1000.0),
        (1000.0, 12.0, 880.0),
        (1000.0, 19.0, 810.0),
        (1000.0, 32.0, 680.0),
        (500.0, 100.0, 0.0),
    ],
    ids=["zero_tax", "pit_12", "linear_19", "pit_32", "full_100_tax"],
)
def test_income_net_balance_impact_tax_tiers(
    gross_amount: float,
    tax_pct: float,
    expected_net: float,
) -> None:
    income = IncomeTransaction(1, "Premia", gross_amount, source="Umowa", tax_pct=tax_pct)

    assert income.net_balance_impact() == pytest.approx(expected_net, rel=1e-6)


@pytest.mark.parametrize("bad_amount", [0.0, -0.01, -250.0], ids=["zero", "minus_cent", "negative"])
def test_non_positive_transaction_amount_raises(bad_amount: float) -> None:
    with pytest.raises(ValueError, match="większa od zera"):
        ExpenseTransaction(1, "Jedzenie", bad_amount)


def test_overdraft_expense_raises_value_error() -> None:
    manager = LedgerManager("Portfel", initial_balance=100.0)
    too_expensive = ExpenseTransaction(1, "Elektronika", 95.0, operator_fee=5.01)

    with pytest.raises(ValueError, match="ujemne saldo"):
        manager.register_transaction(too_expensive)


@pytest.mark.parametrize("bad_tax", [-1.0, 100.5], ids=["below_zero", "above_hundred"])
def test_invalid_tax_percentage_raises(bad_tax: float) -> None:
    with pytest.raises(ValueError, match="0-100"):
        IncomeTransaction(1, "Bonus", 500.0, tax_pct=bad_tax)


def test_negative_operator_fee_raises() -> None:
    with pytest.raises(ValueError, match="ujemna"):
        ExpenseTransaction(1, "Przelew", 50.0, operator_fee=-2.0)


def test_unknown_discriminator_deserialization_raises() -> None:
    with pytest.raises(ValueError, match="Nieznany dyskryminator"):
        deserialize_transaction({"type": "crypto", "tx_id": 1, "category": "BTC", "amount_pln": 100.0})


def test_default_transaction_date_isolated_with_monkeypatch(monkeypatch: pytest.MonkeyPatch) -> None:
    class FixedDateTime:
        @classmethod
        def now(cls) -> datetime:
            return datetime(2026, 12, 24, 18, 30)

    monkeypatch.setattr(models, "datetime", FixedDateTime)

    tx = ExpenseTransaction(1, "Prezenty", 150.0)

    assert tx.tx_date == "2026-12-24"


def test_worker_scheduled_payments_and_threshold_with_monkeypatch(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = BudgetMonitorWorker(interval=10.0, initial_balance=650.0, low_balance_threshold=500.0)
    calendar_schedule = [
        {"payment_id": "2026-12-01-RENT", "title": "Czynsz", "amount_pln": 200.0},
        {"payment_id": "2026-12-15-NET", "title": "Internet", "amount_pln": 50.0},
    ]

    def fake_schedule_loader() -> list[dict[str, object]]:
        return calendar_schedule

    monkeypatch.setattr(worker, "_scheduled_payments", fake_schedule_loader())
    worker._evaluate_budget_state()
    alerts = worker.drain_alerts()
    snap = worker.get_status_snapshot()

    assert snap["current_balance"] == pytest.approx(400.0)
    assert snap["processed_payments"] == ["2026-12-01-RENT", "2026-12-15-NET"]
    assert len(alerts) == 3
    assert "ALERT BUDŻETOWY" in alerts[-1]


def test_add_expense_persists_via_magic_mock(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = LedgerManager("Konto", initial_balance=500.0)
    persist_mock = MagicMock()
    monkeypatch.setattr(services, "persist_new_transaction", persist_mock)

    services.add_expense(manager, "Paliwo", 180.0, 2.5)

    assert manager.calculate_total_balance() == pytest.approx(317.5)
    persist_mock.assert_called_once()
    saved_tx = persist_mock.call_args[0][0]
    assert isinstance(saved_tx, ExpenseTransaction)
    assert saved_tx.category == "Paliwo"
    assert saved_tx.amount_pln == pytest.approx(180.0)