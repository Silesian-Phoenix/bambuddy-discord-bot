"""Wymuszony schemat nazw plików z Discorda: {Model}_{NazwaPliku}_{Tworzywo}.

Bot normalizuje nazwę, sprawdza ją z wybraną drukarką i z filamentem zapisanym
w pliku .gcode.3mf, a do nazwy w Bambuddy dokleja nick autora z Discorda:
{MODEL}_{NazwaPliku}_{TWORZYWO}_{Nick}.gcode.3mf
"""
from __future__ import annotations

import json
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass

SUFFIX = ".gcode.3mf"
MODELS = ("H2S", "P1S", "A1", "X1C")
MATERIALS = ("PLA", "PETG", "ABS", "ASA", "TPU", "PLACF", "PETGCF")
NAME_LIMIT = 40
NICK_LIMIT = 30
PATTERN = "{MODEL}_{NazwaPliku}_{TWORZYWO}.gcode.3mf"
EXAMPLE = "P1S_UchwytKameryV2_PETG.gcode.3mf"

# Litery, których NFKD nie rozkłada na literę bazową i znak diakrytyczny.
_TRANSLIT = str.maketrans({"ł": "l", "Ł": "L", "ß": "ss", "æ": "ae", "Æ": "AE",
                           "ø": "o", "Ø": "O", "đ": "d", "Đ": "D"})
_WORD_SPLIT = re.compile(r"[\s_\-.]+")


class FilenameError(ValueError):
    """Powód odrzucenia, gotowy do pokazania zgłaszającemu."""


@dataclass(frozen=True)
class ParsedName:
    model: str
    name: str
    material: str

    def library_name(self, nick: str) -> str:
        return f"{self.model}_{self.name}_{self.material}_{nick}{SUFFIX}"


def ascii_text(text: str) -> str:
    """Polskie i inne znaki diakrytyczne → łacińskie, reszta spoza ASCII wypada."""
    text = unicodedata.normalize("NFKD", str(text).translate(_TRANSLIT))
    return "".join(c for c in text if not unicodedata.combining(c)).encode("ascii", "ignore").decode()


def pascal(text: str) -> str:
    """'uchwyt kamery_v2' → 'UchwytKameryV2'. Tylko pierwsza litera słowa duża."""
    words = []
    for raw in _WORD_SPLIT.split(ascii_text(text)):
        word = re.sub(r"[^A-Za-z0-9]", "", raw)
        if word:
            words.append(word[0].upper() + word[1:].lower())
    return "".join(words)


def material_code(text: str) -> str:
    """'PLA-CF' / 'pla cf' → 'PLACF'."""
    return re.sub(r"[^A-Z0-9]", "", ascii_text(text).upper())


def model_code(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", ascii_text(text).upper())


def _hint() -> str:
    return (f"Wzór: `{PATTERN}`, np. `{EXAMPLE}`. "
            f"Modele: {', '.join(MODELS)}. Tworzywa: {', '.join(MATERIALS)}.")


def parse(filename: str) -> ParsedName:
    base = str(filename).replace("\\", "/").rsplit("/", 1)[-1]
    if not base.lower().endswith(SUFFIX):
        raise FilenameError(f"Plik musi mieć rozszerzenie `{SUFFIX}`. {_hint()}")
    parts = base[:-len(SUFFIX)].split("_")
    if len(parts) < 3:
        raise FilenameError(f"Nazwa nie pasuje do schematu. {_hint()}")
    model = model_code(parts[0])
    if model not in MODELS:
        raise FilenameError(f"Nieznany model drukarki `{parts[0]}`. {_hint()}")
    material = material_code(parts[-1])
    if material not in MATERIALS:
        raise FilenameError(f"Nieznane tworzywo `{parts[-1]}`. {_hint()}")
    name = pascal("_".join(parts[1:-1]))
    if not name:
        raise FilenameError(f"Brakuje nazwy pliku między modelem a tworzywem. {_hint()}")
    if len(name) > NAME_LIMIT:
        raise FilenameError(
            f"Nazwa pliku `{name}` ma {len(name)} znaków, limit to {NAME_LIMIT}. Skróć ją. {_hint()}")
    return ParsedName(model, name, material)


def check_printer(parsed: ParsedName, printer: dict) -> None:
    model = model_code(printer.get("model") or "")
    if model != parsed.model:
        label = printer.get("name") or f"#{printer.get('id')}"
        raise FilenameError(
            f"Plik jest przygotowany dla **{parsed.model}**, a wybrano drukarkę "
            f"**{label}** ({model or 'nieznany model'}). Wybierz drukarkę {parsed.model} "
            f"albo pociąć plik pod {model or 'wybraną drukarkę'}.")


def file_materials(path: str) -> list[str]:
    """Typy filamentów użytych w pociętym pliku (slice_info), awaryjnie z project_settings."""
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        if "Metadata/slice_info.config" in names:
            root = ET.fromstring(archive.read("Metadata/slice_info.config"))
            types = [f.get("type", "") for f in root.iter("filament") if f.get("type")]
            if types:
                return types
        if "Metadata/project_settings.config" in names:
            data = json.loads(archive.read("Metadata/project_settings.config"))
            types = data.get("filament_type") or []
            if isinstance(types, str):
                types = [types]
            return [str(t) for t in types if t]
    return []


def check_file(parsed: ParsedName, path: str) -> None:
    try:
        found = file_materials(path)
    except (zipfile.BadZipFile, ET.ParseError, ValueError, KeyError, OSError):
        raise FilenameError("Nie udało się odczytać pliku `.gcode.3mf`. Wyeksportuj go ponownie ze slicera.")
    codes = sorted({material_code(t) for t in found})
    if not codes:
        raise FilenameError("W pliku nie ma informacji o filamencie. Wyeksportuj pocięty plik ponownie ze slicera.")
    if len(codes) > 1:
        raise FilenameError(
            f"Plik używa kilku tworzyw ({', '.join(codes)}). Na razie drukujemy jednym tworzywem naraz.")
    if codes[0] != parsed.material:
        raise FilenameError(
            f"Nazwa mówi **{parsed.material}**, a plik jest pocięty pod **{codes[0]}**. "
            "Popraw nazwę albo profil filamentu w slicerze.")


def nick(display_name: str, username: str = "") -> str:
    """Nick z Discorda bez spacji, emoji i polskich znaków; awaryjnie nazwa użytkownika."""
    for candidate in (display_name, username):
        value = pascal(candidate or "")[:NICK_LIMIT]
        if value:
            return value
    return "Discord"


def validate(filename: str, printer: dict, path: str, display_name: str, username: str = "") -> str:
    """Zwraca nazwę dla biblioteki Bambuddy albo rzuca FilenameError z powodem."""
    parsed = parse(filename)
    check_printer(parsed, printer)
    check_file(parsed, path)
    return parsed.library_name(nick(display_name, username))
