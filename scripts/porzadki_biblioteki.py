"""Jednorazowe porządki w bibliotece Bambuddy po plikach z Discorda.

Uruchamiać na serwerze, w katalogu bota (korzysta z .env, jobs.json, approvals.json
i user_mappings.json):

    venv/bin/python scripts/porzadki_biblioteki.py            # tylko plan, nic nie zmienia
    venv/bin/python scripts/porzadki_biblioteki.py --wykonaj  # wykonuje plan

Co robi:
- nazwy zakodowane procentowo (`%5BDiscord%5D%20…`) dekoduje i usuwa prefiks `[Discord] `;
- pliki wysłane przez bota (znane z jobs.json / approvals.json) przenosi do katalogu
  autora w katalogu głównym (`mnowak`), tworząc go w razie potrzeby;
- plików, których autora nie da się ustalić, nie przenosi (tylko poprawia nazwę);
- nigdy nie usuwa plików; przy kolizji nazwy dokleja ` (2)`, ` (3)`…

Klucz z BAMBUDDY_API_KEY musi mieć prawo edycji wszystkich plików biblioteki
(`library:update_all`). Inaczej użyj klucza administratora: BAMBUDDY_API_KEY=… przed poleceniem.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import approval_registry  # noqa: E402
import config  # noqa: E402
import job_registry  # noqa: E402
import user_mapping  # noqa: E402

PREFIX = "[Discord] "
_ENCODED = re.compile(r"%[0-9A-Fa-f]{2}")


def clean_name(name: str) -> str:
    """'%5BDiscord%5D%202_stanowisko.gcode.3mf' → '2_stanowisko.gcode.3mf'."""
    value = name
    for _ in range(3):  # podwójne kodowanie też się zdarza
        if not _ENCODED.search(value):
            break
        value = urllib.parse.unquote(value)
    if value.startswith(PREFIX):
        value = value[len(PREFIX):]
    return value.strip() or name


def unique_name(name: str, taken: set[str]) -> str:
    if name.casefold() not in taken:
        return name
    stem, dot, ext = name.partition(".")
    n = 2
    while True:
        candidate = f"{stem} ({n}){dot}{ext}"
        if candidate.casefold() not in taken:
            return candidate
        n += 1


def authors_by_file(records) -> dict[str, int]:
    """file_id → Discord user_id z rejestrów bota."""
    result = {}
    for record in records:
        fid, uid = record.get("file_id"), record.get("user_id")
        if fid is not None and uid is not None:
            result[str(fid)] = int(uid)
    return result


def plan(files, folders, authors, login_for):
    """Lista zmian: dict(id, old, new, from_folder, to_folder). Czysta funkcja, bez sieci."""
    names = {f["id"]: f.get("name", "") for f in folders}
    roots = {f.get("name", "").casefold(): f["id"] for f in folders if f.get("parent_id") is None}
    taken: dict[object, set[str]] = {}
    for f in files:
        taken.setdefault(f.get("folder_id"), set()).add(f["filename"].casefold())
    changes = []
    for f in files:
        old, folder = f["filename"], f.get("folder_id")
        login = None
        uid = authors.get(str(f["id"]))
        if uid is not None:
            login = login_for(uid)
        target = login if login and names.get(folder, "").casefold() != login.casefold() else None
        new = clean_name(old)
        if new == old and target is None:
            continue
        taken.setdefault(folder, set()).discard(old.casefold())  # plik opuszcza starą nazwę/katalog
        key = roots.get(target.casefold(), ("nowy", target.casefold())) if target else folder
        bucket = taken.setdefault(key, set())
        new = unique_name(new, bucket)
        bucket.add(new.casefold())
        changes.append(dict(id=f["id"], old=old, new=new, from_folder=names.get(folder, "/"),
                            to_folder=target))
    return changes


class Api:
    def __init__(self, base_url, key):
        self.base = base_url.rstrip("/") + "/api/v1"
        self.headers = {"X-API-Key": key, "Accept": "application/json"}

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        headers = dict(self.headers, **({"Content-Type": "application/json"} if data else {}))
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        with urllib.request.urlopen(request, timeout=30) as resp:
            return json.loads(resp.read() or b"null")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wykonaj", action="store_true", help="wykonaj zmiany (domyślnie tylko plan)")
    args = parser.parse_args(argv)
    os.chdir(ROOT)
    api = Api(os.environ.get("BAMBUDDY_URL", config.BAMBUDDY_URL),
              os.environ.get("BAMBUDDY_API_KEY", config.BAMBUDDY_API_KEY))
    job_registry.load(); approval_registry.load()
    authors = authors_by_file(list(job_registry.all_jobs().values()) +
                              list(approval_registry.all_requests().values()))
    folders = api.call("GET", "/library/folders/")
    files = api.call("GET", "/library/files/?include_root=false&internal_only=true")
    changes = plan(files, folders, authors, user_mapping.username_for)
    print(f"Plików: {len(files)}, znanych autorów z rejestrów bota: {len(authors)}, zmian: {len(changes)}")
    for c in changes:
        where = f"  [{c['from_folder']} → {c['to_folder']}]" if c["to_folder"] else ""
        print(f"#{c['id']}: {c['old']}  →  {c['new']}{where}")
    if not args.wykonaj:
        print("\nTo był tylko plan. Uruchom z --wykonaj, aby wprowadzić zmiany.")
        return 0
    log_path = ROOT / f"porzadki_biblioteki_{time.strftime('%Y%m%d_%H%M%S')}.csv"
    root_ids = {f["name"].casefold(): f["id"] for f in folders if f.get("parent_id") is None}
    errors = 0
    with open(log_path, "w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "stara_nazwa", "nowa_nazwa", "z_katalogu", "do_katalogu", "wynik"])
        for c in changes:
            body = {"filename": c["new"]}
            try:
                if c["to_folder"]:
                    key = c["to_folder"].casefold()
                    if key not in root_ids:
                        root_ids[key] = api.call("POST", "/library/folders/", {"name": c["to_folder"]})["id"]
                    body["folder_id"] = root_ids[key]
                api.call("PUT", f"/library/files/{c['id']}", body)
                result = "ok"
            except (urllib.error.URLError, KeyError, ValueError) as exc:
                result = f"błąd: {exc}"
                errors += 1
            writer.writerow([c["id"], c["old"], c["new"], c["from_folder"], c["to_folder"] or "", result])
            print(f"#{c['id']}: {result}")
    print(f"\nGotowe, błędów: {errors}. Dziennik: {log_path.name}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
