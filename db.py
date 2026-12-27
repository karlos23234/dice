"""SQLite շերտ։ Գումարները պահվում են ցենտերով (ամբողջ թիվ)։"""
import sqlite3

DEFAULT_TOPUP_TEXT = (
    "🧾 Համալրման հայտ №{id}\n\n"
    "Գումար՝ ${usd}\n"
    "Փոխանցեք՝ {dash} DASH\n"
    "Հասցե՝ {address}\n"
    "Փոխարժեք՝ 1 DASH = ${rate}\n\n"
    "Փոխանցումից հետո ադմինը կհաստատի հայտը։"
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT, balance INTEGER NOT NULL DEFAULT 0 CHECK(balance >= 0));
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  price INTEGER NOT NULL CHECK(price > 0), photo TEXT, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, product_name TEXT NOT NULL,
  size INTEGER NOT NULL, width TEXT NOT NULL, city TEXT NOT NULL, address TEXT NOT NULL,
  phone TEXT NOT NULL, price INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'new',
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS topups(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, usd INTEGER NOT NULL,
  dash TEXT NOT NULL, rate TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
  created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class DB:
    def __init__(self, path: str):
        self.c = sqlite3.connect(path)
        self.c.row_factory = sqlite3.Row
        self.c.executescript(SCHEMA)

    def one(self, sql, *args):
        return self.c.execute(sql, args).fetchone()

    def all(self, sql, *args):
        return self.c.execute(sql, args).fetchall()

    def run(self, sql, *args):
        with self.c:
            return self.c.execute(sql, args)

    # --- օգտատերեր ---
    def ensure_user(self, uid, username):
        self.run("INSERT INTO users(id, username) VALUES(?,?) "
                 "ON CONFLICT(id) DO UPDATE SET username=excluded.username", uid, username)

    def balance(self, uid) -> int:
        row = self.one("SELECT balance FROM users WHERE id=?", uid)
        return row["balance"] if row else 0

    # --- ապրանքներ ---
    def products(self):
        return self.all("SELECT * FROM products WHERE active=1 ORDER BY id")

    def product(self, pid):
        return self.one("SELECT * FROM products WHERE id=? AND active=1", pid)

    def add_product(self, name, description, price, photo):
        return self.run("INSERT INTO products(name,description,price,photo) VALUES(?,?,?,?)",
                        name, description, price, photo).lastrowid

    def set_field(self, pid, field, value):
        if field not in {"name", "description", "price", "photo", "active"}:
            raise ValueError(field)
        self.run(f"UPDATE products SET {field}=? WHERE id=?", value, pid)

    # --- պատվերներ ---
    def create_order(self, uid, pid, size, width, city, address, phone, expected_price):
        """Վերադարձնում է (order_id, None) կամ (None, սխալի կոդ)։"""
        with self.c:
            p = self.product(pid)
            if not p:
                return None, "gone"
            if p["price"] != expected_price:
                return None, "price"
            cur = self.c.execute("UPDATE users SET balance=balance-? WHERE id=? AND balance>=?",
                                 (p["price"], uid, p["price"]))
            if cur.rowcount != 1:
                return None, "funds"
            cur = self.c.execute(
                "INSERT INTO orders(user_id,product_name,size,width,city,address,phone,price) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (uid, p["name"], size, width, city, address, phone, p["price"]))
            return cur.lastrowid, None

    def set_order_status(self, oid, new, allowed_from, user_id=None):
        """Փոխում է կարգավիճակը մեկ անգամ։ Չեղարկելիս գումարը վերադառնում է։"""
        with self.c:
            o = self.one("SELECT * FROM orders WHERE id=?", oid)
            if not o or o["status"] not in allowed_from:
                return None
            if user_id is not None and o["user_id"] != user_id:
                return None
            self.c.execute("UPDATE orders SET status=? WHERE id=?", (new, oid))
            if new == "cancelled":
                self.c.execute("UPDATE users SET balance=balance+? WHERE id=?",
                               (o["price"], o["user_id"]))
            return o

    # --- համալրումներ ---
    def create_topup(self, uid, usd, dash, rate):
        return self.run("INSERT INTO topups(user_id,usd,dash,rate) VALUES(?,?,?,?)",
                        uid, usd, dash, rate).lastrowid

    def close_topup(self, tid, new, user_id=None):
        with self.c:
            t = self.one("SELECT * FROM topups WHERE id=?", tid)
            if not t or t["status"] != "pending":
                return None
            if user_id is not None and t["user_id"] != user_id:
                return None
            self.c.execute("UPDATE topups SET status=? WHERE id=?", (new, tid))
            if new == "approved":
                self.c.execute("UPDATE users SET balance=balance+? WHERE id=?",
                               (t["usd"], t["user_id"]))
            return t

    # --- կարգավորումներ ---
    def get(self, key, default=""):
        row = self.one("SELECT value FROM settings WHERE key=?", key)
        return row["value"] if row else default

    def set(self, key, value):
        self.run("INSERT INTO settings VALUES(?,?) "
                 "ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, value)
