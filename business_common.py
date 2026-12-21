"""Shared contract of the business-search layer (stdlib only, no HTTP of its own beyond the base class).

Ordo's business tools are SEARCH / RESEARCH tools: they return normalized company records with
provenance (``source``, ``source_url``).  They are not a database and never write to a CRM - the
caller stores the result wherever it wants.  The only thing kept on disk is a TTL response cache
(``business_api.py``), there to be polite to the sources.

This module is imported by every business module and holds what they must agree on:

* ``record()``           - the ONE normalized company record every source adapter returns
* ``norm_*`` / ``identity_keys()`` - phone / domain / social / name+city normalization and the
  identity keys the merger uses (strongest first: id code, phone, domain, social, name+city)
* ``CATEGORIES`` / ``CITIES`` - the canonical category and city vocabularies (ka / en / ru synonyms)
* ``BusinessSource``     - base class of a source adapter (pacing, honest User-Agent, structured errors)

Personal-data rules (hard):
* an 11-digit number is a natural person's personal number: ``record()`` never returns it
  (``id_code`` stays "" and ``id_code_withheld`` is set);
* only BUSINESS contacts published by the business itself or by a register / directory entry of
  that business are returned; home addresses and private persons' data are not collected;
* a director / contact person is returned only as the source publishes it, with the source named.
"""

import html as _html_lib
import json
import re
import threading
import time
import urllib.error
import unicodedata
import urllib.parse
import urllib.request
from typing import Optional

from sao_api import _StrictBase

UA = "OrdoMCP/0.5 (+https://github.com/sitechfromgeorgia/ordo-mcp)"

WARNING = {
    "ka": ("ყურადღება: მონაცემები აღებულია საჯარო ბიზნეს-კატალოგებიდან და რეესტრებიდან და საცნობაროა: "
           "შეიძლება მოძველებული ან არასრული იყოს. თითო ჩანაწერს ახლავს წყარო (source, source_url) — "
           "მიუთითეთ იგი. ცარიელი პასუხი არ ნიშნავს, რომ ასეთი ბიზნესი არ არსებობს; missing_sources-ში "
           "ჩამოთვლილი წყაროები არ შემოწმებულა. კონტაქტები ბიზნეს-კონტაქტებია (თავად ბიზნესის ან "
           "რეესტრის გამოქვეყნებული); მათი გამოყენებისას დაიცავით პერსონალურ მონაცემთა და პირდაპირი "
           "მარკეტინგის წესები."),
    "en": ("WARNING: data come from public business directories and registers and are reference "
           "information: they may be outdated or incomplete. Every record names its source (source, "
           "source_url) - cite it. An empty result is not proof that no such business exists, and the "
           "sources listed in missing_sources were NOT checked. Contacts are business contacts published "
           "by the business itself or by a register; follow the personal-data and direct-marketing rules "
           "that apply to you before using them."),
    "agent_instruction": ("Relay this warning. Cite source_url for every fact. Tell the user which sources "
                          "were not checked (missing_sources / partial). Records merged from several "
                          "sources say on which identity key they were merged (merged_on); a name+city "
                          "merge is weaker than an ID-code, phone or domain merge - say so when it "
                          "matters. Never present a directory listing as an official registry extract."),
}

ERROR_CODES = ("bad_input", "not_found", "blocked", "rate_limited", "captcha_required",
               "http_error", "network_error", "layout_changed")

# ── canonical vocabularies ──────────────────────────────────────
# slug -> synonyms (lower-case; matched as whole words / prefixes by resolve_category) + NACE prefixes
CATEGORIES = {
    "hotel": {"ka": ["სასტუმრო", "სასტუმროები", "ჰოტელი", "ჰოსტელი", "საოჯახო სასტუმრო"],
              "en": ["hotel", "hotels", "hostel", "guesthouse", "guest house", "accommodation"],
              "ru": ["отель", "отели", "гостиница", "гостиницы", "хостел"], "nace": ["55.1", "55.2"]},
    "restaurant": {"ka": ["რესტორანი", "რესტორნები", "სასადილო"], "en": ["restaurant", "restaurants", "dining"],
                   "ru": ["ресторан", "рестораны"], "nace": ["56.1"]},
    "cafe_bar": {"ka": ["კაფე", "ბარი", "კაფე-ბარი", "ყავის სახლი", "პაბი"], "en": ["cafe", "café", "bar", "pub", "coffee"],
                 "ru": ["кафе", "бар", "кофейня"], "nace": ["56.3"]},
    "travel_agency": {"ka": ["ტურისტული კომპანია", "ტურისტული სააგენტო", "ტუროპერატორი", "ტურიზმი"],
                      "en": ["travel agency", "tour operator", "travel", "tourism"],
                      "ru": ["турагентство", "туроператор", "туризм"], "nace": ["79"]},
    "clinic": {"ka": ["კლინიკა", "კლინიკები", "სამედიცინო ცენტრი", "ჰოსპიტალი", "საავადმყოფო"],
               "en": ["clinic", "medical center", "hospital", "medical"],
               "ru": ["клиника", "больница", "медицинский центр"], "nace": ["86.1", "86.2"]},
    "dental": {"ka": ["სტომატოლოგია", "სტომატოლოგიური კლინიკა", "სტომატოლოგიური", "დენტალური"],
               "en": ["dental clinic", "dental practice", "dental care", "dental", "dentist", "dentistry"],
               "ru": ["стоматологическая клиника", "стоматологический кабинет", "стоматология", "стоматолог"],
               "nace": ["86.23"]},
    "pharmacy": {"ka": ["აფთიაქი", "აფთიაქები", "ფარმაცია"], "en": ["pharmacy", "drugstore"],
                 "ru": ["аптека", "аптеки"], "nace": ["47.73"]},
    "beauty": {"ka": ["სილამაზის სალონი", "სალონი", "ესთეტიკური ცენტრი", "სპა", "ბარბერშოპი"],
               "en": ["beauty salon", "beauty", "spa", "barbershop", "hair salon"],
               "ru": ["салон красоты", "спа", "барбершоп"], "nace": ["96.02", "96.04"]},
    "fitness": {"ka": ["ფიტნესი", "ფიტნეს კლუბი", "სპორტული დარბაზი"], "en": ["fitness", "gym", "sports club"],
                "ru": ["фитнес", "спортзал"], "nace": ["93.1"]},
    "construction": {"ka": ["სამშენებლო კომპანია", "მშენებლობა", "სამშენებლო"], "en": ["construction", "builder", "contractor"],
                     "ru": ["строительство", "строительная компания"], "nace": ["41", "42", "43"]},
    "real_estate": {"ka": ["უძრავი ქონება", "დეველოპერი", "დეველოპერული კომპანია", "უძრავი ქონების სააგენტო"],
                    "en": ["real estate", "developer", "property", "realty"],
                    "ru": ["недвижимость", "девелопер", "застройщик"], "nace": ["68"]},
    "building_materials": {"ka": ["სამშენებლო მასალები", "სარემონტო მასალები"], "en": ["building materials", "hardware store"],
                           "ru": ["стройматериалы"], "nace": ["46.73", "47.52"]},
    "auto_service": {"ka": ["ავტოსერვისი", "ავტოსახელოსნო", "ავტონაწილები", "ავტოსალონი"],
                     "en": ["auto service", "car service", "car repair", "auto parts", "car dealer"],
                     "ru": ["автосервис", "автозапчасти", "автосалон"], "nace": ["45"]},
    "car_rental": {"ka": ["ავტომობილის გაქირავება", "მანქანის გაქირავება", "რენტ ქარი"], "en": ["car rental", "rent a car"],
                   "ru": ["прокат авто", "аренда авто"], "nace": ["77.1"]},
    "logistics": {"ka": ["ლოჯისტიკა", "გადაზიდვები", "ტვირთის გადაზიდვა", "საკურიერო"],
                  "en": ["logistics", "freight", "cargo", "shipping", "courier"],
                  "ru": ["логистика", "грузоперевозки"], "nace": ["49.4", "52", "53"]},
    "retail": {"ka": ["მაღაზია", "მაღაზიები", "სავაჭრო ცენტრი", "მარკეტი", "სუპერმარკეტი"],
               "en": ["shop", "store", "retail", "supermarket", "market"],
               "ru": ["магазин", "магазины", "супермаркет"], "nace": ["47"]},
    "food_production": {"ka": ["კვების წარმოება", "საკონდიტრო", "საცხობი", "თონე"], "en": ["food production", "bakery", "confectionery"],
                        "ru": ["пекарня", "кондитерская"], "nace": ["10"]},
    "winery": {"ka": ["ღვინის ქარხანა", "მარანი", "ღვინო", "მეღვინეობა"], "en": ["winery", "wine", "wine cellar"],
               "ru": ["винодельня", "вино"], "nace": ["11.02"]},
    "manufacturing": {"ka": ["წარმოება", "ქარხანა", "საწარმო"], "en": ["manufacturing", "factory", "production"],
                      "ru": ["производство", "завод"], "nace": ["C"]},
    "agriculture": {"ka": ["სოფლის მეურნეობა", "ფერმა", "აგრო"], "en": ["agriculture", "farm", "agro"],
                    "ru": ["сельское хозяйство", "ферма"], "nace": ["01"]},
    "it": {"ka": ["აიტი", "პროგრამული უზრუნველყოფა", "ვებ სტუდია", "საინფორმაციო ტექნოლოგიები"],
           "en": ["it", "software", "web development", "information technology"],
           "ru": ["айти", "разработка", "программное обеспечение"], "nace": ["62", "63"]},
    "marketing": {"ka": ["სარეკლამო სააგენტო", "რეკლამა", "მარკეტინგი", "პოლიგრაფია"],
                  "en": ["advertising", "marketing agency", "marketing", "printing"],
                  "ru": ["реклама", "маркетинг", "полиграфия"], "nace": ["73", "18.1"]},
    "legal": {"ka": ["იურიდიული კომპანია", "იურიდიული მომსახურება", "ადვოკატი", "საადვოკატო ბიურო", "ნოტარიუსი"],
              "en": ["law firm", "legal services", "lawyer", "notary"],
              "ru": ["юридическая компания", "юрист", "адвокат", "нотариус"], "nace": ["69.1"]},
    "accounting": {"ka": ["ბუღალტერია", "საბუღალტრო", "აუდიტი", "აუდიტორული კომპანია"],
                   "en": ["accounting", "bookkeeping", "audit"], "ru": ["бухгалтерия", "аудит"], "nace": ["69.2"]},
    "finance": {"ka": ["ბანკი", "მიკროსაფინანსო", "სადაზღვევო", "დაზღვევა", "ლომბარდი"],
                "en": ["bank", "microfinance", "insurance", "pawnshop"],
                "ru": ["банк", "страхование", "ломбард"], "nace": ["64", "65", "66"]},
    "education": {"ka": ["სკოლა", "საბავშვო ბაღი", "სასწავლო ცენტრი", "უნივერსიტეტი", "კურსები", "ავტოსკოლა"],
                  "en": ["school", "kindergarten", "training center", "university", "courses", "education"],
                  "ru": ["школа", "детский сад", "курсы", "образование"], "nace": ["85"]},
    "entertainment": {"ka": ["გასართობი ცენტრი", "ღამის კლუბი", "კაზინო", "კინოთეატრი"],
                      "en": ["entertainment", "night club", "casino", "cinema"],
                      "ru": ["развлечения", "ночной клуб", "казино"], "nace": ["90", "92", "93.2"]},
    "furniture": {"ka": ["ავეჯი", "ავეჯის სალონი", "ავეჯის წარმოება"], "en": ["furniture"], "ru": ["мебель"],
                  "nace": ["31", "47.59"]},
    "cleaning_services": {"ka": ["დასუფთავება", "ქიმწმენდა", "სამრეცხაო", "დასუფთავების კომპანია"],
                          "en": ["cleaning", "dry cleaning", "laundry"], "ru": ["клининг", "химчистка", "прачечная"],
                          "nace": ["81.2", "96.01"]},
    "security": {"ka": ["დაცვის კომპანია", "დაცვის სამსახური", "უსაფრთხოება"], "en": ["security company", "security"],
                 "ru": ["охрана", "охранная компания"], "nace": ["80"]},
}

# slug -> names in ka / en / ru (first of each = display name) + region slug
CITIES = {
    "tbilisi": {"names": ["თბილისი", "tbilisi", "тбилиси"], "region": "tbilisi", "area_code": "32"},
    "batumi": {"names": ["ბათუმი", "batumi", "батуми"], "region": "adjara", "area_code": "422"},
    "kutaisi": {"names": ["ქუთაისი", "kutaisi", "кутаиси"], "region": "imereti", "area_code": "431"},
    "rustavi": {"names": ["რუსთავი", "rustavi", "рустави"], "region": "kvemo_kartli", "area_code": "341"},
    "zugdidi": {"names": ["ზუგდიდი", "zugdidi", "зугдиди"], "region": "samegrelo", "area_code": "415"},
    "poti": {"names": ["ფოთი", "poti", "поти"], "region": "samegrelo", "area_code": "493"},
    "gori": {"names": ["გორი", "gori", "гори"], "region": "shida_kartli", "area_code": "370"},
    "telavi": {"names": ["თელავი", "telavi", "телави"], "region": "kakheti", "area_code": "350"},
    "kobuleti": {"names": ["ქობულეთი", "kobuleti", "кобулети"], "region": "adjara", "area_code": "426"},
    "borjomi": {"names": ["ბორჯომი", "borjomi", "боржоми"], "region": "samtskhe_javakheti", "area_code": "367"},
    "bakuriani": {"names": ["ბაკურიანი", "bakuriani", "бакуриани"], "region": "samtskhe_javakheti", "area_code": "367"},
    "akhaltsikhe": {"names": ["ახალციხე", "akhaltsikhe", "ахалцихе"], "region": "samtskhe_javakheti", "area_code": "365"},
    "mtskheta": {"names": ["მცხეთა", "mtskheta", "мцхета"], "region": "mtskheta_mtianeti", "area_code": "32"},
    "gudauri": {"names": ["გუდაური", "gudauri", "гудаури"], "region": "mtskheta_mtianeti", "area_code": ""},
    "stepantsminda": {"names": ["სტეფანწმინდა", "stepantsminda", "kazbegi", "ყაზბეგი", "степанцминда", "казбеги"],
                      "region": "mtskheta_mtianeti", "area_code": ""},
    "ozurgeti": {"names": ["ოზურგეთი", "ozurgeti", "озургети"], "region": "guria", "area_code": "496"},
    "samtredia": {"names": ["სამტრედია", "samtredia", "самтредиа"], "region": "imereti", "area_code": "411"},
    "zestaponi": {"names": ["ზესტაფონი", "zestaponi", "зестафони"], "region": "imereti", "area_code": "492"},
    "khashuri": {"names": ["ხაშური", "khashuri", "хашури"], "region": "shida_kartli", "area_code": "368"},
    "senaki": {"names": ["სენაკი", "senaki", "сенаки"], "region": "samegrelo", "area_code": "413"},
    "marneuli": {"names": ["მარნეული", "marneuli", "марнеули"], "region": "kvemo_kartli", "area_code": "357"},
    "sighnaghi": {"names": ["სიღნაღი", "sighnaghi", "signagi", "сигнахи"], "region": "kakheti", "area_code": "355"},
    "mestia": {"names": ["მესტია", "mestia", "местиа"], "region": "samegrelo", "area_code": "410"},
    "gonio": {"names": ["გონიო", "gonio", "гонио"], "region": "adjara", "area_code": "422"},
    "chakvi": {"names": ["ჩაქვი", "chakvi", "чакви"], "region": "adjara", "area_code": "426"},
}

# Hosts that are never a company's own website (their URLs go to `socials` or are dropped from the domain key)
SOCIAL_HOSTS = ("facebook.com", "fb.com", "fb.me", "m.me", "instagram.com", "linkedin.com", "youtube.com", "youtu.be",
                "tiktok.com", "twitter.com", "x.com", "t.me", "telegram.me", "wa.me", "whatsapp.com", "viber.com",
                "vk.com", "ok.ru", "pinterest.com", "linktr.ee")
AGGREGATOR_HOSTS = ("booking.com", "tripadvisor.com", "airbnb.com", "google.com", "goo.gl", "maps.app.goo.gl",
                    "wolt.com", "glovoapp.com", "bolt.eu", "sites.google.com", "business.site", "wixsite.com",
                    "blogspot.com", "wordpress.com", "ss.ge", "myhome.ge", "mymarket.ge", "extra.ge", "expedia.com",
                    "hotels.com", "agoda.com", "foursquare.com", "2gis.ge", "yell.ge", "compania.ge", "madloba.info",
                    "biznesebi.ge", "city24.ge", "gobatumi.com", "tradewithgeorgia.com", "infoajara.com",
                    "phonebook.ge", "kompas.ge", "ibn.ge", "100doc.ge", "medicard.ge", "korter.ge",
                    "wine.gov.ge", "getwine.ge", "fixup.ge", "bit.ly")

# Brand / chain sites: a property's page there IS its website, but the host is shared by many different
# businesses, so it is never an identity (no "domain:" key: Sheraton and Le Meridien are not one company)
SHARED_HOSTS = ("marriott.com", "hilton.com", "radissonhotels.com", "wyndhamhotels.com", "ihg.com", "accor.com",
                "hyatt.com", "bestwestern.com", "kempinski.com")

_LEGAL_FORMS = ("შპს", "სს", "ი/მ", "ი.მ.", "ი.მ", "იმ", "სპს", "კს", "ა(ა)იპ", "აიპ", "სსიპ", "კოოპერატივი",
                "შეზღუდული პასუხისმგებლობის საზოგადოება", "სააქციო საზოგადოება", "ინდივიდუალური მეწარმე",
                "llc", "ltd", "l.l.c", "jsc", "inc", "llp", "gmbh", "ооо", "ао", "ип")
# legal forms are stripped from the name BEFORE punctuation splitting: forms such as "ი/მ", "ი.მ." and
# "ა(ა)იპ" contain characters that the quote / delimiter steps would otherwise break apart
_LEGAL_FORM_RE = re.compile(
    r"(?<![^\W_])(?:" + "|".join(re.escape(f) for f in sorted(_LEGAL_FORMS, key=len, reverse=True)) + r")(?![^\W_])",
    re.IGNORECASE)
# generic words dropped from the name key so "Hotel Era" and "სასტუმრო ერა" give the same key
_GENERIC_WORDS = ("hotel", "სასტუმრო", "otel", "отель", "гостиница", "hostel", "ჰოსტელი", "guesthouse",
                  "restaurant", "რესტორანი", "ресторан", "cafe", "კაფე", "кафе", "bar", "ბარი", "clinic", "კლინიკა",
                  "клиника", "company", "კომპანია", "компания", "group", "ჯგუფი", "georgia", "საქართველო", "the")
_KA2LAT = {"ა": "a", "ბ": "b", "გ": "g", "დ": "d", "ე": "e", "ვ": "v", "ზ": "z", "თ": "t", "ი": "i", "კ": "k",
           "ლ": "l", "მ": "m", "ნ": "n", "ო": "o", "პ": "p", "ჟ": "zh", "რ": "r", "ს": "s", "ტ": "t", "უ": "u",
           "ფ": "p", "ქ": "k", "ღ": "g", "ყ": "k", "შ": "sh", "ჩ": "ch", "ც": "ts", "ძ": "dz", "წ": "ts",
           "ჭ": "ch", "ხ": "kh", "ჯ": "j", "ჰ": "h"}
_RU2LAT = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z", "и": "i",
           "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
           "у": "u", "ф": "p", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "",
           "э": "e", "ю": "iu", "я": "ia"}
# Latin spellings folded to the same letters the Georgian map produces (f/ph -> p, q -> k, w -> v, c -> k ...)
_LAT_FOLD = (("ph", "p"), ("gh", "g"), ("q", "k"), ("f", "p"), ("w", "v"), ("x", "ks"), ("y", "i"), ("c", "k"),
             ("ts", "ts"))
_EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+$")


# ── normalization ───────────────────────────────────────────────
def _clean(s) -> str:
    return " ".join(_html_lib.unescape(str(s or "")).split())


def norm_phone(raw, area_code: str = "") -> str:
    """Georgian business phone -> "+995NNNNNNNNN" (9 national digits). A 6-7 digit local number is
    completed with `area_code` ("32", "422" ...) when that gives 9 digits. A foreign number written
    with "+" / "00" is kept as "+digits". Anything else -> "" (unusable as a contact or a key)."""
    s = str(raw or "").strip()
    intl = s.startswith("+") or s.startswith("00")
    d = re.sub(r"\D", "", s)
    if d.startswith("00"):
        d = d[2:]
    if d.startswith("995") and len(d) == 12:
        return "+" + d
    if len(d) == 10 and d.startswith("0"):
        d = d[1:]
    if len(d) == 9 and not intl:
        return "+995" + d
    if len(d) in (6, 7) and area_code and len(area_code + d) == 9 and not intl:
        return "+995" + area_code + d
    if intl and 8 <= len(d) <= 15 and not d.startswith("995"):
        return "+" + d
    return ""


def norm_email(raw) -> str:
    e = _clean(raw).lower().strip(" .,;<>")
    e = e[7:] if e.startswith("mailto:") else e
    e = e.split("?", 1)[0]
    return e if _EMAIL_RE.match(e) and "email-protection" not in e and not e.endswith((".png", ".jpg")) else ""


def _host(url) -> str:
    u = _clean(url)
    if not u:
        return ""
    if "://" not in u:
        u = "http://" + u
    try:
        h = (urllib.parse.urlsplit(u).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return h[4:] if h.startswith("www.") else h


def _host_in(host: str, hosts) -> bool:
    return any(host == h or host.endswith("." + h) for h in hosts)


def norm_website(url) -> str:
    """A company's own website as "https://host/path" (scheme and host lowercased, no trailing "/") -
    "" for social / aggregator / directory links."""
    h = _host(url)
    if not h or "." not in h or _host_in(h, SOCIAL_HOSTS) or _host_in(h, AGGREGATOR_HOSTS):
        return ""
    u = _clean(url)
    u = u if u.lower().startswith(("http://", "https://")) else "https://" + u
    try:
        p = urllib.parse.urlsplit(u)
    except ValueError:
        return ""
    # scheme and host are case-insensitive: lower them; a trailing "/" is noise (the path's own case is kept)
    path = p.path if (p.query or p.fragment) else p.path.rstrip("/")
    return urllib.parse.urlunsplit((p.scheme.lower(), p.netloc.lower(), path, p.query, p.fragment))


def norm_domain(url) -> str:
    """Identity domain of a company's own website ("" for social / aggregator / directory hosts)."""
    return _host(norm_website(url))


def social_key(url) -> str:
    """"fb:<handle>" / "ig:<handle>" for a Facebook / Instagram page link, else ""."""
    h = _host(url)
    if not h:
        return ""
    u = _clean(url)
    p = urllib.parse.urlsplit(u if "://" in u else "http://" + u)
    parts = [x for x in p.path.split("/") if x]
    if _host_in(h, ("facebook.com", "fb.com", "fb.me")):
        if parts and parts[0] == "profile.php":
            ident = urllib.parse.parse_qs(p.query).get("id", [""])[0]
            return f"fb:{ident}" if ident else ""
        if parts and parts[0] in ("pages", "people", "p") and len(parts) > 1:
            return "fb:" + parts[-1].lower()
        return "fb:" + parts[0].lower() if parts and parts[0] not in ("sharer", "share", "groups", "events") else ""
    if _host_in(h, ("instagram.com",)):
        return "ig:" + parts[0].lower() if parts and parts[0] not in ("p", "reel", "explore") else ""
    return ""


def norm_id_code(raw) -> tuple:
    """-> (code, withheld). A 9-digit company ID code is returned; an 11-digit personal number is
    NEVER returned (("", True)); anything else -> ("", False)."""
    d = re.sub(r"\D", "", str(raw or ""))
    if len(d) == 9:
        return d, False
    return "", len(d) == 11


def _fold(text: str) -> str:
    s = _clean(text).lower()
    s = "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))   # é -> e
    s = "".join(_KA2LAT.get(ch, _RU2LAT.get(ch, ch)) for ch in s)
    for a, b in _LAT_FOLD:
        s = s.replace(a, b)
    return s


def _city_name_pattern(name: str):
    """Case-form-aware word pattern for one city name: Georgian names ending in ი also match their
    common inflected forms (ბათუმი / ბათუმის / ბათუმში / ბათუმს)."""
    if name.endswith("ი") and len(name) > 1:
        body = re.escape(name[:-1]) + "(?:ი|ის|ში|ს)?"
    else:
        body = re.escape(name)
    return re.compile(r"(?<![^\W\d_])" + body + r"(?![^\W\d_])")


_CITY_PATTERNS = {slug: [_city_name_pattern(n) for n in c["names"]] for slug, c in CITIES.items()}


def mentions_city(text, slug: str) -> bool:
    """True when `text` (an address) names the city `slug`, also in a Georgian case form."""
    t = _clean(text).lower()
    if not t or slug not in CITIES:
        return False
    return any(p.search(t) for p in _CITY_PATTERNS[slug])


def norm_city(text) -> str:
    """City slug (a CITIES key) for a city name in ka / en / ru, or found as a word (also in a Georgian
    case form, ბათუმში / ბათუმის) inside an address; else ""."""
    s = _clean(text).lower()
    if not s:
        return ""
    if s in CITIES:
        return s
    hits = []
    for slug, patterns in _CITY_PATTERNS.items():
        for n, pat in zip(CITIES[slug]["names"], patterns):
            m = pat.search(s)
            if m:
                hits.append((m.start(), -len(n), slug))
    return min(hits)[2] if hits else ""


def resolve_category(text) -> str:
    """Canonical category slug (a CATEGORIES key) for free text in ka / en / ru; "" when unknown.
    An exact synonym wins; otherwise the longest synonym contained in the text as whole words
    (longer multi-word phrases win equal-length ties)."""
    s = _clean(text).lower()
    if not s:
        return ""
    if s in CATEGORIES:
        return s
    best, best_score = "", (0, 0)
    for slug, c in CATEGORIES.items():
        for syn in c["ka"] + c["en"] + c["ru"]:
            if s == syn:
                return slug
            score = (len(syn), len(syn.split()))
            if score > best_score and re.search(r"(?<![^\W\d_])" + re.escape(syn) + r"(?![^\W\d_])", s):
                best, best_score = slug, score
    return best


_QUOTES = re.compile(r"[\"'`„“”«»‚‘’()\[\]{}]")
_DROP_WORDS = frozenset(_LEGAL_FORMS) | frozenset(_GENERIC_WORDS)


def _strip_legal_forms(text: str) -> str:
    return _LEGAL_FORM_RE.sub(" ", text)


def name_core(name) -> str:
    """The distinctive words of a business name AS WRITTEN: quotes, legal forms and generic words
    dropped ("სასტუმრო ერა პალასი", "შპს „ერა პალასი“" -> "ერა პალასი"). This is what a source is
    asked for: a register holds "შპს ერა პალასი" and never matches the query "სასტუმრო ერა პალასი".
    "" when nothing distinctive is left ("Hotel Georgia")."""
    s = _strip_legal_forms(_clean(name))
    words = _QUOTES.sub(" ", s).split()
    kept = [w.strip(",;:|") for w in words
            if w.strip(",;:|.") and w.strip(",;:|.").lower() not in _DROP_WORDS]
    return " ".join(w for w in kept if w)


def name_key(name) -> str:
    """Script-independent key of a business name: legal forms, quotes, punctuation and generic words
    ("hotel", "სასტუმრო" ...) dropped, Georgian / Cyrillic folded to Latin. "" when fewer than 4
    characters are left (too weak to match on)."""
    s = _clean(name).lower()
    s = _strip_legal_forms(s)
    s = _QUOTES.sub(" ", s)
    words = [w for w in re.split(r"[\s,;:|/\\\-–—._]+", s) if w]
    kept = [w for w in words if w not in _DROP_WORDS]
    key = "".join(_fold(w) for w in kept)
    key = re.sub(r"[^a-z0-9]", "", key)
    return key if len(key) >= 4 else ""


def identity_keys(rec: dict) -> list:
    """Identity keys of a record, strongest first:
    "id:<9 digits>", "phone:<9 national digits>", "domain:<host>" (not for a SHARED_HOSTS chain site),
    "social:<fb|ig>:<handle>",
    "name:<name_key>|<city slug>" (only when both the name key and the city are known)."""
    keys = []
    if rec.get("id_code"):
        keys.append("id:" + rec["id_code"])
    for p in rec.get("phones") or []:
        d = re.sub(r"\D", "", p)
        keys.append("phone:" + d[-9:])
    dom = norm_domain(rec.get("website"))
    if dom and not _host_in(dom, SHARED_HOSTS):
        keys.append("domain:" + dom)
    for s in rec.get("socials") or []:
        k = social_key(s)
        if k:
            keys.append("social:" + k)
    nk, city = name_key(rec.get("name")), norm_city(rec.get("city")) or norm_city(rec.get("address"))
    if nk and city:
        keys.append(f"name:{nk}|{city}")
    out = []
    for k in keys:
        if k not in out:
            out.append(k)
    return out


KEY_STRENGTH = {"id": 5, "phone": 4, "domain": 4, "social": 3, "name": 1}
RECORD_FIELDS = ("name", "legal_name", "id_code", "entity_kind", "legal_form", "categories", "nace", "size",
                 "city", "region", "address", "phones", "emails", "website", "socials", "director",
                 "contact_person", "description", "lat", "lon", "source", "source_url", "source_id")


def record(source: str, source_url: str, name, *, legal_name="", id_code="", entity_kind="", legal_form="",
           categories=None, nace="", size="", city="", region="", address="", phones=None, emails=None,
           website="", socials=None, director="", contact_person=None, description="", lat=None, lon=None,
           source_id="", area_code="") -> dict:
    """Build THE normalized company record. Every adapter returns only records made here.

    phones / emails / socials accept a string or a list (strings are split on , ; / |). A social or
    aggregator link passed as `website` moves to `socials`. `id_code`: 9 digits or "" - an 11-digit
    personal number is dropped and `id_code_withheld: True` is set. `city` is kept as published and
    `city_slug` is added when it is a known city. `contact_person` = {"name", "role", "phone", "email"}
    only when the source publishes that person as the BUSINESS contact."""
    def _list(v):
        if v is None:
            return []
        if isinstance(v, str):
            return [x for x in re.split(r"[,;|]|\s/\s", v) if x.strip()]
        return [x for x in v if x]

    code, withheld = norm_id_code(id_code)
    city = _clean(city)
    slug = norm_city(city) or norm_city(address)
    area = area_code or (CITIES[slug]["area_code"] if slug else "")
    ph = []
    for p in _list(phones):
        n = norm_phone(p, area)
        if n and n not in ph:
            ph.append(n)
    em = []
    for e in _list(emails):
        n = norm_email(e)
        if n and n not in em:
            em.append(n)
    soc = []
    site = norm_website(website)
    for s in ([website] if website and not site else []) + _list(socials):
        s = _clean(s)
        if s and _host_in(_host(s), SOCIAL_HOSTS):
            s = s if s.lower().startswith(("http://", "https://")) else "https://" + s
            if s not in soc:
                soc.append(s)
    cp = None
    if isinstance(contact_person, dict) and _clean(contact_person.get("name")):
        cp = {"name": _clean(contact_person.get("name")), "role": _clean(contact_person.get("role")),
              "phone": norm_phone(contact_person.get("phone"), area), "email": norm_email(contact_person.get("email"))}
    kind = entity_kind or ("legal_entity" if code else ("individual_entrepreneur" if withheld else "unknown"))
    rec = {"name": _clean(name), "legal_name": _clean(legal_name), "id_code": code, "entity_kind": kind,
           "legal_form": _clean(legal_form), "categories": [c for c in (_clean(x) for x in _list(categories)) if c],
           "nace": _clean(nace), "size": _clean(size), "city": city, "city_slug": slug,
           "region": _clean(region) or (CITIES[slug]["region"] if slug else ""), "address": _clean(address),
           "phones": ph, "emails": em, "website": site, "socials": soc, "director": _clean(director),
           "contact_person": cp, "description": _clean(description)[:500],
           "lat": lat if isinstance(lat, (int, float)) else None, "lon": lon if isinstance(lon, (int, float)) else None,
           "source": source, "source_url": source_url, "source_id": str(source_id or "")}
    if withheld:
        rec["id_code_withheld"] = True
    return rec


def jsonld_blocks(page: str) -> list:
    """Every JSON-LD object of an HTML page (``@graph`` and top-level lists flattened); broken blocks skipped."""
    out = []
    for m in re.finditer(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", page or "",
                         re.S | re.I):
        raw = m.group(1).strip()
        try:
            data = json.loads(raw)
        except ValueError:
            try:
                data = json.loads(re.sub(r"[\x00-\x1f]+", " ", raw))
            except ValueError:
                continue
        stack = [data]
        while stack:
            x = stack.pop(0)
            if isinstance(x, list):
                stack = list(x) + stack
            elif isinstance(x, dict):
                if isinstance(x.get("@graph"), list):
                    stack = list(x["@graph"]) + stack
                else:
                    out.append(x)
    return out


def looks_like_challenge(text: str) -> bool:
    """True for an anti-bot / CAPTCHA interstitial instead of the real page (never worked around)."""
    t = (text or "")[:6000].lower()
    return any(m in t for m in ("cf-challenge", "cf_chl_", "just a moment...", "g-recaptcha", "h-captcha",
                                "hcaptcha.com", "attention required! | cloudflare", "/cdn-cgi/challenge-platform"))


# ── source adapter base ─────────────────────────────────────────
class BusinessSource(_StrictBase):
    """Base class of a business-directory adapter. One adapter = one host.

    A subclass sets the class attributes below and implements ``search`` (and ``company`` when the
    site has detail pages). It does plain HTTP + parsing only: NO caching (business_api caches
    adapter calls), NO threads, NO merging. Every request goes through ``_get`` / ``_get_json``.

    Return contract
    * search(category="", city="", query="", page=1) ->
        {"items": [record(...), ...], "total": int | None, "page": int, "has_more": bool | None,
         "source": KEY, "source_url": <the listing URL fetched>, "applied": {"category": ..., "city": ...,
         "query": ...} (what the SITE really filtered on - a filter the site cannot apply is listed in
         "not_applied" and the caller filters locally), "note": ""}
      A filter combination this source cannot serve at all (e.g. a city outside its region, a query
      on a source without a permitted search) -> ``self._na("reason")`` - NOT an error.
      Zero matches -> {"items": [], "total": 0, ...} - NOT an error.
    * company(source_id) -> {"found": True, **record} | {"found": False, ...} | error
    * any failure -> ``self._err(message, code)`` with code in ERROR_CODES; never an empty list.
    """

    KEY = ""                 # short id used in `sources=[...]`, e.g. "gobatumi"
    HOST = ""                # host actually requested (pacing group), e.g. "gobatumi.com"
    LABEL = ""               # human name
    TIER = 1                 # 1 = default source, 2 = used with caution (see LIMITS)
    DEFAULT = True           # False = runs only when listed in `sources`
    ACCESS = ""              # "json_api" | "html" | "html+jsonld"
    COVERAGE = ""            # what / where: "Adjara tourism businesses, ~1,500"
    GIVES = ()               # record fields this source can fill, e.g. ("name", "phones", "website")
    FILTERS = ()             # subset of ("category", "city", "query")
    LIMITS = ""              # robots.txt / ToS facts as checked, with the check date
    REGIONS = ()             # region slugs covered; empty = nationwide
    HEALTH_QUERY = {}        # kwargs of the one cheap search() that business_health runs
    UA = UA
    TIMEOUT = 25
    MAX_BYTES = 3_000_000

    def __init__(self, rate_limit: float = 1.3):
        super().__init__(rate_limit=rate_limit)
        self._lock = threading.Lock()
        self.last_status = None
        self.last_elapsed_ms = None

    # ── results ──
    def _err(self, message: str, code: str = "http_error", **extra) -> dict:
        out = {"error": message, "error_code": code, "source": self.KEY}
        out.update(extra)
        return out

    def _na(self, reason: str) -> dict:
        return {"items": [], "total": 0, "not_applicable": True, "reason": reason, "source": self.KEY}

    def info(self) -> dict:
        return {"source": self.KEY, "label": self.LABEL, "host": self.HOST, "tier": self.TIER,
                "default": self.DEFAULT, "access": self.ACCESS, "coverage": self.COVERAGE,
                "gives": list(self.GIVES), "filters": list(self.FILTERS), "regions": list(self.REGIONS),
                "limits": self.LIMITS, "pacing_seconds": self.rate_limit}

    # ── HTTP ──
    def _get(self, url: str, headers: Optional[dict] = None, data: Optional[dict] = None, json_body=None):
        """One paced request -> (text, None) or (None, error dict). 403 -> blocked, 429 -> rate_limited
        (neither is retried or worked around), 404 -> not_found, an anti-bot interstitial ->
        captcha_required; a network error or 502/503/504 is retried once."""
        hdrs = {"User-Agent": self.UA, "Accept-Language": "ka,en;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"}
        hdrs.update(self.EXTRA_HEADERS)
        if headers:
            hdrs.update(headers)
        body = None
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json; charset=utf-8"
        elif data is not None:
            body = urllib.parse.urlencode(data, doseq=True).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        with self._lock:
            for attempt in (0, 1):
                self._wait_rate_limit()
                t0 = time.monotonic()
                try:
                    req = urllib.request.Request(url, data=body, headers=hdrs,
                                                 method="POST" if body is not None else "GET")
                    with urllib.request.urlopen(req, timeout=self.TIMEOUT) as resp:
                        raw = resp.read(self.MAX_BYTES + 1)
                        self.last_status = resp.status
                        self.last_elapsed_ms = int((time.monotonic() - t0) * 1000)
                    text = raw[:self.MAX_BYTES].decode("utf-8", errors="replace")
                    if looks_like_challenge(text):
                        return None, self._err(f"{self.HOST} answered with an anti-bot / CAPTCHA page; "
                                               "it is not worked around", "captcha_required", url=url)
                    return text, None
                except urllib.error.HTTPError as e:
                    self.last_status = e.code
                    self.last_elapsed_ms = int((time.monotonic() - t0) * 1000)
                    if e.code in (502, 503, 504) and attempt == 0:
                        time.sleep(2)
                        continue
                    code = {403: "blocked", 429: "rate_limited", 404: "not_found"}.get(e.code, "http_error")
                    return None, self._err(f"HTTP {e.code} {e.reason} from {self.HOST}", code,
                                           http_status=e.code, url=url)
                except Exception as e:  # noqa: BLE001 - network errors: one retry, then reported
                    self.last_status = None
                    self.last_elapsed_ms = int((time.monotonic() - t0) * 1000)
                    if attempt == 0:
                        time.sleep(2)
                        continue
                    return None, self._err(f"{type(e).__name__}: {e}", "network_error", url=url)
        return None, self._err("retries exhausted", "network_error", url=url)

    def _get_json(self, url: str, **kw):
        """_get + JSON decoding -> (data, None) or (None, error dict)."""
        text, err = self._get(url, headers={"Accept": "application/json, */*;q=0.5", **(kw.pop("headers", None) or {})},
                              **kw)
        if err:
            return None, err
        try:
            return json.loads(text), None
        except ValueError:
            return None, self._err(f"{self.HOST} did not return JSON (first bytes: {text[:80]!r})",
                                   "layout_changed", url=url)

    # ── to implement ──
    def search(self, category: str = "", city: str = "", query: str = "", page: int = 1) -> dict:
        raise NotImplementedError

    def company(self, source_id: str) -> dict:
        return self._err(f"{self.KEY} has no detail lookup", "bad_input")

    def health(self) -> dict:
        """One cheap live request (HEALTH_QUERY) -> {source, ok, http_status, records, elapsed_ms,
        sample, error_code?}. `ok` is False for blocked / rate_limited / captcha / layout changes."""
        res = self.search(**self.HEALTH_QUERY)
        out = {"source": self.KEY, "host": self.HOST, "http_status": self.last_status,
               "elapsed_ms": self.last_elapsed_ms}
        if "error" in res:
            out.update(ok=False, records=0, error=res["error"], error_code=res.get("error_code"))
            return out
        items = res.get("items") or []
        sample = {k: v for k, v in (items[0] if items else {}).items() if v and k in ("name", "city", "phones",
                                                                                     "website", "id_code")}
        out.update(ok=bool(items), records=len(items), total=res.get("total"), sample=sample)
        if not items:
            out.update(error="the health query returned no records - the layout may have changed",
                       error_code="layout_changed")
        return out
