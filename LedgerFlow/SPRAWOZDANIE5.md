# Sprawozdanie z Zadania Laboratoryjnego nr [5]
**Przedmiot:** Programowanie w języku Python (`IwIK-S1`)  
    **Projekt:** [NAZWA PROJEKTU, np. CineStream / BrewMaster]  
**Zespół (Autorzy):**  
1. Oskar Ogonek (nr albumu: 164856) – login Git: `ogoniasty0`
2. Karol Zegartowski (nr albumu: 164892) – login Git: `KarolZegartowski`
2. Bartosz Rączka (nr albumu: 164872) – login Git: `braczka34`    
**Data oddania:** [8.12.2026]  

---

## 1. Cel i Zakres Inżynierski Zadania
Zaimplementowanie potoku Producent-Konsument, bezpieczne zamknięcie bez utraty danych, odporność na bląd (w przypadku bledu nie zatrzymuje sie program tylko przechodzi do następnego poprawnego polecenia)
---

## 2. Architektura Rozwiązania i Struktura Modułów
*(Wykaz zrealizowanych plików w katalogu `src/` wraz z przypisaniem ich odpowiedzialności).*
* `src/validators.py` – Walidacja danych/obsluga bledow.
* `src/services.py` – Wartswa aplikacji pośrednicząca między interfejsem a bazą danych i logiką.
* `src/main.py` – Glówny plik wykonawczy
* `src/database.py` – Dostęp do relacyjnej bazy danych
* `src/manager.py` – Logika zarządzania kontem
* `src/migrate.py` – Skrypt migracyjny
* `src/models.py` – Klasy domenowe
* `src/storage.py` – Zapis transakcji, eksport do CSV
* `src/test-database.py` – Automatyczne testy wykonanych zmian

---

## 3. Kluczowy Fragment Kodu i Uzasadnienie Inżynierskie
*(Wybrany, najważniejszy lub najciekawszy fragment kodu źródłowego zrealizowany w tym etapie – maksymalnie 15–25 linii).*

```python
def record_rejected_full(self, source_name: str, payment: dict[str, Any]) -> None:
        with self._lock:
            self._rejected_full_count += 1
        self._push_alert(
            f"[KOLEJKA PEŁNA] Producent '{source_name}' odrzucił płatność '{payment.get('category', '?')}'."
        )
```

**Uzasadnienie wyboru:**  
Odrzucenie platnosci w przypadku pelnej kolejki

---

## 4. Scenariusze Weryfikacji i Wyniki Testów
*(Dowód działania programu w konsoli. Należy przedstawić przynajmniej dwa scenariusze).*

### Scenariusz A: Ścieżka poprawna (Happy Path)
* **Dane wejściowe:** uruchomione 2 harmonogramy producentów
* **Oczekiwany i uzyskany wynik:**
```Zakończono pakiet: wyprodukowano=5, zapisano w SQLite=4, błędy=1.
```

### Scenariusz B: Obsługa błędów i wartości brzegowych
* **Dane wejściowe (błędne):** nieistniejące id konta 
* **Reakcja programu:**
```!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
 POWIADOMIENIA Z WĄTKÓW W TLE:
  >> [BŁĄD POTOKU] Odrzucono płatność {'account_id': 999, 'category': 'zakupy', 'amount_pln': 55.0}: Nieznane konto docelowe o ID 999.
!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!
```
---

## 5. Podział Pracy w Zespole
*(Precyzyjne i uczciwe rozliczenie wkładu obu członków zespołu – weryfikowane z historią commitów `git log`).*
* **[Oskar Ogonek]:**
  * Odpowiedzialność za moduły: `src/...`
  * Zaimplementowane funkcjonalności: [...]
  * Liczba wykonanych commitów: 1
* **[Bartosz Rączka]:**
  * Odpowiedzialność za moduły: `src/...`
  * Zaimplementowane funkcjonalności: [...]
  * Liczba wykonanych commitów: [1]
* **[Karol Zegartowski]:**
  * Odpowiedzialność za moduły: `src/...`
  * Zaimplementowane funkcjonalności: [1]
  * Liczba wykonanych commitów: [...]
