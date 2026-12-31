#!/bin/bash
# /usr/local/bin/bot : control Superbot per secret name
D=/home/ec2-user/Marley
PY=$D/venv/bin/python
cmd="$1"; name="$2"
need() { [ -n "$name" ] || { echo "usage: bot $cmd SECRET_NAME"; exit 1; }; }
case "$cmd" in
  start)   need; sudo systemctl enable --now "superbot@$name" && echo "started $name" ;;
  restart) need
           if [ "$3" = "--keep-orders" ]; then
             sudo systemctl restart "superbot@$name" && echo "restarted $name (orders stay as they are)"
           else
             sudo systemctl stop "superbot@$name"
             cd "$D" && "$PY" cancel_orders.py "$name" --live --yes
             sudo systemctl start "superbot@$name" && echo "restarted $name: orders cancelled, grid laid again from your position and settings"
           fi ;;
  repair)  need
           # keeps every saved price: cancels only this bot's own orders, and only if Delta and the bot's record agree
           if [ "$3" = "--check" ]; then cd "$D" && "$PY" repair_grid.py "$name" --live; exit $?; fi
           sudo systemctl stop "superbot@$name"
           cd "$D" && "$PY" repair_grid.py "$name" --live --yes; rc=$?
           sudo systemctl start "superbot@$name"
           if [ $rc -eq 0 ]; then echo "repaired $name: orders laid again at the saved prices"; else echo "(bot started again as it was; its orders are as they were)"; exit $rc; fi ;;
  stop)    need
           sudo systemctl disable --now "superbot@$name"
           if [ "$3" = "--keep-orders" ]; then
             echo "stopped $name (orders left on Delta)"
           else
             cd "$D" && "$PY" cancel_orders.py "$name" --live --yes && echo "stopped $name and cancelled its pending orders"
           fi ;;
  status)  need; systemctl status "superbot@$name" --no-pager ;;
  logs)    need; journalctl -u "superbot@$name" -n 100 -f --no-pager ;;
  preview) need; cd "$D" && "$PY" superbot_run.py --secret "$name" --live --preview ;;
  list)    systemctl list-units 'superbot@*' --no-pager ;;
  *) echo "usage: bot start|restart|repair|stop|status|logs|preview NAME   |   bot list"
     echo "       bot repair NAME   (lay the orders again at the SAVED prices; bot repair NAME --check only looks)"; echo "       bot stop NAME --keep-orders   (stop without cancelling orders)"; echo "       bot restart NAME --keep-orders   (restart and keep the live orders and old grid)" ;;
esac
