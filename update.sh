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
# the login server, if installed
if systemctl list-unit-files 2>/dev/null | grep -q '^marley-api'; then sudo systemctl restart marley-api && echo "login server restarted"; fi
echo
cat VERSION
echo "Bots keep running the OLD code until restarted:  bot restart NAME   (cancels its orders and lays the grid again)"
