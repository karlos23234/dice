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
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            size TEXT NOT NULL,
            price REAL NOT NULL,
            photo_id TEXT,
            active INTEGER DEFAULT 1,
            sold INTEGER DEFAULT 0
        )
        """)

        await db.execute("""
        CREATE TABLE IF NOT EXISTS product_regions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            city TEXT NOT NULL,
            district TEXT NOT NULL,
            UNIQUE(product_id, city, district)
        )
        """)

        await db.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            city TEXT,
            district TEXT,
            product TEXT,
            size TEXT,
            price REAL,
            balance_used REAL DEFAULT 0,
            pay_amount REAL DEFAULT 0,
            payment_id TEXT UNIQUE,
            pay_address TEXT,
            txid TEXT,
            status TEXT DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            product_id INTEGER
        )
        """)

        await db.execute("""
        CREATE TABLE IF NOT EXISTS topups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            payment_id TEXT UNIQUE,
            pay_address TEXT,
            status TEXT DEFAULT 'pending'
        )
        """)

        # Migration հին տվյալների բազայի համար
        async with db.execute("PRAGMA table_info(products)") as cur:
            product_columns = [
                row[1] for row in await cur.fetchall()
            ]

        if "sold" not in product_columns:
            await db.execute("""
                ALTER TABLE products
                ADD COLUMN sold INTEGER DEFAULT 0
            """)

        async with db.execute("PRAGMA table_info(orders)") as cur:
            order_columns = [
                row[1] for row in await cur.fetchall()
            ]

        if "product_id" not in order_columns:
            await db.execute("""
                ALTER TABLE orders
                ADD COLUMN product_id INTEGER
            """)

        await db.commit()

# ---------------- USERS ----------------

async def add_user(user_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
            INSERT OR IGNORE INTO users(user_id)
            VALUES(?)
        """, (user_id,))
        await db.commit()

async def balance(user_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
            SELECT balance FROM users
            WHERE user_id=?
        """, (user_id,)) as cur:
            row = await cur.fetchone()
            return float(row[0]) if row else 0.0

# ---------------- PRODUCTS ----------------

async def products():
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
            SELECT id, name, size, price, photo_id
            FROM products
            WHERE active=1 AND sold=0
            ORDER BY id DESC
        """) as cur:
            return await cur.fetchall()

async def get_product(product_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
            SELECT id, name, size, price, photo_id
            FROM products
            WHERE id=? AND active=1 AND sold=0
        """, (product_id,)) as cur:
            return await cur.fetchone()

async def products_for_region(city, district):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
            SELECT p.id, p.name, p.size, p.price, p.photo_id
            FROM products p
            JOIN product_regions r ON r.product_id=p.id
            WHERE p.active=1
            AND p.sold=0
            AND r.city=?
            AND r.district=?
        """, (city, district)) as cur:
            return await cur.fetchall()

async def add_product(name, size, price, photo_id=None):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("""
            INSERT INTO products(
                name, size, price, photo_id, active, sold
            )
            VALUES(?,?,?,?,1,0)
        """, (name, size, price, photo_id))

        await db.commit()
        return cur.lastrowid

async def set_product_regions(product_id, regions):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
            DELETE FROM product_regions
            WHERE product_id=?
        """, (product_id,))

        for city, district in regions:
            await db.execute("""
                INSERT OR IGNORE INTO product_regions(
                    product_id, city, district
                )
                VALUES(?,?,?)
            """, (product_id, city, district))

        await db.commit()

async def get_product_regions(product_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
            SELECT city, district
            FROM product_regions
            WHERE product_id=?
        """, (product_id,)) as cur:
            return await cur.fetchall()

async def update_price(product_id, price):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
            UPDATE products
            SET price=?
            WHERE id=? AND sold=0
        """, (price, product_id))
        await db.commit()

async def update_photo(product_id, photo_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
            UPDATE products
            SET photo_id=?
            WHERE id=? AND sold=0
        """, (photo_id, product_id))
        await db.commit()

async def delete_product(product_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
            UPDATE products
            SET active=0
            WHERE id=? AND sold=0
        """, (product_id,))
        await db.commit()

async def mark_product_sold(product_id):
    """
    Ապրանքը փակում է միայն մեկ անգամ։
    True՝ եթե հաջողվել է վաճառել։
    False՝ եթե արդեն վաճառված է կամ փակ։
    """
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        cur = await db.execute("""
            UPDATE products
            SET sold=1, active=0
            WHERE id=? AND sold=0 AND active=1
        """, (product_id,))

        success = cur.rowcount == 1

        await db.commit()
        return success

# ---------------- ORDERS ----------------

async def save_order(data):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("""
            INSERT INTO orders(
                user_id,
                city,
                district,
                product,
                size,
                price,
                balance_used,
                product_id
            )
            VALUES(?,?,?,?,?,?,?,?)
        """, (
            data["user_id"],
            data["city"],
            data["district"],
            data["product"],
            data["size"],
            data["price"],
            data["balance_used"],
            data.get("product_id")
        ))

        await db.commit()
        return cur.lastrowid

async def save_payment(order_id, payment_id, address, amount):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
            UPDATE orders
            SET payment_id=?,
                pay_address=?,
                pay_amount=?
            WHERE id=? AND status='pending'
        """, (
            str(payment_id),
            address,
            amount,
            order_id
        ))

        await db.commit()

async def finish_order(payment_id, txid=None):
    """
    Վճարման ավարտը գրանցում է մեկ անգամ։
    Ապրանքը վաճառված է նշում նույն transaction-ի մեջ։
    """
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute("""
            SELECT
                id,
                user_id,
                balance_used,
                status,
                product_id
            FROM orders
            WHERE payment_id=?
        """, (str(payment_id),)) as cur:
            row = await cur.fetchone()

        if not row or row[3] != "pending":
            await db.rollback()
            return None

        order_id, user_id, used, _, product_id = row

        if product_id is not None:
            cur = await db.execute("""
                UPDATE products
                SET sold=1, active=0
                WHERE id=? AND sold=0 AND active=1
            """, (product_id,))

            if cur.rowcount != 1:
                await db.rollback()
                return None

        await db.execute("""
            INSERT OR IGNORE INTO users(user_id)
            VALUES(?)
        """, (user_id,))

        cur = await db.execute("""
            UPDATE users
            SET balance=balance-?
            WHERE user_id=? AND balance>=?
        """, (used, user_id, used))

        if cur.rowcount != 1:
            await db.rollback()
            return None

        cur = await db.execute("""
            UPDATE orders
            SET status='paid', txid=?
            WHERE id=? AND status='pending'
        """, (str(txid or ""), order_id))

        if cur.rowcount != 1:
            await db.rollback()
            return None

        await db.commit()
        return user_id

async def cancel_order(order_id, user_id):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("""
            UPDATE orders
            SET status='cancelled'
            WHERE id=?
            AND user_id=?
            AND status='pending'
        """, (order_id, user_id))

        await db.commit()
        return cur.rowcount > 0

# ---------------- TOPUPS ----------------

async def create_topup(user_id, amount, payment_id, address):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("""
            INSERT INTO topups(
                user_id, amount, payment_id, pay_address
            )
            VALUES(?,?,?,?)
        """, (
            user_id,
            amount,
            str(payment_id),
            address
        ))

        await db.commit()
        return cur.lastrowid

async def finish_topup(payment_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute("""
            SELECT id, user_id, amount, status
            FROM topups
            WHERE payment_id=?
        """, (str(payment_id),)) as cur:
            row = await cur.fetchone()

        if not row or row[3] != "pending":
            await db.rollback()
            return None

        topup_id, user_id, amount, _ = row

        await db.execute("""
            INSERT OR IGNORE INTO users(user_id)
            VALUES(?)
        """, (user_id,))

        await db.execute("""
            UPDATE users
            SET balance=balance+?
            WHERE user_id=?
        """, (amount, user_id))

        await db.execute("""
            UPDATE topups
            SET status='paid'
            WHERE id=? AND status='pending'
        """, (topup_id,))

        await db.commit()
        return user_id

# ---------------- ADMIN ORDERS ----------------

async def admin_orders():
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
            SELECT
                id,
                user_id,
                product,
                size,
                price,
                pay_amount,
                status
            FROM orders
            ORDER BY id DESC
            LIMIT 30
        """) as cur:
            return await cur.fetchall()
