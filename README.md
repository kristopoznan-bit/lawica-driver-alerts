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
   - opcjonalnie `FR24_API_TOKEN` (oficjalny klucz API Flightradar24)
   - opcjonalnie `LAWICA_JSON_URL` (jeśli tablica lotniska ładuje dane z osobnego endpointu JSON)
3. Gotowy harmonogram w `.github/workflows/check_flights.yml` będzie sprawdzał loty co 10 minut w ciągu dnia.

## Uwaga o źródłach danych (Flightradar24 + Ławica)
- **Flightradar24**: Strona WWW Flightradar24 jest chroniona przed automatycznym scrapingiem. Program korzysta z **oficjalnego API Flightradar24** (`FR24_API_TOKEN`) oraz opcjonalnie z darmowego **OpenSky Network**, bez omijania zabezpieczeń.
- **Strona lotniska Poznań-Ławica**: `LawicaWebsiteSource` obsługuje zarówno HTML, jak i JSON (`lawica_json_url`). Jeśli strona lotniska renderuje tablicę przylotów przez JavaScript, wskaż w `lawica_json_url` adres JSON z zakładki Network przeglądarki.
