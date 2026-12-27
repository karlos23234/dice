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
            product_id INTEGER,
            image_id INTEGER,
            delivery_status TEXT DEFAULT 'none'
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

        # Յուրաքանչյուր ապրանքի նկարների առանձին պահեստ
        await db.execute("""
        CREATE TABLE IF NOT EXISTS product_images (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER NOT NULL,
            file_id TEXT NOT NULL,
            status TEXT DEFAULT 'available',
            order_id INTEGER UNIQUE,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(product_id) REFERENCES products(id),
            FOREIGN KEY(order_id) REFERENCES orders(id),
            UNIQUE(product_id, file_id)
        )
        """)

        # Հին տվյալների բազայի թարմացում
        async with db.execute("PRAGMA table_info(products)") as cur:
            columns = [r[1] for r in await cur.fetchall()]

        if "sold" not in columns:
            await db.execute(
                "ALTER TABLE products ADD COLUMN sold INTEGER DEFAULT 0"
            )

        async with db.execute("PRAGMA table_info(orders)") as cur:
            columns = [r[1] for r in await cur.fetchall()]

        migrations = {
            "product_id": "INTEGER",
            "image_id": "INTEGER",
            "delivery_status": "TEXT DEFAULT 'none'"
        }

        for name, definition in migrations.items():
            if name not in columns:
                await db.execute(
                    f"ALTER TABLE orders ADD COLUMN {name} {definition}"
                )

        await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_images_available
        ON product_images(product_id, status, id)
        """)

        await db.execute("""
        CREATE INDEX IF NOT EXISTS idx_orders_status
        ON orders(status)
        """)

        await db.commit()

# ---------------- USERS ----------------

async def add_user(user_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users(user_id) VALUES(?)",
            (user_id,)
        )
        await db.commit()

async def balance(user_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (user_id,)
        ) as cur:
            row = await cur.fetchone()
            return float(row[0]) if row else 0.0

# ---------------- PRODUCTS ----------------

async def products():
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT id, name, size, price, photo_id
        FROM products
        WHERE active=1
        ORDER BY id DESC
        """) as cur:
            return await cur.fetchall()

async def get_product(product_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT id, name, size, price, photo_id
        FROM products
        WHERE id=? AND active=1
        """, (product_id,)) as cur:
            return await cur.fetchone()

async def products_for_region(city, district):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT p.id, p.name, p.size, p.price, p.photo_id
        FROM products p
        JOIN product_regions r ON r.product_id=p.id
        WHERE p.active=1
        AND r.city=?
        AND r.district=?
        """, (city, district)) as cur:
            return await cur.fetchall()

async def add_product(name, size, price, photo_id=None):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("""
        INSERT INTO products(name, size, price, photo_id, active, sold)
        VALUES(?,?,?,?,1,0)
        """, (name, size, price, photo_id))
        await db.commit()
        return cur.lastrowid

async def set_product_regions(product_id, regions):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute(
            "DELETE FROM product_regions WHERE product_id=?",
            (product_id,)
        )
        for city, district in regions:
            await db.execute("""
            INSERT OR IGNORE INTO product_regions(
                product_id, city, district
            ) VALUES(?,?,?)
            """, (product_id, city, district))
        await db.commit()

async def get_product_regions(product_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT city, district FROM product_regions
        WHERE product_id=?
        """, (product_id,)) as cur:
            return await cur.fetchall()

async def update_price(product_id, price):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
        UPDATE products SET price=?
        WHERE id=? AND active=1
        """, (price, product_id))
        await db.commit()

async def update_photo(product_id, photo_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
        UPDATE products SET photo_id=?
        WHERE id=?
        """, (photo_id, product_id))
        await db.commit()

async def delete_product(product_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
        UPDATE products SET active=0
        WHERE id=?
        """, (product_id,))
        await db.commit()

# ---------------- IMAGE INVENTORY ----------------

async def add_product_images(product_id, file_ids):
    """
    Ավելացնում է մինչև 500 նկար մեկ ապրանքի համար։
    Վերադարձնում է ավելացված նկարների քանակը։
    """
    added = 0

    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute("""
        SELECT COUNT(*) FROM product_images
        WHERE product_id=?
        """, (product_id,)) as cur:
            total = (await cur.fetchone())[0]

        if total >= 500:
            await db.rollback()
            return 0

        async with db.execute("""
        SELECT id FROM products
        WHERE id=? AND active=1
        """, (product_id,)) as cur:
            if not await cur.fetchone():
                await db.rollback()
                return 0

        remaining = 500 - total

        for file_id in file_ids[:remaining]:
            cur = await db.execute("""
            INSERT OR IGNORE INTO product_images(
                product_id, file_id, status
            ) VALUES(?,?,'available')
            """, (product_id, file_id))
            added += cur.rowcount

        await db.commit()

    return added

async def image_inventory(product_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT
            COUNT(*),
            SUM(CASE WHEN status='available' THEN 1 ELSE 0 END),
            SUM(CASE WHEN status='delivered' THEN 1 ELSE 0 END),
            SUM(CASE WHEN status='assigned' THEN 1 ELSE 0 END)
        FROM product_images
        WHERE product_id=?
        """, (product_id,)) as cur:
            row = await cur.fetchone()

    return tuple(int(x or 0) for x in row)

async def delete_available_images(product_id):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("""
        DELETE FROM product_images
        WHERE product_id=? AND status='available'
        """, (product_id,))
        await db.commit()
        return cur.rowcount

# ---------------- ORDERS ----------------

async def save_order(data):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("""
        INSERT INTO orders(
            user_id, city, district, product, size,
            price, balance_used, product_id
        ) VALUES(?,?,?,?,?,?,?,?)
        """, (
            data["user_id"],
            data["city"],
            data["district"],
            data["product"],
            data["size"],
            data["price"],
            data.get("balance_used", 0),
            data.get("product_id")
        ))
        await db.commit()
        return cur.lastrowid

async def save_payment(order_id, payment_id, address, amount):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("""
        UPDATE orders
        SET payment_id=?, pay_address=?, pay_amount=?
        WHERE id=? AND status='pending'
        """, (str(payment_id), address, amount, order_id))
        await db.commit()

async def finish_order(payment_id, txid=None):
    """
    Վճարումը հաստատում է մեկ անգամ և պահեստից ամրագրում
    մեկ ազատ նկար՝ նույն transaction-ի ներսում։
    """
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute("""
        SELECT id, user_id, balance_used, status, product_id
        FROM orders WHERE payment_id=?
        """, (str(payment_id),)) as cur:
            row = await cur.fetchone()

        if not row:
            await db.rollback()
            return None

        order_id, user_id, used, status, product_id = row

        # Կրկնվող IPN-ի դեպքում նույն պատվերը վերադարձնել
        if status == "paid":
            await db.rollback()
            return user_id

        if status != "pending":
            await db.rollback()
            return None

        if product_id is not None:
            async with db.execute("""
            SELECT id FROM product_images
            WHERE product_id=? AND status='available'
            ORDER BY id LIMIT 1
            """, (product_id,)) as cur:
                image = await cur.fetchone()

            if not image:
                await db.rollback()
                return None

            image_id = image[0]

            cur = await db.execute("""
            UPDATE product_images
            SET status='assigned', order_id=?
            WHERE id=? AND status='available'
            """, (order_id, image_id))

            if cur.rowcount != 1:
                await db.rollback()
                return None

            await db.execute("""
            UPDATE orders SET image_id=?
            WHERE id=?
            """, (image_id, order_id))

            await db.execute("""
            UPDATE orders SET delivery_status='pending'
            WHERE id=?
            """, (order_id,))

        await db.execute("""
        INSERT OR IGNORE INTO users(user_id) VALUES(?)
        """, (user_id,))

        if used > 0:
            cur = await db.execute("""
            UPDATE users SET balance=balance-?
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

async def finish_order_from_balance(order_id, user_id):
    """Ամբողջությամբ հաշվեկշռով վճարված պատվերի մշակում։"""
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute("""
        SELECT user_id, product_id, balance_used, status
        FROM orders WHERE id=?
        """, (order_id,)) as cur:
            row = await cur.fetchone()

        if not row:
            await db.rollback()
            return False

        owner, product_id, used, status = row

        if owner != user_id or status != "pending":
            await db.rollback()
            return False

        async with db.execute("""
        SELECT balance FROM users WHERE user_id=?
        """, (user_id,)) as cur:
            bal = await cur.fetchone()

        if not bal or bal[0] < used:
            await db.rollback()
            return False

        if product_id is not None:
            async with db.execute("""
            SELECT id FROM product_images
            WHERE product_id=? AND status='available'
            ORDER BY id LIMIT 1
            """, (product_id,)) as cur:
                image = await cur.fetchone()

            if not image:
                await db.rollback()
                return False

            image_id = image[0]

            await db.execute("""
            UPDATE product_images
            SET status='assigned', order_id=?
            WHERE id=? AND status='available'
            """, (order_id, image_id))

            await db.execute("""
            UPDATE orders
            SET image_id=?, delivery_status='pending'
            WHERE id=?
            """, (image_id, order_id))

        await db.execute("""
        UPDATE users SET balance=balance-?
        WHERE user_id=?
        """, (used, user_id))

        await db.execute("""
        UPDATE orders SET status='paid'
        WHERE id=? AND status='pending'
        """, (order_id,))

        await db.commit()
        return True

async def get_order_delivery(payment_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT o.id, o.user_id, o.delivery_status, i.file_id
        FROM orders o
        LEFT JOIN product_images i ON i.id=o.image_id
        WHERE o.payment_id=?
        """, (str(payment_id),)) as cur:
            return await cur.fetchone()

async def get_pending_deliveries():
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT o.id, o.user_id, i.file_id
        FROM orders o
        JOIN product_images i ON i.id=o.image_id
        WHERE o.status='paid'
        AND o.delivery_status='pending'
        """) as cur:
            return await cur.fetchall()

async def mark_image_delivered(order_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute("""
        SELECT image_id FROM orders
        WHERE id=? AND status='paid'
        AND delivery_status='pending'
        """, (order_id,)) as cur:
            row = await cur.fetchone()

        if not row or row[0] is None:
            await db.rollback()
            return False

        await db.execute("""
        UPDATE product_images
        SET status='delivered'
        WHERE id=? AND order_id=? AND status='assigned'
        """, (row[0], order_id))

        await db.execute("""
        UPDATE orders SET delivery_status='sent'
        WHERE id=? AND delivery_status='pending'
        """, (order_id,))

        await db.commit()
        return True

async def cancel_order(order_id, user_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute("""
        SELECT image_id FROM orders
        WHERE id=? AND user_id=? AND status='pending'
        """, (order_id, user_id)) as cur:
            row = await cur.fetchone()

        if not row:
            await db.rollback()
            return False

        if row[0] is not None:
            await db.execute("""
            UPDATE product_images
            SET status='available', order_id=NULL
            WHERE id=? AND order_id=? AND status='assigned'
            """, (row[0], order_id))

        cur = await db.execute("""
        UPDATE orders SET status='cancelled'
        WHERE id=? AND user_id=? AND status='pending'
        """, (order_id, user_id))

        await db.commit()
        return cur.rowcount > 0

# ---------------- TOPUPS ----------------

async def create_topup(user_id, amount, payment_id, address):
    async with aiosqlite.connect(DATABASE) as db:
        cur = await db.execute("""
        INSERT INTO topups(user_id, amount, payment_id, pay_address)
        VALUES(?,?,?,?)
        """, (user_id, amount, str(payment_id), address))
        await db.commit()
        return cur.lastrowid

async def finish_topup(payment_id):
    async with aiosqlite.connect(DATABASE) as db:
        await db.execute("BEGIN IMMEDIATE")

        async with db.execute("""
        SELECT id, user_id, amount, status
        FROM topups WHERE payment_id=?
        """, (str(payment_id),)) as cur:
            row = await cur.fetchone()

        if not row or row[3] != "pending":
            await db.rollback()
            return None

        topup_id, user_id, amount, _ = row

        await db.execute("""
        INSERT OR IGNORE INTO users(user_id) VALUES(?)
        """, (user_id,))

        await db.execute("""
        UPDATE users SET balance=balance+?
        WHERE user_id=?
        """, (amount, user_id))

        await db.execute("""
        UPDATE topups SET status='paid'
        WHERE id=? AND status='pending'
        """, (topup_id,))

        await db.commit()
        return user_id

# ---------------- SALES REPORTS ----------------

async def sales_report():
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT
            COALESCE(SUM(price), 0),
            COUNT(*)
        FROM orders
        WHERE status='paid'
        """) as cur:
            total, count = await cur.fetchone()

        async with db.execute("""
        SELECT COALESCE(SUM(price), 0)
        FROM orders
        WHERE status='paid'
        AND date(created_at)=date('now')
        """) as cur:
            today = (await cur.fetchone())[0]

        async with db.execute("""
        SELECT COALESCE(SUM(price), 0)
        FROM orders
        WHERE status='paid'
        AND strftime('%Y-%m', created_at)=strftime('%Y-%m', 'now')
        """) as cur:
            month = (await cur.fetchone())[0]

    return {
        "total": float(total or 0),
        "today": float(today or 0),
        "month": float(month or 0),
        "count": int(count or 0)
    }

# ---------------- ADMIN ORDERS ----------------

async def admin_orders():
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT id, user_id, product, size, price,
               pay_amount, status
        FROM orders
        ORDER BY id DESC
        LIMIT 30
        """) as cur:
            return await cur.fetchall()
