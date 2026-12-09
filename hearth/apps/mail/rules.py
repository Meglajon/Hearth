"""Built-in categories for sorting email, tuned for a UK household.

``senders`` are matched against the sender's address and display name, at the start
of a word or domain part ("octopus" matches billing@octopus.energy). Prefix a sender
with * to match anywhere ("*church" matches stmaryschurch.org.uk).
``keywords`` are matched as whole words/phrases in the subject.
Your own additions live in mail_rules.json in the Hearth data folder and are
edited from inside the app (right-click an email -> "Always file this sender under...").
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

DEFAULT_CATEGORIES: List[dict] = [
    {
        "id": "insurance", "name": "Insurance", "icon": "🛡",
        "senders": ["aviva", "directline", "direct line", "admiral", "churchill", "lv.com", "axa",
                    "hastings", "morethan", "nfumutual", "nfu mutual", "esure",
                    "comparethemarket", "confused.com", "gocompare", "moneysupermarket", "ageas",
                    "zurich", "legalandgeneral", "vitality", "petplan", "animalfriends", "manypets",
                    "theaa.com", "the aa", "greenflag", "green flag", "staysure",
                    "domesticandgeneral", "homeserve", "policyexpert", "swinton", "1stcentral",
                    "marshmallow", "bymiles", "ecclesiastical", "endsleigh", "rac.co.uk",
                    "saga.co.uk", "rias.co.uk", "*insurance"],
        "keywords": ["insurance", "policy documents", "your policy", "policy schedule",
                     "certificate of motor insurance", "renewal invitation", "renewal notice",
                     "your renewal", "breakdown cover", "no claims", "insurance quote",
                     "your cover", "policy number"],
    },
    {
        "id": "subscriptions", "name": "Subscriptions", "icon": "🔁",
        "senders": ["netflix", "spotify", "disneyplus", "disney+", "primevideo", "audible",
                    "nowtv", "paramountplus", "discoveryplus", "icloud",
                    "adobe", "dropbox", "openai", "anthropic",
                    "canva", "strava", "duolingo", "nintendo", "playstation", "xbox",
                    "patreon", "substack", "thetimes", "telegraph", "theguardian", "economist",
                    "which.co.uk", "ancestry", "apple.com", "googleplay", "google play",
                    "google one", "kindle", "tidal", "deezer", "crunchyroll", "headspace",
                    "1password", "lastpass", "nordvpn", "expressvpn", "evernote", "todoist"],
        "keywords": ["subscription", "membership", "your plan", "auto-renew", "auto renew",
                     "free trial", "trial ends", "your receipt from apple", "renews on",
                     "has been renewed", "will renew", "payment method", "amazon prime",
                     "prime membership", "prime video", "youtube premium", "microsoft 365",
                     "google one"],
    },
    {
        "id": "bills", "name": "Bills & utilities", "icon": "💡",
        "senders": ["britishgas", "british gas", "octopus", "edfenergy", "edf energy", "eonnext",
                    "e.on", "ovoenergy", "scottishpower", "shellenergy", "utilita", "sowe",
                    "anglianwater", "anglian water", "thameswater", "severntrent", "bt.com",
                    "ee.co.uk", "vodafone", "o2.co.uk", "three.co.uk", "giffgaff", "virginmedia",
                    "sky.com", "sky.uk", "talktalk", "plusnet", "tvlicensing", "tv licensing",
                    "westsuffolk.gov.uk", "council tax", "smarty", "tesco mobile", "id mobile", "lebara",
                    "hyperoptic", "communityfibre", "zen.co.uk"],
        "keywords": ["your bill", "bill is ready", "latest bill", "statement is ready",
                     "direct debit", "meter reading", "council tax", "amount due", "payment due",
                     "energy statement", "your statement", "tv licence", "water bill"],
    },
    {
        "id": "money", "name": "Banking & money", "icon": "🏦",
        "senders": ["barclays", "hsbc", "lloydsbank", "lloyds bank", "natwest", "santander",
                    "nationwide", "halifax", "monzo", "starlingbank", "starling bank", "revolut",
                    "firstdirect", "first direct", "tsb.co.uk", "paypal", "americanexpress",
                    "wise.com", "hl.co.uk", "hargreaves", "vanguard", "nutmeg", "moneybox",
                    "clearscore", "experian", "premium bonds", "nsandi", "chase.co.uk",
                    "virginmoney", "co-operativebank", "metrobank", "tescobank", "mbna",
                    "capitalone", "trading212", "freetrade", "pensionbee"],
        "keywords": ["bank statement", "your statement is ready", "payment received",
                     "you sent a payment", "standing order", "overdraft", "isa",
                     "pension", "credit card", "interest rate"],
    },
    {
        "id": "church", "name": "Church", "icon": "⛪",
        "senders": ["churchsuite", "achurchnearyou", "churchofengland", "cofe", "parishgiving",
                    "cofesuffolk", "iknowchurch", "planningcenter", "*church", "*parish", "*diocese",
                    "*benefice", "*deanery", "*methodist", "*baptist", "vicar", "rector", "*chapel"],
        "keywords": ["church", "parish", "pcc", "diocese", "vicar", "rector", "curate",
                     "sunday service", "worship", "benefice", "deanery", "churchwarden", "sermon",
                     "prayer", "prayers", "notices", "service rota", "communion", "evensong",
                     "advent", "lent", "home group", "bible study", "messy church", "apcm"],
    },
    {
        "id": "travel", "name": "Travel", "icon": "✈",
        "senders": ["booking.com", "airbnb", "easyjet", "ryanair", "britishairways", "ba.com",
                    "jet2", "tui.co.uk", "thetrainline", "trainline", "lner", "greateranglia",
                    "eurostar", "expedia", "hotels.com", "skyscanner", "nationalexpress", "uber.com",
                    "premierinn", "travelodge", "dfds", "poferries", "stenaline", "eurotunnel",
                    "leshuttle", "lastminute", "loveholidays", "onthebeach", "haven.com", "centerparcs",
                    "pitchup", "campingandcaravanningclub", "caravanclub", "holidayextras"],
        "keywords": ["booking confirmation", "your booking", "itinerary", "e-ticket", "eticket",
                     "boarding pass", "your trip", "reservation", "check-in", "your flight",
                     "your stay", "your holiday", "travel documents"],
    },
    {
        "id": "shopping", "name": "Shopping & deliveries", "icon": "📦",
        "senders": ["amazon", "ebay", "argos", "johnlewis", "screwfix", "toolstation", "diy.com",
                    "wickes", "ikea", "currys", "ao.com", "next.co.uk", "marksandspencer",
                    "tesco.com", "sainsburys", "ocado", "asda", "etsy", "aliexpress", "royalmail",
                    "dpd", "evri", "dhl", "ups.com", "yodel", "parcelforce", "vinted", "temu",
                    "decathlon", "halfords", "boots.com", "very.co.uk", "wayfair", "dunelm"],
        "keywords": ["order confirmation", "your order", "order received", "dispatched",
                     "shipped", "out for delivery", "delivered", "delivery update", "your parcel",
                     "refund", "return label", "order number", "has been delivered"],
    },
    {
        "id": "vehicle", "name": "Car & vehicle", "icon": "🚗",
        "senders": ["dvla", "kwik-fit", "kwikfit", "autotrader", "motorway.co.uk", "ringgo",
                    "paybyphone", "justpark", "dartcharge", "dart charge", "tfl.gov.uk", "ford.co.uk",
                    "ford.com", "bookmygarage", "fixter",
                    "mot-reminder", "nationaltyres", "blackcircles"],
        "keywords": ["vehicle tax", "mot", "mot reminder", "service reminder", "your vehicle",
                     "v5c", "parking session", "penalty charge", "congestion charge",
                     "service booking", "car tax"],
    },
    {
        "id": "health", "name": "Health", "icon": "🩺",
        "senders": ["nhs", "bupa", "mydentist", "specsavers", "patientaccess", "accurx",
                    "systmonline", "pharmacy2u", "boots opticians", "visionexpress", "*dental",
                    "*surgery", "*medical"],
        "keywords": ["gp appointment", "dental appointment", "hospital appointment",
                     "your appointment with dr", "prescription", "dental", "dentist", "check-up", "checkup",
                     "eye test", "vaccination", "your gp", "nhs", "test results"],
    },
    {
        "id": "school", "name": "School & kids", "icon": "🎒",
        "senders": ["parentpay", "parentmail", "arbor", "classcharts", "schoolcomms", "weduc",
                    "scopay", "mcas", "edulink", "satchel", "showmyhomework", "bromcom",
                    "onlinescoutmanager", "girlguiding", "*school", "*academy"],
        "keywords": ["school", "parents evening", "parents' evening", "term dates", "homework",
                     "school trip", "consent form", "non-uniform", "headteacher",
                     "year 7", "year 8", "year 9", "year 10", "year 11", "sixth form", "gcse",
                     "scouts", "guides", "brownies"],
    },
    {
        "id": "government", "name": "Tax & government", "icon": "🏛",
        "senders": ["hmrc", "gov.uk", "hmpo", "electoral", "companieshouse", "dwp"],
        "keywords": ["self assessment", "tax return", "tax code", "p60", "p45", "passport",
                     "driving licence", "electoral register", "child benefit", "national insurance",
                     "government gateway"],
    },
    {
        "id": "home", "name": "Home & property", "icon": "🏠",
        "senders": ["rightmove", "zoopla", "onthemarket", "checkatrade", "mybuilder",
                    "trustatrader", "boilerjuice", "hivehome"],
        "keywords": ["mortgage", "boiler service", "boiler", "planning application",
                     "tenancy", "conveyancing", "your installation", "engineer visit"],
    },
]

# Subject phrases that look like a category keyword but are not.
NEGATIVE_PHRASES = ["privacy policy", "cookie policy", "terms and conditions", "terms of service",
                    "returns policy", "policy update", "updated our policy", "updates to our terms"]

OTHER = {"id": "other", "name": "Everything else", "icon": "✉"}


def empty_user_rules() -> dict:
    return {"sender_overrides": {}, "custom_categories": [], "extra": {}}


def load_user_rules(path: Path) -> dict:
    rules = empty_user_rules()
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for k in rules:
            if isinstance(data.get(k), type(rules[k])):
                rules[k] = data[k]
    except Exception:
        pass
    return rules


def save_user_rules(path: Path, rules: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(rules, indent=2, ensure_ascii=False), encoding="utf-8")


def merged_categories(user_rules: dict) -> List[dict]:
    """Built-in categories plus the user's own additions, in display order."""
    cats: List[dict] = []
    extra: Dict[str, dict] = user_rules.get("extra", {})
    for c in user_rules.get("custom_categories", []) + DEFAULT_CATEGORIES:
        add = extra.get(c["id"], {})
        cats.append({
            "id": c["id"], "name": c.get("name", c["id"].title()), "icon": c.get("icon", "📁"),
            "senders": list(c.get("senders", [])) + list(add.get("senders", [])),
            "keywords": list(c.get("keywords", [])) + list(add.get("keywords", [])),
        })
    return cats
