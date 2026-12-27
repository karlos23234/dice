import asyncio
import hashlib
import hmac
import json
import os
import io
import logging

import aiohttp
import aiosqlite
import qrcode

from aiohttp import web

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BufferedInputFile

from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup
)

from config import (
    BOT_TOKEN,
    ADMIN_ID,
    ADMIN_PIN,
    NOWPAYMENTS_API_KEY,
    NOWPAYMENTS_IPN_SECRET,
    BASE_URL,
    DATABASE
)

from database import (
    init_db,
    get_admin_pin,
    set_admin_pin,
    add_user,
    balance,
    add_inventory,
    get_districts,
    get_inventory,
    get_inventory_item,
    create_order,
    save_payment,
    finish_order,
    get_order_items,
    cancel_order,
    sales_report,
    inventory_report
)

# =================================
# CONFIGURATION
# =================================

API_URL = "https://api.nowpayments.io/v1"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

logger = logging.getLogger("LimonShop")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

CITIES = {
    "Երևան": [
        "Շենգավիթ",
        "Կենտրոն",
        "Կվարտալ",
        "Մալաթիա",
        "Մասիվ",
        "Զեյթուն"
    ],
    "Մարզեր": [
        "Էջմիածին",
        "Աբովյան",
        "Մասիս"
    ]
}

# =================================
# FSM
# =================================
class Shop(StatesGroup):
    city = State()
    district = State()
    selecting = State()

    admin_pin = State()
    change_admin_pin = State()

    upload_city = State()
    upload_district = State()
    upload_weight = State()
    upload_price = State()
    upload_photos = State()
# =================================
# KEYBOARDS
# =================================

def keyboard(items, columns=1):

    rows = []
    current = []

    for title, callback in items:

        current.append(
            InlineKeyboardButton(
                text=title,
                callback_data=callback
            )
        )

        if len(current) == columns:
            rows.append(current)
            current = []

    if current:
        rows.append(current)

    return InlineKeyboardMarkup(
        inline_keyboard=rows
    )


def main_menu():

    return keyboard([
        ("🛍 Գնել ապրանք", "buy"),
        ("💰 Իմ հաշվեկշիռը", "balance"),
        ("🧾 Իմ պատվերները", "my_orders"),
        ("🔐 Ադմինի մուտք", "admin_login")
    ])


def admin_menu():
    return keyboard([
        ("📸 Ավելացնել նկարներ", "upload"),
        ("📦 Ապրանքների մնացորդ", "stock"),
        ("📊 Այսօրվա հաշվետվություն", "report_today"),
        ("📅 30 օրվա հաշվետվություն", "report_month"),
        ("🛍 Վաճառքների պատմություն", "admin_orders"),
        ("🔑 Փոխել PIN-ը", "change_pin"),
        ("⬅️ Գլխավոր մենյու", "home")
    ])



def is_admin(user_id):
    return user_id == ADMIN_ID


async def admin_check(call):

    if not is_admin(call.from_user.id):

        await call.answer(
            "Մուտքն արգելված է։",
            show_alert=True
        )

        return False

    return True


async def notify_admin(message):

    try:
        await bot.send_message(
            ADMIN_ID,
            message
        )

    except Exception:
        logger.exception("ADMIN ERROR")


# =================================
# QR CODE
# =================================

def qr_photo(address, amount):

    payload = f"dash:{address}?amount={amount}"

    qr = qrcode.make(payload)

    image = io.BytesIO()
    image.name = "dash_qr.png"

    qr.save(image, format="PNG")
    image.seek(0)

    return image
    # =================================
# NOWPAYMENTS API
# =================================

async def api_request(method, endpoint, payload=None):

    headers = {
        "x-api-key": NOWPAYMENTS_API_KEY,
        "Content-Type": "application/json"
    }

    timeout = aiohttp.ClientTimeout(total=30)

    async with aiohttp.ClientSession(
        timeout=timeout
    ) as session:

        async with session.request(
            method,
            API_URL + endpoint,
            headers=headers,
            json=payload
        ) as response:

            raw = await response.text()

            try:
                result = json.loads(raw)
            except json.JSONDecodeError:
                result = {"response": raw}

            logger.info(
                "NOWPAYMENTS STATUS: %s",
                response.status
            )

            if response.status >= 400:
                logger.error(
                    "NOWPAYMENTS ERROR: %s",
                    result
                )

                raise RuntimeError(
                    f"NOWPayments HTTP {response.status}: {result}"
                )

            return result


# =================================
# CREATE DASH PAYMENT
# =================================

async def create_dash_payment(
    amount_usd,
    order_id,
    description="LimonShop order"
):

    if not NOWPAYMENTS_API_KEY:
        raise RuntimeError("API KEY missing")

    if not BASE_URL.startswith("https://"):
        raise RuntimeError("BASE_URL must use HTTPS")

    payload = {
        "price_amount": round(float(amount_usd), 2),
        "price_currency": "usd",
        "pay_currency": "dash",
        "ipn_callback_url": (
            BASE_URL.rstrip("/") +
            "/nowpayments-ipn"
        ),
        "order_id": str(order_id),
        "order_description": str(description),
        "is_fixed_rate": True,
        "is_fee_paid_by_user": False
    }

    payment = await api_request(
        "POST",
        "/payment",
        payload
    )

    required = [
        "payment_id",
        "pay_address",
        "pay_amount"
    ]

    for key in required:

        if payment.get(key) is None:
            raise RuntimeError(
                f"Missing field {key}: {payment}"
            )

    return payment


# =================================
# VERIFY IPN
# =================================

def verify_ipn(payload, signature):

    if not signature:
        return False

    if not NOWPAYMENTS_IPN_SECRET:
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

    return hmac.compare_digest(
        expected,
        signature
    )


# =================================
# HEALTH CHECK
# =================================

async def health(request):

    return web.Response(
        text="LimonShop is running"
    )


# =================================
# PAYMENT WEBHOOK
# =================================

async def payment_webhook(request):

    try:

        raw = await request.read()

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return web.Response(status=400)

        signature = request.headers.get(
            "x-nowpayments-sig"
        )

        if not verify_ipn(payload, signature):
            logger.warning("INVALID IPN SIGNATURE")
            return web.Response(status=401)

        payment_id = str(
            payload.get("payment_id", "")
        )

        status = payload.get("payment_status")

        if not payment_id:
            return web.Response(status=400)

        logger.info(
            "PAYMENT: %s | STATUS: %s",
            payment_id,
            status
        )

        if status == "finished":

            async with aiosqlite.connect(DATABASE) as db:

                async with db.execute("""
                    SELECT
                        o.id,
                        o.user_id,
                        o.city,
                        o.district,
                        o.total,
                        o.status,
                        p.amount
                    FROM orders o
                    JOIN payments p
                        ON p.order_id=o.id
                    WHERE p.payment_id=?
                """, (payment_id,)) as cursor:

                    order = await cursor.fetchone()

            if not order:
                return web.Response(status=404)

            (
                order_id,
                user_id,
                city,
                district,
                total,
                order_status,
                expected_dash
            ) = order

            if order_status != "pending":
                return web.Response(text="Already processed")

            try:
                actual_dash = float(payload["actually_paid"])
                expected_dash = float(expected_dash)
                actual_usd = float(payload["price_amount"])
            except (KeyError, ValueError, TypeError):
                return web.Response(status=400)

            if payload.get("pay_currency", "").lower() != "dash":
                return web.Response(status=400)

            if actual_dash + 0.00000001 < expected_dash:
                return web.Response(status=400)

            if abs(actual_usd - float(total)) > 0.01:
                return web.Response(status=400)

            txid = str(payload.get("payin_hash") or "")

            user = await finish_order(
                payment_id,
                txid
            )

            if user:

                items = await get_order_items(order_id)

                await bot.send_message(
                    user_id,
                    (
                        "✅ ՎՃԱՐՈՒՄԸ ՀԱՍՏԱՏՎԵԼ Է։\n\n"
                        f"🧾 Պատվեր №{order_id}\n"
                        f"📍 {district}\n"
                        f"📸 Նկարների քանակ՝ {len(items)}\n"
                        f"💵 Գումար՝ {float(total):.2f}$\n\n"
                        "Ձեր նկարները՝"
                    )
                )

                for file_id, price in items:

                    await bot.send_photo(
                        user_id,
                        file_id,
                        caption=f"🍋 Գնված նկար | {price:.2f}$"
                    )

                await notify_admin(
                    (
                        "✅ ՆՈՐ ՎԱՃԱՌՔ\n\n"
                        f"Պատվեր՝ №{order_id}\n"
                        f"Հաճախորդ՝ {user_id}\n"
                        f"Քաղաք՝ {city}\n"
                        f"Համայնք՝ {district}\n"
                        f"Նկարներ՝ {len(items)}\n"
                        f"Գումար՝ {float(total):.2f}$"
                    )
                )

        elif status in ("failed", "expired", "refunded"):

            await notify_admin(
                f"⚠️ Վճարման կարգավիճակ՝ {status}\n"
                f"Payment ID՝ {payment_id}"
            )

        return web.Response(text="OK")

    except Exception:
        logger.exception("WEBHOOK ERROR")
        return web.Response(status=500)


# =================================
# WEB SERVER
# =================================

async def start_server():

    app = web.Application()

    app.router.add_get("/", health)

    app.router.add_post(
        "/nowpayments-ipn",
        payment_webhook
    )

    runner = web.AppRunner(app)

    await runner.setup()

    port = int(os.getenv("PORT", "10000"))

    site = web.TCPSite(
        runner,
        "0.0.0.0",
        port
    )

    await site.start()

    logger.info("WEB SERVER STARTED")

    return runner
    # =================================
# START COMMAND
# =================================

@dp.message(Command("start"))
async def start(message: Message, state: FSMContext):

    await state.clear()

    await add_user(message.from_user.id)

    await message.answer(
        "🍋 Բարի գալուստ LimonShop։\n\n"
        "🇦🇲 Հայաստան\n"
        "Ընտրեք անհրաժեշտ բաժինը։",
        reply_markup=main_menu()
    )


# =================================
# HOME
# =================================

@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery, state: FSMContext):

    await state.clear()

    await call.message.answer(
        "Գլխավոր մենյու։",
        reply_markup=main_menu()
    )

    await call.answer()


# =================================
# BUY
# =================================

@dp.callback_query(F.data == "buy")
async def buy(call: CallbackQuery, state: FSMContext):

    await state.clear()

    await call.message.answer(
        "🏙 Ընտրեք տարածքը։",
        reply_markup=keyboard([
            (city, f"city:{city}")
            for city in CITIES
        ])
    )

    await state.set_state(Shop.city)

    await call.answer()


# =================================
# CITY SELECTION
# =================================

@dp.callback_query(
    Shop.city,
    F.data.startswith("city:")
)
async def city_select(call: CallbackQuery, state: FSMContext):

    city = call.data.split(":", 1)[1]

    if city not in CITIES:
        await call.answer("Սխալ տարածք։")
        return

    await state.update_data(city=city)

    available = await get_districts(city)

    buttons = []

    for district, count, min_price in available:

        if district in CITIES[city] and count > 0:

            buttons.append((
                f"🟢 {district} ({count} հատ)",
                f"district:{district}"
            ))

    if not buttons:

        await call.message.answer(
            "Այս տարածքում նկարներ չկան։"
        )

        await call.answer()
        return

    await call.message.answer(
        "📍 Ընտրեք համայնքը։",
        reply_markup=keyboard(buttons)
    )

    await state.set_state(Shop.district)

    await call.answer()


# =================================
# DISTRICT SELECTION
# =================================

@dp.callback_query(
    Shop.district,
    F.data.startswith("district:")
)
async def district_select(call: CallbackQuery, state: FSMContext):

    data = await state.get_data()

    district = call.data.split(":", 1)[1]

    if district not in CITIES.get(data.get("city"), []):

        await call.answer("Սխալ համայնք։")
        return

    rows = await get_inventory(
        data["city"],
        district
    )

    if not rows:

        await call.message.answer(
            "Այս համայնքում նկարներ չկան։"
        )

        await call.answer()
        return

    await state.update_data(
        district=district,
        selected=[]
    )

    buttons = []

    for item_id, file_id, price in rows:

        buttons.append((
            f"🍋 №{item_id} | {price:.2f}$",
            f"select:{item_id}"
        ))

    buttons.append((
        "❌ Չեղարկել",
        "stop_selection"
    ))

    await call.message.answer(
        f"📍 {district}\n\n"
        "Ընտրեք նկարները։",
        reply_markup=keyboard(buttons, columns=2)
    )

    await state.set_state(Shop.selecting)

    await call.answer()


# =================================
# SELECT ITEM
# =================================

@dp.callback_query(
    Shop.selecting,
    F.data.startswith("select:")
)
async def select_item(call: CallbackQuery, state: FSMContext):

    try:
        item_id = int(call.data.split(":")[1])
    except ValueError:
        await call.answer("Սխալ ապրանք։")
        return

    item = await get_inventory_item(item_id)

    if not item:

        await call.answer(
            "Ապրանքն արդեն վաճառված է։",
            show_alert=True
        )

        return

    data = await state.get_data()

    if (
        item[2] != data.get("city")
        or item[3] != data.get("district")
    ):

        await call.answer("Սխալ համայնք։")
        return

    await state.update_data(
        selected=[item_id],
        total=float(item[4])
    )

    await call.answer("Ապրանքն ընտրվեց։")

    await call.message.answer(
        "🧾 ՊԱՏՎԵՐԻ ԱՄՓՈՓՈՒՄ\n\n"
        f"🍋 Ապրանք՝ {item_id}\n"
        f"📍 Համայնք՝ {data['district']}\n"
        f"💵 Գին՝ {float(item[4]):.2f}$",

        reply_markup=keyboard([
            ("💎 Անցնել DASH վճարման", "pay_order"),
            ("❌ Չեղարկել", "stop_selection")
        ])
    )


# =================================
# FINISH SELECTION
# =================================

@dp.callback_query(
    Shop.selecting,
    F.data == "finish_selection"
)
async def finish_selection(call: CallbackQuery, state: FSMContext):

    data = await state.get_data()

    selected = data.get("selected", [])

    if not selected:

        await call.answer(
            "Ընտրեք առնվազն մեկ նկար։",
            show_alert=True
        )

        return

    items = []

    for item_id in selected:

        item = await get_inventory_item(item_id)

        if not item:

            await call.message.answer(
                f"Նկար №{item_id} այլևս հասանելի չէ։"
            )

            await call.answer()
            return

        items.append((
            item[0],
            item[1],
            float(item[4])
        ))

    total = round(
        sum(item[2] for item in items),
        2
    )

    await state.update_data(total=total)

    await call.message.answer(
        "🧾 ՊԱՏՎԵՐԻ ԱՄՓՈՓՈՒՄ\n\n"
        f"📍 Համայնք՝ {data['district']}\n"
        f"📸 Նկարներ՝ {len(items)}\n"
        f"💰 Ընդհանուր՝ {total:.2f} USD",

        reply_markup=keyboard([
            ("💎 Վճարել DASH-ով", "pay_order"),
            ("❌ Չեղարկել", "stop_selection")
        ])
    )

    await call.answer()


# =================================
# STOP SELECTION
# =================================

@dp.callback_query(F.data == "stop_selection")
async def stop_selection(call: CallbackQuery, state: FSMContext):

    await state.clear()

    await call.message.answer(
        "Պատվերը չեղարկվեց։",
        reply_markup=main_menu()
    )

    await call.answer()
    # =================================
# CUSTOMER PAYMENT
# =================================


@dp.callback_query(F.data == "pay_order")
async def pay_order(call: CallbackQuery, state: FSMContext):

    data = await state.get_data()
    selected = data.get("selected", [])

    if not selected:
        await call.answer(
            "Պատվեր չկա։",
            show_alert=True
        )
        return

    await call.answer()

    await call.message.answer(
        "⏳ Ստեղծում եմ DASH վճարման հարցումը..."
    )

    order_id = None

    try:
        items = []

        for item_id in selected:
            item = await get_inventory_item(item_id)

            if not item:
                raise RuntimeError(
                    f"Նկար №{item_id} այլևս հասանելի չէ։"
                )

            items.append((
                item[0],
                item[1],
                float(item[4])
            ))

        total = round(
            sum(item[2] for item in items),
            2
        )

        order_id, total = await create_order(
            call.from_user.id,
            data["city"],
            data["district"],
            items
        )

        payment = await create_dash_payment(
            total,
            order_id
        )

        payment_id = str(payment["payment_id"])
        address = payment["pay_address"]
        dash_amount = float(payment["pay_amount"])

        await save_payment(
            order_id,
            payment_id,
            address,
            dash_amount
        )

        qr = qr_photo(address, dash_amount)

        if isinstance(qr, bytes):
            photo = BufferedInputFile(
                qr,
                filename="dash_qr.png"
            )
        else:
            photo = BufferedInputFile(
                qr.getvalue(),
                filename="dash_qr.png"
            )

        await call.message.answer_photo(
            photo=photo,
            caption=(
                "💎 DASH ՎՃԱՐՈՒՄ\n\n"
                f"🧾 Պատվեր №{order_id}\n"
                f"📍 {data['district']}\n"
                f"📸 Նկարներ՝ {len(items)}\n"
                f"💵 Ընդհանուր՝ {total:.2f} USD\n"
                f"💎 Վճարել՝ {dash_amount:.8f} DASH\n\n"
                f"📬 Հասցե՝\n`{address}`\n\n"
                "📷 Սկանավորեք QR կոդը։\n"
                "Վճարումը կհաստատվի ավտոմատ։"
            ),
            parse_mode="Markdown",
            reply_markup=keyboard([
                ("📋 Պատճենել հասցեն", f"copy:{order_id}"),
                ("❌ Չեղարկել պատվերը", f"cancel:{order_id}")
            ])
        )

        await notify_admin(
            (
                "🛍 ՆՈՐ ՊԱՏՎԵՐ\n\n"
                f"№{order_id}\n"
                f"Հաճախորդ՝ {call.from_user.id}\n"
                f"Համայնք՝ {data['district']}\n"
                f"Նկարներ՝ {len(items)}\n"
                f"Գումար՝ {total:.2f}$\n"
                f"DASH՝ {dash_amount:.8f}"
            )
        )

        await state.clear()

    except Exception as error:
        logger.exception("PAYMENT ERROR")

        error_text = str(error)

        if order_id:
            await cancel_order(
                order_id,
                call.from_user.id
            )

        await call.message.answer(
            "⚠️ DASH վճարումը չստացվեց։\n\n"
            f"Պատճառը՝ {error_text[:250]}"
        )



# =================================
# COPY DASH ADDRESS
# =================================

@dp.callback_query(F.data.startswith("copy:"))
async def copy_address(call: CallbackQuery):

    try:
        order_id = int(
            call.data.split(":")[1]
        )

    except ValueError:
        await call.answer("Սխալ պատվեր։")
        return

    async with aiosqlite.connect(DATABASE) as db:

        async with db.execute("""
            SELECT address, payment_id
            FROM payments
            WHERE order_id=?
        """, (order_id,)) as cursor:

            row = await cursor.fetchone()

    if not row:

        await call.answer(
            "Հասցեն չի գտնվել։",
            show_alert=True
        )

        return

    await call.message.answer(
        f"📋 DASH հասցեն՝\n`{row[0]}`",
        parse_mode="Markdown"
    )

    await call.answer(
        "Հասցեն ուղարկվեց։"
    )


# =================================
# CANCEL ORDER
# =================================

@dp.callback_query(F.data.startswith("cancel:"))
async def cancel_user_order(call: CallbackQuery):

    try:
        order_id = int(
            call.data.split(":")[1]
        )

    except ValueError:
        await call.answer("Սխալ պատվեր։")
        return

    success = await cancel_order(
        order_id,
        call.from_user.id
    )

    if success:

        await call.message.answer(
            "❌ Պատվերը չեղարկվեց։"
        )

        await notify_admin(
            f"Չեղարկվել է պատվեր №{order_id}"
        )

    else:

        await call.message.answer(
            "Պատվերը հնարավոր չէ չեղարկել։"
        )

    await call.answer()


# =================================
# CUSTOMER BALANCE
# =================================

@dp.callback_query(F.data == "balance")
async def show_balance(call: CallbackQuery):

    value = await balance(
        call.from_user.id
    )

    await call.message.answer(
        f"💰 Ձեր հաշվեկշիռը՝ {value:.2f} USD"
    )

    await call.answer()


# =================================
# CUSTOMER ORDERS
# =================================

@dp.callback_query(F.data == "my_orders")
async def my_orders(call: CallbackQuery):

    async with aiosqlite.connect(DATABASE) as db:

        async with db.execute("""
            SELECT
                id,
                city,
                district,
                total,
                status
            FROM orders
            WHERE user_id=?
            ORDER BY id DESC
            LIMIT 20
        """, (call.from_user.id,)) as cursor:

            rows = await cursor.fetchall()

    if not rows:

        await call.message.answer(
            "Պատվերներ դեռ չկան։"
        )

    else:

        for row in rows:

            await call.message.answer(
                f"🧾 Պատվեր №{row[0]}\n"
                f"🏙 {row[1]}\n"
                f"📍 {row[2]}\n"
                f"💵 {row[3]:.2f}$\n"
                f"Կարգավիճակ՝ {row[4]}"
            )

    await call.answer()
    # =================================
# ADMIN LOGIN COMMAND
# =================================

@dp.message(Command("admin"))
async def admin_command(
    message: Message,
    state: FSMContext
):

    if not is_admin(message.from_user.id):
        return

    await state.clear()

    await state.set_state(
        Shop.admin_pin
    )

    await message.answer(
        "🔐 Մուտքագրեք ադմինի PIN-ը։"
    )


# =================================
# ADMIN LOGIN BUTTON
# =================================

@dp.callback_query(F.data == "admin_login")
async def admin_login(
    call: CallbackQuery,
    state: FSMContext
):

    if not is_admin(call.from_user.id):

        await call.answer(
            "Մուտքն արգելված է։",
            show_alert=True
        )

        return

    await state.clear()

    await state.set_state(
        Shop.admin_pin
    )

    await call.message.answer(
        "🔐 Մուտքագրեք ադմինի PIN-ը։"
    )

    await call.answer()


# =================================
# ADMIN PIN
# =================================

@dp.message(Shop.admin_pin)
async def admin_pin(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    correct_pin = await get_admin_pin(ADMIN_PIN)

    if message.text != correct_pin:
        await state.clear()
        await message.answer("❌ Սխալ PIN։")
        return

    await state.clear()

    await message.answer(
        "👑 ԱԴՄԻՆԻ ՎԱՀԱՆԱԿ V2",
        reply_markup=admin_menu()
    )


# =================================
# UPLOAD START
# =================================

@dp.callback_query(F.data == "upload")
async def upload_start(
    call: CallbackQuery,
    state: FSMContext
):

    if not await admin_check(call):
        return

    await state.clear()

    await call.message.answer(
        "Ընտրեք տարածքը։",

        reply_markup=keyboard([
            (city, f"uploadcity:{city}")
            for city in CITIES
        ])
    )

    await state.set_state(
        Shop.upload_city
    )

    await call.answer()


# =================================
# UPLOAD CITY
# =================================

@dp.callback_query(
    Shop.upload_city,
    F.data.startswith("uploadcity:")
)
async def upload_city_select(
    call: CallbackQuery,
    state: FSMContext
):

    if not await admin_check(call):
        return

    city = call.data.split(":", 1)[1]

    if city not in CITIES:

        await call.answer(
            "Սխալ տարածք։"
        )

        return

    await state.update_data(
        city=city
    )

    await call.message.answer(
        "Ընտրեք համայնքը։",

        reply_markup=keyboard([
            (district, f"uploaddistrict:{district}")
            for district in CITIES[city]
        ])
    )

    await state.set_state(
        Shop.upload_district
    )

    await call.answer()


# =================================
# UPLOAD DISTRICT
# =================================

@dp.callback_query(
    Shop.upload_district,
    F.data.startswith("uploaddistrict:")
)
async def upload_district_select(
    call: CallbackQuery,
    state: FSMContext
):

    print("UPLOAD DISTRICT HANDLER WORKING!")
    print("CALLBACK:", call.data)
    print("STATE:", await state.get_state())

    if not await admin_check(call):
        return

    district = call.data.split(":", 1)[1]

    data = await state.get_data()

    if district not in CITIES.get(data.get("city"), []):
        await call.answer("Սխալ համայնք։", show_alert=True)
        return

    await state.update_data(
        district=district,
        upload_ids=[]
    )

    await state.set_state(Shop.upload_weight)

    await call.message.answer(
        "⚖️ Ընտրեք նկարի քաշը։",
        reply_markup=keyboard([
            ("0.5 կգ", "weight:0.5"),
            ("1 կգ", "weight:1")
        ])
    )

    await call.answer()

# =================================
# UPLOAD WEIGHT
# =================================

@dp.callback_query(
    Shop.upload_weight,
    F.data.startswith("weight:")
)
async def upload_weight_select(
    call: CallbackQuery,
    state: FSMContext
):

    if not await admin_check(call):
        return

    try:
        weight = float(call.data.split(":")[1])
    except ValueError:
        await call.answer("Սխալ քաշ։")
        return

    if weight not in (0.5, 1.0):
        await call.answer("Սխալ քաշ։")
        return

    await state.update_data(weight=weight)

    await state.set_state(Shop.upload_price)

    await call.message.answer(
        "💵 Մուտքագրեք մեկ նկարի գինը USD-ով։"
    )

    await call.answer()



# =================================
# UPLOAD PRICE
# =================================

@dp.message(Shop.upload_price)
async def upload_price(
    message: Message,
    state: FSMContext
):

    if not is_admin(message.from_user.id):

        await state.clear()
        return

    try:

        price = float(
            message.text.replace(",", ".")
        )

        if not 0 < price <= 100000:
            raise ValueError

    except (
        ValueError,
        AttributeError
    ):

        await message.answer(
            "❌ Սխալ գին։"
        )

        return

    await state.update_data(
        price=price
    )

    await state.set_state(
        Shop.upload_photos
    )

    await message.answer(
        "📸 Ուղարկեք նկարները։\n"
        "Կարող եք ուղարկել բազմաթիվ նկարներ։\n\n"
        "Ավարտելուց հետո սեղմեք պահպանել։",

        reply_markup=keyboard([
            ("✅ Պահպանել նկարները", "save_upload"),
            ("❌ Չեղարկել", "stop_upload")
        ])
    )


# =================================
# UPLOAD PHOTO
# =================================

@dp.message(
    Shop.upload_photos,
    F.photo
)
async def upload_photo(
    message: Message,
    state: FSMContext
):

    if not is_admin(message.from_user.id):

        await state.clear()
        return

    data = await state.get_data()

    ids = data.get(
        "upload_ids",
        []
    )

    ids.append(
        message.photo[-1].file_id
    )

    await state.update_data(
        upload_ids=ids
    )

    await message.answer(
        f"📸 Ավելացված է՝ {len(ids)} նկար։"
    )


# =================================
# SAVE UPLOAD
# =================================

@dp.callback_query(F.data == "save_upload")
async def save_upload(
    call: CallbackQuery,
    state: FSMContext
):

    if not await admin_check(call):
        return

    data = await state.get_data()

    ids = data.get(
        "upload_ids",
        []
    )

    if not ids:

        await call.answer(
            "Նկարներ չկան։",
            show_alert=True
        )

        return

    try:

        await add_inventory(
            ids,
            data["city"],
            data["district"],
            data["price"]
        )

        await call.message.answer(
            "✅ ՆԿԱՐՆԵՐԸ ՊԱՀՊԱՆՎԵՑԻՆ\n\n"
            f"🏙 {data['city']}\n"
            f"📍 {data['district']}\n"
            f"📸 Քանակ՝ {len(ids)}\n"
            f"💵 Մեկ նկարը՝ {data['price']:.2f}$\n"
            f"💰 Ընդհանուր՝ "
            f"{len(ids) * data['price']:.2f}$"
        )

        await state.clear()

    except Exception:

        logger.exception(
            "UPLOAD ERROR"
        )

        await call.message.answer(
            "⚠️ Նկարները պահպանել չհաջողվեց։"
        )

    await call.answer()


# =================================
# STOP UPLOAD
# =================================

@dp.callback_query(F.data == "stop_upload")
async def stop_upload(
    call: CallbackQuery,
    state: FSMContext
):

    if not await admin_check(call):
        return

    await state.clear()

    await call.message.answer(
        "Վերբեռնումը չեղարկվեց։"
    )

    await call.answer()
# =================================
# ADMIN INVENTORY
# =================================

@dp.callback_query(F.data == "stock")
async def stock(call: CallbackQuery):

    if not await admin_check(call):
        return

    rows = await inventory_report()

    if not rows:

        await call.message.answer(
            "Ապրանքներ դեռ չկան։"
        )

    else:

        text = "📦 ԱՊՐԱՆՔՆԵՐԻ ՄՆԱՑՈՐԴ\n\n"

        for city, district, total, sold, available in rows:

            text += (
                f"🏙 {city}\n"
                f"📍 {district}\n"
                f"Ընդհանուր՝ {total}\n"
                f"Վաճառված՝ {sold}\n"
                f"Մնացած՝ {available}\n\n"
            )

        await call.message.answer(text)

    await call.answer()


# =================================
# TODAY REPORT
# =================================

@dp.callback_query(F.data == "report_today")
async def report_today(call: CallbackQuery):

    if not await admin_check(call):
        return

    count, amount = await sales_report(1)

    await call.message.answer(
        "📊 ԱՅՍՕՐՎԱ ՀԱՇՎԵՏՎՈՒԹՅՈՒՆ\n\n"
        f"🛍 Պատվերներ՝ {count}\n"
        f"💰 Եկամուտ՝ {amount:.2f} USD"
    )

    await call.answer()


# =================================
# 30 DAYS REPORT
# =================================

@dp.callback_query(F.data == "report_month")
async def report_month(call: CallbackQuery):

    if not await admin_check(call):
        return

    count, amount = await sales_report(30)

    await call.message.answer(
        "📅 ՎԵՐՋԻՆ 30 ՕՐՎԱ ՀԱՇՎԵՏՎՈՒԹՅՈՒՆ\n\n"
        f"🛍 Պատվերներ՝ {count}\n"
        f"💰 Եկամուտ՝ {amount:.2f} USD"
    )

    await call.answer()

# =================================
# CHANGE ADMIN PIN
# =================================

@dp.callback_query(F.data == "change_pin")
async def change_pin(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return

    await state.clear()
    await state.set_state(Shop.change_admin_pin)

    await call.message.answer("🔑 Մուտքագրեք նոր PIN-ը։")
    await call.answer()


@dp.message(Shop.change_admin_pin)
async def save_new_admin_pin(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    new_pin = (message.text or "").strip()

    if not new_pin.isdigit() or not 4 <= len(new_pin) <= 12:
        await message.answer("❌ PIN-ը պետք է լինի 4-12 թվանշան։")
        return

    await set_admin_pin(new_pin)
    await state.clear()

    await message.answer(
        "✅ PIN-ը հաջողությամբ փոխվեց։",
        reply_markup=admin_menu()
    )


# =================================
# ADMIN ORDER HISTORY
# =================================

@dp.callback_query(F.data == "admin_orders")
async def admin_orders_view(call: CallbackQuery):

    if not await admin_check(call):
        return

    async with aiosqlite.connect(DATABASE) as db:

        async with db.execute("""
            SELECT
                id,
                user_id,
                city,
                district,
                total,
                status,
                created_at
            FROM orders
            ORDER BY id DESC
            LIMIT 30
        """) as cursor:

            rows = await cursor.fetchall()

    if not rows:

        await call.message.answer(
            "Պատվերներ չկան։"
        )

    else:

        for row in rows:

            await call.message.answer(
                f"🧾 №{row[0]}\n"
                f"Հաճախորդ՝ {row[1]}\n"
                f"Քաղաք՝ {row[2]}\n"
                f"Համայնք՝ {row[3]}\n"
                f"Գումար՝ {row[4]:.2f}$\n"
                f"Կարգավիճակ՝ {row[5]}\n"
                f"Ամսաթիվ՝ {row[6]}"
            )

    await call.answer()


# =================================
# CANCEL FSM
# =================================

@dp.message(Command("cancel"))
async def cancel_state(
    message: Message,
    state: FSMContext
):

    await state.clear()

    await message.answer(
        "Գործողությունը չեղարկվեց։",
        reply_markup=main_menu()
    )


# =================================
# MAIN
# =================================

async def main():

    await init_db()

    runner = await start_server()

    logger.info("🍋 LIMONSHOP STARTED")

    try:

        await dp.start_polling(bot)

    finally:

        await runner.cleanup()

        await bot.session.close()


# =================================
# RUN BOT
# =================================

if __name__ == "__main__":

    asyncio.run(main())
