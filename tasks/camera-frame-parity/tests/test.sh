#!/usr/bin/env bash
# The submitted graph is loaded and run as nobody; only root can touch the reward directory.
set -uo pipefail
mkdir -p /logs/verifier
chmod 700 /logs/verifier
echo -n 0 > /logs/verifier/reward.txt

work=$(mktemp -d)
chown nobody:nogroup "$work"
chmod -R a+rX /app /tests
cd /tests
PYTHONDONTWRITEBYTECODE=1 HOME="$work" \
  setpriv --reuid nobody --regid nogroup --clear-groups --no-new-privs \
  python3 -m pytest test_outputs.py -p no:cacheprovider --ctrf "$work/ctrf.json"
rc=$?

[ -f "$work/ctrf.json" ] && [ ! -L "$work/ctrf.json" ] && cp "$work/ctrf.json" /logs/verifier/ctrf.json
[ $rc -eq 0 ] && echo -n 1 > /logs/verifier/reward.txt
exit 0
