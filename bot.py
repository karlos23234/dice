
import os
import io
import asyncio
import logging
from decimal import Decimal, InvalidOperation

import qrcode
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    BufferedInputFile
)

import database as db
from payments import (
    get_dash_price,
    calculate_dash,
    check_payment
)

# =====================================================
# CONFIGURATION
# =====================================================

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

TOKEN = os.getenv("BOT_TOKEN")
PASSWORD = os.getenv("ADMIN_PASSWORD", "2222")
ADDRESS = os.getenv("DASH_ADDRESS")

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

if not TOKEN:
    raise RuntimeError("BOT_TOKEN-ը բացակայում է")

if not ADDRESS:
    raise RuntimeError("DASH_ADDRESS-ը բացակայում է")

bot = Bot(TOKEN)
dp = Dispatcher()

admin_sessions = set()

# =====================================================
# CITIES
# =====================================================

CITIES = [
    "Երևան",
    "Աբովյան",
    "Աշտարակ",
    "Արմավիր",
    "Արտաշատ",
    "Հրազդան",
    "Չարենցավան",
    "Սևան",
    "Դիլիջան",
    "Իջևան",
    "Գավառ",
    "Վանաձոր",
    "Գյումրի",
    "Սպիտակ",
    "Ալավերդի",
    "Կապան",
    "Գորիս",
    "Սիսիան",
    "Մեղրի",
    "Եղեգնաձոր",
    "Վայք",
    "Ջերմուկ",
    "Մարտունի",
    "Արթիկ",
    "Մասիս",
    "Եղվարդ",
    "Նոր Հաճն",
    "Բյուրեղավան"
]

# =====================================================
# FSM STATES
# =====================================================

class States(StatesGroup):

    password = State()

    product_name = State()
    product_price = State()
    product_photo = State()

    edit_id = State()
    edit_name = State()
    edit_price = State()
    edit_photo = State()

    delete_id = State()

    city = State()
    size = State()

    refill_amount = State()
    refill_message = State()

    balance_user = State()
    balance_amount = State()

# =====================================================
# KEYBOARD HELPERS
# =====================================================

def keyboard(rows):
    return InlineKeyboardMarkup(
        inline_keyboard=rows
    )

def button(text, callback):
    return InlineKeyboardButton(
        text=text,
        callback_data=callback
    )

def is_admin(user_id):
    return (
        user_id in ADMIN_IDS
        and user_id in admin_sessions
    )

def qr_bytes(data):
    qr = qrcode.QRCode(
        box_size=8,
        border=3
    )

    qr.add_data(data)
    qr.make(fit=True)

    image = qr.make_image(
        fill_color="black",
        back_color="white"
    )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")

    return buffer.getvalue()

# =====================================================
# MAIN MENU
# =====================================================

def main_menu():
    return keyboard([
        [button("🍋 Ապրանքներ", "products")],
        [button("📦 Իմ պատվերները", "myorders")],
        [button("💰 Իմ հաշվեկշիռը", "balance")],
        [button("🧾 Համալրման հայտ", "refill")],
        [button("👨‍💻 Ադմին մուտք", "admin_login")]
    ])

# =====================================================
# ADMIN MENU
# =====================================================

def admin_menu():
    return keyboard([
        [button("➕ Ավելացնել ապրանք", "add")],
        [button("✏️ Փոփոխել ապրանք", "edit")],
        [button("🗑 Ջնջել ապրանք", "delete")],
        [button("📦 Պատվերներ", "admin_orders")],
        [button("🧾 Համալրման հայտեր", "admin_refills")],
        [button("💰 Հաշվեկշռի կառավարում", "balance_admin")],
        [button("📋 Ապրանքների ցանկ", "products")],
        [button("🚪 Դուրս գալ", "admin_logout")]
    ])

async def show_admin(message):
    await message.answer(
        "👨‍💻 ԱԴՄԻՆԻ ԿԱՌԱՎԱՐՄԱՆ ՎԱՀԱՆԱԿ\n\n"
        "Ընտրեք գործողությունը։",
        reply_markup=admin_menu()
    )

# =====================================================
# START
# =====================================================

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):

    await state.clear()

    await db.add_user(message.from_user.id)

    await message.answer(
        "🍋 Բարի գալուստ DASH SHOP։\n\n"
        "Այստեղ կարող եք դիտել ապրանքները, "
        "կատարել պատվեր և վճարել DASH-ով։",
        reply_markup=main_menu()
    )

@dp.message(Command("menu"))
async def menu(message: Message, state: FSMContext):

    await state.clear()

    await message.answer(
        "Գլխավոր մենյու։",
        reply_markup=main_menu()
    )

# =====================================================
# PRODUCTS
# =====================================================

@dp.callback_query(F.data == "products")
async def products(call: CallbackQuery):

    items = await db.get_products()

    if not items:
        await call.message.answer(
            "🍋 Առայժմ ապրանքներ չկան։"
        )

        await call.answer()
        return

    await call.message.answer(
        "🍋 Մեր ապրանքների կատալոգը։"
    )

    for item in items:

        text = (
            f"🍋 {item['name']}\n\n"
            f"💵 Գին՝ ${item['price']:.2f}\n"
            f"🆔 ID՝ {item['id']}"
        )

        markup = keyboard([
            [button(
                "🛒 Պատվիրել",
                f"buy:{item['id']}"
            )]
        ])

        if item["photo"]:

            await call.message.answer_photo(
                photo=item["photo"],
                caption=text,
                reply_markup=markup
            )

        else:

            await call.message.answer(
                text,
                reply_markup=markup
            )

    await call.answer()

# =====================================================
# CREATE ORDER
# =====================================================

@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery, state: FSMContext):

    try:
        pid = int(call.data.split(":")[1])
    except ValueError:
        await call.answer("Սխալ ապրանքի ID։", show_alert=True)
        return

    product = await db.get_product(pid)

    if not product:
        await call.answer(
            "Ապրանքը չի գտնվել։",
            show_alert=True
        )
        return

    await state.clear()

    await state.update_data(
        product_id=pid
    )

    await state.set_state(States.city)

    rows = [
        [button(city, f"city:{city}")]
        for city in CITIES
    ]

    await call.message.answer(
        "🏙 Ընտրեք առաքման քաղաքը։",
        reply_markup=keyboard(rows)
    )

    await call.answer()

@dp.callback_query(
    States.city,
    F.data.startswith("city:")
)
async def choose_city(call: CallbackQuery, state: FSMContext):

    city = call.data.split(":", 1)[1]

    if city not in CITIES:
        await call.answer(
            "Քաղաքը սխալ է։",
            show_alert=True
        )
        return

    await state.update_data(city=city)

    await state.set_state(States.size)

    await call.message.answer(
        "📦 Ընտրեք չափը։",
        reply_markup=keyboard([
            [button("1E", "size:1E")],
            [button("2E", "size:2E")]
        ])
    )

    await call.answer()

@dp.callback_query(
    States.size,
    F.data.startswith("size:")
)
async def choose_size(call: CallbackQuery, state: FSMContext):

    size = call.data.split(":")[1]

    if size not in ("1E", "2E"):
        await call.answer(
            "Սխալ չափ։",
            show_alert=True
        )
        return

    data = await state.get_data()

    product = await db.get_product(
        data["product_id"]
    )

    if not product:
        await state.clear()

        await call.message.answer(
            "Ապրանքը այլևս հասանելի չէ։"
        )

        await call.answer()
        return

    await call.message.answer(
        "💎 Ստուգում ենք DASH-ի ընթացիկ փոխարժեքը..."
    )

    try:

        price = await get_dash_price()

        usd = Decimal(str(product["price"]))

        dash = calculate_dash(
            usd,
            price
        )

        order_id, unique_dash = await db.create_order(
            call.from_user.id,
            data["product_id"],
            data["city"],
            size,
            float(usd),
            float(dash)
        )

    except Exception:

        logging.exception("Order creation failed")

        await call.message.answer(
            "❌ Պատվերը ստեղծել չհաջողվեց։ "
            "Փորձեք մի փոքր ուշ։"
        )

        await state.clear()
        await call.answer()
        return

    payment_uri = (
        f"dash:{ADDRESS}?amount={unique_dash:.8f}"
    )

    qr = qr_bytes(payment_uri)

    await call.message.answer_photo(
        BufferedInputFile(
            qr,
            filename="dash_qr.png"
        ),
        caption=(
            f"🧾 ՊԱՏՎԵՐ №{order_id}\n\n"
            f"🍋 Ապրանք՝ {product['name']}\n"
            f"🏙 Քաղաք՝ {data['city']}\n"
            f"📦 Չափ՝ {size}\n\n"
            f"💵 Արժեք՝ ${usd:.2f}\n"
            f"💎 Վճարում՝ {unique_dash:.8f} DASH\n\n"
            f"💳 Դրամապանակի հասցե՝\n"
            f"`{ADDRESS}`\n\n"
            "Վճարումը ստուգվում է ավտոմատ։"
        ),
        parse_mode="Markdown",
        reply_markup=keyboard([
            [button(
                "❌ Չեղարկել պատվերը",
                f"cancel:{order_id}"
            )]
        ])
    )

    await state.clear()
    await call.answer()

# =====================================================
# CANCEL ORDER
# =====================================================

@dp.callback_query(F.data.startswith("cancel:"))
async def cancel_order(call: CallbackQuery):

    try:
        oid = int(call.data.split(":")[1])
    except ValueError:
        await call.answer("Սխալ պատվերի ID։", show_alert=True)
        return

    success = await db.cancel_order(
        oid,
        call.from_user.id
    )

    if success:

        await call.message.answer(
            f"❌ Պատվեր №{oid} չեղարկվեց։"
        )

        await call.answer("Պատվերը չեղարկվեց։")

    else:

        await call.answer(
            "Պատվերը չի գտնվել կամ արդեն վճարված է։",
            show_alert=True
        )

# =====================================================
# CUSTOMER BALANCE
# =====================================================

@dp.callback_query(F.data == "balance")
async def balance(call: CallbackQuery):

    amount = await db.get_balance(
        call.from_user.id
    )

    await call.message.answer(
        f"💰 Ձեր հաշվեկշիռը՝ ${amount:.2f}"
    )

    await call.answer()

# =====================================================
# CUSTOMER ORDERS
# =====================================================

@dp.callback_query(F.data == "myorders")
async def my_orders(call: CallbackQuery):

    orders = await db.get_recent_orders()

    mine = [
        order for order in orders
        if order["user_id"] == call.from_user.id
    ]

    if not mine:

        await call.message.answer(
            "📦 Դուք դեռ պատվեր չունեք։"
        )

    else:

        for order in mine:

            await call.message.answer(
                f"🧾 Պատվեր №{order['id']}\n"
                f"💵 Գին՝ ${order['usd']:.2f}\n"
                f"💎 DASH՝ {order['dash']:.8f}\n"
                f"🏙 Քաղաք՝ {order['city']}\n"
                f"📦 Չափ՝ {order['size']}\n"
                f"📌 Կարգավիճակ՝ {order['status']}"
            )

    await call.answer()

# =====================================================
# REFILL REQUEST
# =====================================================

@dp.callback_query(F.data == "refill")
async def refill(call: CallbackQuery, state: FSMContext):

    await state.set_state(
        States.refill_amount
    )

    await call.message.answer(
        "🧾 Գրեք համալրման ցանկալի գումարը USD-ով։"
    )

    await call.answer()

@dp.message(States.refill_amount)
async def refill_amount(message: Message, state: FSMContext):

    try:

        amount = Decimal(message.text)

        if not amount.is_finite() or amount <= 0:
            raise ValueError()

    except Exception:

        await message.answer(
            "Գրեք ճիշտ դրական գումար։"
        )
        return

    await state.update_data(
        amount=float(amount)
    )

    await state.set_state(
        States.refill_message
    )

    await message.answer(
        "Գրեք ձեր համալրման հայտի հաղորդագրությունը։"
    )

@dp.message(States.refill_message)
async def refill_message(message: Message, state: FSMContext):

    data = await state.get_data()

    rid = await db.add_refill(
        message.from_user.id,
        data["amount"],
        message.text or ""
    )

    await state.clear()

    await message.answer(
        f"🧾 Ձեր հայտը ստեղծվեց։\n"
        f"Հայտի համար՝ {rid}"
    )

    for admin_id in ADMIN_IDS:

        try:

            await bot.send_message(
                admin_id,
                f"🧾 Նոր համալրման հայտ №{rid}\n\n"
                f"Հաճախորդ՝ {message.from_user.id}\n"
                f"Գումար՝ ${data['amount']:.2f}\n"
                f"Հաղորդագրություն՝ {message.text}"
            )

        except Exception:

            logging.exception(
                "Admin notification failed"
            )

# =====================================================
# ADMIN LOGIN
# =====================================================

@dp.callback_query(F.data == "admin_login")
async def admin_login(call: CallbackQuery, state: FSMContext):

    if call.from_user.id not in ADMIN_IDS:

        await call.answer(
            "Մուտքն արգելված է։",
            show_alert=True
        )
        return

    await state.set_state(
        States.password
    )

    await call.message.answer(
        "🔐 Մուտքագրեք ադմինի գաղտնաբառը։"
    )

    await call.answer()

@dp.message(States.password)
async def check_password(message: Message, state: FSMContext):

    if message.from_user.id not in ADMIN_IDS:

        await state.clear()
        return

    if message.text == PASSWORD:

        admin_sessions.add(
            message.from_user.id
        )

        await state.clear()

        await show_admin(message)

    else:

        await state.clear()

        await message.answer(
            "❌ Գաղտնաբառը սխալ է։"
        )

# =====================================================
# ADMIN LOGOUT
# =====================================================

@dp.callback_query(F.data == "admin_logout")
async def admin_logout(call: CallbackQuery):

    admin_sessions.discard(
        call.from_user.id
    )

    await call.message.answer(
        "🚪 Դուք դուրս եկաք ադմինի բաժնից։",
        reply_markup=main_menu()
    )

    await call.answer()

# =====================================================
# ADMIN ADD PRODUCT
# =====================================================

@dp.callback_query(F.data == "add")
async def add_product_start(call: CallbackQuery, state: FSMContext):

    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return

    await state.set_state(
        States.product_name
    )

    await call.message.answer(
        "🍋 Գրեք նոր ապրանքի անունը։"
    )

    await call.answer()

@dp.message(States.product_name)
async def add_product_name(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    name = (message.text or "").strip()

    if not name:
        await message.answer("Անունը դատարկ է։")
        return

    await state.update_data(name=name)

    await state.set_state(
        States.product_price
    )

    await message.answer(
        "💵 Գրեք ապրանքի գինը USD-ով։"
    )

@dp.message(States.product_price)
async def add_product_price(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:

        price = Decimal(message.text)

        if not price.is_finite() or price <= 0:
            raise ValueError()

    except Exception:

        await message.answer(
            "Գրեք ճիշտ դրական թիվ։"
        )
        return

    await state.update_data(
        price=float(price)
    )

    await state.set_state(
        States.product_photo
    )

    await message.answer(
        "📸 Ուղարկեք ապրանքի նկարը։"
    )

@dp.message(States.product_photo, F.photo)
async def add_product_photo(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    data = await state.get_data()

    pid = await db.add_product(
        data["name"],
        data["price"],
        message.photo[-1].file_id
    )

    await state.clear()

    await message.answer(
        f"✅ Ապրանքը հաջողությամբ ավելացվեց։\n"
        f"Ապրանքի ID՝ {pid}"
    )

@dp.message(States.product_photo)
async def photo_required(message: Message):

    await message.answer(
        "📸 Խնդրում եմ ուղարկել լուսանկար։"
    )

# =====================================================
# ADMIN EDIT PRODUCT
# =====================================================

@dp.callback_query(F.data == "edit")
async def edit_product_start(call: CallbackQuery, state: FSMContext):

    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return

    await state.set_state(
        States.edit_id
    )

    await call.message.answer(
        "✏️ Գրեք փոփոխվող ապրանքի ID-ն։"
    )

    await call.answer()

@dp.message(States.edit_id)
async def edit_product_id(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if not (message.text or "").isdigit():
        await message.answer("Մուտքագրեք թվային ID։")
        return

    pid = int(message.text)

    product = await db.get_product(pid)

    if not product:

        await message.answer(
            "Ապրանքը չի գտնվել։"
        )

        await state.clear()
        return

    await state.update_data(pid=pid)

    await state.set_state(
        States.edit_name
    )

    await message.answer(
        f"Գրեք նոր անունը։\n"
        f"Հին անուն՝ {product['name']}"
    )

@dp.message(States.edit_name)
async def edit_product_name(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    name = (message.text or "").strip()

    if not name:
        await message.answer("Անունը դատարկ է։")
        return

    await state.update_data(name=name)

    await state.set_state(
        States.edit_price
    )

    await message.answer(
        "Գրեք նոր գինը USD-ով։"
    )

@dp.message(States.edit_price)
async def edit_product_price(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:

        price = Decimal(message.text)

        if not price.is_finite() or price <= 0:
            raise ValueError()

    except Exception:

        await message.answer(
            "Գրեք ճիշտ գին։"
        )
        return

    await state.update_data(
        price=float(price)
    )

    await state.set_state(
        States.edit_photo
    )

    await message.answer(
        "📸 Ուղարկեք ապրանքի նոր նկարը։"
    )

@dp.message(States.edit_photo, F.photo)
async def edit_product_photo(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    data = await state.get_data()

    await db.update_product(
        data["pid"],
        data["name"],
        data["price"],
        message.photo[-1].file_id
    )

    await state.clear()

    await message.answer(
        "✅ Ապրանքը հաջողությամբ փոփոխվեց։"
    )

@dp.message(States.edit_photo)
async def edit_photo_required(message: Message):

    await message.answer(
        "Ուղարկեք նոր լուսանկարը։"
    )

# =====================================================
# ADMIN DELETE PRODUCT
# =====================================================

@dp.callback_query(F.data == "delete")
async def delete_product_start(call: CallbackQuery, state: FSMContext):

    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return

    await state.set_state(
        States.delete_id
    )

    await call.message.answer(
        "🗑 Գրեք ջնջվող ապրանքի ID-ն։"
    )

    await call.answer()

@dp.message(States.delete_id)
async def delete_product_finish(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if not (message.text or "").isdigit():
        await message.answer("Գրեք թվային ID։")
        return

    await db.delete_product(
        int(message.text)
    )

    await state.clear()

    await message.answer(
        "🗑 Ապրանքը ջնջվեց։"
    )

# =====================================================
# ADMIN ORDERS
# =====================================================

@dp.callback_query(F.data == "admin_orders")
async def admin_orders(call: CallbackQuery):

    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return

    orders = await db.get_recent_orders()

    if not orders:

        await call.message.answer(
            "Պատվերներ չկան։"
        )

    for order in orders:

        await call.message.answer(
            f"🧾 Պատվեր №{order['id']}\n"
            f"👤 Հաճախորդ՝ {order['user_id']}\n"
            f"💵 USD՝ ${order['usd']:.2f}\n"
            f"💎 DASH՝ {order['dash']:.8f}\n"
            f"🏙 Քաղաք՝ {order['city']}\n"
            f"📦 Չափ՝ {order['size']}\n"
            f"📌 Կարգավիճակ՝ {order['status']}"
        )

    await call.answer()

# =====================================================
# ADMIN REFILL REQUESTS
# =====================================================

@dp.callback_query(F.data == "admin_refills")
async def admin_refills(call: CallbackQuery):

    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return

    requests = await db.get_refills()

    if not requests:

        await call.message.answer(
            "Սպասվող համալրման հայտեր չկան։"
        )

    for req in requests:

        await call.message.answer(
            f"🧾 Հայտ №{req['id']}\n"
            f"👤 Հաճախորդ՝ {req['user_id']}\n"
            f"💵 Գումար՝ ${req['amount']:.2f}\n"
            f"Հաղորդագրություն՝ {req['message']}",
            reply_markup=keyboard([
                [button(
                    "✅ Հաստատել",
                    f"refill_yes:{req['id']}"
                )],
                [button(
                    "❌ Մերժել",
                    f"refill_no:{req['id']}"
                )]
            ])
        )

    await call.answer()

@dp.callback_query(F.data.startswith("refill_yes:"))
@dp.callback_query(F.data.startswith("refill_no:"))
async def process_refill(call: CallbackQuery):

    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return

    approved = call.data.startswith("refill_yes:")

    rid = int(call.data.split(":")[1])

    result = await db.process_refill(
        rid,
        approved
    )

    if result is None:

        await call.answer(
            "Հայտն արդեն մշակված է։",
            show_alert=True
        )
        return

    uid, amount = result

    status = "հաստատվեց" if approved else "մերժվեց"

    await call.message.edit_reply_markup(
        reply_markup=None
    )

    await call.message.answer(
        f"Հայտ №{rid} {status}։"
    )

    await bot.send_message(
        uid,
        f"Ձեր համալրման հայտը {status}։"
    )

    await call.answer()

# =====================================================
# ADMIN BALANCE MANAGEMENT
# =====================================================

@dp.callback_query(F.data == "balance_admin")
async def balance_admin_start(call: CallbackQuery, state: FSMContext):

    if not is_admin(call.from_user.id):
        await call.answer("Մուտքն արգելված է։", show_alert=True)
        return

    await state.set_state(
        States.balance_user
    )

    await call.message.answer(
        "Գրեք հաճախորդի Telegram ID-ն։"
    )

    await call.answer()

@dp.message(States.balance_user)
async def balance_user(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if not (message.text or "").isdigit():
        await message.answer("Մուտքագրեք ճիշտ Telegram ID։")
        return

    await state.update_data(
        user_id=int(message.text)
    )

    await state.set_state(
        States.balance_amount
    )

    await message.answer(
        "Գրեք հաշվեկշռի փոփոխությունը USD-ով։\n"
        "Օրինակ՝ 50 կամ -10։"
    )

@dp.message(States.balance_amount)
async def balance_amount(message: Message, state: FSMContext):

    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:

        amount = Decimal(message.text)

        if not amount.is_finite():
            raise ValueError()

    except Exception:

        await message.answer(
            "Գրեք ճիշտ գումար։"
        )
        return

    data = await state.get_data()

    uid = data["user_id"]

    current = Decimal(str(await db.get_balance(uid)))

    if current + amount < 0:

        await message.answer(
            "❌ Հաշվեկշիռը չի կարող բացասական լինել։"
        )
        return

    await db.change_balance(
        uid,
        float(amount)
    )

    await state.clear()

    await message.answer(
        f"✅ Հաշվեկշիռը փոփոխվեց։\n"
        f"Հաճախորդ՝ {uid}\n"
        f"Փոփոխություն՝ ${amount:.2f}\n"
        f"Նոր հաշվեկշիռ՝ ${current + amount:.2f}"
    )

    try:

        await bot.send_message(
            uid,
            f"💰 Ձեր հաշվեկշիռը թարմացվել է։\n"
            f"Նոր գումար՝ ${current + amount:.2f}"
        )

    except Exception:

        logging.exception(
            "Balance notification failed"
        )

# =====================================================
# DASH AUTOMATIC PAYMENT MONITOR
# =====================================================

async def payment_monitor():

    while True:

        try:

            orders = await db.get_pending_orders()

            for order in orders:

                try:

                    txid = await check_payment(
                        ADDRESS,
                        order["dash"],
                        order["created_at"]
                    )

                    if not txid:
                        continue

                    success = await db.mark_paid(
                        order["id"],
                        txid
                    )

                    if success:

                        await bot.send_message(
                            order["user_id"],
                            f"✅ ՎՃԱՐՈՒՄԸ ՀԱՍՏԱՏՎԵՑ։\n\n"
                            f"🧾 Պատվեր №{order['id']}\n"
                            f"💎 {order['dash']:.8f} DASH\n"
                            f"🔗 TXID՝ {txid}"
                        )

                        for admin_id in ADMIN_IDS:

                            try:

                                await bot.send_message(
                                    admin_id,
                                    f"💎 Նոր վճարված պատվեր։\n"
                                    f"Պատվեր №{order['id']}\n"
                                    f"Հաճախորդ՝ {order['user_id']}\n"
                                    f"TXID՝ {txid}"
                                )

                            except Exception:

                                logging.exception(
                                    "Admin payment notification failed"
                                )

                except Exception:

                    logging.exception(
                        "Payment check failed: %s",
                        order["id"]
                    )

        except Exception:

            logging.exception(
                "Payment monitor failed"
            )

        await asyncio.sleep(30)

# =====================================================
# APPLICATION
# =====================================================

async def main():

    await db.init_db()

    logging.info("DASH SHOP started")

    monitor = asyncio.create_task(
        payment_monitor()
    )

    try:

        await dp.start_polling(bot)

    finally:

        monitor.cancel()

        try:
            await monitor
        except asyncio.CancelledError:
            pass

        await bot.session.close()

if __name__ == "__main__":

    asyncio.run(main())
