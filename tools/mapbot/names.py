from .regions import LANGS

_EXTRA = {
    "XK": {"tr": "Kosova", "en": "Kosovo", "de": "Kosovo", "ru": "Косово", "ar": "كوسوفو"},
}
_PART = {"tr": "Bölüm", "en": "Part", "de": "Teil", "ru": "Часть", "ar": "جزء"}


def country_names(cc):
    if cc in _EXTRA:
        return dict(_EXTRA[cc])
    out = {}
    try:
        from babel import Locale
    except Exception:  # babel yoksa kodla devam
        return {lang: cc for lang in LANGS}
    for lang in LANGS:
        try:
            out[lang] = Locale.parse(lang).territories.get(cc) or cc
        except Exception:
            out[lang] = cc
    return out


def part_label(lang, i, n):
    return f"{_PART.get(lang, 'Part')} {i}/{n}"


def compose(cname, pname_by_lang, fallback_en):
    """'Ülke – Parça' adı; parça adı yoksa İngilizce kullanılır."""
    return {lang: f"{cname[lang]} – {pname_by_lang.get(lang) or fallback_en}" for lang in LANGS}
