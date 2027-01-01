#!/bin/bash
# /usr/local/bin/bot : control Superbot per secret name
D=/home/ec2-user/Marley
PY=$D/venv/bin/python
cmd="$1"; name="$2"
need() { [ -n "$name" ] || { echo "usage: bot $cmd SECRET_NAME"; exit 1; }; }
case "$cmd" in
  start)   need; sudo systemctl enable --now "superbot@$name" && echo "started $name" ;;
  restart|repair) need
           # the grid is kept: the bot's own orders are cancelled and laid again at the SAVED prices (no new grid, nothing moves to today's price)
           if [ "$3" = "--keep-orders" ]; then
             sudo systemctl restart "superbot@$name" && echo "restarted $name (orders stay as they are)"; exit $?
           fi
           if [ "$3" = "--check" ]; then cd "$D" && "$PY" repair_grid.py "$name" --live; exit $?; fi
           sudo systemctl stop "superbot@$name"
           cd "$D" && "$PY" repair_grid.py "$name" --live --yes; rc=$?
           sudo systemctl start "superbot@$name"
           if [ $rc -eq 0 ]; then echo "$cmd done for $name: orders laid again at the saved prices"; else echo "(bot started again as it was; its orders are as they were. If it has no grid yet it lays one now.)"; fi
           [ $rc -eq 3 ] && exit 0; exit $rc ;;
  fresh)   need
           # a NEW grid at today's price (the only command that moves the grid)
           sudo systemctl stop "superbot@$name"
           cd "$D" && "$PY" repair_grid.py "$name" --live --yes --fresh; rc=$?
           sudo systemctl start "superbot@$name"
           if [ $rc -eq 0 ]; then echo "fresh grid for $name: laid at today's price from your position"; else echo "(bot started again as it was)"; exit $rc; fi ;;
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
  *) echo "usage: bot start|restart|repair|fresh|stop|status|logs|preview NAME   |   bot list"
     echo "       bot restart NAME = bot repair NAME   (keeps the saved prices; --check only looks)"; echo "       bot fresh NAME   (a NEW grid at today's price: the only command that moves the grid)"; echo "       bot stop NAME --keep-orders   (stop without cancelling orders)"; echo "       bot restart NAME --keep-orders   (restart and keep the live orders and old grid)" ;;
esac
