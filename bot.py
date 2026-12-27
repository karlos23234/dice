
import asyncio
import hashlib
import hmac
import json
import io
import os

import aiohttp
import aiosqlite
import qrcode

from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup
)

from config import (
    BOT_TOKEN, ADMIN_ID, ADMIN_PIN,
    NOWPAYMENTS_API_KEY, NOWPAYMENTS_IPN_SECRET,
    BASE_URL, DATABASE, CITIES
)

from database import (
    init_db, add_user, balance, products,
    save_order, save_payment, finish_order,
    cancel_order, create_topup, finish_topup,
    update_price, update_photo, add_product,
    delete_product, admin_orders
)

bot = Bot(BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

API_URL = "https://api.nowpayments.io/v1"

class Shop(StatesGroup):
    city = State()
    product = State()
    district = State()
    receipt = State()
    topup_amount = State()

class Admin(StatesGroup):
    pin = State()
    price = State()
    photo = State()
    new_name = State()
    new_size = State()
    new_price = State()
    delete = State()
    balance_user = State()
    balance_amount = State()

def keyboard(items):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t, callback_data=d)]
            for t, d in items
        ]
    )


def main_menu():
    buttons = [
        ("🛍 Նոր պատվեր", "new_order"),
        ("💰 Իմ հաշվեկշիռը", "balance"),
        ("🧾 Իմ պատվերները", "my_orders"),
        ("💎 DASH հաշվեկշռի համալրում", "topup"),
        ("❌ Չեղարկել պատվերը", "cancel_order")
    ]

    if ADMIN_ID:
        buttons.append(("🔐 Ադմինի մուտք", "admin_login"))

    return keyboard(buttons)

    ])

def admin_menu():
    return keyboard([
        ("📦 Պատվերներ", "admin_orders"),
        ("🍋 Ապրանքներ", "admin_products"),
        ("💵 Գների փոփոխում", "admin_prices"),
        ("📸 Նկարի փոփոխում", "admin_photos"),
        ("➕ Ապրանք ավելացնել", "admin_add"),
        ("🗑 Ապրանք հեռացնել", "admin_delete"),
        ("💰 Հաճախորդի հաշվեկշիռ", "admin_balance"),
        ("🔐 Ադմինի մուտք", "admin_login")
    ])
def qr_photo(address, amount):
    payload = f"dash:{address}?amount={amount}"
    qr = qrcode.make(payload)
    image = io.BytesIO()
    image.name = "dash_qr.png"
    qr.save(image, format="PNG")
    image.seek(0)
    return image

async def api_request(method, endpoint, payload=None):
    headers = {
        "x-api-key": NOWPAYMENTS_API_KEY,
        "Content-Type": "application/json"
    }

    async with aiohttp.ClientSession() as session:
        async with session.request(
            method,
            API_URL + endpoint,
            headers=headers,
            json=payload,
            timeout=aiohttp.ClientTimeout(total=25)
        ) as response:
            result = await response.json(content_type=None)

            if response.status >= 400:
                raise RuntimeError(
                    f"NOWPayments error: {result}"
                )

            return result

async def create_dash_payment(amount_usd, order_id, description):
    return await api_request(
        "POST",
        "/payment",
        {
            "price_amount": round(float(amount_usd), 2),
            "price_currency": "usd",
            "pay_currency": "dash",
            "ipn_callback_url": BASE_URL + "/nowpayments-ipn",
            "order_id": str(order_id),
            "order_description": description,
            "is_fixed_rate": True,
            "is_fee_paid_by_user": False
        }
    )

def verify_ipn(payload, signature):
    if not signature:
        return False

    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False
    )

    expected = hmac.new(
        NOWPAYMENTS_IPN_SECRET.encode(),
        canonical.encode(),
        hashlib.sha512
    ).hexdigest()

    return hmac.compare_digest(expected, signature)

async def notify_admin(text):
    try:
        await bot.send_message(ADMIN_ID, text)
    except Exception:
        pass

async def payment_webhook(request):
    try:
        payload = await request.json()
        signature = request.headers.get("x-nowpayments-sig")

        if not verify_ipn(payload, signature):
            return web.Response(status=401, text="Invalid signature")

        payment_status = payload.get("payment_status")
        payment_id = str(payload.get("payment_id", ""))
        txid = payload.get("purchase_id") or payload.get("outcome_amount")

        if not payment_id:
            return web.Response(status=400, text="Missing payment ID")

        if payment_status == "finished":
            user_id = await finish_order(payment_id, str(txid or ""))

            if user_id:
                order = await get_order_for_notification(payment_id)
                await bot.send_message(
                    user_id,
                    "✅ Ձեր DASH վճարումը հաստատվել է։\n"
                    "Ձեր պատվերն ընդունված է։"
                )
                await notify_admin(
                    f"✅ Վճարված պատվեր\n"
                    f"Payment ID: {payment_id}"
                )
            else:
                topup_user = await finish_topup(payment_id)

                if topup_user:
                    await bot.send_message(
                        topup_user,
                        "💰 Ձեր հաշվեկշիռը հաջողությամբ համալրվել է։"
                    )
                    await notify_admin(
                        f"💰 Համալրումը հաստատվել է։\n"
                        f"Payment ID: {payment_id}"
                    )

        elif payment_status in ("failed", "expired", "refunded"):
            await notify_admin(
                f"⚠️ DASH վճարման կարգավիճակ՝ {payment_status}\n"
                f"Payment ID: {payment_id}"
            )

        return web.Response(text="OK")

    except Exception as error:
        print("IPN ERROR:", str(error))
        return web.Response(status=500, text="Server error")

async def get_order_for_notification(payment_id):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            "SELECT id FROM orders WHERE payment_id=?",
            (str(payment_id),)
        ) as cur:
            return await cur.fetchone()

@dp.message(Command("start"))
async def start(message: Message, state: FSMContext):
    await state.clear()
    await add_user(message.from_user.id)

    await message.answer(
        "Բարի գալուստ մեր խանութ։ 🛍️\n\n"
        "🇦🇲 Երկիր՝ Հայաստան\n"
        "Ընտրեք անհրաժեշտ բաժինը։",
        reply_markup=main_menu()
    )

@dp.callback_query(F.data == "new_order")
async def new_order(call: CallbackQuery, state: FSMContext):
    await state.clear()

    await call.message.answer(
        "🏙 Ընտրեք քաղաքը։",
        reply_markup=keyboard([
            (city, f"city:{i}")
            for i, city in enumerate(CITIES)
        ])
    )

    await state.set_state(Shop.city)
    await call.answer()

@dp.callback_query(Shop.city, F.data.startswith("city:"))
async def city_select(call: CallbackQuery, state: FSMContext):
    try:
        index = int(call.data.split(":")[1])
        city = CITIES[index]
    except (ValueError, IndexError):
        await call.answer("Սխալ քաղաք։")
        return

    await state.update_data(city=city)

    rows = await products()

    if not rows:
        await call.message.answer("Ապրանքներ չկան։")
        await state.clear()
        await call.answer()
        return

    await call.message.answer(
        "🍋 Ընտրեք ապրանքը և չափը։",
        reply_markup=keyboard([
            (
                f"{p[1]} | {p[2]} | {p[3]:.2f} USD",
                f"product:{p[0]}"
            )
            for p in rows
        ])
    )

    await state.set_state(Shop.product)
    await call.answer()


@dp.callback_query(F.data == "admin_products")
async def show_admin_products(call: CallbackQuery):
    if not await admin_check(call):
        return

    try:
        rows = await products()

        if not rows:
            await call.message.answer(
                "📦 Ապրանքների ցանկը դատարկ է։\n"
                "Օգտագործեք «Ապրանք ավելացնել» կոճակը։"
            )
        else:
            text = "📦 ԱՊՐԱՆՔՆԵՐԻ ՑԱՆԿԸ\n\n"

            for p in rows:
                text += (
                    f"🆔 ID՝ {p[0]}\n"
                    f"🍋 Անուն՝ {p[1]}\n"
                    f"📦 Չափ՝ {p[2]}\n"
                    f"💵 Գին՝ {float(p[3]):.2f} USD\n\n"
                )

            await call.message.answer(text)

    except Exception as error:
        print("ADMIN PRODUCTS ERROR:", repr(error))
        await call.message.answer(
            "⚠️ Ապրանքները բեռնել չհաջողվեց։"
        )

    await call.answer()


    await call.message.answer(
        "📍 Ընտրեք շրջանը։",
        reply_markup=keyboard([
            ("Երևան կենտրոն", "district:Երևան կենտրոն"),
            ("Երևան այլ շրջան", "district:Երևան այլ շրջան"),
            ("Այլ շրջան", "district:Այլ շրջան")
        ])
    )

    await state.set_state(Shop.district)
    await call.answer()

@dp.callback_query(Shop.district, F.data.startswith("district:"))
async def district_select(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    district = call.data.split(":", 1)[1]

    user_balance = await balance(call.from_user.id)
    used = min(user_balance, data["price"])
    payable = round(data["price"] - used, 2)

    if payable <= 0:
        order_id = await save_order({
            "user_id": call.from_user.id,
            "city": data["city"],
            "district": district,
            "product": data["product"],
            "size": data["size"],
            "price": data["price"],
            "balance_used": used
        })

        async with aiosqlite.connect(DATABASE) as db:
            await db.execute("""
            UPDATE orders SET status='paid'
            WHERE id=?
            """, (order_id,))
            await db.execute("""
            UPDATE users SET balance=balance-?
            WHERE user_id=?
            """, (used, call.from_user.id))
            await db.commit()

        await call.message.answer(
            f"✅ Պատվեր №{order_id} հաստատված է։",
            reply_markup=main_menu()
        )
        await notify_admin(f"Նոր ամբողջությամբ հաշվեկշռով վճարված պատվեր №{order_id}")
        await state.clear()
        await call.answer()
        return

    await call.message.answer("⏳ Ստեղծում եմ անհատական DASH վճարման հասցեն...")

    try:
        order_id = await save_order({
            "user_id": call.from_user.id,
            "city": data["city"],
            "district": district,
            "product": data["product"],
            "size": data["size"],
            "price": data["price"],
            "balance_used": used
        })

        payment = await create_dash_payment(
            payable,
            order_id,
            f"{data['product']} {data['size']}"
        )

        payment_id = payment["payment_id"]
        address = payment["pay_address"]
        dash_amount = float(payment["pay_amount"])

        await save_payment(
            order_id,
            payment_id,
            address,
            dash_amount
        )

        qr = qr_photo(address, dash_amount)

        await call.message.answer_photo(
            qr,
            caption=(
                f"💎 DASH ՎՃԱՐՈՒՄ\n\n"
                f"🧾 Պատվեր №{order_id}\n"
                f"🍋 {data['product']}\n"
                f"📦 Չափ՝ {data['size']}\n"
                f"💵 Արժեք՝ {data['price']:.2f} USD\n"
                f"💰 Բալանսից՝ {used:.2f} USD\n"
                f"💎 Վճարել՝ {dash_amount:.8f} DASH\n\n"
                f"📬 Ձեր անհատական հասցեն՝\n"
                f"`{address}`\n\n"
                "📷 Սկանավորեք QR կոդը Dash Wallet-ով։\n"
                "⏳ Վճարումը կստուգվի ավտոմատ։"
            ),
            parse_mode="Markdown",
            reply_markup=keyboard([
                ("❌ Չեղարկել պատվերը", f"cancel:{order_id}")
            ])
        )

        await notify_admin(
            f"🛍 Նոր պատվեր №{order_id}\n"
            f"Հաճախորդ՝ {call.from_user.id}\n"
            f"Վճարում՝ {dash_amount:.8f} DASH\n"
            f"Payment ID՝ {payment_id}"
        )

        await state.clear()

    except Exception as error:
        print("PAYMENT ERROR:", str(error))
        await call.message.answer(
            "⚠️ Վճարման հասցե ստեղծել չհաջողվեց։ "
            "Փորձեք ավելի ուշ։"
        )

    await call.answer()

@dp.callback_query(F.data.startswith("cancel:"))
async def cancel_user_order(call: CallbackQuery):
    order_id = int(call.data.split(":")[1])

    success = await cancel_order(order_id, call.from_user.id)

    if success:
        await call.message.answer("❌ Պատվերը չեղարկվեց։")
        await notify_admin(f"Չեղարկվել է պատվեր №{order_id}")
    else:
        await call.message.answer(
            "Պատվերը հնարավոր չէ չեղարկել։ "
            "Եթե վճարումն արդեն ընթացքի մեջ է, կապվեք ադմինի հետ։"
        )

    await call.answer()

@dp.callback_query(F.data == "balance")
async def show_balance(call: CallbackQuery):
    value = await balance(call.from_user.id)
    await call.message.answer(f"💰 Ձեր հաշվեկշիռը՝ {value:.2f} USD")
    await call.answer()

@dp.callback_query(F.data == "topup")
async def topup_start(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(Shop.topup_amount)
    await call.message.answer("Մուտքագրեք համալրման գումարը USD-ով։")
    await call.answer()

@dp.message(Shop.topup_amount)
async def topup_amount(message: Message, state: FSMContext):
    try:
        amount = float(message.text.replace(",", "."))
        if not 0 < amount <= 100000:
            raise ValueError
    except (ValueError, AttributeError):
        await message.answer("Մուտքագրեք ճիշտ գումար։")
        return

    try:
        temp_id = f"TOPUP-{message.from_user.id}-{message.message_id}"

        payment = await create_dash_payment(
            amount,
            temp_id,
            "LimonShop balance topup"
        )

        payment_id = payment["payment_id"]
        address = payment["pay_address"]
        dash_amount = float(payment["pay_amount"])

        await create_topup(
            message.from_user.id,
            amount,
            payment_id,
            address
        )

        await message.answer_photo(
            qr_photo(address, dash_amount),
            caption=(
                "💎 DASH ՀԱՇՎԵԿՇՌԻ ՀԱՄԱԼՐՈՒՄ\n\n"
                f"💵 Գումար՝ {amount:.2f} USD\n"
                f"💎 Վճարել՝ {dash_amount:.8f} DASH\n\n"
                f"📬 Հասցե՝\n`{address}`\n\n"
                "Վճարումը ստուգվելուց հետո գումարը "
                "կավելանա ձեր հաշվեկշռին։"
            ),
            parse_mode="Markdown",
            reply_markup=main_menu()
        )

        await state.clear()

    except Exception as error:
        print("TOPUP ERROR:", error)
        await message.answer("Վճարման հարցում սխալ առաջացավ։")

@dp.callback_query(F.data == "my_orders")
async def my_orders(call: CallbackQuery):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT id,product,size,price,pay_amount,status
        FROM orders WHERE user_id=?
        ORDER BY id DESC LIMIT 20
        """, (call.from_user.id,)) as cur:
            rows = await cur.fetchall()

    if not rows:
        await call.message.answer("Պատվերներ դեռ չկան։")
    else:
        for row in rows:
            await call.message.answer(
                f"Պատվեր №{row[0]}\n"
                f"🍋 {row[1]} / {row[2]}\n"
                f"💵 {row[3]:.2f} USD\n"
                f"💎 {row[4]:.8f} DASH\n"
                f"Կարգավիճակ՝ {row[5]}"
            )

    await call.answer()

@dp.callback_query(F.data == "cancel_order")
async def cancel_menu(call: CallbackQuery):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute("""
        SELECT id FROM orders
        WHERE user_id=? AND status='pending'
        """, (call.from_user.id,)) as cur:
            rows = await cur.fetchall()

    if not rows:
        await call.message.answer("Չեղարկվող պատվերներ չկան։")
    else:
        await call.message.answer(
            "Ընտրեք պատվերը։",
            reply_markup=keyboard([
                (f"❌ №{r[0]}", f"cancel:{r[0]}")
                for r in rows
            ])
        )

    await call.answer()

# ---------------- ADMIN ----------------

def is_admin(user_id):
    return user_id == ADMIN_ID

async def admin_check(call):
    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return False
    return True

@dp.message(Command("admin"))
async def admin_login(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return

    await state.clear()
    await state.set_state(Admin.pin)
    await message.answer("🔐 Մուտքագրեք ադմինի PIN-ը։")
@dp.callback_query(F.data == "admin_login")
async def admin_login_button(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return

    await state.clear()
    await state.set_state(Admin.pin)

    await call.message.answer("🔐 Մուտքագրեք ադմինի PIN-ը։")
    await call.answer()
@dp.message(Admin.pin)
async def check_pin(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if message.text != ADMIN_PIN:
        await state.clear()
        await message.answer("❌ Սխալ PIN։")
        return

    await state.clear()
    await message.answer("👨‍💻 Ադմինի վահանակ", reply_markup=admin_menu())

@dp.callback_query(F.data == "admin_orders")
async def show_admin_orders(call: CallbackQuery):
    if not await admin_check(call):
        return

    rows = await admin_orders()

    if not rows:
        await call.message.answer("Պատվերներ չկան։")

    for r in rows:
        await call.message.answer(
            f"№{r[0]} | Հաճախորդ {r[1]}\n"
            f"{r[2]} / {r[3]}\n"
            f"USD՝ {r[4]}\n"
            f"DASH՝ {r[5]}\n"
            f"Կարգավիճակ՝ {r[6]}"
        )

    await call.answer()

@dp.callback_query(F.data == "admin_products")
async def show_admin_products(call: CallbackQuery):
    if not await admin_check(call):
        return

    rows = await products()

    for p in rows:
        await call.message.answer(
            f"ID՝ {p[0]}\n"
            f"{p[1]} / {p[2]}\n"
            f"Գին՝ {p[3]} USD"
        )

    await call.answer()

@dp.callback_query(F.data == "admin_prices")
async def price_menu(call: CallbackQuery):
    if not await admin_check(call):
        return

    await call.message.answer(
        "Ընտրեք ապրանքը։",
        reply_markup=keyboard([
            (f"{p[1]} {p[2]} — {p[3]} USD", f"price:{p[0]}")
            for p in await products()
        ])
    )
    await call.answer()

@dp.callback_query(F.data.startswith("price:"))
async def price_select(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return

    product_id = int(call.data.split(":")[1])
    await state.update_data(product_id=product_id)
    await state.set_state(Admin.price)
    await call.message.answer("Մուտքագրեք նոր USD գինը։")
    await call.answer()

@dp.message(Admin.price)
async def price_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        price = float(message.text.replace(",", "."))
        if not 0 < price <= 100000:
            raise ValueError
    except (ValueError, AttributeError):
        await message.answer("Սխալ գին։")
        return

    data = await state.get_data()
    await update_price(data["product_id"], price)
    await state.clear()
    await message.answer("✅ Գինը փոխվեց։")

@dp.callback_query(F.data == "admin_photos")
async def photo_menu(call: CallbackQuery):
    if not await admin_check(call):
        return

    await call.message.answer(
        "Ընտրեք ապրանքը։",
        reply_markup=keyboard([
            (f"{p[1]} {p[2]}", f"photo:{p[0]}")
            for p in await products()
        ])
    )
    await call.answer()

@dp.callback_query(F.data.startswith("photo:"))
async def photo_select(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return

    product_id = int(call.data.split(":")[1])
    await state.update_data(product_id=product_id)
    await state.set_state(Admin.photo)
    await call.message.answer("Ուղարկեք նոր ապրանքի լուսանկարը։")
    await call.answer()

@dp.message(Admin.photo, F.photo)
async def photo_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    data = await state.get_data()
    await update_photo(
        data["product_id"],
        message.photo[-1].file_id
    )
    await state.clear()
    await message.answer("✅ Նկարը պահպանվեց։")

@dp.callback_query(F.data == "admin_add")
async def add_start(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return

    await state.clear()
    await state.set_state(Admin.new_name)
    await call.message.answer("Մուտքագրեք ապրանքի անունը։")
    await call.answer()

@dp.message(Admin.new_name)
async def add_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    await state.update_data(name=message.text.strip()[:100])
    await state.set_state(Admin.new_size)
    await message.answer("Մուտքագրեք չափը, օրինակ՝ 1E կամ 2E։")

@dp.message(Admin.new_size)
async def add_size(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    await state.update_data(size=message.text.strip()[:20])
    await state.set_state(Admin.new_price)
    await message.answer("Մուտքագրեք ապրանքի գինը USD-ով։")

@dp.message(Admin.new_price)
async def add_price(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        price = float(message.text.replace(",", "."))
        if not 0 < price <= 100000:
            raise ValueError
    except (ValueError, AttributeError):
        await message.answer("Սխալ գին։")
        return

    data = await state.get_data()

    try:
        await add_product(data["name"], data["size"], price)
    except Exception:
        await message.answer("Ապրանքը հնարավոր չէ ավելացնել։")
        return

    await state.clear()
    await message.answer(
        "✅ Ապրանքը ավելացվեց։ Նկար կարող եք ավելացնել նկարի բաժնից։"
    )

@dp.callback_query(F.data == "admin_delete")
async def delete_menu(call: CallbackQuery):
    if not await admin_check(call):
        return

    await call.message.answer(
        "Ընտրեք հեռացվող ապրանքը։",
        reply_markup=keyboard([
            (f"{p[1]} {p[2]}", f"delete:{p[0]}")
            for p in await products()
        ])
    )
    await call.answer()

@dp.callback_query(F.data.startswith("delete:"))
async def delete_confirm(call: CallbackQuery):
    if not await admin_check(call):
        return

    product_id = int(call.data.split(":")[1])
    await delete_product(product_id)
    await call.message.answer("🗑 Ապրանքը հեռացվեց։")
    await call.answer()

@dp.callback_query(F.data == "admin_balance")
async def admin_balance_start(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return

    await state.clear()
    await state.set_state(Admin.balance_user)
    await call.message.answer("Մուտքագրեք հաճախորդի Telegram ID-ն։")
    await call.answer()

@dp.message(Admin.balance_user)
async def admin_balance_user(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        user_id = int(message.text)
    except (ValueError, TypeError):
        await message.answer("Սխալ ID։")
        return

    await state.update_data(user_id=user_id)
    await state.set_state(Admin.balance_amount)
    await message.answer("Մուտքագրեք գումարը USD-ով։")

@dp.message(Admin.balance_amount)
async def admin_balance_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        amount = float(message.text.replace(",", "."))
        if not -100000 <= amount <= 100000:
            raise ValueError
    except (ValueError, AttributeError):
        await message.answer("Սխալ գումար։")
        return

    data = await state.get_data()

    async with aiosqlite.connect(DATABASE) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users(user_id) VALUES(?)",
            (data["user_id"],)
        )
        await db.execute(
            "UPDATE users SET balance=balance+? WHERE user_id=?",
            (amount, data["user_id"])
        )
        await db.commit()

    new_value = await balance(data["user_id"])
    await state.clear()

    await message.answer(
        f"✅ Հաշվեկշիռը թարմացվեց։\n"
        f"Նոր հաշվեկշիռ՝ {new_value:.2f} USD"
    )

@dp.message(Command("cancel"))
async def cancel_state(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Գործողությունը չեղարկվեց։",
        reply_markup=main_menu()
    )

async def health(request):
    return web.Response(text="LimonShop is running")

async def start_server():
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_post("/nowpayments-ipn", payment_webhook)

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

    print(f"Webhook server running on port {port}")
    return runner

async def main():
    await init_db()
    runner = await start_server()

    print("LimonShop started")

    try:
        await dp.start_polling(bot)
    finally:
        await runner.cleanup()
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())
