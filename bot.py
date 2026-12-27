import asyncio
import io
import logging
import os
from decimal import Decimal

import aiosqlite
import qrcode
from aiohttp import web

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from config import (
    ADMIN_ID,
    ADMIN_PIN,
    BOT_TOKEN,
    DASH_ADDRESS,
    DATABASE,
)
from database import (
    add_inventory,
    add_user,
    balance,
    cancel_order,
    create_order,
    credit_user_balance_by_txid,
    finish_order_by_id,
    get_districts,
    get_inventory,
    get_inventory_item,
    get_order_items,
    get_pending_order,
    init_db,
    inventory_report,
    is_txid_used,
    list_available_inventory,
    sales_report,
    save_payment,
    update_inventory_price,
)
from payments import verify_dash_txid
from rates import dash_usd, to_dash

# =================================
# CONFIGURATION
# =================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger("DarthVaderTM_Bot")

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

CITIES = {
    "Երևան": [
        "Շենգավիթ",
        "Կենտրոն",
        "Կվարտալ",
        "Մալաթիա",
        "Մասիվ",
        "Զեյթուն",
    ],
    "Մարզեր": [
        "Էջմիածին",
        "Աբովյան",
        "Մասիս",
    ],
}

# =================================
# FSM
# =================================

class Shop(StatesGroup):
    city = State()
    district = State()
    selecting = State()

    waiting_txid = State()
    deposit_amount = State()
    deposit_txid = State()

    admin_pin = State()
    admin_edit_price_id = State()
    admin_edit_price_val = State()

    upload_city = State()
    upload_district = State()
    upload_weight = State()
    upload_price = State()
    upload_photos = State()


ALLOWED_WEIGHTS = {
    "0.5kg": "0.5kg",
    "0.5 կգ": "0.5kg",
    "0,5kg": "0.5kg",
    "1kg": "1kg",
    "1 կգ": "1kg",
    "1,0kg": "1kg",
}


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
                callback_data=callback,
            )
        )

        if len(current) == columns:
            rows.append(current)
            current = []

    if current:
        rows.append(current)

    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_menu():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="☘️ Գնել ապրանք", callback_data="buy")],
            [InlineKeyboardButton(text="💰 Իմ հաշվեկշիռը", callback_data="balance")],
            [InlineKeyboardButton(text="🧾 Իմ պատվերները", callback_data="my_orders")],
            [InlineKeyboardButton(text="💬 Աջակցություն (@DarthVaderTM)", url="https://t.me/DarthVaderTM")],
            [InlineKeyboardButton(text="🔐 Ադմինի մուտք", callback_data="admin_login")],
        ]
    )


def admin_menu():
    return keyboard([
        ("📸 Ավելացնել նկարներ", "upload"),
        ("💲 Փոխել ապրանքի գինը", "edit_price"),
        ("📦 Ապրանքների մնացորդ", "stock"),
        ("📊 Այսօրվա հաշվետվություն", "report_today"),
        ("📅 30 օրվա հաշվետվություն", "report_month"),
        ("🛍 Վաճառքների պատմություն", "admin_orders"),
        ("⬅️ Գլխավոր մենյու", "home"),
    ])


def is_admin(user_id):
    return user_id == ADMIN_ID


async def admin_check(call):
    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return False
    return True


async def notify_admin(message):
    try:
        await bot.send_message(ADMIN_ID, message)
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
# HEALTH CHECK
# =================================


async def health(request):
    return web.Response(text='"DarthVaderTM_Bot" is running')

async def start_server():
    app = web.Application()
    app.router.add_get("/", health)

    runner = web.AppRunner(app)
    await runner.setup()

    port = int(os.getenv("PORT", "10000"))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()

    logger.info("WEB SERVER STARTED")
    return runner


# =================================
# START / HOME
# =================================


@dp.message(Command("start"))
async def start(message: Message, state: FSMContext):
    await state.clear()
    await add_user(message.from_user.id)

    await message.answer(
        "🔥 Բարի գալուստ DarthVaderTM_Bot։\n\n"
        "🇦🇲 Հայաստան\n"
        "Ընտրեք անհրաժեշտ բաժինը։",
        reply_markup=main_menu(),
    )

@dp.callback_query(F.data == "home")
async def home(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer("Գլխավոր մենյու։", reply_markup=main_menu())
    await call.answer()


# =================================
# BUY FLOW
# =================================


@dp.callback_query(F.data == "buy")
async def buy(call: CallbackQuery, state: FSMContext):
    await state.clear()

    await call.message.answer(
        "🏙 Ընտրեք տարածքը։",
        reply_markup=keyboard([(city, f"city:{city}") for city in CITIES]),
    )

    await state.set_state(Shop.city)
    await call.answer()


@dp.callback_query(Shop.city, F.data.startswith("city:"))
async def city_select(call: CallbackQuery, state: FSMContext):
    city = call.data.split(":", 1)[1]

    if city not in CITIES:
        await call.answer("Սխալ տարածք։")
        return

    await state.update_data(city=city)
    available = await get_districts(city)

    buttons = []
    for district, count, _min_price in available:
        if district in CITIES[city] and count > 0:
            buttons.append((f"🟢 {district} ({count} հատ)", f"district:{district}"))

    if not buttons:
        await call.message.answer("Այս տարածքում նկարներ չկան։")
        await call.answer()
        return

    await call.message.answer("📍 Ընտրեք համայնքը։", reply_markup=keyboard(buttons))
    await state.set_state(Shop.district)
    await call.answer()


@dp.callback_query(Shop.district, F.data.startswith("district:"))
async def district_select(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    district = call.data.split(":", 1)[1]

    if district not in CITIES.get(data.get("city"), []):
        await call.answer("Սխալ համայնք։")
        return

    rows = await get_inventory(data["city"], district)
    if not rows:
        await call.message.answer("Այս համայնքում նկարներ չկան։")
        await call.answer()
        return

    await state.update_data(district=district, selected=[])

    buttons = [
        (f"🍋 №{item_id} | {weight} | {price:.2f}$", f"select:{item_id}")
        for item_id, _file_id, price, weight in rows
    ]
    buttons.append(("❌ Չեղարկել", "stop_selection"))

    await call.message.answer(
        f"📍 {district}\n\nԸնտրեք ապրանքները։",
        reply_markup=keyboard(buttons, columns=2),
    )

    await state.set_state(Shop.selecting)
    await call.answer()


@dp.callback_query(Shop.selecting, F.data.startswith("select:"))
async def select_item(call: CallbackQuery, state: FSMContext):
    try:
        item_id = int(call.data.split(":")[1])
    except ValueError:
        await call.answer("Սխալ ապրանք։")
        return

    item = await get_inventory_item(item_id)
    if not item:
        await call.answer("Ապրանքն արդեն վաճառված է։", show_alert=True)
        return

    data = await state.get_data()
    if item[2] != data.get("city") or item[3] != data.get("district"):
        await call.answer("Սխալ համայնք։")
        return

    weight = item[5] if len(item) > 5 else "0.5kg"
    await state.update_data(selected=[item_id], total=float(item[4]))
    await call.answer("Ապրանքն ընտրվեց։")

    await call.message.answer(
        "🧾 ՊԱՏՎԵՐԻ ԱՄՓՈՓՈՒՄ\n\n"
        f"☘️ Ապրանք՝ {item_id}\n"
        f"⚖️ Քաշ՝ {weight}\n"
        f"📍 Համայնք՝ {data['district']}\n"
        f"💵 Գին՝ {float(item[4]):.2f}$",
        reply_markup=keyboard([
            ("📲 Անցնել DASH վճարման", "pay_order"),
            ("❌ Չեղարկել", "stop_selection"),
        ]),
    )


@dp.callback_query(F.data == "stop_selection")
async def stop_selection(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.answer("Պատվերը չեղարկվեց։", reply_markup=main_menu())
    await call.answer()


# =================================
# DIRECT DASH PAYMENT
# =================================


@dp.callback_query(F.data == "pay_order")
async def pay_order(call: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    selected = data.get("selected", [])

    if not selected:
        await call.answer("Պատվեր չկա։", show_alert=True)
        return

    await call.answer()
    await call.message.answer("⏳ Հաշվարկում եմ DASH փոխարժեքը և ստեղծում պատվերը...")

    order_id = None
    try:
        items = []
        for item_id in selected:
            item = await get_inventory_item(item_id)
            if not item:
                raise RuntimeError(f"Ապրանք №{item_id} այլևս հասանելի չէ։")
            items.append((item[0], item[1], float(item[4])))

        total = round(sum(item[2] for item in items), 2)
        order_id, total = await create_order(
            call.from_user.id,
            data["city"],
            data["district"],
            items,
        )

        rate = await dash_usd()
        cents = int(round(total * 100))
        dash_amount = Decimal(to_dash(cents, rate))

        payment_id = f"order-{order_id}"
        await save_payment(order_id, payment_id, DASH_ADDRESS, float(dash_amount))

        qr = qr_photo(DASH_ADDRESS, dash_amount)
        photo = BufferedInputFile(qr.getvalue(), filename="dash_qr.png")

        await call.message.answer_photo(
            photo=photo,
            caption=(
                "💎 DASH ՎՃԱՐՈՒՄ\n\n"
                f"🧾 Պատվեր №{order_id}\n"
                f"📍 {data['district']}\n"
                f"📸 Նկարներ՝ {len(items)}\n"
                f"💵 Ընդհանուր՝ {total:.2f} USD\n"
                f"📈 Փոխարժեք՝ 1 DASH = ${rate:.2f}\n"
                f"💎 Վճարել՝ {dash_amount:.8f} DASH\n\n"
                f"📬 Հասցե՝\n`{DASH_ADDRESS}`\n\n"
                "Վճարելուց հետո սեղմեք «Ուղարկել txid»՝ ավտոմատ ստուգման համար։"
            ),
            parse_mode="Markdown",
            reply_markup=keyboard([
                ("🔎 Ուղարկել txid (ավտո ստուգում)", f"txid:{order_id}"),
                ("📋 Պատճենել հասցեն", f"copy:{order_id}"),
                ("❌ Չեղարկել պատվերը", f"cancel:{order_id}"),
            ]),
        )

        await notify_admin(
            "☘️ ՆՈՐ ՊԱՏՎԵՐ\n\n"
            f"№{order_id}\n"
            f"Հաճախորդ՝ {call.from_user.id}\n"
            f"Համայնք՝ {data['district']}\n"
            f"Նկարներ՝ {len(items)}\n"
            f"Գումար՝ {total:.2f}$\n"
            f"DASH՝ {dash_amount:.8f}"
        )

        await state.clear()

    except Exception as error:
        logger.exception("PAYMENT ERROR")
        if order_id:
            await cancel_order(order_id, call.from_user.id)
        await call.message.answer(
            "⚠️ DASH վճարման հարցումը չստացվեց։\n\n"
            f"Պատճառը՝ {str(error)[:250]}"
        )


@dp.callback_query(F.data.startswith("txid:"))
async def ask_txid(call: CallbackQuery, state: FSMContext):
    try:
        order_id = int(call.data.split(":")[1])
    except ValueError:
        await call.answer("Սխալ պատվեր։")
        return

    order = await get_pending_order(order_id, call.from_user.id)
    if not order or order[5] != "pending":
        await call.answer("Պատվերը ակտիվ չէ։", show_alert=True)
        return

    await state.update_data(txid_order_id=order_id)
    await state.set_state(Shop.waiting_txid)

    await call.message.answer(
        f"🔎 Պատվեր №{order_id}-ի համար ուղարկեք DASH տրանզակցիայի `txid`-ն (64 նիշ)։",
        parse_mode="Markdown",
    )
    await call.answer()


@dp.message(Shop.waiting_txid)
async def handle_txid(message: Message, state: FSMContext):
    data = await state.get_data()
    order_id = data.get("txid_order_id")
    if not order_id:
        await state.clear()
        return

    order = await get_pending_order(order_id, message.from_user.id)
    if not order or order[5] != "pending":
        await state.clear()
        await message.answer("Պատվերն արդեն փակված է կամ չեղարկված։")
        return

    txid = (message.text or "").strip().lower()
    if await is_txid_used(txid):
        await message.answer("❌ Այս txid-ն արդեն օգտագործված է։")
        return

    expected_dash = Decimal(str(order[4] or 0))
    await message.answer("⏳ Ստուգում եմ DASH բլոկչեյնում...")

    ok, reason, received = await verify_dash_txid(txid, expected_dash)
    if not ok:
        await message.answer(
            f"⚠️ Ստուգումը չանցավ՝ {reason}\n"
            "Եթե վճարումը նոր է ուղարկվել, սպասեք հաստատմանը և կրկին ուղարկեք `txid`-ն կամ գրեք @DarthVaderTM։",
            parse_mode="Markdown",
        )
        return

    user_id = await finish_order_by_id(order_id, txid)
    await state.clear()

    if not user_id:
        await message.answer("Պատվերը չհաջողվեց ավարտել։")
        return

    items = await get_order_items(order_id)
    await message.answer(
        f"✅ ՎՃԱՐՈՒՄԸ ՀԱՍՏԱՏՎԵԼ Է ({received:.8f} DASH)։\n"
        f"🧾 Պատվեր №{order_id}\n"
        f"📸 Նկարների քանակ՝ {len(items)}"
    )

    for file_id, price in items:
        await bot.send_photo(user_id, file_id, caption=f"🍋 Գնված նկար | {price:.2f}$")

    await notify_admin(
        "✅ ԱՎՏՈ ՀԱՍՏԱՏՎԱԾ ՎԱՃԱՌՔ\n"
        f"Պատվեր՝ №{order_id}\n"
        f"Հաճախորդ՝ {user_id}\n"
        f"DASH՝ {received:.8f}\n"
        f"TXID՝ {txid}"
    )


@dp.callback_query(F.data.startswith("copy:"))
async def copy_address(call: CallbackQuery):
    try:
        order_id = int(call.data.split(":")[1])
    except ValueError:
        await call.answer("Սխալ պատվեր։")
        return

    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            "SELECT address FROM payments WHERE order_id=?",
            (order_id,),
        ) as cursor:
            row = await cursor.fetchone()

    addr = row[0] if row and row[0] else DASH_ADDRESS
    await call.message.answer(f"📋 DASH հասցեն՝\n`{addr}`", parse_mode="Markdown")
    await call.answer("Հասցեն ուղարկվեց։")


@dp.callback_query(F.data.startswith("cancel:"))
async def cancel_user_order(call: CallbackQuery):
    try:
        order_id = int(call.data.split(":")[1])
    except ValueError:
        await call.answer("Սխալ պատվեր։")
        return

    success = await cancel_order(order_id, call.from_user.id)
    if success:
        await call.message.answer("❌ Պատվերը չեղարկվեց։")
        await notify_admin(f"Չեղարկվել է պատվեր №{order_id}")
    else:
        await call.message.answer("Պատվերը հնարավոր չէ չեղարկել։")
    await call.answer()


# =================================
# USER BALANCE / DEPOSIT DASH
# =================================


@dp.callback_query(F.data == "balance")
async def show_balance(call: CallbackQuery):
    value = await balance(call.from_user.id)
    await call.message.answer(
        f"💰 Ձեր հաշվեկշիռը՝ {value:.2f} USD",
        reply_markup=keyboard([
            ("➕ Լիցքավորել հաշվեկշիռը (DASH)", "deposit_dash"),
            ("⬅️ Գլխավոր մենյու", "home"),
        ]),
    )
    await call.answer()


@dp.callback_query(F.data == "deposit_dash")
async def deposit_start(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(Shop.deposit_amount)
    await call.message.answer(
        "💎 Մուտքագրեք լիցքավորման գումարը USD-ով (օրինակ՝ 10 կամ 25.50)։"
    )
    await call.answer()


@dp.message(Shop.deposit_amount)
async def deposit_amount_step(message: Message, state: FSMContext):
    try:
        usd = round(float((message.text or "").replace(",", ".")), 2)
        if usd <= 0 or usd > 100000:
            raise ValueError
    except ValueError:
        await message.answer("❌ Սխալ գումար։ Մուտքագրեք դրական թիվ USD-ով։")
        return

    rate = await dash_usd()
    cents = int(round(usd * 100))
    dash_amount = Decimal(to_dash(cents, rate))

    await state.update_data(
        deposit_usd=float(usd),
        deposit_dash=str(dash_amount),
    )
    await state.set_state(Shop.deposit_txid)

    qr = qr_photo(DASH_ADDRESS, dash_amount)
    photo = BufferedInputFile(qr.getvalue(), filename="dash_deposit_qr.png")

    await message.answer_photo(
        photo=photo,
        caption=(
            "➕ ՀԱՇՎԵԿՇՌԻ ԼԻՑՔԱՎՈՐՈՒՄ (DASH)\n\n"
            f"💵 Գումար՝ {usd:.2f} USD\n"
            f"📈 Փոխարժեք՝ 1 DASH = ${rate:.2f}\n"
            f"💎 Ուղարկել՝ {dash_amount:.8f} DASH\n\n"
            f"📬 Հասցե՝\n`{DASH_ADDRESS}`\n\n"
            "Փոխանցումից հետո ուղարկեք `txid`-ն (64 նիշ)՝ հաշվեկշիռը ավտոմատ լիցքավորելու համար։"
        ),
        parse_mode="Markdown",
    )


@dp.message(Shop.deposit_txid)
async def deposit_txid_step(message: Message, state: FSMContext):
    data = await state.get_data()
    usd = Decimal(str(data.get("deposit_usd", 0)))
    expected_dash = Decimal(str(data.get("deposit_dash", 0)))
    txid = (message.text or "").strip().lower()

    if usd <= 0 or expected_dash <= 0:
        await state.clear()
        await message.answer("Լիցքավորման տվյալները սպառվել են։ Սկսեք նորից։")
        return

    await message.answer("⏳ Ստուգում եմ DASH փոխանցումը բլոկչեյնում...")
    ok, reason, received = await verify_dash_txid(txid, expected_dash)
    if not ok:
        await message.answer(
            f"⚠️ Ստուգումը չանցավ՝ {reason}\n"
            "Կարող եք կրկին ուղարկել `txid`-ն կամ գրել @DarthVaderTM։",
            parse_mode="Markdown",
        )
        return

    credited = await credit_user_balance_by_txid(message.from_user.id, float(usd), txid)
    await state.clear()

    if not credited:
        await message.answer("❌ Այս txid-ն արդեն օգտագործված է։")
        return

    new_bal = await balance(message.from_user.id)
    await message.answer(
        f"✅ Հաշվեկշիռը լիցքավորվեց +{usd:.2f} USD-ով ({received:.8f} DASH)։\n"
        f"💰 Նոր հաշվեկշիռ՝ {new_bal:.2f} USD"
    )
    await notify_admin(
        "➕ DEPOSIT DASH\n"
        f"Օգտատեր՝ {message.from_user.id}\n"
        f"USD՝ {usd:.2f}\n"
        f"DASH՝ {received:.8f}\n"
        f"TXID՝ {txid}"
    )


@dp.callback_query(F.data == "my_orders")
async def my_orders(call: CallbackQuery):
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            """
            SELECT id, city, district, total, status
            FROM orders
            WHERE user_id=?
            ORDER BY id DESC
            LIMIT 20
            """,
            (call.from_user.id,),
        ) as cursor:
            rows = await cursor.fetchall()

    if not rows:
        await call.message.answer("Պատվերներ դեռ չկան։")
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
# ADMIN PANEL
# =================================


@dp.message(Command("admin"))
async def admin_command(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.clear()
    await state.set_state(Shop.admin_pin)
    await message.answer("🔐 Մուտքագրեք ադմինի PIN-ը։")


@dp.callback_query(F.data == "admin_login")
async def admin_login(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return
    await state.clear()
    await state.set_state(Shop.admin_pin)
    await call.message.answer("🔐 Մուտքագրեք ադմինի PIN-ը։")
    await call.answer()


@dp.message(Shop.admin_pin)
async def admin_pin(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if message.text != ADMIN_PIN:
        await state.clear()
        await message.answer("❌ Սխալ PIN։")
        return

    await state.clear()
    await message.answer("👑 ԱԴՄԻՆԻ ՎԱՀԱՆԱԿ", reply_markup=admin_menu())


@dp.callback_query(F.data == "edit_price")
async def edit_price_start(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return

    rows = await list_available_inventory(limit=25)
    if not rows:
        await call.message.answer("Առկա ապրանքներ չկան։")
        await call.answer()
        return

    lines = ["💲 Ընտրեք ապրանքի ID-ն՝ գինը փոխելու համար (չի ջնջվում)։\n"]
    buttons = []
    for item_id, city, district, weight, price in rows:
        lines.append(f"• №{item_id} | {weight} | {city}/{district} | {float(price):.2f}$")
        buttons.append((f"№{item_id} ({float(price):.2f}$)", f"pick_price:{item_id}"))

    await state.set_state(Shop.admin_edit_price_id)
    await call.message.answer("\n".join(lines), reply_markup=keyboard(buttons, columns=2))
    await call.answer()


@dp.callback_query(Shop.admin_edit_price_id, F.data.startswith("pick_price:"))
async def edit_price_pick(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return

    item_id = int(call.data.split(":")[1])
    await state.update_data(edit_item_id=item_id)
    await state.set_state(Shop.admin_edit_price_val)
    await call.message.answer(f"💵 Մուտքագրեք №{item_id} ապրանքի նոր գինը USD-ով։")
    await call.answer()


@dp.message(Shop.admin_edit_price_val)
async def edit_price_save(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    data = await state.get_data()
    item_id = data.get("edit_item_id")

    try:
        new_price = float((message.text or "").replace(",", "."))
        if not 0 < new_price <= 100000:
            raise ValueError
    except ValueError:
        await message.answer("❌ Սխալ գին։")
        return

    ok = await update_inventory_price(int(item_id), new_price)
    await state.clear()

    if ok:
        await message.answer(f"✅ №{item_id} ապրանքի գինը թարմացվեց՝ {new_price:.2f}$։")
    else:
        await message.answer("⚠️ Ապրանքը չգտնվեց կամ արդեն վաճառված է։")


@dp.callback_query(F.data == "upload")
async def upload_start(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return
    await state.clear()
    await call.message.answer(
        "Ընտրեք տարածքը։",
        reply_markup=keyboard([(city, f"uploadcity:{city}") for city in CITIES]),
    )
    await state.set_state(Shop.upload_city)
    await call.answer()


@dp.callback_query(Shop.upload_city, F.data.startswith("uploadcity:"))
async def upload_city_select(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return
    city = call.data.split(":", 1)[1]
    if city not in CITIES:
        await call.answer("Սխալ տարածք։")
        return
    await state.update_data(city=city)
    await call.message.answer(
        "Ընտրեք համայնքը։",
        reply_markup=keyboard([(d, f"uploaddistrict:{d}") for d in CITIES[city]]),
    )
    await state.set_state(Shop.upload_district)
    await call.answer()


@dp.callback_query(Shop.upload_district, F.data.startswith("uploaddistrict:"))
async def upload_district_select(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return
    district = call.data.split(":", 1)[1]
    data = await state.get_data()
    if district not in CITIES.get(data.get("city"), []):
        await call.answer("Սխալ համայնք։")
        return
    await state.update_data(district=district, upload_ids=[])
    await call.message.answer(
        "⚖️ Ընտրեք քաշը։",
        reply_markup=keyboard([
            ("0.5 կգ", "uploadweight:0.5kg"),
            ("1 կգ", "uploadweight:1kg"),
        ], columns=2),
    )
    await state.set_state(Shop.upload_weight)
    await call.answer()


@dp.callback_query(Shop.upload_weight, F.data.startswith("uploadweight:"))
async def upload_weight_select(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return
    raw_weight = call.data.split(":", 1)[1].strip().lower().replace(",", ".")
    weight = ALLOWED_WEIGHTS.get(raw_weight)
    if not weight:
        await call.answer(f"Սխալ քաշ՝ {raw_weight}", show_alert=True)
        return
    await state.update_data(weight=weight)
    await state.set_state(Shop.upload_price)
    await call.message.answer(
        f"⚖️ Քաշ՝ {weight}\n"
        "💵 Մուտքագրեք մեկ նկարի գինը USD-ով։\n"
        "Օրինակ՝ 10.50$"
    )
    await call.answer()


@dp.callback_query(Shop.upload_weight, F.data.startswith("uploadweight:"))
async def upload_weight_select(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return
    weight = call.data.split(":", 1)[1]
    if weight not in ("0.5G", "1G"):
        await call.answer("Սխալ քաշ։")
        return
    await state.update_data(weight=weight)
    await state.set_state(Shop.upload_price)
    await call.message.answer(
        f"⚖️ Քաշ՝ {weight}\n"
        "💵 Մուտքագրեք մեկ նկարի գինը USD-ով։\n"
        "Օրինակ՝ 10.50$"
    )
    await call.answer()


@dp.message(Shop.upload_price)
async def upload_price(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    try:
        price = float((message.text or "").replace(",", "."))
        if not 0 < price <= 100000:
            raise ValueError
    except ValueError:
        await message.answer("❌ Սխալ գին։")
        return

    await state.update_data(price=price)
    await state.set_state(Shop.upload_photos)
    await message.answer(
        "📸 Ուղարկեք նկարները։ Ավարտելուց հետո սեղմեք պահպանել։",
        reply_markup=keyboard([
            ("✅ Պահպանել նկարները", "save_upload"),
            ("❌ Չեղարկել", "stop_upload"),
        ]),
    )


@dp.message(Shop.upload_photos, F.photo)
async def upload_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    ids = data.get("upload_ids", [])
    ids.append(message.photo[-1].file_id)
    await state.update_data(upload_ids=ids)
    await message.answer(f"📸 Ավելացված է՝ {len(ids)} նկար։")


@dp.callback_query(F.data == "save_upload")
async def save_upload(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return
    data = await state.get_data()
    ids = data.get("upload_ids", [])
    if not ids:
        await call.answer("Նկարներ չկան։", show_alert=True)
        return
    try:
        weight = data.get("weight", "0.5kg")
        await add_inventory(ids, data["city"], data["district"], data["price"], weight=weight)
        await call.message.answer(
            "✅ ՆԿԱՐՆԵՐԸ ՊԱՀՊԱՆՎԵՑԻՆ\n\n"
            f"🏙 {data['city']}\n"
            f"📍 {data['district']}\n"
            f"⚖️ Քաշ՝ {weight}\n"
            f"📸 Քանակ՝ {len(ids)}\n"
            f"💵 Մեկ նկարը՝ {data['price']:.2f}$\n"
            f"💰 Ընդհանուր՝ {len(ids) * data['price']:.2f}$"
        )
        await state.clear()
    except Exception:
        logger.exception("UPLOAD ERROR")
        await call.message.answer("⚠️ Նկարները պահպանել չհաջողվեց։")
    await call.answer()


@dp.callback_query(F.data == "stop_upload")
async def stop_upload(call: CallbackQuery, state: FSMContext):
    if not await admin_check(call):
        return
    await state.clear()
    await call.message.answer("Վերբեռնումը չեղարկվեց։")
    await call.answer()


@dp.callback_query(F.data == "stock")
async def stock(call: CallbackQuery):
    if not await admin_check(call):
        return
    rows = await inventory_report()
    if not rows:
        await call.message.answer("Ապրանքներ դեռ չկան։")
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


@dp.callback_query(F.data == "report_today")
async def report_today(call: CallbackQuery):
    if not await admin_check(call):
        return
    count, amount = await sales_report(1)
    await call.message.answer(
        f"📊 ԱՅՍՕՐՎԱ ՀԱՇՎԵՏՎՈՒԹՅՈՒՆ\n\n☘️ Պատվերներ՝ {count}\n💰 Եկամուտ՝ {amount:.2f} USD"
    )
    await call.answer()


@dp.callback_query(F.data == "report_month")
async def report_month(call: CallbackQuery):
    if not await admin_check(call):
        return
    count, amount = await sales_report(30)
    await call.message.answer(
        f"📅 ՎԵՐՋԻՆ 30 ՕՐՎԱ ՀԱՇՎԵՏՎՈՒԹՅՈՒՆ\n\n☘️ Պատվերներ՝ {count}\n💰 Եկամուտ՝ {amount:.2f} USD"
    )
    await call.answer()


@dp.callback_query(F.data == "admin_orders")
async def admin_orders_view(call: CallbackQuery):
    if not await admin_check(call):
        return
    async with aiosqlite.connect(DATABASE) as db:
        async with db.execute(
            """
            SELECT id, user_id, city, district, total, status, created_at
            FROM orders
            ORDER BY id DESC
            LIMIT 30
            """
        ) as cursor:
            rows = await cursor.fetchall()

    if not rows:
        await call.message.answer("Պատվերներ չկան։")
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


@dp.message(Command("cancel"))
async def cancel_state(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Գործողությունը չեղարկվեց։", reply_markup=main_menu())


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


if __name__ == "__main__":
    asyncio.run(main())
