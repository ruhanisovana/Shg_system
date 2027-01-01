import unicodedata
import re

BENGALI_DIGITS = "০১২৩৪৫৬৭৮৯"

def contains_bengali(value):
    return any("\u0980" <= ch <= "\u09ff" for ch in (value or ""))

# Best-effort Roman Bengali phonetic fallback. Names are not translations.
# Explicit Bengali spellings supplied by users take precedence.
_VOWELS = {
    "a": ("আ", "া"), "aa": ("আ", "া"), "i": ("ই", "ি"),
    "ii": ("ঈ", "ী"), "ee": ("ঈ", "ী"), "u": ("উ", "ু"),
    "oo": ("ঊ", "ূ"), "e": ("এ", "ে"), "oi": ("ঐ", "ৈ"),
    "o": ("ও", "ো"), "ou": ("ঔ", "ৌ")
}
_CONSONANTS = {
    "ksh":"ক্ষ", "chh":"ছ", "sh":"শ", "kh":"খ", "gh":"ঘ",
    "ch":"চ", "jh":"ঝ", "th":"থ", "dh":"ধ", "ph":"ফ",
    "bh":"ভ", "ng":"ং", "ny":"ঞ", "rr":"ড়",
    "k":"ক", "g":"গ", "c":"ক", "j":"জ", "t":"ত",
    "d":"দ", "n":"ন", "p":"প", "f":"ফ", "b":"ব",
    "m":"ম", "y":"য়", "r":"র", "l":"ল", "s":"স",
    "h":"হ", "v":"ভ", "z":"জ", "w":"ও", "x":"ক্স", "q":"ক"
}
# Common spellings used by this group; other names use phonetic conversion.
_NAME_SPELLINGS = {
    "progoti": "প্রগতি",
    "anju manara begam": "আঞ্জু মানারা বেগাম",
    "sovana ruhani": "সোভানা রুহানি",
}

def transliterate_name(value):
    value = unicodedata.normalize("NFC", (value or "").strip())
    if not value:
        raise ValueError("নাম লিখুন।")
    if contains_bengali(value):
        return value
    if value.casefold() in _NAME_SPELLINGS:
        return _NAME_SPELLINGS[value.casefold()]
    # Prefer a working Avro implementation if installed.
    try:
        import avro
        converted = avro.parse(value.lower())
        if isinstance(converted, str) and contains_bengali(converted):
            return unicodedata.normalize("NFC", converted.strip())
    except Exception:
        pass
    result = []
    for word in re.findall(r"[A-Za-z]+|[^A-Za-z]+", value):
        if not word.isascii() or not word.isalpha():
            result.append(word)
            continue
        w = word.lower()
        if w in _NAME_SPELLINGS:
            result.append(_NAME_SPELLINGS[w])
            continue
        i = 0
        pending = False
        out = ""
        while i < len(w):
            token = next((w[i:i+n] for n in (3,2,1)
                          if w[i:i+n] in _VOWELS or w[i:i+n] in _CONSONANTS), None)
            if token is None:
                out += w[i]; i += 1; pending = False
                continue
            if token in _VOWELS:
                # A single 'o' after a consonant often represents the inherent vowel.
                independent, sign = _VOWELS[token]
                out += ("" if token == "o" else sign) if pending else independent
                pending = False
            else:
                if pending:
                    out += "্"
                out += _CONSONANTS[token]
                pending = token not in ("ng",)
            i += len(token)
        result.append(out)
    return unicodedata.normalize("NFC", "".join(result))

def display_name(value, saved=None):
    original = str(value or "").strip()
    saved = str(saved or "").strip()
    if saved and contains_bengali(saved) and not re.search(r"[A-Za-z]", saved):
        return saved
    return transliterate_name(original) if original else ""

def display_group(value, saved=None):
    original = str(value or "").strip()
    saved = str(saved or "").strip()
    if saved and contains_bengali(saved) and not re.search(r"[A-Za-z]", saved):
        return saved
    match = re.fullmatch(r"(.+?)\s+shgs?", original, flags=re.I)
    if match:
        return transliterate_name(match.group(1)) + " স্বনির্ভর গোষ্ঠী"
    return display_name(original)

def digits_to_ascii(value):
    return (value or "").translate(str.maketrans(BENGALI_DIGITS, "0123456789"))

def money_to_paise(value):
    from decimal import Decimal, InvalidOperation
    try:
        amount = Decimal(digits_to_ascii(str(value)).strip())
    except (InvalidOperation, ValueError):
        raise ValueError("সঠিক টাকার পরিমাণ লিখুন।")
    if amount <= 0 or amount > Decimal("100000000"):
        raise ValueError("টাকার পরিমাণ শূন্যের বেশি এবং যুক্তিসঙ্গত হতে হবে।")
    return int(amount * 100)
