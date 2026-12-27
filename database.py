
import aiosqlite
import os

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
            user_id INTEGER,
            product_id INTEGER,
            city TEXT,
            size TEXT,
            usd REAL,
            dash REAL,
            status TEXT DEFAULT 'pending',
            txid TEXT UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS refill_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            amount REAL,
            message TEXT,
            status TEXT DEFAULT 'pending'
        );
        """)
        await db.commit()


async def add_user(user_id):
    async with aiosqlite.connect(DB) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users(id) VALUES(?)",
            (user_id,)
        )
        await db.commit()


async def add_product(name, price, photo):
    async with aiosqlite.connect(DB) as db:
        await db.execute(
            "INSERT INTO products(name,price,photo) VALUES(?,?,?)",
            (name, price, photo)
        )
        await db.commit()


async def get_products():
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM products ORDER BY id DESC")
        return await cur.fetchall()


async def get_product(product_id):
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM products WHERE id=?",
            (product_id,)
        )
        return await cur.fetchone()


async def delete_product(product_id):
    async with aiosqlite.connect(DB) as db:
        await db.execute(
            "DELETE FROM products WHERE id=?",
            (product_id,)
        )
        await db.commit()


async def create_order(user_id, product_id, city, size, usd, dash):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("""
            INSERT INTO orders
            (user_id,product_id,city,size,usd,dash)
            VALUES(?,?,?,?,?,?)
        """, (user_id, product_id, city, size, usd, dash))
        await db.commit()
        return cur.lastrowid


async def get_order(order_id):
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM orders WHERE id=?",
            (order_id,)
        )
        return await cur.fetchone()


async def cancel_order(order_id, user_id):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("""
            UPDATE orders SET status='cancelled'
            WHERE id=? AND user_id=? AND status='pending'
        """, (order_id, user_id))
        await db.commit()
        return cur.rowcount > 0


async def get_balance(user_id):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute(
            "SELECT balance FROM users WHERE id=?",
            (user_id,)
        )
        row = await cur.fetchone()
        return row[0] if row else 0


async def change_balance(user_id, amount):
    async with aiosqlite.connect(DB) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users(id) VALUES(?)",
            (user_id,)
        )
        await db.execute(
            "UPDATE users SET balance=balance+? WHERE id=?",
            (amount, user_id)
        )
        await db.commit()


async def add_refill(user_id, amount, message):
    async with aiosqlite.connect(DB) as db:
        await db.execute("""
            INSERT INTO refill_requests(user_id,amount,message)
            VALUES(?,?,?)
        """, (user_id, amount, message))
        await db.commit()


async def pending_orders():
    async with aiosqlite.connect(DB) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("""
            SELECT * FROM orders WHERE status='pending'
        """)
        return await cur.fetchall()


async def confirm_payment(order_id, txid):
    async with aiosqlite.connect(DB) as db:
        await db.execute("""
            UPDATE orders SET status='paid', txid=?
            WHERE id=? AND status='pending'
        """, (txid, order_id))
        await db.commit()
