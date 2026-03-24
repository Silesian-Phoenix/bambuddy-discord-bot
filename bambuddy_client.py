import aiohttp
import aiofiles


class BambuddyClient:
    """Thin async wrapper around the Bambuddy REST API."""

    def __init__(self, base_url: str, api_key: str):
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "X-API-Key": api_key,
            "Accept": "application/json",
        }

    def _url(self, path: str) -> str:
        return f"{self.base_url}/api/v1{path}"

    async def get_printers(self) -> list[dict]:
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(self._url("/printers/")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_printer_status(self, printer_id: str) -> dict:
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(self._url(f"/printers/{printer_id}/status")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def list_folders(self) -> list[dict]:
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(self._url("/library/folders/")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def create_folder(self, name: str) -> dict:
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(self._url("/library/folders/"), json={"name": name}) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def get_or_create_folder(self, name: str) -> str:
        """Return the folder ID for *name*, creating it if it doesn't exist."""
        folders = await self.list_folders()
        for folder in folders:
            if folder.get("name", "").lower() == name.lower():
                return str(folder.get("id") or folder.get("folder_id"))
        created = await self.create_folder(name)
        return str(created.get("id") or created.get("folder_id"))

    async def upload_file(self, file_path: str, filename: str, folder_id: str | None = None) -> dict:
        url = self._url("/library/files")
        if folder_id:
            url += f"?folder_id={folder_id}"
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with aiofiles.open(file_path, "rb") as f:
                data = aiohttp.FormData()
                data.add_field(
                    "file",
                    await f.read(),
                    filename=filename,
                    content_type="application/octet-stream",
                )
                async with session.post(url, data=data) as resp:
                    resp.raise_for_status()
                    return await resp.json()

    async def clear_plate(self, printer_id: str) -> dict:
        """Send the clear-plate command to a printer."""
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(self._url(f"/printers/{printer_id}/clear-plate")) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def add_to_queue(self, printer_id: str, file_id: str, filename: str) -> dict:
        payload = {
            "printer_id": printer_id,
            "library_file_id": file_id,
            #"filename": filename,
        }
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(self._url("/queue/"), json=payload) as resp:
                resp.raise_for_status()
                return await resp.json()

    async def cancel_queue_item(self, item_id: str) -> None:
        """Remove a job from the print queue by its queue item ID."""
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.post(self._url(f"/queue/{item_id}/cancel")) as resp:
                resp.raise_for_status()

    async def get_queue(self, printer_id: str | None = None) -> list[dict]:
        url = self._url("/queue/")
        if printer_id:
            url += f"?printer_id={printer_id}"
            url += f"&status=pending"
        async with aiohttp.ClientSession(headers=self.headers) as session:
            async with session.get(url) as resp:
                resp.raise_for_status()
                return await resp.json()
