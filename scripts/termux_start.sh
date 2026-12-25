#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

cd "$(dirname "$0")/.."

if [ ! -f config.json ]; then
  cp config.example.json config.json
  echo "Utworzono config.json — wpisz swoj temat ntfy lub dane Telegrama."
fi

# Zapobiega usypianiu procesu przez Androida po zablokowaniu ekranu
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || true
fi

echo "Startuje monitor przylotow Poznan-Lawica (POZ) co 5 minut..."
python main.py --watch --interval 300
