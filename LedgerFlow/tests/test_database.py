import sqlite3

import pytest

from database import LedgerRepository
from manager import LedgerManager
from models import ExpenseTransaction, IncomeTransaction


def test_save_and_restore_account_with_transactions(repo: LedgerRepository) -> None:
    manager = LedgerManager("Budżet Domowy", initial_balance=1000.0)
    manager.register_transaction(IncomeTransaction(1, "Pensja", 3000.0, source="Firma", tax_pct=10.0, tx_date="2026-12-01"))
    manager.register_transaction(ExpenseTransaction(2, "Czynsz", 1200.0, operator_fee=5.0, tx_date="2026-12-05"))

    acc_id = repo.save_account_with_transactions(manager)
    restored = repo.get_account(acc_id)

    assert restored is not None
    assert restored.account_name == "Budżet Domowy"
    assert len(restored.transactions) == 2
    assert restored.calculate_total_balance() == pytest.approx(2495.0)


def test_cascade_delete_removes_account_transactions(seeded_account: tuple[LedgerRepository, int]) -> None:
    repo, acc_id = seeded_account
    repo.add_transaction(acc_id, ExpenseTransaction(1, "Zakupy", 120.0, tx_date="2026-12-10"))
    repo.add_transaction(acc_id, IncomeTransaction(2, "Zwrot", 50.0, tx_date="2026-12-11"))
    assert repo.count_transactions() == 2

    deleted = repo.delete_account(acc_id)

    assert deleted is True
    assert repo.count_accounts() == 0
    assert repo.count_transactions() == 0


def test_search_transactions_rejects_sql_injection_column(seeded_account: tuple[LedgerRepository, int]) -> None:
    repo, acc_id = seeded_account
    repo.add_transaction(acc_id, ExpenseTransaction(1, "Kawa", 18.0, tx_date="2026-12-12"))

    with pytest.raises(ValueError, match="Niedozwolona kolumna"):
        repo.search_transactions(sort_by="tx_id; DROP TABLE transactions;--")


def test_atomic_transfer_and_rollback_on_missing_target(seeded_account: tuple[LedgerRepository, int]) -> None:
    repo, src_id = seeded_account
    dst_id = repo.create_account("Oszczędności", initial_balance_pln=500.0)

    out_id, in_id = repo.transfer_funds(src_id, dst_id, 400.0, tx_date="2026-12-15")
    assert out_id > 0 and in_id > 0

    src_acc = repo.get_account(src_id)
    dst_acc = repo.get_account(dst_id)
    assert src_acc is not None and dst_acc is not None
    assert src_acc.calculate_total_balance() == pytest.approx(1600.0)
    assert dst_acc.calculate_total_balance() == pytest.approx(900.0)

    with pytest.raises(sqlite3.IntegrityError):
        repo.transfer_funds(src_id, 9999, 100.0, tx_date="2026-12-15")

    src_after_rollback = repo.get_account(src_id)
    assert src_after_rollback is not None
    assert src_after_rollback.calculate_total_balance() == pytest.approx(1600.0)