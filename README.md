# Powiadomienia dla kierowcy – Lotnisko Poznań-Ławica (POZ)

Program monitoruje przyloty na lotnisko **Poznań-Ławica (POZ / EPPO)**, wykrywa **fale przylotów** (kilka samolotów wychodzących w podobnym czasie) oraz **opóźnienia / odwołania**, a następnie wysyła powiadomienia push na telefon kierowcy (**ntfy** lub **Telegram**).

## Dlaczego „fale” i czas wyjścia pasażerów?
Sama godzina lądowania nie mówi jeszcze, kiedy pasażerowie wyjdą przed terminal:
- **Loty Schengen**: pasażerowie pojawiają się przy wyjściu ok. **15 min** po lądowaniu.
- **Loty spoza Schengen** (np. Wielka Brytania, Turcja, Egipt): kontrola paszportowa + bagaż to ok. **30 min** po lądowaniu.
- Gdy na postoju czeka wielu kierowców, pojedynczy mały samolot często nie daje kursu. Program grupuje loty, których pasażerowie wyjdą z hali w oknie **30 minut**, i podpowiada dokładną godzinę: **„Podstaw się na HH:MM”**.

## Szybki start (test offline)
1. Skopiuj `config.example.json` do `config.json`.
2. Uruchom test demo w konsoli:
   ```bash
   python main.py --demo --dry-run
   python main.py --demo --summary --dry-run
   ```
3. Aby dostać testowe powiadomienie od razu na telefon:
   - Zainstaluj darmową aplikację **ntfy** (Android / iPhone) i zasubskrybuj wymyślony przez siebie temat, np. `lawica-janek-9482`.
   - Wpisz ten temat w `config.json` (`notifications.ntfy.topic`) i uruchom:
   ```bash
   python main.py --demo
   ```

## Jak uruchamiać bez własnego serwera?

### Opcja A: Bezpośrednio na telefonie z Androidem (Termux + ntfy lub lokalne powiadomienia)
1. Zainstaluj z **Google Play** lub **F-Droid**:
   - **ntfy** (najwygodniejsze powiadomienia push na ekran blokady)
   - **Termux** (z F-Droid) — oraz opcjonalnie **Termux:API**, jeśli chcesz lokalnych powiadomień Androida (`notifications.termux_local.enabled: true`) bez internetu dla samego komunikatu.
2. W Termux zainstaluj Pythona:
   ```bash
   pkg update && pkg install python
   ```
3. Skopiuj folder `lawica-driver-alerts` na telefon, przejdź do niego i skopiuj `config.example.json` do `config.json`.
4. Uruchom skrypt z blokadą usypiania:
   ```bash
   chmod +x scripts/termux_start.sh
   ./scripts/termux_start.sh
   ```
   W ustawieniach baterii Androida wyłącz oszczędzanie baterii dla **Termux** (i **ntfy**), żeby system nie zatrzymywał monitoringu w tle.

### Opcja B: Darmowa chmura GitHub Actions (Android i iPhone, zero własnego serwera)
1. Wrzuć ten folder do prywatnego repozytorium na GitHubie.
2. W ustawieniach repozytorium (**Settings -> Secrets and variables -> Actions**) dodaj:
   - `NTFY_TOPIC` (albo `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`)
   - `AIRLABS_API_KEY` (darmowy klucz z `airlabs.co` — ok. 1000 zapytań/mies. bez karty płatniczej; zwraca tablicę przylotów i opóźnienia dla `POZ`)
   - opcjonalnie `FR24_API_TOKEN` (oficjalny klucz API Flightradar24)
3. Gotowy harmonogram w `.github/workflows/check_flights.yml` sprawdza przyloty co 30 minut w ciągu dnia (ok. 32 zapytania/dzień, mieści się w darmowym limicie AirLabs). Możesz też w zakładce **Actions** uruchomić tryb testowy (`demo: true`), żeby od razu sprawdzić powiadomienie na telefonie.

## Uwaga o źródłach danych (AirLabs + Flightradar24 + Ławica)
- **AirLabs (`AIRLABS_API_KEY`)**: najprostsze darmowe źródło z rozkładem przylotów i opóźnieniami dla `POZ`.
- **Flightradar24 (`FR24_API_TOKEN`)**: strona WWW Flightradar24 jest chroniona przed automatycznym scrapingiem, więc program korzysta z oficjalnego API Flightradar24.
- **Strona lotniska Poznań-Ławica**: `poznanairport.pl` używa ochrony anty-botowej Cloudflare, dlatego domyślnie w chmurze ten adapter jest wyłączony (można go włączyć ręcznie lub podać własny `LAWICA_JSON_URL`).
