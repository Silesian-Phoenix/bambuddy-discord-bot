"""Approximate Polish color names derived from AMS RGB, not vendor spool names."""
import colorsys
import re


def rgb_hex(value):
    text = str(value or "").strip().lstrip("#")
    if len(text) not in (6, 8) or any(c not in "0123456789abcdefABCDEF" for c in text):
        return None
    return text[:6].upper()  # AMS supplies RRGGBBAA; alpha is not a color name.


def color_name(value):
    code = rgb_hex(value)
    if code is None:
        return "nieznany kolor"
    rgb = tuple(int(code[i:i+2], 16) / 255 for i in (0, 2, 4))
    hue, saturation, brightness = colorsys.rgb_to_hsv(*rgb)
    if brightness <= 0.04:
        return "czarny"
    if brightness < 0.12:
        return "prawie czarny"
    if saturation < 0.12:
        if brightness < 0.35:
            return "ciemnoszary"
        if brightness < 0.70:
            return "szary"
        if brightness < 0.93:
            return "jasnoszary"
        return "biały"
    degrees = hue * 360
    if 15 <= degrees < 55 and brightness < 0.65:
        return "brązowy"
    if 20 <= degrees < 65 and saturation < 0.35:
        return "beżowy"
    if (degrees < 15 or degrees >= 340) and saturation < 0.55 and brightness > 0.7:
        return "różowy"
    if degrees < 15 or degrees >= 345:
        name = "czerwony"
    elif degrees < 45:
        name = "pomarańczowy"
    elif degrees < 70:
        name = "żółty"
    elif degrees < 165:
        name = "zielony"
    elif degrees < 195:
        name = "turkusowy"
    elif degrees < 255:
        name = "niebieski"
    elif degrees < 290:
        name = "fioletowy"
    else:
        name = "różowy"
    if brightness < 0.5:
        return "ciemno" + name
    if saturation < 0.4 and brightness > 0.75:
        return "jasno" + name
    return name


def color_description(value):
    code = rgb_hex(value)
    return f"{color_name(value)} (#{code})" if code else "nieznany kolor"


def humanize_ams_text(text):
    """Render old persisted cards without changing their decision or fingerprint."""
    pattern = r"^Slot (\d+): (.+?) #(\?|[0-9A-Fa-f]{6}) \(plik: #(\?|[0-9A-Fa-f]{6})\)$"
    def replace(match):
        slot, material, actual, required = match.groups()
        return f"Slot {slot}: {material} — {color_description(actual)}\nPlik: {color_description(required)}"
    return re.sub(pattern, replace, text, flags=re.MULTILINE)
