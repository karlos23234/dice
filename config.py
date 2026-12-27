import os

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.getenv("ADMIN_ID", "9026863337"))
ADMIN_PIN = os.environ["ADMIN_PIN"]

DASH_ADDRESS = os.getenv(
    "DASH_ADDRESS",
    "XrNmF7NxwcaBjnJYEMWvm6tQM57TPNGDet",
).strip()

DASH_CONFIRMATIONS = int(os.getenv("DASH_CONFIRMATIONS", "1"))

DATABASE = (
    os.getenv("DATABASE")
    or os.getenv("DB_PATH")
    or "shop_new.db"
)

# Ensure the database directory exists (for example, Render's /var/data mount).
_db_dir = os.path.dirname(os.path.abspath(DATABASE))
os.makedirs(_db_dir, exist_ok=True)

# Optional legacy NOWPayments fields (kept only if still needed elsewhere).
NOWPAYMENTS_API_KEY = os.getenv("NOWPAYMENTS_API_KEY", "")
NOWPAYMENTS_IPN_SECRET = os.getenv("NOWPAYMENTS_IPN_SECRET", "")
BASE_URL = os.getenv("BASE_URL", "").rstrip("/")

CITIES = [
    "Երևան",
    "Էջմիածին",
    "Աբովյան",
    "Մասիս",
    "Շենգավիթ",
]

AREAS = {
    "📍Երևան": [
        "🔥Շենգավիթ",
        "🔥Կենտրոն",
        "🔥Կվարտալ",
        "🔥Մալաթիա",
        "🔥Մասիվ",
        "🔥Զեյթուն",
    ],
    "📍Մարզեր": [
        "🔥Էջմիածին",
        "🔥Աբովյան",
        "🔥Մասիս",
    ],
}
