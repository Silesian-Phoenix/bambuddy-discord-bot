import os
from dotenv import load_dotenv

load_dotenv()

DISCORD_TOKEN    = os.getenv("DISCORD_TOKEN", "")
FORUM_CHANNEL_ID = int(os.getenv("FORUM_CHANNEL_ID", "0"))

BAMBUDDY_URL     = os.getenv("BAMBUDDY_URL", "http://localhost:8080")
BAMBUDDY_API_KEY = os.getenv("BAMBUDDY_API_KEY", "")
PRINTER_ID       = os.getenv("PRINTER_ID", "")

# Shared inbox in the root of the Bambuddy library, independent of Discord threads.
UPLOAD_FOLDER_NAME = "Discord"

ALLOWED_ROLE_IDS_RAW = os.getenv("ALLOWED_ROLE_IDS", "")
ALLOWED_ROLE_IDS: set[int] = (
    {int(r.strip()) for r in ALLOWED_ROLE_IDS_RAW.split(",") if r.strip()}
    if ALLOWED_ROLE_IDS_RAW else set()
)

# Comma-separated Discord user IDs that can queue prints without approval
SUPERUSER_IDS_RAW = os.getenv("SUPERUSER_IDS", "")
SUPERUSER_IDS: set[int] = (
    {int(u.strip()) for u in SUPERUSER_IDS_RAW.split(",") if u.strip()}
    if SUPERUSER_IDS_RAW else set()
)

# Single Discord user ID that reacts ✅/❌ to approve or deny pending requests
APPROVER_ID = int(os.getenv("APPROVER_ID", "0"))

APPROVER_ROLE_IDS = [
    int(x.strip())
    for x in os.getenv("APPROVER_ROLE_IDS", "").split(",")
    if x.strip()
]

MAX_FILE_SIZE_MB      = float(os.getenv("MAX_FILE_SIZE_MB", "250"))
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "30"))
