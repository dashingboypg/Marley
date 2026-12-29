"""
Move every bot's settings out of AWS Secrets Manager into state-<bot>/settings.json, and leave one
keys-only secret per Delta account.

    python migrate_settings.py              # step 1: safe. Adds files and keys-only secrets. Deletes nothing.
    python migrate_settings.py --cleanup    # step 2, after the bots run fine: strip old rows, delete duplicate secrets
                                            #   (deleted secrets can be restored for 7 days)

Bots that share an API key share one account secret, named acct-<common start of their names>.
A bot that has its own key keeps using its own secret (now keys only).
Running bots are not touched; they pick up the new layout the next time they restart.
"""
import argparse, glob, hashlib, json, os, re, sys

from botstore import ACCOUNT_ROW, bots_on_account, is_key_row, read_settings, split_rows, write_settings

BASE = os.path.dirname(os.path.abspath(__file__))


def bot_names(base):
    names = set()
    for p in glob.glob(os.path.join(base, "state-*")):
        n = os.path.basename(p)[len("state-"):]
        if n != "api" and os.path.isdir(p):
            names.add(n)
    try:
        users = json.load(open(os.path.join(base, "state-api", "users.json")))
        for u in users.values():
            names.update(u.get("bots", []))
    except (OSError, ValueError):
        pass
    return sorted(names)


def common_prefix(names):
    p = os.path.commonprefix(names)
    p = re.sub(r"[^A-Za-z0-9]", "", p)
    if len(re.sub(r"[A-Z]+$", "", p)) >= 3:
        p = re.sub(r"[A-Z]+$", "", p)                      # "BhavuS" (from BhavuSox, BhavuSNXX) -> "Bhavu"
    return p if len(p) >= 3 else re.sub(r"[^A-Za-z0-9]", "", sorted(names)[0])


def plan(secrets, base, names):
    """-> (groups {fingerprint: [bots]}, rows {bot: secret dict}, skipped [(bot, why)])"""
    groups, rows, skipped = {}, {}, []
    for n in names:
        if read_settings(base, n) is not None:
            skipped.append((n, "already migrated"))
            continue
        try:
            d = secrets.get(n)
        except Exception as e:
            skipped.append((n, "no secret of that name (" + type(e).__name__ + ")"))
            continue
        low = {k.lower(): v for k, v in d.items()}
        if not low.get("api_key") or not low.get("api_secret"):
            skipped.append((n, "secret has no API keys"))
            continue
        rows[n] = d
        groups.setdefault(hashlib.sha256(str(low["api_key"]).encode()).hexdigest()[:12], []).append(n)
    return groups, rows, skipped


def migrate(secrets, base, names, out=print):
    groups, rows, skipped = plan(secrets, base, names)
    for n, why in skipped:
        out(f"  skip {n}: {why}")
    done = {}
    for fp, members in sorted(groups.items()):
        if len(members) == 1:
            account = members[0]                          # its own key: its own secret, now keys only
        else:
            account = "acct-" + common_prefix(members)
            keys = {k: v for k, v in rows[members[0]].items() if is_key_row(k)}
            try:
                existing = secrets.get(account)
            except Exception:
                existing = None
            if existing is None:
                secrets.create(account, keys)
                out(f"  created keys-only secret {account}")
            elif {k.lower(): v for k, v in existing.items()}.get("api_key") != {k.lower(): v for k, v in keys.items()}["api_key"]:
                account += "-" + fp[:4]                   # name taken by a different key
                secrets.create(account, keys)
                out(f"  created keys-only secret {account}")
        for n in members:
            _, rest = split_rows(rows[n])
            rest[ACCOUNT_ROW] = account
            write_settings(base, n, rest)
            done[n] = account
            out(f"  {n}: settings saved, keys from {account}")
    return done


def cleanup(secrets, base, names, out=print):
    """Strip settings rows from single-bot account secrets; delete secrets nobody uses any more."""
    used = {}
    for n in names:
        s = read_settings(base, n)
        if s is not None:
            used.setdefault(s.get(ACCOUNT_ROW) or n, []).append(n)
    for n in names:
        s = read_settings(base, n)
        if s is None or (s.get(ACCOUNT_ROW) or n) == n:
            continue
        if n not in used:                                  # a bot's own old secret that now only holds duplicate keys
            try:
                secrets.delete(n)
                out(f"  deleted duplicate secret {n} (restorable for 7 days)")
            except Exception as e:
                out(f"  could not delete {n}: {type(e).__name__}")
    for account, bots in sorted(used.items()):
        try:
            d = secrets.get(account)
        except Exception:
            continue
        keys, rest = split_rows(d)
        if rest:
            secrets.put(account, keys)
            out(f"  {account}: old settings rows removed, keys only")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--cleanup", action="store_true")
    ap.add_argument("--region", default="ap-south-1")
    a = ap.parse_args()
    os.environ["MARLEY_API_NO_APP"] = "1"                  # use the AWS helper without starting the web app
    from marley_api import AwsSecrets
    sc = AwsSecrets(a.region)
    names = bot_names(BASE)
    print("bots found:", ", ".join(names))
    if a.cleanup:
        cleanup(sc, BASE, names)
    else:
        migrate(sc, BASE, names)
    print("done")
