
import os
import aiosqlite

DB = os.getenv("DB_PATH", "shop.db")


async def init_db():
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)

    async with aiosqlite.connect(DB) as db:
        await db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            balance REAL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            price REAL NOT NULL,
            photo TEXT
        );

        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_id INTEGER,
            city TEXT,
            size TEXT,
            usd REAL,
            dash REAL,
            status TEXT DEFAULT 'pending',
            txid TEXT UNIQUE,
            created_at INTEGER DEFAULT (strftime('%s','now'))
        );

        CREATE TABLE IF NOT EXISTS refill_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            amount REAL,
            message TEXT,
            status TEXT DEFAULT 'pending'
        );

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_orders_status
        ON orders(status);
        """)
        await db.commit()


async def add_user(uid):
    async with aiosqlite.connect(DB) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,)
        )
        await db.commit()


async def add_product(name, price, photo):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute(
            "INSERT INTO products(name,price,photo) VALUES(?,?,?)",
            (name, price, photo)
        )
        await db.commit()
        return cur.lastrowid


async def get_products():
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM products ORDER BY id DESC")
        return await cur.fetchall()


async def get_product(pid):
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM products WHERE id=?", (pid,)
        )
        return await cur.fetchone()


async def update_product(pid, name, price, photo):
    async with aiosqlite.connect(DB) as db:
        await db.execute("""
            UPDATE products
            SET name=?, price=?, photo=?
            WHERE id=?
        """, (name, price, photo, pid))
        await db.commit()


async def delete_product(pid):
    async with aiosqlite.connect(DB) as db:
        await db.execute("DELETE FROM products WHERE id=?", (pid,))
        await db.commit()


async def create_order(uid, pid, city, size, usd, dash):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("""
            INSERT INTO orders(user_id,product_id,city,size,usd,dash)
            VALUES(?,?,?,?,?,?)
        """, (uid, pid, city, size, usd, dash))

        oid = cur.lastrowid

        # Վճարման գումարը դարձնում ենք եզակի։
        unique_dash = round(dash + oid * 0.00000001, 8)

        await db.execute(
            "UPDATE orders SET dash=? WHERE id=?",
            (unique_dash, oid)
        )
        await db.commit()
        return oid, unique_dash


async def get_order(oid):
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM orders WHERE id=?", (oid,)
        )
        return await cur.fetchone()


async def get_pending_orders():
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("""
            SELECT * FROM orders
            WHERE status='pending'
            ORDER BY id ASC
        """)
        return await cur.fetchall()


async def cancel_order(oid, uid):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("""
            UPDATE orders SET status='cancelled'
            WHERE id=? AND user_id=? AND status='pending'
        """, (oid, uid))
        await db.commit()
        return cur.rowcount == 1


async def mark_paid(oid, txid):
    async with aiosqlite.connect(DB) as db:
        try:
            await db.execute("""
                UPDATE orders
                SET status='paid', txid=?
                WHERE id=? AND status='pending'
            """, (txid, oid))
            await db.commit()
            cur = await db.execute(
                "SELECT status,txid FROM orders WHERE id=?", (oid,)
            )
            row = await cur.fetchone()
            return bool(row and row[0] == "paid" and row[1] == txid)
        except aiosqlite.IntegrityError:
            return False


async def get_balance(uid):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute(
            "SELECT balance FROM users WHERE id=?", (uid,)
        )
        row = await cur.fetchone()
        return float(row[0]) if row else 0.0


async def change_balance(uid, amount):
    async with aiosqlite.connect(DB) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,)
        )
        await db.execute(
            "UPDATE users SET balance=balance+? WHERE id=?",
            (amount, uid)
        )
        await db.commit()


async def add_refill(uid, amount, message):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("""
            INSERT INTO refill_requests(user_id,amount,message)
            VALUES(?,?,?)
        """, (uid, amount, message))
        await db.commit()
        return cur.lastrowid


async def get_refills():
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("""
            SELECT * FROM refill_requests
            WHERE status='pending'
            ORDER BY id DESC
        """)
        return await cur.fetchall()


async def process_refill(rid, approved):
    async with aiosqlite.connect(DB) as db:
        await db.execute("BEGIN IMMEDIATE")

        cur = await db.execute("""
            SELECT user_id, amount, status
            FROM refill_requests WHERE id=?
        """, (rid,))
        row = await cur.fetchone()

        if not row or row[2] != "pending":
            await db.rollback()
            return None

        uid, amount, _ = row
        status = "approved" if approved else "rejected"

        await db.execute(
            "UPDATE refill_requests SET status=? WHERE id=?",
            (status, rid)
        )

        if approved and amount > 0:
            await db.execute(
                "INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,)
            )
            await db.execute(
                "UPDATE users SET balance=balance+? WHERE id=?",
                (amount, uid)
            )

        await db.commit()
        return uid, amount


async def get_recent_orders():
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("""
            SELECT * FROM orders
            ORDER BY id DESC LIMIT 30
        """)
        return await cur.fetchall()
