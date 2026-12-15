import asyncio
import aiohttp
import aiofiles


def file_form(content: bytes, filename: str) -> aiohttp.FormData:
    """Multipart z nazwą pliku przekazaną dosłownie.

    Domyślne quote_fields=True koduje nazwę procentowo, a Bambuddy zapisuje ją bez
    dekodowania: „[Discord] 2_stanowisko” trafiało jako „%5BDiscord%5D%202_stanowisko”.
    """
    data = aiohttp.FormData(quote_fields=False)
    data.add_field("file", content, filename=filename, content_type="application/octet-stream")
    return data


class BambuddyClient:
    """Thin async wrapper around the Bambuddy REST API."""

    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "X-API-Key": api_key,
            "Accept": "application/json",
        }
        self._folder_lock = asyncio.Lock()

    def _url(self, path: str) -> str:
        return f"{self.base_url}/api/v1{path}"

    async def get_me(self) -> dict:
        """Właściciel klucza i uprawnienia, z których klucz faktycznie może korzystać."""
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(self._url("/auth/me")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_printers(self) -> list[dict]:
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(self._url("/printers/")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_printer_status(self, printer_id: str) -> dict:
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(self._url(f"/printers/{printer_id}/status")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def list_folders(self) -> list[dict]:
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(self._url("/library/folders/")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_current_print_user(self, printer_id: str) -> dict:
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=5)) as session:
            async with session.get(self._url(f"/printers/{printer_id}/current-print-user")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def create_folder(self, name: str) -> dict:
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(self._url("/library/folders/"), json={"name": name}) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_or_create_folder(self, name: str) -> str:
        """Find one root folder, without creating duplicates for concurrent uploads."""
        async with self._folder_lock:
            folders = await self.list_folders()
            matches = [f for f in folders if f.get("name", "").casefold() == name.casefold()
                       and f.get("parent_id") is None]
            if len(matches) > 1:
                raise ValueError("Multiple matching root upload folders")
            folder = matches[0] if matches else await self.create_folder(name)
            folder_id = folder.get("id") or folder.get("folder_id")
            if folder_id is None:
                raise ValueError("Upload folder response missing ID")
            return str(folder_id)

    async def upload_file(self, file_path: str, filename: str, folder_id: str | None = None) -> dict:
        url = self._url("/library/files")
        if folder_id:
            url += f"?folder_id={folder_id}"
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=180)) as session:
            async with aiofiles.open(file_path, "rb") as f:
                data = file_form(await f.read(), filename)
                async with session.post(url, data=data) as resp:
                    resp.raise_for_status()
                    return await resp.json()

    async def get_ams_filaments(self, printer_id: str) -> list[dict]:
        """Return a flat list of AMS slot dicts for the printer.

        Each dict has at minimum: 'id', 'type' (material name), 'color'.
        See _flatten_ams() below if Bambuddy's response structure differs.
        """
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(self._url(f"/printers/{printer_id}/status")) as resp:
                resp.raise_for_status()
                data = await resp.json()
        return _flatten_ams(data)

    async def get_file_filaments(self, file_id: str) -> list[dict]:
        """Return the filament requirements for an uploaded file.

        Each dict has at minimum: 'index' (0-based int), 'type' (material name), 'color'.
        See _flatten_filaments() below if Bambuddy's response structure differs.
        """
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(self._url(f"/library/files/{file_id}/filament-requirements")) as resp:
                resp.raise_for_status()
                data = await resp.json()
        return _flatten_filaments(data)

    async def add_to_queue(self, printer_id: str, file_id: str, filename: str,
                           ams_mapping: list[int] | None = None) -> dict:
        payload: dict = {
            "printer_id": printer_id,
            "library_file_id": file_id,
            # Match the UI's Queue mode: append, not ASAP priority insertion.
            "insert_at_top": False,
            "scheduled_time": None,
            "manual_start": False,
        }
        if ams_mapping is not None:
            payload["ams_mapping"] = ams_mapping
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=30)) as session:
            async with session.post(self._url("/queue/"), json=payload) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_queue(self, printer_id: str | None = None, status: str | None = "pending") -> list[dict]:
        url = self._url("/queue/")
        if printer_id:
            url += f"?printer_id={printer_id}"
        if status:
            url += ("&" if "?" in url else "?") + f"status={status}"
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(url) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def cancel_queue_item(self, item_id: str) -> None:
        """Remove a job from the print queue by its queue item ID."""
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(self._url(f"/queue/{item_id}/cancel")) as resp:
                resp.raise_for_status()

    async def get_queue_item(self, item_id: str) -> dict:
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.get(self._url(f"/queue/{item_id}")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def clear_plate(self, printer_id: str) -> dict:
        """Send the clear-plate command to a printer."""
        async with aiohttp.ClientSession(headers=self.headers, timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.post(self._url(f"/printers/{printer_id}/clear-plate")) as resp:
                resp.raise_for_status()
                return await resp.json()


# ── AMS response normalisers ──────────────────────────────────────────────────
# Bambuddy may return AMS data nested or flat. Adjust these two functions if the
# actual response structure differs from what's assumed here.

def _flatten_ams(data) -> list[dict]:
    """Normalise the /printers/{id}/ams response into a flat list of slot dicts.

    Handles both a plain list of slots and a nested {"ams": [{..., "tray": [...]}]}
    structure. Each output dict has 'slot_idx' (int), 'type', 'color'.
    slot_idx is a zero-based running index across all AMS units and is the integer
    Bambuddy expects in the ams_mapping list.
    """
    if isinstance(data, list):
        # Already flat — ensure slot_idx exists
        for i, s in enumerate(data):
            s.setdefault("slot_idx", i)
        return data

    slots: list[dict] = []
    idx = 0

    for ams_unit in data.get("ams", [data] if "tray" in data else []):
        for slot in ams_unit.get("tray", []):
            slots.append({
                "slot_idx": idx,
                "type":  slot.get("type") or slot.get("tray_type") or slot.get("material") or "",
                "color": slot.get("color") or slot.get("tray_color") or "",
            })
            idx += 1

    return slots


def _flatten_filaments(data) -> list[dict]:
    """Normalise a file-detail response into a list of required-filament dicts.

    Each output dict has 'index' (int), 'type' (str), 'color' (str).
    """
    # data might be {"filaments": [...]} or {"file": {"filaments": [...]}} or a list
    if isinstance(data, list):
        raw = data
    else:
        raw = (
            data.get("filaments")
            or data.get("file", {}).get("filaments")
            or []
        )

    result = []
    for i, f in enumerate(raw):
        result.append({
            "index": f.get("index", f.get("id", i)),
            "type":  f.get("type") or f.get("filament_type") or f.get("material") or "",
            "color": f.get("color") or f.get("color_hex") or "",
        })
    return result
