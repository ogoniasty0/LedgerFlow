import sqlite3
from pathlib import Path
from typing import Iterator

import pytest

from database import LedgerRepository, get_connection
from pipeline import LedgerPipeline
from worker import BudgetMonitorWorker


@pytest.fixture
def db_conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    db_file = tmp_path / "ledgerflow_test.db"
    conn = get_connection(db_file)
    yield conn
    conn.close()


@pytest.fixture
def repo(db_conn: sqlite3.Connection) -> LedgerRepository:
    return LedgerRepository(db_conn)


@pytest.fixture
def seeded_account(repo: LedgerRepository) -> tuple[LedgerRepository, int]:
    account_id = repo.create_account("Konto Główne", initial_balance_pln=2000.0)
    return repo, account_id


@pytest.fixture
def monitor_worker() -> Iterator[BudgetMonitorWorker]:
    worker = BudgetMonitorWorker(
        interval=0.05,
        initial_balance=1000.0,
        low_balance_threshold=500.0,
    )
    yield worker
    if worker.is_alive():
        worker.stop(timeout=1.0)


@pytest.fixture
def pipeline_factory(tmp_path: Path) -> Iterator[tuple[Path, list[LedgerPipeline]]]:
    db_file = tmp_path / "pipeline_pytest.db"
    conn = get_connection(db_file)
    try:
        repository = LedgerRepository(conn)
        repository.create_account("Konto Główne", initial_balance_pln=2000.0)
    finally:
        conn.close()

    created: list[LedgerPipeline] = []
    yield db_file, created

    for pipe in created:
        pipe.shutdown()