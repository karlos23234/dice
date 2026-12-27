
import os
import asyncio
import io
import qrcode

from decimal import Decimal
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup,
    InlineKeyboardButton, BufferedInputFile
)
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext

import database as db
from payments import get_dash_price, calculate_dash, check_dash_payment

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")
PASSWORD = os.getenv("ADMIN_PASSWORD", "2222")
ADDRESS = os.getenv("DASH_ADDRESS")
ADMIN_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()
}

if not TOKEN or not ADDRESS:
    raise RuntimeError("BOT_TOKEN և DASH_ADDRESS պարտադիր են")

bot = Bot(TOKEN)
dp = Dispatcher()

admin_sessions = set()
cities = [
    "Երևան", "Գյումրի", "Վանաձոր", "Աբովյան",
    "Էջմիածին", "Հրազդան", "Արմավիր", "Արտաշատ",
    "Կապան", "Գորիս", "Սևան", "Դիլիջան",
    "Իջևան", "Գավառ", "Աշտարակ", "Եղեգնաձոր"
]


class AdminState(StatesGroup):
    password = State()
    name = State()
    price = State()
    photo = State()
    delete_id = State()


class OrderState(StatesGroup):
    city = State()
    size = State()


def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=rows)


def is_admin(user_id):
    return user_id in ADMIN_IDS or user_id in admin_sessions


def qr_image(data):
    qr = qrcode.QRCode(box_size=8, border=3)
    qr.add_data(data)
    qr.make(fit=True)
    image = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@dp.message(CommandStart())
async def start(message: Message):
    await db.add_user(message.from_user.id)

    keyboard = kb([
        [InlineKeyboardButton(
            text="🍋 Ապրանքներ",
            callback_data="products"
        )],
        [InlineKeyboardButton(
            text="💰 Իմ հաշվեկշիռը",
            callback_data="balance"
        )],
        [InlineKeyboardButton(
            text="🧾 Համալրման հայտ",
            callback_data="refill"
        )],
        [InlineKeyboardButton(
            text="❌ Չեղարկել պատվերը",
            callback_data="cancel"
        )],
        [InlineKeyboardButton(
            text="👨‍💻 Ադմին մուտք",
            callback_data="admin_login"
        )]
    ])

    await message.answer(
        "Բարի գալուստ մեր խանութ։ 🍋\nԸնտրեք անհրաժեշտ բաժինը։",
        reply_markup=keyboard
    )


@dp.callback_query(F.data == "products")
async def products(call: CallbackQuery):
    items = await db.get_products()

    if not items:
        await call.message.answer("Առայժմ ապրանքներ չկան։")
        await call.answer()
        return

    for item in items:
        keyboard = kb([[
            InlineKeyboardButton(
                text="🛒 Պատվիրել",
                callback_data=f"buy:{item['id']}"
            )
        ]])

        caption = (
            f"🍋 {item['name']}\n"
            f"💵 Գին՝ ${item['price']:.2f}"
        )

        if item["photo"]:
            await call.message.answer_photo(
                item["photo"],
                caption=caption,
                reply_markup=keyboard
            )
        else:
            await call.message.answer(
                caption,
                reply_markup=keyboard
            )

    await call.answer()


@dp.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery, state: FSMContext):
    product_id = int(call.data.split(":")[1])
    product = await db.get_product(product_id)

    if not product:
        await call.answer("Ապրանքը չի գտնվել։", show_alert=True)
        return

    await state.update_data(product_id=product_id)

    rows = [
        [InlineKeyboardButton(text=city, callback_data=f"city:{city}")]
        for city in cities
    ]

    await state.set_state(OrderState.city)
    await call.message.answer(
        "🏙 Ընտրեք քաղաքը։",
        reply_markup=kb(rows)
    )
    await call.answer()


@dp.callback_query(OrderState.city, F.data.startswith("city:"))
async def choose_city(call: CallbackQuery, state: FSMContext):
    city = call.data.split(":", 1)[1]
    await state.update_data(city=city)
    await state.set_state(OrderState.size)

    await call.message.answer(
        "📦 Ընտրեք չափը։",
        reply_markup=kb([
            [InlineKeyboardButton(text="1E", callback_data="size:1E")],
            [InlineKeyboardButton(text="2E", callback_data="size:2E")]
        ])
    )
    await call.answer()


@dp.callback_query(OrderState.size, F.data.startswith("size:"))
async def choose_size(call: CallbackQuery, state: FSMContext):
    size = call.data.split(":")[1]
    data = await state.get_data()
    product = await db.get_product(data["product_id"])

    if not product:
        await call.message.answer("Ապրանքը այլևս հասանելի չէ։")
        await state.clear()
        await call.answer()
        return

    try:
        price = await get_dash_price()
    except Exception:
        await call.message.answer(
            "DASH փոխարժեքը ստանալ չհաջողվեց։ Փորձեք ավելի ուշ։"
        )
        await state.clear()
        await call.answer()
        return

    usd = float(product["price"])
    dash = calculate_dash(usd, price)

    order_id = await db.create_order(
        call.from_user.id,
        data["product_id"],
        data["city"],
        size,
        usd,
        dash
    )

    qr = qr_image(ADDRESS)

    await call.message.answer_photo(
        BufferedInputFile(qr, filename="dash_qr.png"),
        caption=(
            f"🧾 Պատվեր №{order_id}\n"
            f"🍋 {product['name']}\n"
            f"🏙 {data['city']}\n"
            f"📦 {size}\n"
            f"💵 ${usd:.2f}\n"
            f"💎 Վճարել՝ {dash:.8f} DASH\n\n"
            f"Դրամապանակի հասցեն՝\n"
            f"`{ADDRESS}`\n\n"
            "Վճարումը ստուգվում է ավտոմատ։"
        ),
        parse_mode="Markdown"
    )

    await state.clear()
    await call.answer()


@dp.callback_query(F.data == "balance")
async def balance(call: CallbackQuery):
    amount = await db.get_balance(call.from_user.id)
    await call.message.answer(f"💰 Ձեր հաշվեկշիռը՝ ${amount:.2f}")
    await call.answer()


@dp.callback_query(F.data == "refill")
async def refill(call: CallbackQuery):
    await db.add_refill(
        call.from_user.id,
        0,
        "Հաճախորդը դիմել է հաշվեկշռի համալրման համար"
    )

    await call.message.answer(
        "🧾 Ձեր համալրման հայտը ստեղծվեց։\n"
        "Ադմինը կտեսնի այն կառավարման բաժնում։"
    )
    await call.answer()


@dp.callback_query(F.data == "cancel")
async def cancel_info(call: CallbackQuery):
    await call.message.answer(
        "Չեղարկման համար գրեք /cancel ՊԱՏՎԵՐԻ_ID"
    )
    await call.answer()


@dp.message(Command("cancel"))
async def cancel_order(message: Message):
    parts = message.text.split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Օրինակ՝ /cancel 15")
        return

    success = await db.cancel_order(
        int(parts[1]), message.from_user.id
    )

    await message.answer(
        "❌ Պատվերը չեղարկվեց։" if success
        else "Պատվերը չի գտնվել կամ այլևս չի կարող չեղարկվել։"
    )


@dp.callback_query(F.data == "admin_login")
async def admin_login(call: CallbackQuery, state: FSMContext):
    if is_admin(call.from_user.id):
        await show_admin(call.message)
    else:
        await state.set_state(AdminState.password)
        await call.message.answer("🔐 Մուտքագրեք ադմինի գաղտնաբառը։")

    await call.answer()


@dp.message(AdminState.password)
async def check_password(message: Message, state: FSMContext):
    if message.text == PASSWORD:
        admin_sessions.add(message.from_user.id)
        await state.clear()
        await show_admin(message)
    else:
        await message.answer("❌ Սխալ գաղտնաբառ։")
        await state.clear()


async def show_admin(message: Message):
    await message.answer(
        "👨‍💻 ԱԴՄԻՆԻ ՎԱՀԱՆԱԿ",
        reply_markup=kb([
            [InlineKeyboardButton(
                text="➕ Ավելացնել ապրանք",
                callback_data="add_product"
            )],
            [InlineKeyboardButton(
                text="🗑 Ջնջել ապրանք",
                callback_data="delete_product"
            )],
            [InlineKeyboardButton(
                text="📦 Ապրանքների ցանկ",
                callback_data="products"
            )]
        ])
    )


@dp.callback_query(F.data == "add_product")
async def add_product_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Թույլտվություն չկա։", show_alert=True)
        return

    await state.set_state(AdminState.name)
    await call.message.answer("Գրեք ապրանքի անունը։")
    await call.answer()


@dp.message(AdminState.name)
async def add_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    await state.update_data(name=message.text)
    await state.set_state(AdminState.price)
    await message.answer("Գրեք ապրանքի գինը USD-ով։")


@dp.message(AdminState.price)
async def add_price(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    try:
        price = Decimal(message.text)
        if not price.is_finite() or price <= 0:
            raise ValueError()
    except Exception:
        await message.answer("Գրեք ճիշտ դրական թիվ։")
        return

    await state.update_data(price=float(price))
    await state.set_state(AdminState.photo)
    await message.answer("📸 Ուղարկեք ապրանքի նկարը։")


@dp.message(AdminState.photo, F.photo)
async def add_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    data = await state.get_data()
    photo_id = message.photo[-1].file_id

    await db.add_product(
        data["name"],
        data["price"],
        photo_id
    )

    await state.clear()
    await message.answer("✅ Ապրանքը հաջողությամբ ավելացվեց։")


@dp.message(AdminState.photo)
async def photo_required(message: Message):
    await message.answer("Խնդրում եմ ուղարկել նկարը Telegram-ի միջոցով։")


@dp.callback_query(F.data == "delete_product")
async def delete_start(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        await call.answer("Թույլտվություն չկա։", show_alert=True)
        return

    await state.set_state(AdminState.delete_id)
    await call.message.answer("Գրեք ջնջվող ապրանքի ID-ն։")
    await call.answer()


@dp.message(AdminState.delete_id)
async def delete_finish(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        await state.clear()
        return

    if not message.text.isdigit():
        await message.answer("Մուտքագրեք թվային ID։")
        return

    await db.delete_product(int(message.text))
    await state.clear()
    await message.answer("🗑 Ապրանքը ջնջվեց։")


async def payment_monitor():
    while True:
        try:
            orders = await db.pending_orders()

            for order in orders:
                txid = await check_dash_payment(
                    ADDRESS,
                    order["dash"]
                )

                if txid:
                    await db.confirm_payment(order["id"], txid)

                    await bot.send_message(
                        order["user_id"],
                        f"✅ Վճարումը հաստատվեց։\n"
                        f"Պատվեր №{order['id']}\n"
                        f"Գործարք՝ {txid}"
                    )

                    for admin_id in ADMIN_IDS | admin_sessions:
                        try:
                            await bot.send_message(
                                admin_id,
                                f"💎 Նոր վճարված պատվեր №{order['id']}"
                            )
                        except Exception:
                            pass

        except Exception as error:
            print("Payment monitor error:", error)

        await asyncio.sleep(30)


async def main():
    await db.init_db()

    monitor = asyncio.create_task(payment_monitor())

    try:
        await dp.start_polling(bot)
    finally:
        monitor.cancel()
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
