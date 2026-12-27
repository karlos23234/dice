import asyncio
import html
import logging
import os
from decimal import Decimal, InvalidOperation

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from db import DB, DEFAULT_TOPUP_TEXT
from rates import dash_usd, to_dash

TOKEN = os.environ["BOT_TOKEN"]
ADMINS = {int(x) for x in os.environ["ADMIN_IDS"].split(",") if x.strip()}
db = DB(os.getenv("DB_PATH", "shop.db"))

CITIES = ["Երևան", "Գյումրի", "Վանաձոր", "Վաղարշապատ", "Աբովյան", "Կապան", "Հրազդան",
          "Արմավիր", "Արտաշատ", "Իջևան", "Աշտարակ", "Գավառ", "Եղեգնաձոր", "Գորիս", "Դիլիջան"]
SIZES = range(36, 47)
WIDTHS = ["1E", "2E"]
STATUS = {"new": "🆕 Նոր", "shipped": "🚚 Ուղարկված", "done": "✅ Հանձնված", "cancelled": "❌ Չեղարկված"}

router = Router()
router.message.filter(F.chat.type == "private")


class Order(StatesGroup):
    address = State()
    phone = State()
    confirm = State()


class Topup(StatesGroup):
    amount = State()


class Admin(StatesGroup):
    name = State()
    description = State()
    price = State()
    photo = State()
    edit = State()
    topup_text = State()
    address = State()


# ---------- օգնական ֆունկցիաներ ----------
def money(cents: int) -> str:
    return f"{cents / 100:.2f}"


def parse_usd(text: str | None) -> int | None:
    try:
        value = Decimal((text or "").replace(",", ".").strip())
        if not value.is_finite() or not 0 < value <= 100000:
            return None
        return int(value * 100) or None
    except (InvalidOperation, ValueError):
        return None


def kb(*rows):
    """kb([(տեքստ, data), ...], ...)"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows])


def grid(items, per_row):
    return [items[i:i + per_row] for i in range(0, len(items), per_row)]


MENU = kb([("👟 Կատալոգ", "catalog")],
          [("💰 Հաշվեկշիռ", "balance"), ("📦 Իմ պատվերները", "orders")])


async def notify_admins(bot: Bot, text: str, markup=None):
    for admin in ADMINS:
        try:
            await bot.send_message(admin, text, reply_markup=markup)
        except Exception as exc:
            logging.warning("cannot notify admin %s: %s", admin, exc)


async def notify(bot: Bot, uid: int, text: str):
    try:
        await bot.send_message(uid, text)
    except Exception as exc:
        logging.warning("cannot notify %s: %s", uid, exc)


# ---------- հաճախորդ ----------
@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    db.ensure_user(m.from_user.id, m.from_user.username)
    await m.answer("Բարի գալուստ կոշիկի խանութ 👟", reply_markup=MENU)


@router.message(Command("cancel"))
async def cancel_cmd(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Գործողությունը չեղարկվեց։", reply_markup=MENU)


@router.callback_query(F.data == "abort")
async def abort(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await c.message.answer("Չեղարկվեց։", reply_markup=MENU)
    await c.answer()


@router.callback_query(F.data == "catalog")
async def catalog(c: CallbackQuery):
    items = db.products()
    if not items:
        await c.message.answer("Կատալոգը դեռ դատարկ է։", reply_markup=MENU)
    else:
        await c.message.answer("Ընտրեք մոդելը՝", reply_markup=kb(
            *[[(f"{p['name']} — ${money(p['price'])}", f"p:{p['id']}")] for p in items]))
    await c.answer()


@router.callback_query(F.data.startswith("p:"))
async def show_product(c: CallbackQuery):
    p = db.product(int(c.data.split(":")[1]))
    if not p:
        return await c.answer("Ապրանքն այլևս չկա։", show_alert=True)
    text = f"<b>{html.escape(p['name'])}</b>\n{html.escape(p['description'])}\n\nԳին՝ ${money(p['price'])}\nԸնտրեք չափը՝"
    markup = kb(*grid([(str(s), f"s:{p['id']}:{s}") for s in SIZES], 4), [("❌ Չեղարկել", "abort")])
    if p["photo"]:
        await c.message.answer_photo(p["photo"], caption=text, reply_markup=markup, parse_mode="HTML")
    else:
        await c.message.answer(text, reply_markup=markup, parse_mode="HTML")
    await c.answer()


@router.callback_query(F.data.startswith("s:"))
async def pick_width(c: CallbackQuery):
    _, pid, size = c.data.split(":")
    await c.message.answer("Ընտրեք լայնությունը՝", reply_markup=kb(
        [(w, f"w:{pid}:{size}:{w}") for w in WIDTHS], [("❌ Չեղարկել", "abort")]))
    await c.answer()


@router.callback_query(F.data.startswith("w:"))
async def pick_city(c: CallbackQuery):
    _, pid, size, width = c.data.split(":")
    buttons = [(name, f"c:{pid}:{size}:{width}:{i}") for i, name in enumerate(CITIES)]
    await c.message.answer("Առաքման քաղաքը՝", reply_markup=kb(*grid(buttons, 3), [("❌ Չեղարկել", "abort")]))
    await c.answer()


@router.callback_query(F.data.startswith("c:"))
async def ask_address(c: CallbackQuery, state: FSMContext):
    _, pid, size, width, city = c.data.split(":")
    p = db.product(int(pid))
    if not p:
        return await c.answer("Ապրանքն այլևս չկա։", show_alert=True)
    await state.set_state(Order.address)
    await state.set_data(dict(pid=int(pid), size=int(size), width=width,
                              city=CITIES[int(city)], price=p["price"]))
    await c.message.answer("Գրեք առաքման հասցեն (փողոց, շենք, բնակարան)։ Չեղարկել՝ /cancel")
    await c.answer()


@router.message(Order.address, F.text)
async def ask_phone(m: Message, state: FSMContext):
    await state.update_data(address=m.text.strip()[:200])
    await state.set_state(Order.phone)
    await m.answer("Գրեք ձեր հեռախոսահամարը՝")


@router.message(Order.phone, F.text)
async def confirm_order(m: Message, state: FSMContext):
    await state.update_data(phone=m.text.strip()[:30])
    d = await state.get_data()
    p = db.product(d["pid"])
    if not p:
        await state.clear()
        return await m.answer("Ապրանքն այլևս չկա։", reply_markup=MENU)
    await state.set_state(Order.confirm)
    await m.answer(
        f"Ստուգեք պատվերը՝\n\n👟 {p['name']}\nՉափ՝ {d['size']} ({d['width']})\n"
        f"Քաղաք՝ {d['city']}\nՀասցե՝ {d['address']}\nՀեռ․՝ {d['phone']}\nԳին՝ ${money(d['price'])}",
        reply_markup=kb([("✅ Հաստատել", "confirm"), ("❌ Չեղարկել", "abort")]))


@router.callback_query(Order.confirm, F.data == "confirm")
async def place_order(c: CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    await state.clear()
    db.ensure_user(c.from_user.id, c.from_user.username)
    oid, error = db.create_order(c.from_user.id, d["pid"], d["size"], d["width"], d["city"],
                                 d["address"], d["phone"], d["price"])
    if error:
        text = {"funds": "Հաշվեկշիռը բավարար չէ։ Համալրեք այն և նորից պատվիրեք։",
                "price": "Գինը փոխվել է, պատվիրեք նորից։",
                "gone": "Ապրանքն այլևս չկա։"}[error]
        await c.message.answer(text, reply_markup=MENU)
    else:
        await c.message.answer(f"✅ Պատվեր №{oid} ընդունված է։", reply_markup=MENU)
        await notify_admins(
            bot, f"🆕 Պատվեր №{oid}\nՉափ՝ {d['size']} {d['width']}\n{d['city']}, {d['address']}\n{d['phone']}",
            kb([("📦 Բացել", f"ao:{oid}")]))
    await c.answer()


@router.callback_query(F.data == "orders")
async def my_orders(c: CallbackQuery):
    rows = db.all("SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10", c.from_user.id)
    if not rows:
        await c.message.answer("Դեռ պատվերներ չունեք։", reply_markup=MENU)
    for o in rows:
        markup = kb([("❌ Չեղարկել", f"oc:{o['id']}")]) if o["status"] == "new" else None
        await c.message.answer(
            f"№{o['id']} {o['product_name']}, {o['size']} {o['width']} — ${money(o['price'])}\n{STATUS[o['status']]}",
            reply_markup=markup)
    await c.answer()


@router.callback_query(F.data.startswith("oc:"))
async def cancel_order(c: CallbackQuery, bot: Bot):
    oid = int(c.data.split(":")[1])
    if not db.set_order_status(oid, "cancelled", {"new"}, user_id=c.from_user.id):
        return await c.answer("Այս պատվերը հնարավոր չէ չեղարկել։", show_alert=True)
    await c.message.answer(f"Պատվեր №{oid} չեղարկված է, գումարը վերադարձվեց։", reply_markup=MENU)
    await notify_admins(bot, f"❌ Հաճախորդը չեղարկեց պատվեր №{oid}")
    await c.answer()


@router.callback_query(F.data == "balance")
async def balance(c: CallbackQuery):
    await c.message.answer(f"💰 Հաշվեկշիռ՝ ${money(db.balance(c.from_user.id))}",
                           reply_markup=kb([("➕ Համալրել", "topup")]))
    await c.answer()


@router.callback_query(F.data == "topup")
async def topup(c: CallbackQuery, state: FSMContext):
    await state.set_state(Topup.amount)
    await c.message.answer("Քանի՞ USD-ով համալրել (օր․՝ 25)։ Չեղարկել՝ /cancel")
    await c.answer()


@router.message(Topup.amount, F.text)
async def topup_amount(m: Message, state: FSMContext, bot: Bot):
    cents = parse_usd(m.text)
    if not cents or cents < 100:
        return await m.answer("Գրեք թիվ՝ առնվազն 1 USD։")
    address = db.get("address", os.getenv("DASH_ADDRESS", ""))
    if not address:
        return await m.answer("Համալրումը դեռ կարգավորված չէ։")
    try:
        rate = await dash_usd()
    except RuntimeError:
        return await m.answer("Փոխարժեքը հիմա հասանելի չէ, փորձեք մի փոքր ուշ։")
    await state.clear()
    db.ensure_user(m.from_user.id, m.from_user.username)
    dash = to_dash(cents, rate)
    tid = db.create_topup(m.from_user.id, cents, dash, str(rate))
    text = db.get("topup_text", DEFAULT_TOPUP_TEXT)
    for key, value in {"id": tid, "usd": money(cents), "dash": dash,
                       "address": address, "rate": f"{rate:.2f}"}.items():
        text = text.replace("{%s}" % key, str(value))
    await m.answer(text, reply_markup=kb([("❌ Չեղարկել հայտը", f"tc:{tid}")]))
    await notify_admins(bot, f"🧾 Հայտ №{tid}: ${money(cents)} = {dash} DASH\n@{m.from_user.username or m.from_user.id}",
                        kb([("✅ Հաստատել", f"ta:{tid}"), ("🚫 Մերժել", f"tr:{tid}")]))


@router.callback_query(F.data.startswith("tc:"))
async def cancel_topup(c: CallbackQuery, bot: Bot):
    tid = int(c.data.split(":")[1])
    if not db.close_topup(tid, "cancelled", user_id=c.from_user.id):
        return await c.answer("Հայտն արդեն փակված է։", show_alert=True)
    await c.message.answer(f"Հայտ №{tid} չեղարկված է։", reply_markup=MENU)
    await notify_admins(bot, f"❌ Հաճախորդը չեղարկեց հայտ №{tid}")
    await c.answer()


# ---------- ադմին ----------
admin = Router()
admin.message.filter(F.chat.type == "private", F.from_user.id.in_(ADMINS))
admin.callback_query.filter(F.from_user.id.in_(ADMINS))

PANEL = kb([("➕ Նոր ապրանք", "a:add"), ("✏️ Ապրանքներ", "a:list")],
           [("📦 Պատվերներ", "a:orders"), ("🧾 Հայտեր", "a:topups")],
           [("💬 Հայտի տեքստը", "a:text"), ("💎 DASH հասցե", "a:addr")])


@admin.message(Command("admin"))
async def panel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("👨‍💻 Կառավարման վահանակ", reply_markup=PANEL)


@admin.callback_query(F.data == "a:add")
async def add_start(c: CallbackQuery, state: FSMContext):
    await state.set_state(Admin.name)
    await c.message.answer("Մոդելի անունը՝ (չեղարկել՝ /cancel)")
    await c.answer()


@admin.message(Admin.name, F.text, ~F.text.startswith("/"))
async def add_name(m: Message, state: FSMContext):
    await state.update_data(name=m.text.strip()[:50])
    await state.set_state(Admin.description)
    await m.answer("Նկարագրությունը՝")


@admin.message(Admin.description, F.text, ~F.text.startswith("/"))
async def add_description(m: Message, state: FSMContext):
    await state.update_data(description=m.text.strip()[:600])
    await state.set_state(Admin.price)
    await m.answer("Գինը USD-ով՝")


@admin.message(Admin.price, F.text, ~F.text.startswith("/"))
async def add_price(m: Message, state: FSMContext):
    cents = parse_usd(m.text)
    if not cents:
        return await m.answer("Սխալ գին։")
    await state.update_data(price=cents)
    await state.set_state(Admin.photo)
    await m.answer("Ուղարկեք նկարը (կամ գրեք - առանց նկարի)։")


@admin.message(Admin.photo, F.photo | (F.text == "-"))
async def add_photo(m: Message, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    db.add_product(d["name"], d["description"], d["price"], m.photo[-1].file_id if m.photo else None)
    await m.answer("✅ Ավելացվեց։", reply_markup=PANEL)


@admin.callback_query(F.data == "a:list")
async def admin_list(c: CallbackQuery):
    for p in db.products():
        i = p["id"]
        await c.message.answer(f"{p['name']} — ${money(p['price'])}\n{'📸 նկար կա' if p['photo'] else 'առանց նկարի'}",
                               reply_markup=kb(
            [("Անուն", f"ae:name:{i}"), ("Նկարագրություն", f"ae:description:{i}"), ("Գին", f"ae:price:{i}")],
            [("📸 Փոխել նկարը", f"ae:photo:{i}"), ("🗑 Նկարը", f"ax:photo:{i}")],
            [("❌ Հեռացնել ապրանքը", f"ax:item:{i}")]))
    await c.answer("Ապրանքներ չկան" if not db.products() else None)


@admin.callback_query(F.data.startswith("ae:"))
async def edit_start(c: CallbackQuery, state: FSMContext):
    _, field, pid = c.data.split(":")
    await state.set_state(Admin.edit)
    await state.set_data({"field": field, "pid": int(pid)})
    await c.message.answer("Ուղարկեք նոր նկարը։" if field == "photo" else "Գրեք նոր արժեքը։")
    await c.answer()


@admin.message(Admin.edit, F.photo | (F.text & ~F.text.startswith("/")))
async def edit_save(m: Message, state: FSMContext):
    d = await state.get_data()
    field = d["field"]
    if field == "photo":
        value = m.photo[-1].file_id if m.photo else None
    elif field == "price":
        value = parse_usd(m.text)
    else:
        value = (m.text or "").strip()[:50 if field == "name" else 600] or None
    if value is None:
        return await m.answer("Սխալ արժեք, փորձեք նորից։")
    db.set_field(d["pid"], field, value)
    await state.clear()
    await m.answer("✅ Պահպանվեց։", reply_markup=PANEL)


@admin.callback_query(F.data.startswith("ax:"))
async def remove(c: CallbackQuery):
    _, what, pid = c.data.split(":")
    db.set_field(int(pid), "photo" if what == "photo" else "active", None if what == "photo" else 0)
    await c.answer("Հեռացվեց։", show_alert=True)


def order_view(o):
    rows = []
    if o["status"] == "new":
        rows.append([("🚚 Ուղարկված", f"as:shipped:{o['id']}")])
    if o["status"] == "shipped":
        rows.append([("✅ Հանձնված", f"as:done:{o['id']}")])
    if o["status"] in ("new", "shipped"):
        rows.append([("❌ Չեղարկել", f"as:cancelled:{o['id']}")])
    text = (f"№{o['id']} {STATUS[o['status']]}\n{o['product_name']}, {o['size']} {o['width']}, ${money(o['price'])}\n"
            f"{o['city']}, {o['address']}\n{o['phone']}")
    return text, kb(*rows)


@admin.callback_query(F.data.startswith("ao:"))
async def open_order(c: CallbackQuery):
    o = db.one("SELECT * FROM orders WHERE id=?", int(c.data.split(":")[1]))
    text, markup = order_view(o)
    await c.message.answer(text, reply_markup=markup)
    await c.answer()


@admin.callback_query(F.data == "a:orders")
async def admin_orders(c: CallbackQuery):
    rows = db.all("SELECT * FROM orders WHERE status IN ('new','shipped') ORDER BY id LIMIT 20")
    for o in rows:
        text, markup = order_view(o)
        await c.message.answer(text, reply_markup=markup)
    await c.answer(None if rows else "Բաց պատվերներ չկան")


@admin.callback_query(F.data.startswith("as:"))
async def change_status(c: CallbackQuery, bot: Bot):
    _, new, oid = c.data.split(":")
    allowed = {"shipped": {"new"}, "done": {"shipped"}, "cancelled": {"new", "shipped"}}[new]
    o = db.set_order_status(int(oid), new, allowed)
    if not o:
        return await c.answer("Կարգավիճակն արդեն փոխված է։", show_alert=True)
    await notify(bot, o["user_id"], f"Պատվեր №{oid}՝ {STATUS[new]}")
    await c.answer("Պահպանվեց")


@admin.callback_query(F.data == "a:topups")
async def admin_topups(c: CallbackQuery):
    rows = db.all("SELECT * FROM topups WHERE status='pending' ORDER BY id LIMIT 20")
    for t in rows:
        await c.message.answer(f"№{t['id']}՝ ${money(t['usd'])} = {t['dash']} DASH (ID {t['user_id']})",
                               reply_markup=kb([("✅ Հաստատել", f"ta:{t['id']}"), ("🚫 Մերժել", f"tr:{t['id']}")]))
    await c.answer(None if rows else "Բաց հայտեր չկան")


@admin.callback_query(F.data.startswith(("ta:", "tr:")))
async def decide_topup(c: CallbackQuery, bot: Bot):
    action, tid = c.data.split(":")
    new = "approved" if action == "ta" else "rejected"
    t = db.close_topup(int(tid), new)
    if not t:
        return await c.answer("Հայտն արդեն փակված է։", show_alert=True)
    await notify(bot, t["user_id"], f"✅ Հաշվեկշիռը համալրվեց ${money(t['usd'])}-ով։" if new == "approved"
                 else f"🚫 Հայտ №{tid} մերժվեց։")
    await c.answer("Պահպանվեց")


@admin.callback_query(F.data.in_({"a:text", "a:addr"}))
async def settings_start(c: CallbackQuery, state: FSMContext):
    if c.data == "a:text":
        await state.set_state(Admin.topup_text)
        await c.message.answer("Ուղարկեք նոր տեքստը։ Կարող եք օգտագործել {id} {usd} {dash} {address} {rate}\n\n"
                               "Ներկա տեքստը՝\n" + db.get("topup_text", DEFAULT_TOPUP_TEXT))
    else:
        await state.set_state(Admin.address)
        await c.message.answer("Ուղարկեք խանութի DASH հասցեն։")
    await c.answer()


@admin.message(StateFilter(Admin.topup_text, Admin.address), F.text, ~F.text.startswith("/"))
async def settings_save(m: Message, state: FSMContext):
    key = "topup_text" if await state.get_state() == Admin.topup_text.state else "address"
    db.set(key, m.text.strip()[:1500])
    await state.clear()
    await m.answer("✅ Պահպանվեց։", reply_markup=PANEL)


# ---------- գործարկում ----------
async def health_server():
    """Render-ի web service-ը պահանջում է բաց պորտ։"""
    app = web.Application()
    app.router.add_get("/", lambda _: web.Response(text="ok"))
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "10000"))).start()


async def main():
    logging.basicConfig(level=logging.INFO)
    bot = Bot(TOKEN)
    dp = Dispatcher()
    # /cancel-ը և /start-ը router-ում են, ադմինի state handler-ները "/" տեքստ չեն ընդունում
    dp.include_routers(admin, router)
    await health_server()
    await bot.delete_webhook()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
