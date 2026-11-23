"""Initial company, market, offering and role vocabulary."""
import re

STOP_WORDS = frozenset("""
a an the and or at to for of from in on by with as is are was were be been that this
we our us they their it its you your through across into can will have has all more
company companies private limited pvt llp ltd inc india indian linkedin followers
http https www com amp leading leader best global high world quality solutions
solution service services provide provides providing offer offers offering clients
customers experience business businesses industry industries technology technologies
team years dedicated help helps helping make making work working trusted commitment
turn take together coming came bring brings
based out etc located location address deals dealing effective timely delivery
established incorporated incepted diverse different various range wide array
products product manufacturer manufacturing distributor distributing trader trading
wholesaler wholesaling supplier supplying center centre works enterprises group
government rules follows also regulations customer satisfaction information
andhra pradesh arunachal assam bihar chhattisgarh goa gujarat haryana himachal
jharkhand karnataka kerala ladakh madhya maharashtra manipur meghalaya mizoram
nagaland odisha orissa punjab rajasthan sikkim tamil nadu tamilnadu telangana
tripura uttar uttarakhand uttaranchal bengal jammu kashmir puducherry
""".split())

CITY_ALIASES = {
    "ahmedabad": "ahmedabad", "ahmadabad": "ahmedabad", "allahabad": "prayagraj",
    "prayagraj": "prayagraj", "bangalore": "bengaluru", "bengaluru": "bengaluru",
    "chandigarh": "chandigarh", "chennai": "chennai", "coimbatore": "coimbatore",
    "delhi": "delhi ncr", "faridabad": "delhi ncr", "ghaziabad": "delhi ncr",
    "gurgaon": "delhi ncr", "gurugram": "delhi ncr", "noida": "delhi ncr",
    "hyderabad": "hyderabad", "secunderabad": "hyderabad", "indore": "indore",
    "jaipur": "jaipur", "jalandhar": "jalandhar", "kochi": "kochi",
    "cochin": "kochi", "kolkata": "kolkata", "calcutta": "kolkata",
    "lucknow": "lucknow", "ludhiana": "ludhiana", "mumbai": "mumbai",
    "bombay": "mumbai", "thane": "mumbai", "mysore": "mysuru", "mysuru": "mysuru",
    "nagpur": "nagpur", "nashik": "nashik", "patna": "patna", "pune": "pune",
    "surat": "surat", "vadodara": "vadodara", "vizag": "visakhapatnam",
    "visakhapatnam": "visakhapatnam", "trivandrum": "thiruvananthapuram",
    "thiruvananthapuram": "thiruvananthapuram",
}
CITY_PATTERN = re.compile(r"\b(" + "|".join(CITY_ALIASES) + r")\b")
STOP_WORDS = STOP_WORDS.union(CITY_ALIASES)
LEGAL_SUFFIX = re.compile(r"(?: (?:pvt|private|limited|ltd|llp|inc|opc|india))+$")
LOCAL_TERMS = {"dental", "dentist", "salon", "restaurant", "spa", "catering", "clinic"}
LOCAL_INDUSTRIES = {"dentists", "medical practices", "restaurants", "personal care services"}
INDUSTRY_ALIASES = {"information technology services": "it services and it consulting"}

ROLE_PATTERNS = {
    "software engineering": r"(?:software|backend|front end|frontend|full stack|ios|android|react|node js|web) (?:developers?|engineers?)",
    "mechanical engineering": r"mechanical (?:design )?(?:engineers?|engineering)|robotics engineers?",
    "sales": r"(?:sales|tele sales|telesales) (?:tele )?(?:executives?|associates?|managers?)|business development executives?|lead generation specialists?",
    "marketing": r"digital marketing (?:experts?|specialists?|executives?)|marketing executives?|social media managers?",
    "education": r"english faculty|educators?|academic counsellors?|instructors?|teachers?",
    "video editing": r"video editors?",
    "production operations": r"(?:production|manufacturing) (?:managers?|supervisors?)|(?:manager|supervisor) production",
    "recruiting": r"hr interns?|recruiters?|talent acquisition specialists?",
    "accounting": r"accountants?|accounting associates?|articled assistants?",
}
ROLE_PATTERNS = {
    role: re.compile(r"\b(?:" + pattern + r")\b")
    for role, pattern in ROLE_PATTERNS.items()
}
# Specific operating capabilities that imply a plausible occupation.
TALENT_CAPABILITIES = {
    "software engineering": {"software development", "web development", "mobile app", "application development"},
    "marketing": {"digital marketing", "seo", "content marketing"},
    "visual design": {"graphic design", "visual design", "brand identity"},
    "photography": {"wedding photography", "event photography", "product photography", "portrait photography"},
    "video production": {"video production", "video editing", "film production"},
    "mechanical engineering": {"mechanical design", "machine design", "industrial automation"},
    "civil engineering": {"civil engineering", "structural engineering", "structural design"},
    "dental care": {"dental care", "dental implants", "root canal", "dental clinic"},
    "accounting": {"chartered accountants", "tax audit", "financial accounting", "statutory audit"},
    "medical coding": {"medical coding", "medical billing"},
    "recruiting": {"talent acquisition", "executive search", "staffing recruitment"},
    "food service": {"outdoor catering", "event catering", "corporate catering"},
}
# Canonical offerings are based on explicit phrases in company descriptions.
OFFERING_ALIASES = {
    "search engine optimization": ("search engine optimization", "search engine optimisation", "seo"),
    "digital marketing": ("digital marketing", "online marketing", "internet marketing"),
    "social media marketing": ("social media marketing", "social media management", "social media advertising"),
    "web development": ("web development", "website development", "website design and development"),
    "mobile app development": ("mobile app development", "mobile application development", "android app development", "ios app development"),
    "software development": ("software development", "software engineering", "custom software development"),
    "graphic design": ("graphic design", "graphic designing", "graphics design"),
    "branding": ("brand strategy", "branding services", "brand identity"),
    "video production": ("video production", "film production", "video editing"),
    "wedding photography": ("wedding photography", "wedding photographer", "wedding photographers"),
    "event photography": ("event photography", "event photographer"),
    "dental implants": ("dental implants", "dental implant"),
    "medical coding": ("medical coding", "medical billing and coding"),
    "medical billing": ("medical billing", "medical billing services"),
    "talent acquisition": ("talent acquisition", "recruitment services", "recruiting services", "staffing services"),
    "structural design": ("structural engineering", "structural design", "structural engineers"),
    "tax services": ("tax audit", "taxation services", "tax consulting"),
    "industrial automation": ("industrial automation", "factory automation"),
    "event management": ("event management", "event planning", "event organisers", "event organizers"),
    "interior design": ("interior design", "interior designing", "interior designers"),
}
OFFERING_ROLES = {
    "search engine optimization": "marketing", "digital marketing": "marketing",
    "social media marketing": "marketing", "web development": "software engineering",
    "mobile app development": "software engineering", "software development": "software engineering",
    "graphic design": "visual design", "branding": "visual design",
    "video production": "video production", "wedding photography": "photography",
    "event photography": "photography", "dental implants": "dental care",
    "medical coding": "medical coding", "medical billing": "medical coding",
    "talent acquisition": "recruiting", "structural design": "civil engineering",
    "tax services": "accounting", "industrial automation": "mechanical engineering",
}
BUSINESS_MODELS = {
    "recruiter": ("recruitment agency", "recruitment services", "staffing services"),
    "manufacturer": ("manufacturer", "manufacturing"),
    "distributor": ("distributor", "wholesaler", "wholesale", "trading"),
    "agency": ("marketing agency", "advertising agency", "digital agency"),
}
CUSTOMER_SEGMENTS = {
    "businesses": ("b2b", "business to business", "enterprise clients", "enterprise customers"),
    "consumers": ("b2c", "business to consumer", "individual consumers"),
}
HIRING = re.compile(
    r"\b(?:we(?:['’]re|\s+are)\s+(?:actively\s+)?hiring|now hiring|hiring alert|join our team)\b",
    re.I,
)
ROLE_LABEL = re.compile(
    r"\b(?:position|role|job title|open roles?)\s*[:\-]\s*([^.!?\n|]{1,120})",
    re.I,
)
MARKET_LABEL = re.compile(
    r"\b(?:work location|job location|location|based in)\s*[:\-]?\s*([^.!?\n|]{1,85})",
    re.I,
)
THIRD_PARTY = re.compile(r"\b(?:our client|on behalf of|third party payroll)\b", re.I)


