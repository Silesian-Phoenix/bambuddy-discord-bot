import re
import aiohttp
import aiofiles
import discord
from pathlib import Path


def sanitize_folder_name(name: str) -> str:
    """Strip characters invalid in folder names and truncate to 100 chars."""
    name = re.sub(r'[\\/:*?"<>|]', "", name).strip()
    return name[:100] or "Untitled"


def format_queue_position(position: int) -> str:
    suffixes = {1: "st", 2: "nd", 3: "rd"}
    return f"{position}{suffixes.get(position % 10 if position % 100 not in (11, 12, 13) else 0, 'th')}"


def printer_state_emoji(state: str) -> str:
    return {
        "idle":     "🟢",
        "printing": "🟡",
        "paused":   "🟠",
        "error":    "🔴",
        "offline":  "⚫",
        "finish":   "✅",
    }.get((state or "").lower(), "⚪")


def is_gcode_3mf(attachment: discord.Attachment) -> bool:
    return attachment.filename.lower().endswith(".gcode.3mf")


def member_is_allowed(member: discord.Member, allowed_role_ids: set[int]) -> bool:
    if not allowed_role_ids:
        return True
    return bool(allowed_role_ids.intersection({r.id for r in member.roles}))


def is_superuser(member: discord.Member, superuser_ids: set[int]) -> bool:
    return member.id in superuser_ids


async def download_url(url: str, dest: str) -> None:
    """Stream-download any URL to a local path."""
    import config
    limit = int(config.MAX_FILE_SIZE_MB * 1024 * 1024)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180)) as session:
        async with session.get(url) as resp:
            resp.raise_for_status()
            if resp.content_length and resp.content_length > limit:
                raise ValueError("Attachment exceeds configured limit")
            received = 0
            async with aiofiles.open(dest, "wb") as f:
                async for chunk in resp.content.iter_chunked(1024 * 64):
                    received += len(chunk)
                    if received > limit:
                        raise ValueError("Attachment exceeds configured limit")
                    await f.write(chunk)


async def download_attachment(attachment: discord.Attachment, dest: str) -> None:
    await download_url(attachment.url, dest)


_COLOR_EMOJIS = [
    ("⚫", (30,  30,  30)),
    ("⚪", (220, 220, 220)),
    ("🔴", (220, 30,  30)),
    ("🟠", (230, 130, 20)),
    ("🟡", (220, 210, 30)),
    ("🟢", (30,  160, 50)),
    ("🔵", (30,  80,  210)),
    ("🟣", (130, 40,  160)),
    ("🟤", (140, 80,  40)),
]


def color_emoji(hex_color: str) -> str:
    """Return the Discord circle emoji closest to the given hex color."""
    c = hex_color.lstrip("#").upper()
    if len(c) == 8:
        c = c[:6]
    if len(c) != 6:
        return "🎨"
    try:
        rgb = (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))
    except ValueError:
        return "🎨"
    return min(_COLOR_EMOJIS, key=lambda e: sum((a - b) ** 2 for a, b in zip(rgb, e[1])))[0]


def _color_distance(a: str, b: str) -> float:
    """Euclidean RGB distance between two hex color strings. Returns inf if either is unparseable."""
    def parse(c: str):
        c = c.lstrip("#").upper()
        if len(c) == 8:  # strip alpha channel
            c = c[:6]
        if len(c) == 6:
            try:
                return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
            except ValueError:
                return None
        return None
    ra, rb = parse(a), parse(b)
    if ra is None or rb is None:
        return float("inf")
    return sum((x - y) ** 2 for x, y in zip(ra, rb)) ** 0.5


def build_ams_mapping(
    required: list[dict],
    slots: list[dict],
) -> tuple[list[int], list[dict], str | None]:
    """Match required filaments to AMS slots by material type, picking the closest color.

    Returns (mapping, slot_info, None) on success, or ([], [], error_message) if any
    required material type is not present in the AMS at all.

    mapping    — list[int] of slot_idx values, one per filament (sorted by filament index)
    slot_info  — list of dicts with keys: filament_index, required_type, required_color,
                 actual_type, actual_color
    """
    # Group slots by normalised material type
    slots_by_type: dict[str, list[dict]] = {}
    for slot in slots:
        mat = (slot.get("type") or "").strip().lower()
        if mat:
            slots_by_type.setdefault(mat, []).append(slot)

    mapping: list[int] = []
    slot_info: list[dict] = []
    missing: list[str] = []

    for filament in sorted(required, key=lambda f: f["index"]):
        mat = (filament.get("type") or "").strip().lower()
        if not mat:
            continue
        if mat not in slots_by_type:
            missing.append(filament.get("type") or mat)
            continue

        req_color = filament.get("color") or ""
        best = min(slots_by_type[mat], key=lambda s: _color_distance(req_color, s.get("color") or ""))

        mapping.append(int(best["slot_idx"]))
        slot_info.append({
            "filament_index": filament["index"],
            "required_type":  filament.get("type") or "",
            "required_color": req_color,
            "actual_type":    best.get("type") or "",
            "actual_color":   best.get("color") or "",
        })

    if missing:
        missing_str = ", ".join(f"`{m}`" for m in missing)
        return [], [], f"Required material(s) not loaded in AMS: {missing_str}"

    return mapping, slot_info, None
