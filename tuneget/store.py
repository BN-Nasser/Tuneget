import os, sqlite3, threading, time, json

def data_dir():
    base = os.environ.get("TUNEGET_HOME") or os.path.join(os.path.expanduser("~"), ".tuneget")
    os.makedirs(base, exist_ok=True)
    return base


class Store:
    def __init__(self, path=None):
        self.db = sqlite3.connect(path or os.path.join(data_dir(), "tuneget.db"), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.db:
            self.db.execute("CREATE TABLE IF NOT EXISTS history(url TEXT PRIMARY KEY, title TEXT, file TEXT, mode TEXT, size INT, done_at REAL)")
            self.db.execute("CREATE TABLE IF NOT EXISTS queue(id INTEGER PRIMARY KEY, spec TEXT)")
            self.db.execute("CREATE TABLE IF NOT EXISTS subs(id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT UNIQUE, title TEXT, interval INT, last_id TEXT, last_check REAL, spec TEXT, paused INT DEFAULT 0)")
            self.db.execute("CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT)")

    def q(self, sql, a=(), one=False):
        with self.lock, self.db:
            cur = self.db.execute(sql, a)
            rows = [dict(r) for r in cur.fetchall()] if cur.description else []
        return (rows[0] if rows else None) if one else rows

    def add_history(self, url, title, file, mode, size):
        self.q("INSERT OR REPLACE INTO history VALUES(?,?,?,?,?,?)", (url, title, file, mode, size, time.time()))

    def history(self, limit=200):
        return self.q("SELECT * FROM history ORDER BY done_at DESC LIMIT ?", (limit,))

    def in_history(self, url):
        r = self.q("SELECT file FROM history WHERE url=?", (url,), one=True)
        return bool(r and r["file"] and os.path.exists(r["file"]))

    def clear_history(self):
        self.q("DELETE FROM history")

    def save_queue(self, specs):
        with self.lock, self.db:
            self.db.execute("DELETE FROM queue")
            self.db.executemany("INSERT INTO queue(id,spec) VALUES(?,?)", [(i, json.dumps(s)) for i, s in specs])

    def load_queue(self):
        return [json.loads(r["spec"]) for r in self.q("SELECT spec FROM queue ORDER BY id")]

    def get_setting(self, key, default=None):
        r = self.q("SELECT value FROM settings WHERE key=?", (key,), one=True)
        return r["value"] if r else default

    def set_setting(self, key, value):
        self.q("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))
