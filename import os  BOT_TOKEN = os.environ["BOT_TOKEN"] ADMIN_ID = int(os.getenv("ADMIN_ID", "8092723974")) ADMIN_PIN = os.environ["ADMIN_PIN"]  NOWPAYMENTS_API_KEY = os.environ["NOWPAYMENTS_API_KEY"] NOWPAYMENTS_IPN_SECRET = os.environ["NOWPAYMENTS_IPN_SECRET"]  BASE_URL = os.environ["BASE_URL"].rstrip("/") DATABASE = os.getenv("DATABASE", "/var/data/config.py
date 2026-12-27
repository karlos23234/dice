
import os

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.getenv("ADMIN_ID", "8092723974"))
ADMIN_PIN = os.environ["ADMIN_PIN"]

NOWPAYMENTS_API_KEY = os.environ["NOWPAYMENTS_API_KEY"]
NOWPAYMENTS_IPN_SECRET = os.environ["NOWPAYMENTS_IPN_SECRET"]

BASE_URL = os.environ["BASE_URL"].rstrip("/")
DATABASE = os.getenv("DATABASE", "/var/data/shop.db")

CITIES = [
    "Երևան", "Գյումրի", "Վանաձոր", "Աբովյան",
    "Հրազդան", "Չարենցավան", "Արմավիր",
    "Վաղարշապատ", "Արտաշատ", "Մասիս",
    "Աշտարակ", "Ապարան", "Գավառ", "Սևան",
    "Դիլիջան", "Իջևան", "Ալավերդի",
    "Ստեփանավան", "Կապան", "Գորիս",
    "Սիսիան", "Մեղրի", "Եղեգնաձոր",
    "Վայք", "Ջերմուկ"
]
