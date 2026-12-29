"""
Where a bot's keys and settings live.

NEW layout (one keys-only secret per Delta account):
    AWS secret "<account>"            API_Key, API_Secret            (shared by every bot on that account)
    state-<bot>/settings.json         Account, Symbol, Step, ...     (one file per bot, edited from the app)

OLD layout (still works until a bot is migrated): everything in the AWS secret named after the bot.

A bot is "migrated" when state-<bot>/settings.json exists. Nothing else changes: the trade record stays in
the same state-<bot>/ folder.
"""
import json, os, tempfile, time

SETTINGS_FILE = "settings.json"
ACCOUNT_ROW = "Account"
KEY_ROWS = {"api_key", "api_secret"}


def is_key_row(k: str) -> bool:
    return str(k).lower() in KEY_ROWS


def settings_path(base: str, name: str) -> str:
    return os.path.join(base, f"state-{name}", SETTINGS_FILE)


def read_settings(base: str, name: str):
    """The bot's settings file as a dict, or None (old layout / not migrated / unreadable)."""
    try:
        with open(settings_path(base, name)) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def write_settings(base: str, name: str, d: dict):
    p = settings_path(base, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(p), prefix=".settings-")
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)                                   # all or nothing: a bot never reads half a file


def split_rows(d: dict):
    """(key rows, everything else)"""
    keys = {k: v for k, v in d.items() if is_key_row(k)}
    rest = {k: v for k, v in d.items() if not is_key_row(k) and k != ACCOUNT_ROW}
    return keys, rest


def bots_on_account(base: str, account: str, skip: str = "") -> list:
    """Bots whose settings file names this account (so an account secret is deleted only when nobody uses it)."""
    out = []
    try:
        names = os.listdir(base)
    except OSError:
        return out
    for e in names:
        if not e.startswith("state-") or e == "state-api":
            continue
        n = e[len("state-"):]
        if n == skip:
            continue
        s = read_settings(base, n)
        if s and (s.get(ACCOUNT_ROW) or n) == account:
            out.append(n)
    return out


class BotStore:
    """Drop-in for the old secrets client: get/put/create/delete by bot name, plus create_bot()."""

    def __init__(self, secrets, base, ttl: float = 600.0):
        self.secrets = secrets
        self.base = base                                 # a string, or a function returning the folder
        self.ttl = ttl
        self._keys = {}                                  # account -> (time, key rows)

    def _base(self) -> str:
        return self.base() if callable(self.base) else self.base

    def _account_keys(self, account: str) -> dict:
        hit = self._keys.get(account)
        if hit and time.time() - hit[0] < self.ttl:
            return hit[1]
        try:
            d = self.secrets.get(account)
        except Exception:
            if hit:
                return hit[1]                            # AWS hiccup: keep using what we had
            raise
        keys = {k: v for k, v in d.items() if is_key_row(k)}
        self._keys[account] = (time.time(), keys)
        return keys

    # -- reading
    def account_of(self, name: str) -> str:
        s = read_settings(self._base(), name)
        return (s.get(ACCOUNT_ROW) or name) if s else name

    def migrated(self, name: str) -> bool:
        return read_settings(self._base(), name) is not None

    def get(self, name: str) -> dict:
        s = read_settings(self._base(), name)
        if s is None:
            return self.secrets.get(name)                # old layout
        merged = dict(self._account_keys(s.get(ACCOUNT_ROW) or name))
        merged.update({k: v for k, v in s.items() if k != ACCOUNT_ROW})
        return merged

    # -- writing
    def put(self, name: str, d: dict):
        s = read_settings(self._base(), name)
        if s is None:
            return self.secrets.put(name, d)             # old layout
        _, rest = split_rows(d)
        rest[ACCOUNT_ROW] = s.get(ACCOUNT_ROW) or name
        write_settings(self._base(), name, rest)

    def create(self, name: str, d: dict):
        """New bot with its own keys: a keys-only secret named after it, plus its settings file."""
        keys, rest = split_rows(d)
        if keys:
            self.secrets.create(name, keys)
            self._keys.pop(name, None)
        rest[ACCOUNT_ROW] = name
        write_settings(self._base(), name, rest)

    def create_bot(self, name: str, account: str, settings: dict):
        """New bot on an account that already exists: settings file only, no new secret."""
        _, rest = split_rows(settings)
        rest[ACCOUNT_ROW] = account
        write_settings(self._base(), name, rest)

    def delete(self, name: str):
        base = self._base()
        s = read_settings(base, name)
        if s is None:                                    # old layout
            if bots_on_account(base, name, skip=name):
                return                                   # other bots still use these keys
            return self.secrets.delete(name)
        account = s.get(ACCOUNT_ROW) or name
        os.replace(settings_path(base, name), settings_path(base, name) + ".removed")
        legacy_bot = account != name and read_settings(base, account) is None and os.path.isdir(os.path.join(base, f"state-{account}"))
        if not legacy_bot and not bots_on_account(base, account, skip=name):
            self.secrets.delete(account)                 # last bot on that account: remove the keys too
            self._keys.pop(account, None)
