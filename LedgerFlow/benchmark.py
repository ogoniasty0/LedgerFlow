import cProfile
import io
import math
import pstats
import random
import sqlite3
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
SRC_DIR = ROOT_DIR / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from database import DDL_ACCOUNTS, DDL_TRANSACTIONS, LedgerRepository, get_connection
from manager import LedgerManager
from models import ExpenseTransaction, IncomeTransaction, Transaction


def measure_ms(func: Callable[..., Any], *args: Any, repeats: int = 5) -> float:
    samples: list[float] = []
    for _ in range(repeats):
        start = time.perf_counter()
        func(*args)
        elapsed = time.perf_counter() - start
        samples.append(elapsed * 1000.0)
    return statistics.median(samples)


def profile_call(func: Callable[..., Any], *args: Any, top: int = 5, sort_by: str = "tottime") -> str:
    profiler = cProfile.Profile()
    profiler.enable()
    try:
        func(*args)
    finally:
        profiler.disable()
    stream = io.StringIO()
    stats = pstats.Stats(profiler, stream=stream)
    stats.sort_stats(sort_by).print_stats(top)
    return stream.getvalue()


def explain_plan(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[str]:
    rows = conn.execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
    return [str(row[-1]) for row in rows]


def generate_synthetic_transactions(
    n_transactions: int = 6000,
    n_categories: int = 400,
    seed: int = 42,
) -> list[Transaction]:
    rng = random.Random(seed)
    years = ["2022", "2023", "2024", "2025", "2026"]
    categories = [f"Kategoria-{i:03d}" for i in range(1, n_categories + 1)]
    tax_options = [0.0, 12.0, 19.0]
    transactions: list[Transaction] = []

    for tx_id in range(1, n_transactions + 1):
        tx_date = f"{rng.choice(years)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        category = rng.choice(categories)
        if rng.random() < 0.75:
            amount = round(rng.uniform(10.0, 500.0), 2)
            fee = round(rng.uniform(0.0, 5.0), 2)
            transactions.append(ExpenseTransaction(tx_id, category, amount, operator_fee=fee, tx_date=tx_date))
        else:
            amount = round(rng.uniform(500.0, 4000.0), 2)
            tax_pct = rng.choice(tax_options)
            transactions.append(IncomeTransaction(tx_id, category, amount, source="Etat", tax_pct=tax_pct, tx_date=tx_date))
    return transactions


def build_synthetic_db(
    n_accounts: int = 100,
    n_transactions: int = 6000,
    n_categories: int = 400,
    seed: int = 42,
) -> sqlite3.Connection:
    rng = random.Random(seed)
    conn = get_connection(":memory:")
    with conn:
        conn.execute(DDL_ACCOUNTS)
        conn.execute(DDL_TRANSACTIONS)
        conn.executemany(
            "INSERT INTO accounts (account_name, initial_balance_pln) VALUES (?, ?);",
            [(f"Konto-{i:03d}", 50000.0) for i in range(1, n_accounts + 1)],
        )

        years = ["2022", "2023", "2024", "2025", "2026"]
        categories = [f"Kategoria-{i:03d}" for i in range(1, n_categories + 1)]
        rows: list[tuple[Any, ...]] = []
        for _ in range(n_transactions):
            account_id = rng.randint(1, n_accounts)
            tx_date = f"{rng.choice(years)}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
            category = rng.choice(categories)
            if rng.random() < 0.75:
                rows.append((account_id, tx_date, category, round(rng.uniform(10.0, 500.0), 2), "WYDATEK", round(rng.uniform(0.0, 5.0), 2), "Inne", 0.0))
            else:
                rows.append((account_id, tx_date, category, round(rng.uniform(500.0, 4000.0), 2), "PRZYCHOD", 0.0, "Etat", rng.choice([0.0, 12.0, 19.0])))

        conn.executemany(
            "INSERT INTO transactions "
            "(account_id, tx_date, category, amount_pln, tx_type, operator_fee, source, tax_pct) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?);",
            rows,
        )
    return conn


def balances_n_plus_1(conn: sqlite3.Connection) -> dict[int, float]:
    accounts = conn.execute("SELECT account_id, initial_balance_pln FROM accounts;").fetchall()
    result: dict[int, float] = {}
    for row in accounts:
        aid = int(row["account_id"])
        init_bal = float(row["initial_balance_pln"])
        agg = conn.execute(
            "SELECT ROUND("
            "? "
            "+ COALESCE(SUM(CASE WHEN tx_type = 'PRZYCHOD' THEN amount_pln * (1.0 - tax_pct / 100.0) ELSE 0.0 END), 0.0) "
            "- COALESCE(SUM(CASE WHEN tx_type = 'WYDATEK' THEN (amount_pln + operator_fee) ELSE 0.0 END), 0.0), "
            "2) AS bal "
            "FROM transactions WHERE account_id = ?;",
            (init_bal, aid),
        ).fetchone()
        result[aid] = float(agg["bal"])
    return result


def balances_single_join(repo: LedgerRepository) -> dict[int, float]:
    rows = repo.get_accounts_balance_report(min_balance=-1e9)
    return {int(r["account_id"]): float(r["current_balance_pln"]) for r in rows}


def run_benchmark(
    n_transactions: int = 6000,
    n_categories: int = 400,
    n_accounts: int = 100,
) -> dict[str, float]:
    print("=" * 72)
    print(f"BENCHMARK LEDGERFLOW (transakcje={n_transactions}, kategorie={n_categories}, konta={n_accounts})")
    print("=" * 72)

    txs = generate_synthetic_transactions(n_transactions=n_transactions, n_categories=n_categories, seed=42)
    manager = LedgerManager("Benchmark", initial_balance=50000.0, transactions=txs)

    assert manager.calculate_summaries_slow() == manager.calculate_summaries_fast()

    py_before = measure_ms(manager.calculate_summaries_slow, repeats=5)
    py_after = measure_ms(manager.calculate_summaries_fast, repeats=5)
    py_speedup = py_before / max(py_after, 1e-9)

    print("\n[1] PYTHON O(n^2) vs O(n) — bilanse roczne i sumy kategorii")
    print(f"  Przed (pętle zagnieżdżone / list): {py_before:.2f} ms")
    print(f"  Po    (jednoprzebiegowy dict)    : {py_after:.2f} ms")
    print(f"  Przyspieszenie                   : {py_speedup:.2f}x")
    print("\n  cProfile PRZED (top 5 po tottime):")
    print(profile_call(manager.calculate_summaries_slow, top=5, sort_by="tottime"))

    conn = build_synthetic_db(n_accounts=n_accounts, n_transactions=n_transactions, n_categories=n_categories, seed=42)
    try:
        sql_acc = "SELECT * FROM transactions WHERE account_id = ?;"
        sql_cat = "SELECT * FROM transactions WHERE category = ?;"
        sample_ids = list(range(1, 51))
        sample_cats = [f"Kategoria-{i:03d}" for i in range(1, 51)]

        def run_acc_queries() -> int:
            return sum(len(conn.execute(sql_acc, (aid,)).fetchall()) for aid in sample_ids)

        def run_cat_queries() -> int:
            return sum(len(conn.execute(sql_cat, (cat,)).fetchall()) for cat in sample_cats)

        plan_acc_before = explain_plan(conn, sql_acc, (42,))
        plan_cat_before = explain_plan(conn, sql_cat, ("Kategoria-042",))
        acc_count_before = run_acc_queries()
        cat_count_before = run_cat_queries()
        db_acc_before = measure_ms(run_acc_queries, repeats=5)
        db_cat_before = measure_ms(run_cat_queries, repeats=5)
        n1_before = measure_ms(balances_n_plus_1, conn, repeats=5)

        print("[2] SQLITE EXPLAIN QUERY PLAN PRZED INDEKSAMI")
        print(f"  WHERE account_id = ? : {plan_acc_before}")
        print(f"  WHERE category   = ? : {plan_cat_before}")

        print("\n  cProfile dla antywzorca N+1 (top 5 po cumtime):")
        print(profile_call(balances_n_plus_1, conn, top=5, sort_by="cumtime"))

        repo = LedgerRepository(conn)

        plan_acc_after = repo.explain_query_plan(sql_acc, (42,))
        plan_cat_after = repo.explain_query_plan(sql_cat, ("Kategoria-042",))
        assert any("USING INDEX" in line for line in plan_acc_after)
        assert any("USING INDEX" in line for line in plan_cat_after)
        assert run_acc_queries() == acc_count_before
        assert run_cat_queries() == cat_count_before

        res_n1 = balances_n_plus_1(conn)
        res_join = balances_single_join(repo)
        assert res_n1.keys() == res_join.keys()
        assert all(math.isclose(res_n1[k], res_join[k], abs_tol=1e-6) for k in res_n1)

        db_acc_after = measure_ms(run_acc_queries, repeats=5)
        db_cat_after = measure_ms(run_cat_queries, repeats=5)
        join_after = measure_ms(balances_single_join, repo, repeats=5)

        print("[3] SQLITE EXPLAIN QUERY PLAN PO INDEKSACH")
        print(f"  WHERE account_id = ? : {plan_acc_after}")
        print(f"  WHERE category   = ? : {plan_cat_after}")

        print("\n[4] CZASY SQLITE (50 zapytań filtrujących oraz bilans 100 kont)")
        print(f"  account_id : {db_acc_before:.2f} ms -> {db_acc_after:.2f} ms ({db_acc_before / max(db_acc_after, 1e-9):.2f}x)")
        print(f"  category   : {db_cat_before:.2f} ms -> {db_cat_after:.2f} ms ({db_cat_before / max(db_cat_after, 1e-9):.2f}x)")
        print(f"  N+1 -> JOIN: {n1_before:.2f} ms -> {join_after:.2f} ms ({n1_before / max(join_after, 1e-9):.2f}x)")
        print("\n  cProfile dla pojedynczego LEFT JOIN (top 5 po cumtime):")
        print(profile_call(balances_single_join, repo, top=5, sort_by="cumtime"))

        return {
            "py_before_ms": py_before,
            "py_after_ms": py_after,
            "py_speedup": py_speedup,
            "acc_before_ms": db_acc_before,
            "acc_after_ms": db_acc_after,
            "cat_before_ms": db_cat_before,
            "cat_after_ms": db_cat_after,
            "n1_before_ms": n1_before,
            "join_after_ms": join_after,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    run_benchmark()