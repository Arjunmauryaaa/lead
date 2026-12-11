"""Business categories (with OpenStreetMap tags) and a worldwide city list for autopilot."""

# key -> (label, group, [osm (key, value) selectors], [synonyms])
CATEGORIES: dict[str, tuple[str, str, list[tuple[str, str]], list[str]]] = {
    # Food & hospitality
    "restaurant": ("Restaurants", "Food & Hospitality", [("amenity", "restaurant")], ["restaurants", "dining", "eatery"]),
    "cafe": ("Cafes", "Food & Hospitality", [("amenity", "cafe")], ["coffee", "coffee shop", "cafes"]),
    "bakery": ("Bakeries", "Food & Hospitality", [("shop", "bakery"), ("shop", "pastry")], ["bakeries", "cake shop"]),
    "bar": ("Bars & Pubs", "Food & Hospitality", [("amenity", "bar"), ("amenity", "pub")], ["pub", "pubs", "bars", "lounge"]),
    "hotel": ("Hotels", "Food & Hospitality", [("tourism", "hotel"), ("tourism", "guest_house"), ("tourism", "motel")], ["hotels", "guest house", "motel", "resort", "homestay"]),
    "caterer": ("Caterers", "Food & Hospitality", [("craft", "caterer")], ["catering", "caterers"]),
    # Health
    "dentist": ("Dentists", "Health & Wellness", [("amenity", "dentist"), ("healthcare", "dentist")], ["dental", "dental clinic", "dentists"]),
    "clinic": ("Clinics & Doctors", "Health & Wellness", [("amenity", "clinic"), ("amenity", "doctors")], ["clinic", "doctor", "doctors", "medical", "hospital"]),
    "physio": ("Physiotherapists", "Health & Wellness", [("healthcare", "physiotherapist")], ["physiotherapy", "physio", "chiropractor"]),
    "pharmacy": ("Pharmacies", "Health & Wellness", [("amenity", "pharmacy")], ["chemist", "pharmacies", "drugstore"]),
    "optician": ("Opticians", "Health & Wellness", [("shop", "optician")], ["optical", "eyewear", "optometrist"]),
    "veterinary": ("Veterinary", "Health & Wellness", [("amenity", "veterinary")], ["vet", "vets", "animal hospital", "pet clinic"]),
    "gym": ("Gyms & Fitness", "Health & Wellness", [("leisure", "fitness_centre"), ("leisure", "sports_centre")], ["gym", "gyms", "fitness", "crossfit", "yoga studio"]),
    "salon": ("Salons & Beauty", "Health & Wellness", [("shop", "hairdresser"), ("shop", "beauty")], ["salon", "hair salon", "beauty", "barber", "spa", "nail"]),
    "spa": ("Spas & Massage", "Health & Wellness", [("leisure", "spa"), ("shop", "massage"), ("amenity", "spa")], ["massage", "wellness center"]),
    # Professional services (B2B — great for lead automation)
    "lawyer": ("Law Firms", "Professional Services", [("office", "lawyer")], ["lawyer", "lawyers", "attorney", "law firm", "advocate", "legal"]),
    "accountant": ("Accountants", "Professional Services", [("office", "accountant"), ("office", "tax_advisor")], ["accounting", "ca", "chartered accountant", "tax", "bookkeeping", "cpa"]),
    "real_estate": ("Real Estate Agents", "Professional Services", [("office", "estate_agent")], ["real estate", "realtor", "property", "estate agent", "realty", "broker"]),
    "insurance": ("Insurance Agents", "Professional Services", [("office", "insurance")], ["insurance agency", "insurance broker"]),
    "financial": ("Financial Advisors", "Professional Services", [("office", "financial"), ("office", "financial_advisor")], ["finance", "wealth management", "investment", "loan"]),
    "consultant": ("Consultants", "Professional Services", [("office", "consulting")], ["consulting", "consultancy", "business consultant"]),
    "architect": ("Architects", "Professional Services", [("office", "architect")], ["architecture", "architects"]),
    "interior": ("Interior Designers", "Professional Services", [("shop", "interior_decoration"), ("craft", "interior_decorator")], ["interior design", "interior designer", "interiors"]),
    "it_company": ("IT & Software Companies", "Professional Services", [("office", "it"), ("office", "company"), ("office", "telecommunication")], ["software", "it company", "it services", "tech company", "saas"]),
    "marketing_agency": ("Agencies", "Professional Services", [("office", "advertising_agency")], ["advertising", "agency", "marketing agency"]),
    "recruitment": ("Recruitment Agencies", "Professional Services", [("office", "employment_agency")], ["staffing", "recruiter", "hr agency", "placement"]),
    "travel_agency": ("Travel Agencies", "Professional Services", [("shop", "travel_agency"), ("office", "travel_agent")], ["travel", "tour operator", "tours"]),
    # Education
    "school": ("Schools", "Education", [("amenity", "school")], ["schools", "academy"]),
    "coaching": ("Coaching & Tuition", "Education", [("amenity", "training"), ("office", "educational_institution"), ("amenity", "language_school")], ["tuition", "coaching", "training institute", "language school", "tutor"]),
    "driving_school": ("Driving Schools", "Education", [("amenity", "driving_school")], ["driving lessons"]),
    "kindergarten": ("Preschools", "Education", [("amenity", "kindergarten"), ("amenity", "childcare")], ["preschool", "daycare", "childcare", "nursery"]),
    # Retail
    "clothing": ("Clothing & Boutiques", "Retail", [("shop", "clothes"), ("shop", "boutique"), ("shop", "fashion")], ["boutique", "fashion", "apparel", "clothes"]),
    "jewelry": ("Jewellers", "Retail", [("shop", "jewelry")], ["jewellery", "jeweller", "jewelers"]),
    "furniture": ("Furniture Stores", "Retail", [("shop", "furniture")], ["furniture store", "home decor"]),
    "electronics": ("Electronics & Mobile", "Retail", [("shop", "electronics"), ("shop", "mobile_phone"), ("shop", "computer")], ["mobile shop", "computer store", "electronics store"]),
    "florist": ("Florists", "Retail", [("shop", "florist")], ["flowers", "flower shop"]),
    "pet_store": ("Pet Stores", "Retail", [("shop", "pet"), ("shop", "pet_grooming")], ["pet shop", "pet grooming"]),
    "supermarket": ("Grocery & Supermarkets", "Retail", [("shop", "supermarket"), ("shop", "convenience")], ["grocery", "supermarket", "kirana"]),
    # Home & trades
    "car_dealer": ("Car Dealers", "Automotive", [("shop", "car")], ["car showroom", "auto dealer", "dealership"]),
    "car_repair": ("Car Repair & Garages", "Automotive", [("shop", "car_repair"), ("shop", "tyres")], ["garage", "mechanic", "auto repair", "car service"]),
    "plumber": ("Plumbers", "Home Services", [("craft", "plumber")], ["plumbing"]),
    "electrician": ("Electricians", "Home Services", [("craft", "electrician")], ["electrical contractor"]),
    "builder": ("Builders & Contractors", "Home Services", [("craft", "builder"), ("office", "construction_company")], ["construction", "contractor", "builder", "renovation"]),
    "hvac": ("HVAC & Roofing", "Home Services", [("craft", "hvac"), ("craft", "roofer")], ["roofing", "air conditioning", "heating"]),
    "cleaning": ("Cleaning Services", "Home Services", [("craft", "cleaning"), ("shop", "dry_cleaning"), ("shop", "laundry")], ["cleaners", "laundry", "dry cleaning", "pest control"]),
    "photographer": ("Photographers & Studios", "Creative", [("craft", "photographer"), ("shop", "photo")], ["photography", "photo studio", "wedding photographer"]),
    "event": ("Event & Wedding Venues", "Creative", [("amenity", "events_venue"), ("amenity", "conference_centre")], ["wedding", "event planner", "banquet", "venue"]),
    "manufacturer": ("Manufacturers & Industry", "Industry", [("man_made", "works"), ("industrial", "factory"), ("office", "manufacturer")], ["factory", "manufacturing", "industrial", "exporter"]),
    "logistics": ("Logistics & Courier", "Industry", [("office", "logistics"), ("office", "courier"), ("amenity", "courier")], ["courier", "shipping", "freight", "transport", "movers"]),
}

GROUPS = sorted({v[1] for v in CATEGORIES.values()})


def resolve_category(text: str) -> str | None:
    """Map free text ('dental clinic', 'Realtors') to a category key, or None."""
    t = text.strip().lower()
    if not t:
        return None
    if t in CATEGORIES:
        return t
    for key, (label, _, _, syn) in CATEGORIES.items():
        if t == label.lower() or t in syn or t.rstrip("s") in syn or t == key.replace("_", " "):
            return key
    for key, (label, _, _, syn) in CATEGORIES.items():
        hay = [label.lower(), key.replace("_", " "), *syn]
        if any(t in h or h in t for h in hay if len(h) > 3):
            return key
    return None


def category_label(key_or_text: str) -> str:
    return CATEGORIES[key_or_text][0] if key_or_text in CATEGORIES else key_or_text.title()


# Autopilot targets: (city, country, region). Spread across every continent.
CITIES: list[tuple[str, str, str]] = [
    # India
    *[(c, "India", "South Asia") for c in [
        "Mumbai", "Delhi", "Bengaluru", "Hyderabad", "Chennai", "Pune", "Kolkata", "Ahmedabad", "Jaipur",
        "Surat", "Lucknow", "Indore", "Chandigarh", "Kochi", "Coimbatore", "Nagpur", "Vadodara", "Noida",
        "Gurugram", "Bhopal", "Visakhapatnam", "Goa"]],
    *[(c, "Pakistan", "South Asia") for c in ["Karachi", "Lahore", "Islamabad"]],
    *[(c, "Bangladesh", "South Asia") for c in ["Dhaka"]],
    *[(c, "Sri Lanka", "South Asia") for c in ["Colombo"]],
    *[(c, "Nepal", "South Asia") for c in ["Kathmandu"]],
    # Middle East
    *[(c, "United Arab Emirates", "Middle East") for c in ["Dubai", "Abu Dhabi", "Sharjah"]],
    *[(c, "Saudi Arabia", "Middle East") for c in ["Riyadh", "Jeddah"]],
    *[(c, "Qatar", "Middle East") for c in ["Doha"]],
    *[(c, "Oman", "Middle East") for c in ["Muscat"]],
    *[(c, "Kuwait", "Middle East") for c in ["Kuwait City"]],
    *[(c, "Bahrain", "Middle East") for c in ["Manama"]],
    *[(c, "Israel", "Middle East") for c in ["Tel Aviv"]],
    *[(c, "Turkey", "Middle East") for c in ["Istanbul", "Ankara"]],
    # North America
    *[(c, "United States", "North America") for c in [
        "New York", "Los Angeles", "Chicago", "Houston", "Phoenix", "Philadelphia", "San Antonio", "San Diego",
        "Dallas", "Austin", "Miami", "Atlanta", "Seattle", "Denver", "Boston", "Las Vegas", "San Francisco",
        "Orlando", "Tampa", "Charlotte", "Nashville", "Portland", "Minneapolis", "Detroit"]],
    *[(c, "Canada", "North America") for c in ["Toronto", "Vancouver", "Montreal", "Calgary", "Ottawa", "Edmonton"]],
    *[(c, "Mexico", "Latin America") for c in ["Mexico City", "Guadalajara", "Monterrey"]],
    # Europe
    *[(c, "United Kingdom", "Europe") for c in ["London", "Manchester", "Birmingham", "Leeds", "Glasgow", "Edinburgh", "Bristol", "Liverpool"]],
    *[(c, "Ireland", "Europe") for c in ["Dublin"]],
    *[(c, "Germany", "Europe") for c in ["Berlin", "Munich", "Hamburg", "Frankfurt", "Cologne"]],
    *[(c, "France", "Europe") for c in ["Paris", "Lyon", "Marseille"]],
    *[(c, "Netherlands", "Europe") for c in ["Amsterdam", "Rotterdam"]],
    *[(c, "Spain", "Europe") for c in ["Madrid", "Barcelona", "Valencia"]],
    *[(c, "Italy", "Europe") for c in ["Rome", "Milan"]],
    *[(c, "Portugal", "Europe") for c in ["Lisbon"]],
    *[(c, "Belgium", "Europe") for c in ["Brussels"]],
    *[(c, "Switzerland", "Europe") for c in ["Zurich", "Geneva"]],
    *[(c, "Austria", "Europe") for c in ["Vienna"]],
    *[(c, "Sweden", "Europe") for c in ["Stockholm"]],
    *[(c, "Denmark", "Europe") for c in ["Copenhagen"]],
    *[(c, "Norway", "Europe") for c in ["Oslo"]],
    *[(c, "Finland", "Europe") for c in ["Helsinki"]],
    *[(c, "Poland", "Europe") for c in ["Warsaw", "Krakow"]],
    *[(c, "Czechia", "Europe") for c in ["Prague"]],
    *[(c, "Greece", "Europe") for c in ["Athens"]],
    # Asia Pacific
    *[(c, "Singapore", "Asia Pacific") for c in ["Singapore"]],
    *[(c, "Malaysia", "Asia Pacific") for c in ["Kuala Lumpur"]],
    *[(c, "Thailand", "Asia Pacific") for c in ["Bangkok"]],
    *[(c, "Indonesia", "Asia Pacific") for c in ["Jakarta", "Bali"]],
    *[(c, "Philippines", "Asia Pacific") for c in ["Manila"]],
    *[(c, "Vietnam", "Asia Pacific") for c in ["Ho Chi Minh City", "Hanoi"]],
    *[(c, "Japan", "Asia Pacific") for c in ["Tokyo", "Osaka"]],
    *[(c, "South Korea", "Asia Pacific") for c in ["Seoul"]],
    *[(c, "Hong Kong", "Asia Pacific") for c in ["Hong Kong"]],
    *[(c, "Australia", "Oceania") for c in ["Sydney", "Melbourne", "Brisbane", "Perth", "Adelaide"]],
    *[(c, "New Zealand", "Oceania") for c in ["Auckland", "Wellington"]],
    # Africa
    *[(c, "South Africa", "Africa") for c in ["Johannesburg", "Cape Town", "Durban"]],
    *[(c, "Nigeria", "Africa") for c in ["Lagos", "Abuja"]],
    *[(c, "Kenya", "Africa") for c in ["Nairobi"]],
    *[(c, "Egypt", "Africa") for c in ["Cairo"]],
    *[(c, "Morocco", "Africa") for c in ["Casablanca"]],
    *[(c, "Ghana", "Africa") for c in ["Accra"]],
    # Latin America
    *[(c, "Brazil", "Latin America") for c in ["São Paulo", "Rio de Janeiro"]],
    *[(c, "Argentina", "Latin America") for c in ["Buenos Aires"]],
    *[(c, "Colombia", "Latin America") for c in ["Bogotá", "Medellín"]],
    *[(c, "Chile", "Latin America") for c in ["Santiago"]],
    *[(c, "Peru", "Latin America") for c in ["Lima"]],
]

REGIONS = sorted({r for _, _, r in CITIES})
