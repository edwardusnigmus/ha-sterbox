# Sterbox HA API Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://github.com/hacs/integration)
[![GitHub release](https://img.shields.io/github/release/edwardusnigmus/ha-sterbox.svg)](https://github.com/edwardusnigmus/ha-sterbox/releases)
[![HA Version](https://img.shields.io/badge/Home%20Assistant-2025.8+-blue.svg)](https://www.home-assistant.io)

## Co nowego w 1.2.1

- **Poprawka: ostrzeżenie „Detected blocking call to open” w logu.** Wersja integracji jest odczytywana z pliku poza główną pętlą Home Assistant. Działanie encji i sterowników się nie zmienia.

## Co nowego w 1.2.0

**Przed aktualizacją zrób kopię zapasową Home Assistant.** Powrót do 1.1.x wymaga jej przywrócenia: starsza wersja nie uruchomi sterowników zapisanych przez 1.2.0.

- **Stałe identyfikatory zmiennych.** Encja nie zależy już od nazwy zmiennej w sterowniku. Zmiana zmiennej, np. „góra” w rolecie, zachowuje encję, historię, obszar i automatyzacje.
- Przejście następuje samo przy pierwszym starcie. entity_id istniejących encji się nie zmieniają.
- Import „Zastąp” rozpoznaje istniejące zmienne po numerze, nazwie i obwodzie, więc przywrócenie kopii nie kasuje encji.
- Po zmianie typu zmiennej, np. switch na przycisk, stara encja jest usuwana.
- Sterownik dodany w starszej wersji dostaje identyfikator (adres IP), więc nie da się go dodać drugi raz.
- Dwie zmienne o tym samym obwodzie tworzą dwie encje. Wcześniej druga była pomijana.

## Co nowego w 1.1.12

- **Czas ruchu rolety.** Bez sygnałów feedback HA pokazuje otwieranie lub zamykanie najwyżej przez podany czas (domyślnie 60 s). Wcześniej po zatrzymaniu przyciskiem na ścianie pokazywał ruch bez końca.
- Ruch uruchomiony przyciskiem na ścianie jest widoczny po zejściu z krańcówki.
- Otwieranie z pozycji zamkniętej jest pokazywane do końca, a nie tylko do zejścia z krańcówki dolnej.
- Panel opisuje stan rolety słownie i pokazuje „◐ pośrodku, ostatnio w górę” zamiast ❓.

Czas ruchu dotyczy tylko tego, co pokazuje HA. Integracja nie zatrzymuje po nim rolety. Zapisanych rolet nie trzeba zmieniać.

## Co nowego w 1.1.9

- **Poprawka: druga karta panelu nie kasuje zmiennych.** Zapis zrobiony ze starej listy jest odrzucany, panel wczytuje aktualną listę, a wypełniony formularz zostaje do ponownego zapisu. Dotyczy zmiennych, grup i importu.
- Okna ⚙️ i „Zmień konfigurację” nie przywracają listy zmiennych z chwili ich otwarcia.
- Zmiana zapisana w jednej karcie pojawia się od razu w pozostałych, o ile nie ma w nich otwartego formularza.
- Grupy i przypisane do nich zmienne zapisują się razem.

Po aktualizacji odśwież otwarte karty panelu. Stara karta nie zapisze zmian w zmiennych.

## Co nowego w 1.1.8

- **Poprawka: złe hasło nie zasypuje sterownika logowaniami.** Po trzech nieskutecznych próbach przerwy rosną do 5 minut. Zakładka Status pokazuje wtedy „brak danych po zalogowaniu — sprawdź hasło”.
- Gdy sterownik był wyłączony lub niedostępny, logowanie po jego powrocie następuje bez dodatkowej przerwy.
- Zmienna, dla której sterownik zwraca `er`, nie wywołuje ponownego logowania.
- Dodawanie sterownika i „Zmień konfigurację” sprawdzają hasło próbnym odczytem. Wcześniej złe hasło mogło zostać przyjęte.

## Co nowego w 1.1.7

- **Poprawka: polecenie po wygaśnięciu sesji.** Integracja sama się loguje i wysyła polecenie jeszcze raz. Wcześniej pierwsze kliknięcie po wygaśnięciu sesji kończyło się błędem.
- Gdy sterownik nie odpowie na polecenie, integracja sprawdza sesję odczytem tej samej zmiennej. Ponawia tylko wtedy, gdy sesja wygasła, czyli gdy polecenie na pewno się nie wykonało. W pozostałych przypadkach pokazuje błąd i nie ryzykuje drugiego impulsu.

## Co nowego w 1.1.6

- **Poprawka: pole liczbowe w tabeli panelu nie wysyła niczego samo.** Wcześniej kliknięcie w pole i wyjście z niego wysyłało do sterownika minimum zakresu, a Enter mógł wysłać wartość dwa razy.
- Wartość wychodzi tylko po naciśnięciu Enter lub ✓. Esc czyści pole.
- Pole jest puste, dopóki nic nie wpiszesz. Po wysłaniu szary tekst pokazuje ostatnią wartość wysłaną z panelu.
- Wartość spoza zakresu nie jest wysyłana, a panel pokazuje błąd.

## Co nowego w 1.1.5

- **Poprawka: wartość `0` w rolecie.** `0` wybrane dla góry, dołu lub stopu zapisywało się i wysyłało jako `1`. Teraz `0`, `1` i `2` działają dokładnie tak, jak wybrano.
- Tak samo naprawione: maksimum `0` w liczbie (zapisywało się jako `100`) i czas potwierdzenia `0` w przełączniku (zapisywał się jako 5 s; `0` wyłącza kontrolę).
- Panel nie pozwala zapisać liczby, w której maksimum nie jest większe od minimum.

Zapisane zmienne się nie zmieniają. Kto wcześniej wybrał `0`, musi otworzyć zmienną, wybrać `0` i zapisać ponownie.

## Co nowego w 1.1.4

- **Poprawka: błąd odczytu nie zostawia starej wartości.** Gdy sterownik w 3 kolejnych odczytach zwróci `er`, puste pole albo tekst zamiast liczby, wartość jest usuwana. Czujnik staje się niedostępny, a roleta bez działającej krańcówki dolnej ma stan nieznany. Pozostałe encje działają dalej.
- Panel pokazuje ⚠ przy zmiennej, której sterownik nie podaje, a w zakładce Status liczbę takich zmiennych.
- Po poprawnym odczycie wartość wraca sama.

## Co nowego w 1.1.3

- **STOP nie czeka w kolejce.** Idzie przed innymi poleceniami i kasuje czekające ruchy tej samej rolety. Czeka najwyżej na polecenie, które jest właśnie wysyłane.
- **Brak spóźnionych poleceń.** Polecenie, którego nie da się wysłać w 5 s, przepada z komunikatem błędu. Nie dotyczy to STOP.
- Nowy ruch rolety zastępuje jej starszy, jeszcze niewysłany.
- Światła i inne polecenia idą na zmianę z serią rolet, więc nie czekają na jej koniec.

## Co nowego w 1.1.2

- **Poprawka: polecenie jest wysyłane tylko raz.** Gdy sterownik zerwał połączenie bez odpowiedzi, biblioteka HTTP sama powtarzała zapis, co mogło dać drugi impuls.
- Brak odpowiedzi na polecenie ma osobny komunikat: polecenie mogło się wykonać, więc trzeba sprawdzić stan przed ponowieniem.

## Co nowego w 1.1.1

- **Poprawka: zanik sterownika jest widoczny w HA.** Po ok. 30 s bez poprawnego odczytu encje stają się niedostępne. Wcześniej pokazywały ostatni znany stan bez końca.
- Po pierwszym poprawnym odczycie encje wracają same, z wartościami odczytanymi od nowa.
- Awaria sterownika nie blokuje już integracji serią 5 logowań. Kolejna próba następuje po kilku sekundach.
- Panel nie pokazuje starych wartości sterownika, który nie odpowiada.
- Seria błędów połączenia daje jedno ostrzeżenie w logu zamiast wpisu przy każdej próbie.

Gdy encje są niedostępne, przyciski rolet i przełączników w HA nie działają. Sterownik bez żadnej zmiennej odczytu nie jest sprawdzany.

## Co nowego w 1.1.0

- **Panel na żywo** — wartości i stan online w panelu zmieniają się same, bez odświeżania strony i bez odpytywania backendu co 5 s.
- **Zmień konfigurację** (Ustawienia → Sterbox → ⋮) — zmiana adresu IP lub hasła ze sprawdzeniem połączenia; zmienne i ustawienia zostają.
- **Test połączenia przy dodawaniu** — Sterbox, który nie odpowiada, nie zostanie dodany z błędnym adresem.
- **Stan po restarcie HA** — number pokazuje ostatnią wysłaną wartość, switch bez feedbacku ostatni znany stan.
- **Bez „duchów”** — usunięcie zmiennej w panelu usuwa też jej encję z Home Assistant.
- **Diagnostyka** — Ustawienia → Sterbox → ⋮ → Pobierz diagnostykę (hasło ukryte).
- Roleta w panelu pokazuje ruch (⬆/⬇) z feedbacku otwierania/zamykania.
- ⚙️ Konfiguruj zawiera teraz tylko nazwę i interwały; IP i hasło są w „Zmień konfigurację”.

## Co nowego w 1.0.7

- Poprawka: switch z feedbackiem pokazuje teraz rzeczywisty stan odczytany z PLC (wcześniej tylko stan „oczekiwany” po kliknięciu).
- Poprawka: ten sam obwód @gcd użyty w kilku encjach (np. krańcówka rolety i osobny binary_sensor) zasila wszystkie te encje i jest odpytywany z najszybszym z ich priorytetów.
- Nieudane polecenie (switch, przycisk, roleta, liczba) pokazuje w HA komunikat błędu zamiast cicho nic nie robić.
- Roleta z krańcówkami pokazuje stan pewny — HA wyszarza np. „otwórz” przy otwartej rolecie.
- Encje odświeżają stan tylko przy zmianie wartości — mniejsze obciążenie HA przy odpytywaniu co 1 s.
- Hasło jest kodowane w adresie (znaki &, #, spacja działają) i maskowane w logach.
- Kontrola potwierdzenia switcha działa w tle — wywołanie usługi kończy się od razu.
- Kod dostosowany do aktualnych zaleceń Home Assistant (runtime_data, config_entry w coordinatorze, PARALLEL_UPDATES).

## Co nowego w 1.0.6

- Zapis z panelu przeładowuje integrację najwyżej raz, i tylko gdy to potrzebne. Priorytet, grupa, przerwa między paczkami i tolerancja błędów działają od razu, bez restartu encji.
- Edycja przez ⚙️ (opcje integracji) nie resetuje już proaktywnego re-auth ani tolerancji błędów i sama przeładowuje integrację po zapisie.
- Panel i jego API dostępne tylko dla administratorów HA (panel zawiera hasła i steruje wyjściami PLC).
- Poprawione tłumaczenia formularzy (polski i angielski).
- Poprawiona instalacja przez HACS (pliki pobierane bezpośrednio z wydania).
- Wymagany Home Assistant 2025.8 lub nowszy.

## Co nowego w 1.0.5

- Współdzielona sesja HTTP z Home Assistant (zamiast własnej) — mniej ryzyka wycieków połączeń
- Blokada dodania tego samego Sterboxa dwa razy (unique_id po adresie IP)
- Uporządkowany kod: usunięte duplikaty, scalone funkcje wersjonowania
- Obsługa przekroczenia czasu odpowiedzi — krótkie przerwy nie powodują już niedostępności encji

## Funkcje

- Odczyt zmiennych analogowych (`@gca` → `sensor`) i cyfrowych (`@gcd` → `binary_sensor`)
- Zapis cyfrowy (`@scd` → `switch`, `switch_fb`, `button`) i analogowy (`@sca` → `number`)
- Rolety (`cover`) z pełną obsługą stanów: krańcówki + feedback ruchu (animacja otwierania/zamykania)
- Switch z feedbackiem — stan zawsze aktualny z PLC, reaguje na fizyczne włączniki
- Panel boczny do zarządzania zmiennymi bez edycji YAML
- Priorytety odpytywania (wysoki/średni/niski) z osobnymi interwałami
- Grupowanie zmiennych w panelu
- Import/Export konfiguracji JSON
- Proaktywne odświeżanie sesji HTTP (zapobiega wygasaniu sesji)
- Tolerancja błędów — encje nie stają się niedostępne przy przerwach krótszych niż ok. 30 s
- Hasło opcjonalne — Sterboxy bez autoryzacji działają od razu
- Wartości na żywo w panelu, zmiana IP/hasła z poziomu HA, diagnostyka
- Obsługa wielu instancji Sterboxa

## Instalacja przez HACS

1. HACS → **Custom repositories** → dodaj `https://github.com/edwardusnigmus/ha-sterbox` → kategoria **Integration**
2. Zainstaluj **Sterbox HA API Integration**
3. Restart Home Assistant
4. **Ustawienia → Integracje → Dodaj integrację → Sterbox**

## Instalacja ręczna

Pobierz `sterbox_vX.Y.Z.zip` z [wydań](https://github.com/edwardusnigmus/ha-sterbox/releases), rozpakuj w katalogu `/config` (archiwum zawiera ścieżkę `custom_components/sterbox/`) i zrestartuj HA.

Panel boczny **Sterbox** jest widoczny tylko dla administratorów.

## Konfiguracja

Po dodaniu integracji panel boczny **Sterbox** pojawia się automatycznie w menu HA.

### Typy zmiennych

| Obwód | Typ encji | Opis |
|-------|-----------|------|
| `@gca` | `sensor` | Odczyt analogowy — temperatura, napięcie, itp. |
| `@gcd` | `binary_sensor` | Odczyt cyfrowy — czujnik ON/OFF |
| `@scd` | `switch` | Zapis cyfrowy — włącz/wyłącz |
| `@scd` | `switch_fb` | Zapis cyfrowy + potwierdzenie stanu z `@gcd` |
| `@scd` | `button` | Jednorazowy impuls (0/1/2=toggle) |
| `@sca` | `number` | Zapis analogowy — suwak lub pole tekstowe |
| — | `cover` | Roleta — pełna obsługa stanów |

### Konfiguracja rolety

Roleta obsługuje cztery opcjonalne sygnały zwrotne z PLC:

| Pole | Obwód | Efekt w HA |
|------|-------|------------|
| Krańcówka góra | `@gcd` | Ikona 🔓 gdy roleta na górze |
| Krańcówka dół | `@gcd` | Ikona 🔒 gdy roleta na dole |
| Feedback otwierania | `@gcd` | Animacja ⬆ Otwieranie... podczas ruchu |
| Feedback zamykania | `@gcd` | Animacja ⬇ Zamykanie... podczas ruchu |

Z feedbackiem ruch jest pokazywany w czasie rzeczywistym z PLC. Bez niego integracja ustala go sama:

| Sytuacja | Stan w HA |
|----------|-----------|
| Polecenie góra lub dół z HA | otwieranie / zamykanie |
| Zejście z krańcówki dolnej / górnej | otwieranie / zamykanie, także z przycisku na ścianie |
| Dojazd do krańcówki | otwarta / zamknięta |
| Minął **czas ruchu**, obie krańcówki 0 | otwarta, w panelu „◐ pośrodku” |

Czas ruchu: pełny przejazd plus kilka sekund, od 1 do 600, domyślnie 60. Po jego upływie nic nie jest wysyłane do rolety.

Wartość wysyłana dla góry, dołu i stopu:

| Wartość | Działanie | Kiedy używać |
|---------|-----------|--------------|
| `2` | zmienia stan wejścia na przeciwny | program daje impuls po każdej zmianie |
| `1` | włącza zmienną | program sam ją potem zeruje |
| `0` | wyłącza zmienną | np. STOP, gdy roleta jedzie, dopóki zmienna ma `1` |

### Priorytety odpytywania

Każda zmienna ma przypisany priorytet:
- 🔴 **Wysoki** — co `interval_high` sekund (domyślnie 1s)
- 🟡 **Średni** — co `interval_medium` sekund (domyślnie 5s)
- 🔵 **Niski** — co `interval_low` sekund (domyślnie 10s)

## Wymagania

- Home Assistant 2025.8+
- Sterbox z dostępem HTTP w sieci lokalnej

## Autor

**ENIGMA** · [GitHub](https://github.com/edwardusnigmus/ha-sterbox)
