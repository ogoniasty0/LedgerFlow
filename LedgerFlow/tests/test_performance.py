import random

import pytest

from database import LedgerRepository
from manager import LedgerManager
from models import ExpenseTransaction, IncomeTransaction, Transaction


def test_summaries_slow_equals_fast_equivalence() -> None:
    rng = random.Random(42)
    years = ["2023", "2024", "2025", "2026"]
    categories = [f"Kat-{i:02d}" for i in range(1, 41)]
    txs: list[Transaction] = []

    for tx_id in range(1, 301):
        tx_date = f"{rng.choice(years)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        cat = rng.choice(categories)
        if rng.random() < 0.7:
            txs.append(ExpenseTransaction(tx_id, cat, round(rng.uniform(5.0, 400.0), 2), round(rng.uniform(0.0, 4.0), 2), tx_date))
        else:
            txs.append(IncomeTransaction(tx_id, cat, round(rng.uniform(500.0, 3000.0), 2), "Etat", rng.choice([0.0, 12.0, 19.0]), tx_date))

    manager = LedgerManager("Test", initial_balance=10000.0, transactions=txs)
    slow_years, slow_cats = manager.calculate_summaries_slow()
    fast_years, fast_cats = manager.calculate_summaries_fast()

    assert list(slow_years.keys()) == list(fast_years.keys())
    assert list(slow_cats.keys()) == list(fast_cats.keys())
    assert fast_years == pytest.approx(slow_years)
    assert fast_cats == pytest.approx(slow_cats)


def test_summaries_empty_manager() -> None:
    manager = LedgerManager("Pusty", initial_balance=0.0)

    assert manager.calculate_summaries_slow() == ({}, {})
    assert manager.calculate_summaries_fast() == ({}, {})


def test_summaries_single_year_and_category_totals() -> None:
    txs: list[Transaction] = [
        IncomeTransaction(1, "Pensja", 2000.0, "Etat", tax_pct=19.0, tx_date="2026-01-10"),
        ExpenseTransaction(2, "Zakupy", 150.0, operator_fee=2.0, tx_date="2026-02-05"),
        ExpenseTransaction(3, "Zakupy", 50.0, operator_fee=0.0, tx_date="2026-03-01"),
        ExpenseTransaction(4, "Czynsz", 1000.0, operator_fee=0.0, tx_date="2025-12-15"),
    ]
    manager = LedgerManager("Dom", initial_balance=0.0, transactions=txs)

    years, cats = manager.calculate_summaries_fast()

    assert years == pytest.approx({"2026": 1418.0, "2025": -1000.0})
    assert cats == pytest.approx({"Zakupy": 202.0, "Czynsz": 1000.0})


def test_sqlite_indexes_used_in_explain_query_plan(seeded_account: tuple[LedgerRepository, int]) -> None:
    repo, acc_id = seeded_account
    repo.add_transaction(acc_id, ExpenseTransaction(1, "Paliwo", 180.0, tx_date="2026-12-15"))
    repo.add_transaction(acc_id, ExpenseTransaction(2, "Zakupy", 95.0, tx_date="2026-12-16"))

    plan_acc = repo.explain_query_plan("SELECT * FROM transactions WHERE account_id = ?;", (acc_id,))
    plan_cat = repo.explain_query_plan("SELECT * FROM transactions WHERE category = ?;", ("Paliwo",))

    assert any("USING INDEX idx_transactions_account_id" in line for line in plan_acc)
    assert any("USING INDEX idx_transactions_category" in line for line in plan_cat)


def test_sqlite_balance_report_matches_domain_balances(repo: LedgerRepository) -> None:
    acc1 = repo.create_account("Główne", initial_balance_pln=1000.0)
    acc2 = repo.create_account("Puste", initial_balance_pln=500.0)
    acc3 = repo.create_account("Wydatki", initial_balance_pln=200.0)

    repo.add_transaction(acc1, IncomeTransaction(1, "Pensja", 2000.0, tax_pct=19.0, tx_date="2026-12-01"))
    repo.add_transaction(acc1, ExpenseTransaction(2, "Czynsz", 800.0, operator_fee=5.0, tx_date="2026-12-05"))
    repo.add_transaction(acc3, ExpenseTransaction(3, "Zakupy", 50.0, operator_fee=1.5, tx_date="2026-12-10"))

    report = {
        int(row["account_id"]): float(row["current_balance_pln"])
        for row in repo.get_accounts_balance_report(min_balance=-1e9)
    }

    for aid in (acc1, acc2, acc3):
        account = repo.get_account(aid)
        assert account is not None
        assert report[aid] == pytest.approx(account.calculate_total_balance())