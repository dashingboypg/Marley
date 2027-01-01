"""
Repair a bot's grid WITHOUT moving any price.

    python repair_grid.py BhavuSNXX --live           # only looks and reports
    python repair_grid.py BhavuSNXX --live --yes     # cancels the bot's own orders so it can lay them again

It compares the lots you really hold on Delta with the bot's own record. Lots bought by hand get sells, lots sold by hand lose their highest sells. It cancels the
bot's own open orders (never other orders, never the position) and leave a marker, so the bot's next start lays
the orders again at the SAVED prices instead of building a new grid at today's price. When they disagree it
changes nothing and says what differs. Normally used through:  bot repair NAME
"""
import argparse, os, sys
from superbot_core import Ledger
from superbot_run import load_bot, conf_from_secret
from delta_adapter import DeltaClient, DeltaError, DeltaExchange, PROD, TESTNET, dec
from cancel_orders import open_orders


def assess(ledger, pos, orders, prefix):
    """The facts and the verdict. pos = (lots, entry) from Delta or None; orders = Delta's open orders for the product."""
    open_lots = sorted((o for o in ledger.obls.values() if not o.done), key=lambda o: o.price)
    mine = [o for o in orders if dec(str(o.get("client_order_id") or "")).startswith(prefix)]
    rep = {"held": len(open_lots), "delta": None if pos is None else pos[0], "mine": mine,
           "others": len(orders) - len(mine), "sells": [o.price for o in open_lots]}
    if pos is None:
        rep["ok"], rep["why"] = False, "could not read your position from Delta"
    elif not open_lots:
        rep["ok"], rep["why"] = False, "the bot's record holds no lots, so there is no grid to repair (use Start)"
    else:
        rep["ok"], rep["why"] = True, ""
    rep["extra"] = max(0, rep["delta"] - rep["held"]) if rep["ok"] else 0          # lots bought by hand: they get sells at the repair
    rep["gone"] = max(0, rep["held"] - rep["delta"]) if rep["ok"] else 0           # lots sold by hand: their highest sells are dropped
    return rep


def words(rep):
    lines = [f"lots held on Delta: {rep['delta']}   lots in the bot's record: {rep['held']}"]
    if rep["sells"]:
        lines.append(f"saved sell prices: {rep['sells'][0]} up to {rep['sells'][-1]}  ({len(rep['sells'])} lots)")
    if rep.get("extra"):
        lines.append(f"{rep['extra']} lot(s) were bought outside the bot: the repair gives them sells (nearest sell minus a step, or the farthest plus a step)")
    if rep.get("gone"):
        lines.append(f"{rep['gone']} lot(s) were sold outside the bot: the repair drops their highest sells")
    sb = sum(1 for o in rep["mine"] if o.get("side") == "buy")
    lines.append(f"the bot's open orders now: {sb} buys, {len(rep['mine']) - sb} sells" +
                 (f"   (other orders on this market, left alone: {rep['others']})" if rep["others"] else ""))
    return lines


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("name"); ap.add_argument("--region", default="ap-south-1")
    ap.add_argument("--live", action="store_true"); ap.add_argument("--yes", action="store_true")
    ap.add_argument("--fresh", action="store_true", help="cancel the bot's orders and ask the next start for a NEW grid at today's price")
    a = ap.parse_args(argv)
    base = os.path.dirname(os.path.abspath(__file__))
    key, sec, d = load_bot(a.name, a.region)
    conf = conf_from_secret(d, a.name)
    sym = next(iter(conf["instruments"]))
    state = os.path.join(base, f"state-{a.name}")
    lpath = os.path.join(state, f"{sym}.ledger.json")
    if not os.path.exists(lpath):
        print(f"{a.name}: no record of this bot yet, so nothing to repair (use Start)."); return 3
    ledger = Ledger.from_json(open(lpath).read())
    client = DeltaClient(key, sec, PROD if a.live else TESTNET)
    ex = DeltaExchange(client, sym)
    rep = assess(ledger, ex.position(), open_orders(client, ex.product_id), f"sb-{sym}-")
    for l in words(rep):
        print(l)
    if a.fresh:
        rep["ok"] = True
        if not a.yes:
            print("Fresh grid: would cancel the bot's orders; the next start lays a NEW grid at today's price. Run again with --yes."); return 0
    if not rep["ok"]:
        print("NOT repaired, nothing was changed: " + rep["why"] + "."); return 3
    if not a.yes:
        print("Looks repairable. Run again with --yes to do it."); return 0
    failed = 0
    for o in rep["mine"]:
        try:
            client.request("DELETE", "/v2/orders", body={"id": int(o["id"]), "product_id": ex.product_id})
        except DeltaError as e:
            failed += 1
            print(f"could not cancel {o.get('id')}: {e}")
    left = [o for o in open_orders(client, ex.product_id) if dec(str(o.get("client_order_id") or "")).startswith(f"sb-{sym}-")]
    if failed or left:
        print(f"NOT finished: {len(left)} of the bot's orders are still open. Nothing else was changed."); return 1
    if a.fresh:
        open(os.path.join(state, f"{sym}.fresh_grid"), "w").write("fresh\n")
        print(f"cancelled {len(rep['mine'])} of the bot's orders. Its next start lays a NEW grid at today's price.")
    else:
        print(f"cancelled {len(rep['mine'])} of the bot's orders. Its next start lays them again at the saved prices.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
