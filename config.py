import os
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN    = os.getenv("DISCORD_TOKEN", "")
FORUM_CHANNEL_ID = int(os.getenv("FORUM_CHANNEL_ID", "0"))

BAMBUDDY_URL     = os.getenv("BAMBUDDY_URL", "http://localhost:8080")
BAMBUDDY_API_KEY = os.getenv("BAMBUDDY_API_KEY", "")
PRINTER_ID       = os.getenv("PRINTER_ID", "")

ALLOWED_ROLE_IDS_RAW = os.getenv("ALLOWED_ROLE_IDS", "")
ALLOWED_ROLE_IDS: set[int] = (
    {int(r.strip()) for r in ALLOWED_ROLE_IDS_RAW.split(",") if r.strip()}
    if ALLOWED_ROLE_IDS_RAW else set()
)

MAX_FILE_SIZE_MB      = float(os.getenv("MAX_FILE_SIZE_MB", "250"))
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "30"))
