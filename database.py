from datetime import datetime, timedelta, timezone
import aiosqlite
from config import DATABASE


async def init_db():
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                balance REAL DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS inventory (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                file_id TEXT NOT NULL,
                city TEXT NOT NULL,
                district TEXT NOT NULL,
                price REAL NOT NULL,
                status TEXT DEFAULT 'available',
                created_at TEXT NOT NULL,
                weight TEXT DEFAULT '0.5kg'
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                city TEXT NOT NULL,
                district TEXT NOT NULL,
                total REAL NOT NULL,
                payment_id TEXT,
                pay_amount REAL DEFAULT 0,
                status TEXT DEFAULT 'pending',
                txid TEXT,
                created_at TEXT NOT NULL,
                paid_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                price REAL NOT NULL,
                file_id TEXT NOT NULL,
                FOREIGN KEY(order_id) REFERENCES orders(id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS payments (
                payment_id TEXT PRIMARY KEY,
                order_id INTEGER,
                address TEXT,
                amount REAL,
                status TEXT DEFAULT 'waiting'
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS topups (
                payment_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                status TEXT DEFAULT 'waiting'
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS sales (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER UNIQUE,
                user_id INTEGER,
                city TEXT,
                district TEXT,
                amount REAL,
                created_at TEXT
            )
        """)
        await db.execute("""
            CREATE INDEX IF NOT EXISTS idx_inventory_location
            ON inventory(city, district, status)
        """)
        await db.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_txid_unique
            ON orders(lower(txid))
            WHERE txid IS NOT NULL AND txid != '' AND status = 'paid'
        """)
        await db.commit()


async def add_user(user_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users(user_id, balance) VALUES(?, 0)",
            (user_id,),
        )
        await db.commit()


async def balance(user_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (user_id,),
        ) as cur:
            row = await cur.fetchone()
            return float(row[0]) if row else 0.0


async def add_inventory(file_ids, city, district, price, weight="0.5kg"):
    now = datetime.now(timezone.utc).isoformat()
    async with aiosqlite.connect(DATABASE) as db:
        for file_id in file_ids:
            await db.execute(
                """
                INSERT INTO inventory(file_id, city, district, price, created_at, weight)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (file_id, city, district, float(price), now, str(weight)),
            )
        await db.commit()


async def update_inventory_price(item_id: int, new_price: float) -> bool:
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute(
            """
            UPDATE inventory
            SET price = ?
            WHERE id = ? AND status = 'available'
            """,
            (round(float(new_price), 2), int(item_id)),
        )
        await db.commit()
        return cur.rowcount > 0


async def list_available_inventory(limit: int = 30):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            """
            SELECT id, city, district, weight, price
            FROM inventory
            WHERE status = 'available'
            ORDER BY id DESC
            LIMIT ?
            """,
            (int(limit),),
        ) as cur:
            return await cur.fetchall()


async def get_districts(city):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            """
            SELECT district, COUNT(*), MIN(price)
            FROM inventory
            WHERE city=? AND status='available'
            GROUP BY district
            """,
            (city,),
        ) as cur:
            return await cur.fetchall()


async def get_inventory(city, district, weight=None):
    async with aiosqlite.connect(DATABASE) as db:
        if weight is None:
            query = """
                SELECT id, file_id, price, weight
                FROM inventory
                WHERE city=? AND district=? AND status='available'
                ORDER BY id
            """
            params = (city, district)
        else:
            query = """
                SELECT id, file_id, price, weight
                FROM inventory
                WHERE city=? AND district=? AND weight=? AND status='available'
                ORDER BY id
            """
            params = (city, district, str(weight))
        async with db.execute(query, params) as cur:
            return await cur.fetchall()


async def get_inventory_item(item_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            """
            SELECT id, file_id, city, district, price, weight
            FROM inventory
            WHERE id=? AND status='available'
            """,
            (item_id,),
        ) as cur:
            return await cur.fetchone()


async def create_order(user_id, city, district, items):
    now = datetime.now(timezone.utc).isoformat()
    total = round(sum(float(item[2]) for item in items), 2)
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")
        for item in items:
            async with db.execute(
                "SELECT status FROM inventory WHERE id=?",
                (item[0],),
            ) as cur:
                row = await cur.fetchone()
            if not row or row[0] != "available":
                await db.rollback()
                raise ValueError("Նկարն արդեն վաճառված է։")

        cur = await db.execute(
            """
            INSERT INTO orders(user_id, city, district, total, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (user_id, city, district, total, now),
        )
        order_id = cur.lastrowid

        for item in items:
            await db.execute(
                """
                UPDATE inventory SET status='reserved'
                WHERE id=? AND status='available'
                """,
                (item[0],),
            )
            await db.execute(
                """
                INSERT INTO order_items(order_id, product_id, price, file_id)
                VALUES (?, ?, ?, ?)
                """,
                (order_id, item[0], item[2], item[1]),
            )
        await db.commit()
    return order_id, total


async def save_payment(order_id, payment_id, address, amount):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute(
            """
            INSERT OR REPLACE INTO payments(payment_id, order_id, address, amount, status)
            VALUES (?, ?, ?, ?, 'waiting')
            """,
            (str(payment_id), order_id, address, amount),
        )
        await db.execute(
            """
            UPDATE orders SET payment_id=?, pay_amount=?
            WHERE id=?
            """,
            (str(payment_id), amount, order_id),
        )
        await db.commit()


async def get_pending_order(order_id: int, user_id: int):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            """
            SELECT id, city, district, total, pay_amount, status
            FROM orders
            WHERE id=? AND user_id=?
            """,
            (order_id, user_id),
        ) as cur:
            return await cur.fetchone()


async def is_txid_used(txid: str) -> bool:
    clean = (txid or "").strip().lower()
    if not clean:
        return False
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            "SELECT 1 FROM orders WHERE lower(txid)=? AND status='paid'",
            (clean,),
        ) as cur:
            if await cur.fetchone():
                return True
        async with db.execute(
            "SELECT 1 FROM topups WHERE payment_id=? AND status='paid'",
            (f"txid:{clean}",),
        ) as cur:
            return (await cur.fetchone()) is not None


async def credit_user_balance_by_txid(user_id: int, usd_amount: float, txid: str) -> bool:
    clean_txid = (txid or "").strip().lower()
    if not clean_txid:
        return False

    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute(
            "SELECT 1 FROM orders WHERE lower(txid)=? AND status='paid'",
            (clean_txid,),
        ) as cur:
            if await cur.fetchone():
                await db.rollback()
                return False

        async with db.execute(
            "SELECT 1 FROM topups WHERE payment_id=? AND status='paid'",
            (f"txid:{clean_txid}",),
        ) as cur:
            if await cur.fetchone():
                await db.rollback()
                return False

        await db.execute(
            "INSERT OR IGNORE INTO users(user_id, balance) VALUES(?, 0)",
            (user_id,),
        )
        await db.execute(
            "UPDATE users SET balance = balance + ? WHERE user_id = ?",
            (float(usd_amount), user_id),
        )
        await db.execute(
            """
            INSERT OR REPLACE INTO topups(payment_id, user_id, amount, status)
            VALUES (?, ?, ?, 'paid')
            """,
            (f"txid:{clean_txid}", user_id, float(usd_amount)),
        )
        await db.commit()
        return True


async def finish_order_by_id(order_id, txid=""):
    now = datetime.now(timezone.utc).isoformat()
    clean_txid = (txid or "").strip().lower()
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            """
            SELECT user_id, city, district, total, status
            FROM orders WHERE id=?
            """,
            (order_id,),
        ) as cur:
            order = await cur.fetchone()

        if not order or order[4] != "pending":
            await db.rollback()
            return None

        user_id, city, district, total, _ = order

        await db.execute(
            """
            UPDATE orders SET status='paid', txid=?, paid_at=?
            WHERE id=?
            """,
            (clean_txid, now, order_id),
        )
        await db.execute(
            """
            UPDATE payments SET status='finished'
            WHERE order_id=?
            """,
            (order_id,),
        )
        await db.execute(
            """
            UPDATE inventory SET status='sold'
            WHERE id IN (
                SELECT product_id FROM order_items WHERE order_id=?
            )
            """,
            (order_id,),
        )
        await db.execute(
            """
            INSERT OR IGNORE INTO sales(order_id, user_id, city, district, amount, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (order_id, user_id, city, district, total, now),
        )
        await db.commit()
        return user_id


async def get_order_items(order_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            "SELECT file_id, price FROM order_items WHERE order_id=?",
            (order_id,),
        ) as cur:
            return await cur.fetchall()


async def cancel_order(order_id, user_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT status FROM orders WHERE id=? AND user_id=?",
            (order_id, user_id),
        ) as cur:
            row = await cur.fetchone()
        if not row or row[0] != "pending":
            await db.rollback()
            return False

        await db.execute(
            "UPDATE orders SET status='cancelled' WHERE id=?",
            (order_id,),
        )
        await db.execute(
            """
            UPDATE inventory SET status='available'
            WHERE id IN (SELECT product_id FROM order_items WHERE order_id=?)
              AND status='reserved'
            """,
            (order_id,),
        )
        await db.commit()
        return True


async def sales_report(days):
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            """
            SELECT COUNT(*), COALESCE(SUM(amount), 0)
            FROM sales WHERE created_at >= ?
            """,
            (since,),
        ) as cur:
            return await cur.fetchone()


async def inventory_report():
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            """
            SELECT city, district,
                COUNT(*),
                SUM(CASE WHEN status='sold' THEN 1 ELSE 0 END),
                SUM(CASE WHEN status='available' THEN 1 ELSE 0 END)
            FROM inventory
            GROUP BY city, district
            ORDER BY city, district
            """
        ) as cur:
            return await cur.fetchall()
