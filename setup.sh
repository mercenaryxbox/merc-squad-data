#!/bin/bash
# Sets up the stats publisher for the clan app. Run as your normal user, not with sudo.
set -e
for t in git python3 ssh-keygen crontab curl; do
  command -v "$t" >/dev/null || { echo "Missing: $t. Install it, then run this again."; exit 1; }
done
D="$HOME/merc-publisher"
mkdir -p "$D"
curl -fsSL https://raw.githubusercontent.com/mercenaryxbox/merc-squad-data/main/publish.py -o "$D/publish.py"
NEW=
[ -f "$D/key" ] || NEW=1
[ -f "$D/key" ] || ssh-keygen -q -t ed25519 -N "" -C "merc-pi-publisher" -f "$D/key"
LINE="*/5 * * * * /usr/bin/python3 $D/publish.py >$D/log.txt 2>&1"
( crontab -l 2>/dev/null | grep -vF "$D/publish.py" || true; echo "$LINE" ) | crontab -
if [ -z "$NEW" ]; then
  python3 "$D/publish.py"
  echo "Updated. Nothing else to do."
  exit 0
fi
echo
echo "Done. Send Claude this line (it is the public half of the key, safe to share):"
echo
cat "$D/key.pub"
