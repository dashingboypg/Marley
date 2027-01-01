#!/bin/bash
# The one command to update the server:   cd ~/Marley && git pull && bash update.sh
# Safe to run any number of times. Never touches your secrets or the state-* folders.
set -e
cd "$(dirname "$0")"
# the "bot" command
sudo cp bot_command.sh /usr/local/bin/bot && sudo chmod +x /usr/local/bin/bot
# the service template for "bot start NAME" (only if it is missing)
[ -f /etc/systemd/system/superbot@.service ] || { sudo cp superbot@.service /etc/systemd/system/ && sudo systemctl daemon-reload; }
# python packages
if [ -d venv ]; then venv/bin/pip install -q -r requirements.txt; else echo "no venv yet: python3 -m venv venv && venv/bin/pip install -r requirements.txt"; fi
# settings out of AWS secrets into each bot's own file (safe to repeat; adds only, deletes nothing)
if [ -d venv ]; then venv/bin/python migrate_settings.py || echo "settings migration skipped (see the message above)"; fi
# the login server, if installed
if systemctl list-unit-files 2>/dev/null | grep -q '^marley-api'; then sudo systemctl restart marley-api && echo "login server restarted"; fi
echo
cat VERSION
echo "When your bots run fine on the new layout, remove the duplicate secrets:  venv/bin/python migrate_settings.py --cleanup"
echo "Bots keep running the OLD code until restarted:  bot restart NAME   (keeps the grid: its orders are laid again at the saved prices; bot fresh NAME = a NEW grid at today's price)"
