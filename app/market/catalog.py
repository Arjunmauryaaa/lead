"""The starting catalogue. It is open-ended: any request that fits nothing here creates a new category on the spot.

Prices are typical Mumbai ranges in ₹ (a starting estimate shown to customers; the worker confirms the final price).
Aliases are the words people really type — English, Hindi/Hinglish and Marathi.
"""
# slug, name, group, onsite, price_min, price_max, unit, aliases
SEED = [
    # Home repair
    ("plumber", "Plumber", "Home repair", True, 200, 1500, "per visit", ["plumber", "plumbing", "tap", "leak", "leakage", "pipe", "nal", "nall", "tanki", "flush", "drain", "blockage", "geyser fitting"]),
    ("electrician", "Electrician", "Home repair", True, 200, 1500, "per visit", ["electrician", "wiring", "switch", "fan", "light", "bijli", "short circuit", "mcb", "socket", "inverter fitting"]),
    ("carpenter", "Carpenter", "Home repair", True, 300, 3000, "per visit", ["carpenter", "furniture repair", "door", "hinge", "bed repair", "sutar", "wardrobe", "drawer"]),
    ("ac-repair", "AC service & repair", "Appliances", True, 450, 3500, "per visit", ["ac", "a/c", "air conditioner", "ac service", "ac gas", "ac leak", "ac not cooling"]),
    ("appliance-repair", "Appliance repair", "Appliances", True, 300, 2500, "per visit", ["washing machine", "fridge", "refrigerator", "microwave", "ro", "water purifier", "geyser", "chimney", "tv repair"]),
    ("painter", "Painter", "Home repair", True, 1500, 25000, "per job", ["painter", "painting", "paint", "rang", "wall paint", "waterproofing"]),
    ("pest-control", "Pest control", "Cleaning", True, 800, 3500, "per visit", ["pest", "cockroach", "termite", "bed bugs", "rats", "mosquito", "keede", "dimak"]),
    ("deep-cleaning", "Home deep cleaning", "Cleaning", True, 1500, 6000, "per home", ["deep cleaning", "cleaning", "safai", "bathroom cleaning", "kitchen cleaning", "sofa cleaning", "full home cleaning"]),
    ("maid", "House help / maid", "Daily help", True, 3000, 12000, "per month", ["maid", "bai", "kaamwali", "kamwali", "house help", "jhadu pocha", "bartan", "domestic help"]),
    ("cook", "Cook", "Daily help", True, 4000, 15000, "per month", ["cook", "khana", "khana banane", "chef at home", "maharaj", "tiffin cook"]),
    ("driver", "Driver", "Daily help", True, 500, 1500, "per day", ["driver", "chauffeur", "gaadi chalane", "car driver"]),
    ("babysitter", "Babysitter / nanny", "Daily help", True, 400, 1200, "per day", ["babysitter", "nanny", "aaya", "child care"]),
    ("elder-care", "Elder care / attendant", "Daily help", True, 600, 1500, "per day", ["elder care", "attendant", "patient care", "caretaker", "nurse at home"]),
    ("movers", "Packers & movers", "Moving", True, 3000, 30000, "per move", ["packers", "movers", "shifting", "house shifting", "tempo", "saman shift"]),
    ("laundry", "Laundry & ironing", "Cleaning", True, 100, 800, "per load", ["laundry", "ironing", "press", "dhobi", "dry clean"]),
    ("car-wash", "Car wash & cleaning", "Vehicles", True, 300, 1200, "per wash", ["car wash", "car cleaning", "bike wash", "car detailing"]),
    ("mechanic", "Mechanic (bike/car)", "Vehicles", True, 300, 3000, "per visit", ["mechanic", "bike repair", "car repair", "puncture", "battery jump", "gaadi kharab"]),
    # Beauty & wellness
    ("salon-women", "Salon at home (women)", "Beauty", True, 500, 4000, "per visit", ["parlour", "parlor", "waxing", "facial", "threading", "salon at home", "beautician"]),
    ("salon-men", "Haircut at home (men)", "Beauty", True, 200, 800, "per visit", ["haircut", "barber", "shave", "nai", "beard"]),
    ("mehendi", "Mehendi artist", "Beauty", True, 500, 8000, "per event", ["mehendi", "mehndi", "henna"]),
    ("makeup", "Makeup artist", "Beauty", True, 2000, 25000, "per event", ["makeup", "bridal makeup", "party makeup"]),
    ("massage", "Massage / physiotherapy", "Wellness", True, 700, 2500, "per session", ["massage", "physio", "physiotherapy", "malish", "back pain therapy"]),
    ("yoga", "Yoga / fitness trainer", "Wellness", True, 500, 2000, "per session", ["yoga", "trainer", "gym trainer", "fitness", "zumba"]),
    # Learning
    ("tutor", "Home tutor", "Learning", True, 3000, 12000, "per month", ["tutor", "tuition", "teacher", "maths", "science", "english", "class 10", "home tuition", "padhai"]),
    ("music-teacher", "Music / dance teacher", "Learning", True, 2000, 8000, "per month", ["guitar", "music teacher", "dance teacher", "singing", "keyboard", "tabla", "classical dance"]),
    ("language", "Language tutor", "Learning", False, 400, 1500, "per hour", ["spoken english", "french", "german", "japanese", "language class"]),
    # Events
    ("photographer", "Photographer / videographer", "Events & media", True, 3000, 40000, "per event", ["photographer", "photography", "videographer", "photo shoot", "wedding shoot", "product shoot", "food photography"]),
    ("caterer", "Caterer", "Events & media", True, 250, 1200, "per plate", ["caterer", "catering", "party food", "khana party"]),
    ("decorator", "Event decorator", "Events & media", True, 3000, 50000, "per event", ["decorator", "decoration", "birthday decoration", "balloon", "flower decoration"]),
    ("pandit", "Pandit / puja", "Events & media", True, 1100, 11000, "per puja", ["pandit", "puja", "pooja", "havan", "griha pravesh"]),
    ("dj", "DJ / sound", "Events & media", True, 5000, 40000, "per event", ["dj", "sound system", "music for party"]),
    # Business & digital (also remote)
    ("website", "Website design", "Digital", False, 5000, 40000, "per site", ["website", "web design", "site banana", "landing page", "online store", "ecommerce"]),
    ("graphic-design", "Graphic design", "Digital", False, 500, 8000, "per design", ["logo", "graphic design", "poster", "banner", "flyer", "visiting card", "menu card", "brochure"]),
    ("social-media", "Social media management", "Digital", False, 5000, 30000, "per month", ["instagram", "social media", "reels", "facebook page", "smm", "content creator"]),
    ("video-editing", "Video editing", "Digital", False, 500, 10000, "per video", ["video editing", "reel editing", "youtube editing", "edit video"]),
    ("google-listing", "Google Maps / reviews setup", "Digital", False, 1500, 6000, "per business", ["google listing", "google business", "google maps", "gmb", "reviews"]),
    ("accounting", "Accountant / GST / tax", "Business", False, 1000, 15000, "per month", ["ca", "accountant", "gst", "itr", "tax", "bookkeeping", "tally"]),
    ("legal", "Lawyer / legal documents", "Business", False, 1000, 20000, "per matter", ["lawyer", "advocate", "notary", "rent agreement", "legal notice", "affidavit"]),
    ("it-support", "Computer / IT support", "Business", True, 300, 2500, "per visit", ["computer repair", "laptop repair", "printer", "wifi", "it support", "cctv", "networking"]),
    ("signage", "Signboard / printing", "Business", True, 2000, 40000, "per job", ["signboard", "board", "printing", "flex", "glow sign", "shop board"]),
    ("office-cleaning", "Office / shop cleaning", "Cleaning", True, 1500, 15000, "per visit", ["office cleaning", "shop cleaning", "restaurant cleaning", "commercial cleaning"]),
    ("delivery", "Delivery / errands", "Errands", True, 80, 600, "per trip", ["delivery", "courier", "pick up", "drop", "errand", "sāmān pahuchana", "parcel"]),
    ("tailor", "Tailor", "Daily help", True, 200, 3000, "per item", ["tailor", "darzi", "stitching", "alteration", "blouse"]),
    ("pet-care", "Pet care / grooming", "Daily help", True, 300, 2500, "per visit", ["dog walker", "pet grooming", "pet sitter", "dog training", "vet at home"]),
    ("gardener", "Gardener", "Home repair", True, 300, 2000, "per visit", ["gardener", "mali", "plants", "garden"]),
    # Finance, office & work from home
    ("field-verification", "Field verification / loan PD", "Finance & office", True, 300, 1000, "per case", ["field verification", "fi", "cpv", "pd", "personal discussion", "loan verification", "residence verification", "office verification", "kyc visit", "document pickup", "field work", "field executive"]),
    ("data-entry", "Data entry / typing", "Work from home", False, 300, 3000, "per task", ["data entry", "typing", "copy paste", "form filling", "excel entry", "pdf to word", "typist"]),
    ("telecalling", "Tele-calling / customer support", "Work from home", False, 500, 12000, "per month", ["telecalling", "tele calling", "telecaller", "calling", "customer support", "customer care", "lead calling", "bpo"]),
    ("virtual-assistant", "Virtual assistant", "Work from home", False, 500, 15000, "per month", ["virtual assistant", "va", "assistant", "back office", "email management", "admin support"]),
    ("excel-analyst", "Excel / MIS / data analysis", "Work from home", False, 500, 10000, "per report", ["excel", "mis", "dashboard", "power bi", "data analysis", "business analyst", "ba", "reports", "pivot", "analytics"]),
    ("other", "Other help", "Other", True, 200, 3000, "per job", []),
]


# ───────── storefront: icons, fixed-price packages, cities ─────────
# Packages are starting prices the customer sees upfront (the pro confirms extras, e.g. spare parts, before starting).

ICON = {"plumber": "🚰", "electrician": "💡", "carpenter": "🪚", "ac-repair": "❄️", "appliance-repair": "🔧", "painter": "🎨",
        "pest-control": "🪳", "deep-cleaning": "🧽", "maid": "🧹", "cook": "🍳", "driver": "🚗", "babysitter": "🧸",
        "elder-care": "🤝", "movers": "📦", "laundry": "👕", "car-wash": "🚿", "mechanic": "🛠️", "salon-women": "💅",
        "salon-men": "💈", "mehendi": "🌿", "makeup": "💄", "massage": "💆", "yoga": "🧘", "tutor": "📚",
        "music-teacher": "🎵", "language": "🗣️", "photographer": "📷", "caterer": "🍽️", "decorator": "🎈", "pandit": "🪔",
        "dj": "🎧", "website": "🌐", "graphic-design": "✏️", "social-media": "📱", "video-editing": "🎬",
        "google-listing": "📍", "accounting": "🧾", "legal": "⚖️", "it-support": "💻", "signage": "🪧",
        "office-cleaning": "🏢", "delivery": "🛵", "tailor": "🧵", "pet-care": "🐾", "gardener": "🌱", "other": "✨",
        "field-verification": "🗂️", "data-entry": "⌨️", "telecalling": "☎️", "virtual-assistant": "🧑‍💻", "excel-analyst": "📊"}

GROUP_TINT = {"Home repair": "#FFF1E6", "Appliances": "#E8F3FF", "Cleaning": "#E9F9EF", "Daily help": "#FFF6DB",
              "Moving": "#F1ECFF", "Vehicles": "#EEF1F5", "Beauty": "#FFEAF2", "Wellness": "#E6F7F5", "Learning": "#EEF0FF",
              "Events & media": "#FFF0E0", "Digital": "#E8F6FF", "Business": "#F2F2F2", "Errands": "#FFF4E5", "Other": "#F5F0E8",
              "Finance & office": "#EEF6EA", "Work from home": "#EAF2FF"}

MENU = {
    "plumber": [("Tap / mixer repair", 199, "Fix a leaking or jammed tap"), ("Blockage removal", 349, "Sink, basin or drain"),
                ("Toilet / flush repair", 299, "Leaks, flush tank, seat"), ("Water tank cleaning", 899, "Up to 1000 litres")],
    "electrician": [("Switch / socket repair", 149, "Per point, includes testing"), ("Fan installation", 249, "Ceiling or wall fan"),
                    ("Light / tubelight fitting", 199, "Up to 2 fittings"), ("Wiring check & MCB", 399, "Find and fix a fault")],
    "carpenter": [("Door / hinge repair", 249, "Alignment, lock, hinges"), ("Furniture assembly", 499, "Bed, table, wardrobe"),
                  ("Drawer / channel repair", 299, "Kitchen or wardrobe")],
    "ac-repair": [("AC service (split/window)", 549, "Jet wash of filters & coil"), ("AC not cooling — check-up", 349, "Diagnosis, repair quoted"),
                  ("Gas refill", 2499, "Includes leak test"), ("AC installation", 1499, "Split AC, standard fitting")],
    "appliance-repair": [("Washing machine repair", 399, "Check-up, parts extra"), ("Fridge repair", 399, "Check-up, parts extra"),
                         ("RO / water purifier service", 449, "Filter check & cleaning"), ("Geyser repair", 349, "Check-up, parts extra")],
    "painter": [("1 room repaint", 4999, "Up to 120 sq ft walls, 2 coats"), ("Full 1 BHK repaint", 14999, "Walls & ceiling"),
                ("Waterproofing check", 499, "Inspection & quote")],
    "pest-control": [("Cockroach control", 999, "Kitchen + bathrooms, 1 BHK"), ("Termite treatment", 2499, "1 BHK, drill-fill-seal"),
                     ("Bed bug treatment", 1499, "2 visits")],
    "deep-cleaning": [("Bathroom deep clean", 499, "Per bathroom"), ("Kitchen deep clean", 1199, "Including chimney exterior"),
                      ("Full home — 1 BHK", 2999, "Every room, kitchen & bathrooms"), ("Sofa cleaning", 599, "Up to 5 seats")],
    "maid": [("Trial day", 499, "One day of cleaning & dishes"), ("Monthly part-time", 4999, "2 hours a day")],
    "cook": [("Trial meal", 499, "One meal for up to 4"), ("Monthly cook — 1 meal/day", 5999, "Veg or non-veg")],
    "driver": [("Driver for 8 hours", 799, "In city, your car"), ("Outstation per day", 1299, "Plus food & stay")],
    "salon-women": [("Waxing — full arms & legs", 699, "Honey or Rica"), ("Facial & cleanup", 999, "Skin-type based"),
                    ("Manicure + pedicure", 899, "With scrub & massage")],
    "salon-men": [("Haircut", 249, "At home"), ("Haircut + beard", 349, "At home")],
    "massage": [("Full body massage — 60 min", 1199, "Swedish or deep tissue"), ("Physiotherapy session", 799, "45 minutes")],
    "tutor": [("Demo class", 0, "Free first class"), ("Monthly — 3 days a week", 3999, "Classes 1–10, one subject")],
    "photographer": [("Product / food shoot", 2999, "20 edited photos"), ("Event photography — 4 hours", 7999, "Edited photos in 3 days")],
    "website": [("Business website", 6999, "Up to 5 pages, mobile-ready"), ("Google Business profile setup", 1999, "Verified listing")],
    "it-support": [("Laptop / PC repair visit", 399, "Diagnosis, parts extra"), ("Wi-Fi / printer setup", 349, "Home or office")],
    "movers": [("Within city — 1 BHK", 6999, "Packing, truck, unpacking"), ("Mini move (few items)", 1999, "Tempo + 2 helpers")],
    "car-wash": [("Exterior wash at home", 349, "Hatchback / sedan"), ("Interior + exterior", 799, "Vacuum & polish")],
    "mehendi": [("Both hands — front", 599, "Arabic or simple"), ("Bridal mehendi", 4999, "Hands & feet")],
    "pandit": [("Griha pravesh / satyanarayan puja", 2100, "Samagri extra")],
    "tailor": [("Blouse stitching", 499, "With lining"), ("Alteration (per item)", 149, "Pick-up & drop")],
    "pet-care": [("Dog grooming at home", 999, "Bath, trim, nails"), ("Dog walking — monthly", 2999, "Once a day")],
    "gardener": [("Garden / balcony maintenance", 399, "Per visit, up to 2 hours")],
    "accounting": [("GST return filing (monthly)", 799, "GSTR-1 + 3B, small business"), ("ITR filing — salaried", 999, "Form 16, one employer"),
                   ("Monthly bookkeeping (Tally / Zoho)", 2999, "Up to 150 entries a month")],
    "field-verification": [("Residence / office verification", 400, "One visit + report with photos"),
                           ("Loan PD (personal discussion)", 700, "Visit, discussion & written report"), ("Document pick-up", 250, "Within city")],
    "data-entry": [("Data entry — 500 rows", 499, "Excel / Google Sheets"), ("Typing — 20 pages", 599, "Hindi or English")],
    "telecalling": [("Calling — 200 leads", 999, "Script, call notes in a sheet"), ("Part-time tele-caller — monthly", 7999, "4 hours a day")],
    "virtual-assistant": [("VA — 10 hours", 1999, "Email, scheduling, research"), ("VA — monthly part-time", 9999, "2 hours a day")],
    "excel-analyst": [("Excel / MIS report", 999, "Clean data, pivots, charts"), ("Power BI dashboard", 3999, "Connected to your sheets")],
}

# Services people need again: days after which we send a friendly "time for the next one?" reminder
REPEAT = {"pest-control": 90, "ac-repair": 120, "deep-cleaning": 60, "salon-women": 30, "salon-men": 30, "car-wash": 30,
          "appliance-repair": 180, "massage": 30, "pet-care": 45, "gardener": 30, "accounting": 30}

CITIES = ["Mumbai", "Delhi", "Bengaluru", "Hyderabad", "Chennai", "Kolkata", "Pune", "Ahmedabad", "Jaipur", "Lucknow",
          "Surat", "Chandigarh", "Indore", "Bhopal", "Nagpur", "Kochi", "Coimbatore", "Vadodara", "Noida", "Gurugram",
          "Thane", "Navi Mumbai", "Ghaziabad", "Patna", "Bhubaneswar", "Visakhapatnam", "Nashik", "Ludhiana", "Kanpur", "Goa"]

SLOTS = [("08-10", "8–10 AM"), ("10-12", "10 AM–12"), ("12-14", "12–2 PM"), ("14-16", "2–4 PM"), ("16-18", "4–6 PM"), ("18-20", "6–8 PM")]


def packages(slug: str, pmin: float, pmax: float, unit: str) -> list[dict]:
    rows = MENU.get(slug) or []
    if rows:
        return [{"name": n, "price": float(p), "desc": d} for n, p, d in rows]
    return [{"name": "Visit & quote", "price": float(pmin), "desc": f"The pro inspects and confirms the final price ({unit})"},
            {"name": "Standard job", "price": float(round((pmin + pmax) / 2 / 50) * 50 or pmin),
             "desc": f"Typical job, {unit}. Final price agreed before work starts"}]
