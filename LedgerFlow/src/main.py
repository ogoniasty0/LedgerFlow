import sqlite3
import time

from database import DEFAULT_DB_PATH
from pipeline import LedgerPipeline
from services import (
    add_expense,
    add_income,
    display_analytical_reports,
    display_filtered_transactions,
    display_ledger,
    perform_transfer_and_reload,
)
from storage import create_secondary_account, export_to_csv, load_manager
from validators import get_int_input, get_non_empty_string
from worker import BudgetMonitorWorker

MANAGER = load_manager()
WORKER = BudgetMonitorWorker(
    interval=2.0,
    initial_balance=MANAGER.calculate_total_balance(),
    low_balance_threshold=500.0,
)
PIPELINE = LedgerPipeline(
    db_path=DEFAULT_DB_PATH,
    max_queue_size=10,
    processors=1,
    batch_size=3,
    flush_every=0.2,
)


def display_pending_alerts() -> None:
    alerts = WORKER.drain_alerts() + PIPELINE.drain_alerts()
    if alerts:
        print("\n" + "!" * 56)
        print(" POWIADOMIENIA Z WĄTKÓW W TLE:")
        for alert in alerts:
            print(f"  >> {alert}")
        print("!" * 56)


def handle_menu_choice(choice: str) -> bool:
    global MANAGER
    match choice.strip():
        case "1":
            display_ledger(MANAGER)
            return True
        case "2":
            print("\n--- Dodawanie Wydatku ---")
            category = get_non_empty_string("Podaj kategorię: ")
            amount = float(get_non_empty_string("Podaj kwotę PLN: "))
            fee = float(get_non_empty_string("Podaj prowizję operatora PLN [0 jeśli brak]: "))
            try:
                add_expense(MANAGER, category, amount, fee)
                WORKER.update_balance(MANAGER.calculate_total_balance())
                PIPELINE.refresh_balances()
            except (ValueError, TypeError) as e:
                print(f"\n[BŁĄD BIZNESOWY] {e}")
            return True
        case "3":
            print("\n--- Dodawanie Przychodu ---")
            category = get_non_empty_string("Podaj kategorię: ")
            amount = float(get_non_empty_string("Podaj kwotę PLN: "))
            source = get_non_empty_string("Podaj źródło (np. Etat, Premia): ")
            tax = float(get_non_empty_string("Podaj podatek u źródła % [0-100]: "))
            try:
                add_income(MANAGER, category, amount, source, tax)
                WORKER.update_balance(MANAGER.calculate_total_balance())
                PIPELINE.refresh_balances()
            except (ValueError, TypeError) as e:
                print(f"\n[BŁĄD BIZNESOWY] {e}")
            return True
        case "4":
            print("\n--- EKSPORT DO CSV ---")
            count = export_to_csv(MANAGER)
            print(f"Wyeksportowano {count} wierszy do pliku exports/ledger_export.csv.")
            return True
        case "5":
            print("\n--- WYSZUKIWANIE TRANSAKCJI (BEZPIECZNY FILTR SQL) ---")
            phrase = input("Fragment kategorii [Enter = wszystkie]: ")
            tx_type = input("Typ (PRZYCHOD / WYDATEK) [Enter = wszystkie]: ").strip() or None
            date_from = input("Data od (RRRR-MM-DD) [Enter = brak]: ").strip() or None
            date_to = input("Data do (RRRR-MM-DD) [Enter = brak]: ").strip() or None
            min_amt_raw = input("Kwota minimalna PLN [Enter = 0]: ").strip()
            min_amt = float(min_amt_raw) if min_amt_raw else 0.0
            display_filtered_transactions(phrase, tx_type, date_from, date_to, min_amt, "tx_date")
            return True
        case "6":
            print("\n--- RAPORTY ANALITYCZNE (SQL JOIN / GROUP BY / HAVING) ---")
            min_bal_raw = input("Minimalne saldo konta PLN [Enter = 0]: ").strip()
            min_spent_raw = input("Minimalna suma wydatków w kategorii PLN [Enter = 0]: ").strip()
            min_bal = float(min_bal_raw) if min_bal_raw else 0.0
            min_spent = float(min_spent_raw) if min_spent_raw else 0.0
            display_analytical_reports(min_balance=min_bal, min_spent=min_spent)
            return True
        case "7":
            print("\n--- PRZELEW MIĘDZY RACHUNKAMI (TRANSAKCJA ACID) ---")
            print("1. Utwórz dodatkowy rachunek (np. Konto Oszczędnościowe)")
            print("2. Wykonaj przelew między istniejącymi rachunkami")
            sub = input("Wybierz [1-2]: ").strip()
            if sub == "1":
                name = get_non_empty_string("Nazwa nowego rachunku: ")
                init_bal = float(get_non_empty_string("Saldo początkowe PLN: "))
                new_id = create_secondary_account(name, init_bal)
                print(f"Utworzono rachunek '{name}' o ID = {new_id}.")
            elif sub == "2":
                from_id = get_int_input("ID konta źródłowego: ", min_val=1)
                to_id = get_int_input("ID konta docelowego: ", min_val=1)
                amount = float(get_non_empty_string("Kwota przelewu PLN: "))
                try:
                    MANAGER = perform_transfer_and_reload(from_id, to_id, amount)
                    WORKER.update_balance(MANAGER.calculate_total_balance())
                    PIPELINE.refresh_balances()
                except (ValueError, sqlite3.IntegrityError) as e:
                    print(f"\n[ROLLBACK TRANSAKCJI] Przelew odrzucony: {e}")
            return True
        case "8":
            print("\n--- MONITOR BUDŻETU W TLE (WĄTEK ROBOCZY) ---")
            print("1. Podgląd stanu monitora (migawka chroniona Lock)")
            print("2. Zaplanuj płatność cykliczną do wykonania w tle")
            sub = input("Wybierz [1-2]: ").strip()
            if sub == "1":
                snap = WORKER.get_status_snapshot()
                print(f"  Aktywny wątek: {WORKER.is_alive()}")
                print(f"  Saldo monitora: {snap['current_balance']:.2f} PLN (Próg alertu: {snap['low_balance_threshold']:.2f} PLN)")
                print(f"  Cykle kontrolne: {snap['ticks_count']} | Przetworzone płatności: {snap['processed_payments']}")
            elif sub == "2":
                pay_id = get_non_empty_string("ID płatności (np. SUB-01): ")
                title = get_non_empty_string("Nazwa płatności (np. Internet): ")
                amount = float(get_non_empty_string("Kwota PLN: "))
                try:
                    WORKER.add_scheduled_payment(pay_id, title, amount)
                    print(f"Dodano płatność '{title}' ({amount:.2f} PLN) do kolejki monitora w tle.")
                except ValueError as e:
                    print(f"[BŁĄD] {e}")
            return True
        case "9":
            print("\n--- POTOK PŁATNOŚCI CYKLICZNYCH ---")
            print("1. Uruchom 2 harmonogramy producentów")
            print("2. Wyślij pojedyncze zlecenie płatności do kolejki potoku")
            print("3. Podgląd statystyk i bilansu potoku")
            sub = input("Wybierz [1-3]: ").strip()
            if sub == "1":
                PIPELINE.refresh_balances()
                schedules = {
                    "Media": [
                        {"account_id": 1, "category": "Prąd", "amount_pln": 120.0},
                        {"account_id": 1, "category": "Internet", "amount_pln": 65.0},
                    ],
                    "Subskrypcje": [
                        {"account_id": 1, "category": "Muzyka", "amount_pln": 25.0},
                        {"account_id": 1, "category": "Chmura", "amount_pln": 15.0},
                    ],
                }
                schedulers = PIPELINE.start_schedulers(schedules)
                for s in schedulers:
                    s.join(timeout=3.0)
                time.sleep(0.35)
                MANAGER = load_manager()
                WORKER.update_balance(MANAGER.calculate_total_balance())
                stats = PIPELINE.get_stats()
                print(
                    f"Zakończono pakiet: wyprodukowano={stats['produced_count']}, "
                    f"zapisano w SQLite={stats['saved_count']}, błędy={stats['error_count']}."
                )
            elif sub == "2":
                PIPELINE.refresh_balances()
                acc_id = get_int_input("ID konta [np. 1]: ", min_val=1)
                cat = get_non_empty_string("Kategoria płatności: ")
                amt = float(get_non_empty_string("Kwota PLN: "))
                ok = PIPELINE.submit_payment({"account_id": acc_id, "category": cat, "amount_pln": amt}, timeout=0.5)
                if not ok:
                    print("[OSTRZEŻENIE] Kolejka potoku jest pełna — odrzucono zlecenie.")
                else:
                    time.sleep(0.3)
                    MANAGER = load_manager()
                    WORKER.update_balance(MANAGER.calculate_total_balance())
                    print("Przekazano zlecenie do potoku przetwarzania.")
            elif sub == "3":
                stats = PIPELINE.get_stats()
                print(f"  Wyprodukowano zleceń : {stats['produced_count']}")
                print(f"  Zaakceptowano        : {stats['accepted_count']}")
                print(f"  Zapisano w SQLite    : {stats['saved_count']} (paczki: {stats['flush_count']})")
                print(f"  Odrzucone błędy      : {stats['error_count']}")
                print(f"  Procesor / Pisarz    : {stats['processors_alive']} / {stats['writer_alive']}")
            return True
        case "10" | "q" | "exit":
            print("Zamykanie programu i opróżnianie potoku wątków...")
            return False
        case _:
            print("Nieznana opcja. Wybierz 1-10.")
            return True


def print_menu() -> None:
    print("\n" + "=" * 56)
    print(" ASYSTENT BUDŻETU DOMOWEGO (LEDGERFLOW PIPELINE)")
    print("=" * 56)
    print(f" Dostępne Saldo: {MANAGER.calculate_total_balance():.2f} PLN")
    print("-" * 56)
    print("1. Wyświetl rejestr i saldo portfela")
    print("2. Dodaj Wydatek")
    print("3. Dodaj Przychód")
    print("4. Eksportuj rejestr do CSV")
    print("5. Szukaj transakcji (Filtr SQL + Sortowanie)")
    print("6. Raporty analityczne (JOIN / GROUP BY / HAVING)")
    print("7. Rachunki i Przelew między kontami (ACID)")
    print("8. Monitor budżetu i płatności cykliczne (Wątek tła)")
    print("9. Potok płatności cyklicznych (Producent-Konsument)")
    print("10. Wyjście z programu")
    print("-" * 56)


def main() -> None:
    WORKER.start()
    PIPELINE.start()
    try:
        running = True
        while running:
            display_pending_alerts()
            print_menu()
            user_choice = input("Wybierz opcję [1-10]: ")
            running = handle_menu_choice(user_choice)
    finally:
        WORKER.stop(timeout=1.0)
        PIPELINE.shutdown()


if __name__ == "__main__":
    main()