"""JobRadar v2: polls ~5,000 company job boards directly (no Claude, no browser) and catches new entry-level
postings in Aryan's target roles within one sweep of publication (Mon-Fri: hourly 8am-6pm ET, every 2 h overnight).

Run:   python jobradar.py               one sweep, 24-hour window (scheduled Mon-Fri: hourly 8am-6pm ET, every 2 h 8pm-8am ET)
       python jobradar.py --dry-run     no push, no state update
       python jobradar.py --only greenhouse,ashby   limit to some ATS types (testing)
Env:   NTFY_TOPIC=<secret topic>        phone push via the free ntfy app (optional)
Files: companies.csv (company,ats,slug,site,lca)  careers.csv (company,url,lca,source)  state.json  sponsors.csv (optional)
Out:   out/jobs-YYYY-MM-DD.md  full JDs of every kept posting today (the file you hand to Claude)
       out/latest.md  last sweep summary     out/history.csv  posting-time log
"""
import sys
import csv, json, os, re, time, html, argparse, urllib.request, urllib.error, urllib.parse, concurrent.futures as cf
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36 JobRadar/2",
      "Accept": "application/json, text/html;q=0.9"}
from zoneinfo import ZoneInfo
from eligibility import verdict as elig_verdict  # sentence-level work-authorization gate (10 Nov 2026)
ET = ZoneInfo("America/New_York")  # was a fixed UTC-4, which reads an hour late after daylight saving ends
WINDOW_H = 24

# ---------------- targeting ----------------
TITLE_OK = re.compile(
    r"\banalyst\b|analytics|business intelligence|\bbi\b|decision scien|data scien|machine learning|\bml\b|\bai\b|"
    r"applied scien|research (associate|assistant|professional|specialist|scientist|fellow)|predoc|pre-doc|statistic|"
    r"biostatistic|econometric|economist|quantitative|\bquant\b|model (risk|validation|evaluation|developer)|"
    r"risk (model|scientist)|data engineer|analytics engineer|data (quality|validation|governance|specialist|associate)|"
    r"insights|reporting|forecast|actuarial analyst|strategy (associate|analytics)|evaluation|\bllms?\b|\bnlp\b|"
    r"new grad|early career|graduate program|rotational|development program|associate,? data|junior data|"
    r"forward[- ]deployed|deploy(ment|ed) engineer|automation|transformation|agentic|generative|\bgen ?ai\b|"
    r"prompt engineer|"
    r"(delivery|success|solutions?|implementation|deployment|onboarding|customer|technical|product)( and \w+)? (associate|strategist)|"
    r"associate,? (deployment|solutions?|implementation|delivery|product|technical)", re.I)  # 23 Nov: builder family; 10 Dec: associate roles
CORE = re.compile(  # his target families: these can be HOT; any other TITLE_OK match is "broad" (max MAYBE)
    r"data (analyst|scien|engineer|analytics|quality|validation)|business intelligence|\bbi (analyst|developer|engineer)|"
    r"analytics (analyst|engineer|associate|specialist|consultant)|(decision|product|marketing|growth|insights|reporting|pricing|"
    r"investment|portfolio|performance|research|statistical|quantitative|risk|credit risk|market risk|fraud|model risk|"
    r"healthcare data|financial data|strategy) analy|decision scien|quantitative|\bquant\b|model (risk|validation|development)|"
    r"risk (model|analytics|scien)|machine learning|\bml\b|applied scien|\bai (engineer|scientist|evaluation)|\bllms?\b|\bnlp\b|"
    r"statistician|biostatistic|econometric|economist|research (associate|assistant|professional|data|scientist)|predoc|pre-doc|"
    r"analytics|data science|\bai/ml\b|"
    # 10 Dec 2026 (Aryan): associate and customer-facing tech roles (a recruiter brought Ketryx's Delivery and Success
    # Associate - Enterprise); year gates in classify() still apply
    r"(delivery|success|solutions|implementation|deployment)( and \w+)? (associate|strategist)|associate,? (deployment|solutions|implementation|delivery)", re.I)
TITLE_BAD = re.compile(
    r"\blead\b|leader|expert|\bavp\b|manager|director|principal|distinguished|staff|\bhead\b|\bvp\b|vice president|"
    r"\bchief\b|partner\b|co-op|\bcoop\b|summer 20|\b20\d\d[ -]?(summer|fall|spring|winter|autumn)\b|(fall|spring|winter|autumn) 20\d\d|"
    r"graduate assistant|student (worker|employment|assistant)|\biii\b|\biv\b|level [3-5]|"  # 25 Nov 2026: year-first terms ("2027 Summer")
    r"\b[3-5]\b(?!\d)|architect|sales|recruit|counsel|attorney|paralegal|account exec|nurse|\brn\b|physician|pharmac|"
    r"security analyst|cyber|soc analyst|threat|penetration|help ?desk|service desk|desktop|network|technician|"
    r"mechanic|warehouse|driver|cashier|clinical (research )?coordinator|post-?doc|student|apprentice|"
    r"\((d/f/m|m/w/d|f/m/d|w/m/d|h/f)\)|professor|faculty|lecturer|teacher|"
    r"software engineer(?!.*(data|ml|machine|ai\b))|firmware|hardware|embedded|electrical|mechanical|chemist|circuit|analog|"
    r"semiconductor|silicon|asic|fpga|\brf\b|antenna|verification engineer|loan (officer|processor|closer|servicing)|fulfillment|"
    r"real estate|payroll|accounts payable|tax\b|audit(or)?\b|underwrit|claims|loan officer|collector|customer service|"
    r"molecular|biolog|clinical research|wet lab|assay|\bcell\b|chemistry|genomic|histolog|field research|"
    r"trade finance|transportation|logistics|supply chain|"   # 2 Nov 2026: part-time, temporary, seasonal, visiting and volunteer roles are back in scope (tagged in classify)
    r"procurement|hr analyst|human resources|benefits analyst|compensation analyst|\bit analyst|application analyst|"
    r"\berp\b|oracle (technical|functional)|salesforce|servicenow|sap\b|business systems analyst|product owner|scrum|"
    r"test automation|qa automation|automation tester|marketing automation|industrial automation|building automation|"
    r"lab automation|automation technician|plc\b|"
    r"^(?!.*\b(ai|ml|data|llm|agentic|genai|analytics)\b).*\bautomation (engineer|specialist|developer)\b", re.I)  # 23 Nov: automation words now pass TITLE_OK, these stay out
# Builder family (Aryan, 12 Nov 2026, after SharkNinja): entry Forward Deployed / Deployment Engineer, AI Engineer I,
# Analytics Engineer, AI solutions analyst, automation or transformation associate, LLM evaluation. Most such postings are
# senior or startup-only, so a builder title counts as core (can be HOT) only when the description asks for Python AND
# SQL and at most 2 years. Otherwise it stays "broad" (MAYBE at best). QA, marketing and plant automation stay out.
BUILDER = re.compile(r"forward[- ]deployed|deploy(ment|ed) engineer|\bai (engineer|developer|specialist|analyst|associate)|"
    r"applied ai|generative ai|\bgen ?ai\b|agentic|\bllms?\b|ai solutions?|ai automation|"
    r"(ai|data|ml|genai|llm) (solutions|platform) (engineer|analyst|associate|specialist|developer)|"
    r"automation (analyst|associate|engineer|developer|specialist)|transformation (analyst|associate|specialist)|"
    r"(ai|model|llm|agent|agentic)\W+(\w+\W+)?evaluat|\bevals?\b|analytics engineer|machine learning engineer|"
    r"\bml engineer|ai/ml engineer|prompt engineer", re.I)
BUILDER_BAD = re.compile(r"test automation|qa automation|automation tester|quality assurance|marketing automation|"
    r"industrial automation|plc\b|scada|robotic process|\brpa\b|lab automation|building automation|security|devops|"
    r"firmware|hardware|test (and|&) evaluation|t&e\b", re.I)
PY = re.compile(r"\bpython\b", re.I)
SQL = re.compile(r"\bsql\b|postgres|mysql|bigquery|snowflake|t-sql|pl/sql", re.I)


def builder_role(title, desc, yoe):
    """yoe is ignored on purpose: min_yoe reads "5 years ... including 2 in X" as 2. Builder postings need every
    stated year count at 2 or below (Clera, 23 Nov 2026)."""
    nums = [int(m.group(1)) for m in YOE_RE.finditer(desc) if int(m.group(1)) <= 15]
    return (bool(BUILDER.search(title)) and not BUILDER_BAD.search(title) and bool(PY.search(desc))
            and bool(SQL.search(desc)) and (not nums or max(nums) <= 2))


# 10 Nov 2026 (Salesforce "Data Systems Senior Analyst" miss): "Senior", "Sr", "II" and "level 2" are no longer
# dropped on the title. The description is read and min_yoe decides (4+ years skips); a soft-senior title with no
# years stated is capped at MAYBE with a note. Lead/Staff/Principal/Manager/Director/III/IV stay hard blocks.
TITLE_SOFT = re.compile(r"senior|\bsr\.?\b|\bii\b|level 2|\b2\b(?!\d)", re.I)
# Early-talent programs (fellowships, rotations, new-grad programs) count as core when the description is data/AI work.
EARLY = re.compile(r"rotational|fellowship|\bfellows?\b|emerging talent|early talent|early career|new grad|"
                   r"graduate (program|scheme)|development program|futureforce|residency program|leadership program", re.I)
EARLY_TECH = [re.compile(x, re.I) for x in (r"python", r"\bsql\b", r"machine learning", r"data scien|data analy",
              r"statistic", r"\bllms?\b|large language model", r"tableau|power bi", r"\bml\b|ai/ml", r"pytorch|tensorflow|scikit")]
EARLY_BAD = re.compile(r"coordinator|advisor|conseill|trainee|civil|structural|mechanical|electrical|manufacturing|bim|"
                       r"traffic|environmental|clinical|nurs|sales|account", re.I)


def early_program(title, desc):  # needs 2+ distinct data/AI skill words in the description
    return bool(EARLY.search(title)) and not EARLY_BAD.search(title) and sum(bool(r.search(desc)) for r in EARLY_TECH) >= 2
# 27 Nov 2026 (Wayflyer "Graduate Credit Analyst" miss): an explicitly entry-level analyst title in a finance or risk
# family (credit, risk, quant, investment, portfolio, treasury, pricing, research, strategy) counts as core when the
# description asks for any data skill. Before, CORE only knew "credit risk analyst", so the role was a "broad" title and,
# with no data-occupation H-1B filings, fell to LOW. Plain "Credit Analyst" (bank underwriting) is unchanged: the title
# must say graduate, new grad, entry-level or junior. "Analyst I" and FP&A "Financial Analyst" titles stay as they were:
# replayed on two weeks of history (7,034 rows), adding those would have lifted 30+ accounting and underwriting roles.
ENTRY_MARK = re.compile(r"\bgraduate\b(?! (assistant|student|program|scheme))|new grad|entry[- ]level|\bjunior\b|\bjr\.?\b", re.I)
ENTRY_DOMAIN = re.compile(r"credit|risk|quant|investment|portfolio|treasury|pricing|research|strategy", re.I)
ENTRY_DATA = re.compile(r"\bsql\b|python|excel|statistic|\br\b|tableau|power bi|data analy|analy[sz]e[^.;]{0,40}data|modell?ing", re.I)


def entry_finance_analyst(title, desc):
    return bool(ENTRY_MARK.search(title) and ENTRY_DOMAIN.search(title) and re.search(r"\banaly(st|tics)\b", title, re.I)
                and ENTRY_DATA.search(desc))
# Companies where Aryan has a referral: matches at fit >= 45 surface in MAYBE whatever the tier, and 4-year asks stay in.
REFERRAL_FILE = Path(__file__).resolve().parent / "referrals.txt"
REFERRALS = {l.strip().lower() for l in (REFERRAL_FILE.read_text().splitlines() if REFERRAL_FILE.exists() else [])
             if l.strip() and not l.startswith("#")}


def is_referral(company):
    c = (company or "").lower()
    return any(r == c or c.startswith(r + " ") or c.startswith(r + ",") for r in REFERRALS)


# ---- location gate (rewritten 23 Nov 2026 after the Zug, Sabana, Lucknow, Haifa and Chengdu leaks) ----
# Three causes: (1) Workday lists only a site name ("CRI-Sabana", "Corp - Zug Corporate Office", "Cork"), so the
# posting's own country (detail API) is now read; (2) country codes collide with state codes ("Haifa ... IL",
# "Lucknow-UP", Lever "CA" = Canada) and Ashby appends " remote", which counted as US; (3) FOREIGN had no word
# boundaries, so "india" matched "Indiana" and "mexico" matched "New Mexico", while US towns that share a name with a
# foreign city (Dublin OH, Melbourne FL, Vancouver WA) were dropped. Names are now split into FOREIGN (only abroad)
# and FOREIGN_SHARED (also a US town: foreign unless a state code or US place sits next to it).
US_STATES = (r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|hawaii|idaho|illinois|"
             r"indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|"
             r"missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|"
             r"ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|texas|utah|vermont|"
             r"virginia|washington|wisconsin|wyoming|district of columbia|puerto rico")  # Georgia is handled in US_HINT
US_WORDS = re.compile(r"united states|\busa\b|\bu\.s\.(a\.)?|\b(" + US_STATES + r")\b", re.I)
US_TOKEN = re.compile(r"(?<![A-Za-z])US(?![A-Za-z])")  # case-sensitive: "Remote - US", "US-IL-Deerfield", Lever "US"
US_CITY = re.compile(r"\b(new york|nyc|brooklyn|manhattan|boston|chicago|san francisco|seattle|austin|dallas|houston|"
    r"atlanta|denver|philadelphia|charlotte|miami|los angeles|pittsburgh|minneapolis|phoenix|detroit|columbus|nashville|"
    r"raleigh|salt lake|san diego|san jose, ca|princeton|baltimore|tampa|orlando|st\.? louis|kansas city|cleveland|"
    r"cincinnati|indianapolis|milwaukee|omaha|sacramento|las vegas|irvine|plano|wilmington|hartford|providence|"
    r"ann arbor|new haven|albany|jersey city|hoboken|newark|arlington|mclean|reston|bethesda|herndon|irving|fort worth|"
    r"san antonio|oklahoma city|tulsa|louisville|memphis|new orleans|baton rouge|jacksonville|fort lauderdale|boca raton|"
    r"honolulu|boise|spokane|bellevue|redmond|palo alto|menlo park|mountain view|sunnyvale|santa clara|oakland|berkeley|"
    r"santa monica|pasadena|scottsdale|tempe|tucson|albuquerque|reno|lehi|boulder|des moines|grand rapids|waltham|"
    r"somerville|needham|woburn|framingham|worcester|parsippany|morristown|basking ridge|stamford, ct|greenwich, ct|"
    r"washington,? d\.?c\.?|cambridge, ma|durham, nc|rochester, (ny|mn)|richmond, va|portland, (or|me))\b", re.I)
US_HINT = re.compile(r"\bremote\b|\bgeorgia\b|cambridge|jersey|portland|richmond|madison|durham|rochester|buffalo|"
                     r"stamford|greenwich|washington|virtual|work from home|work at home|telecommut", re.I)
STATE = re.compile(r"(?:^|,\s*|\s|-)(AL|AK|AZ|AR|CA|CO|CT|DE|DC|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|"
                   r"NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)(?:\b|$)")  # case-sensitive on purpose
FOREIGN = re.compile(r"\b(" + "|".join([
    # countries and regions (Georgia, Jordan, Lebanon, Poland and others that are also US places are in FOREIGN_SHARED)
    r"afghanistan|albania|algeria|andorra|angola|argentina|armenia|australia|austria|azerbaijan|bahamas|bahrain|bangladesh",
    r"barbados|belarus|belize|benin|bhutan|bolivia|bosnia|botswana|brazil|brasil|brunei|bulgaria|burkina faso|burundi",
    r"cambodia|cameroon|canada|cape verde|chile|china|colombia|congo|costa rica|ivory coast|c[ôo]te d.ivoire|croatia",
    r"cyprus|czech republic|czechia|djibouti|dominican republic|ecuador|egypt|el salvador|eritrea|estonia|eswatini",
    r"ethiopia|fiji|finland|france|gabon|gambia|germany|deutschland|ghana|greece|guatemala|guinea|guyana|haiti|honduras",
    r"hong kong|hungary|iceland|india|indonesia|iran|iraq|ireland|israel|italy|italia|japan|kazakhstan|kenya|kosovo",
    r"kuwait|kyrgyzstan|laos|latvia|lesotho|liberia|libya|liechtenstein|lithuania|luxembourg|macao|macau|madagascar",
    r"malawi|malaysia|maldives|mali|mauritania|mauritius|moldova|monaco|mongolia|montenegro|morocco|mozambique|myanmar",
    r"namibia|nepal|netherlands|the netherlands|new zealand|nicaragua|niger|nigeria|north macedonia|macedonia|oman",
    r"pakistan|palestine|papua new guinea|paraguay|philippines|portugal|qatar|romania|russia|rwanda|saudi arabia",
    r"senegal|serbia|seychelles|sierra leone|singapore|slovakia|slovenia|somalia|south africa|south korea|korea|sudan",
    r"spain|espa[ñn]a|sri lanka|suriname|switzerland|schweiz|syria|taiwan|tajikistan|tanzania|thailand|togo|trinidad",
    r"tunisia|t[üu]rkiye|turkmenistan|uganda|ukraine|united arab emirates|uae|united kingdom|uk|great britain|scotland",
    r"northern ireland|uruguay|uzbekistan|venezuela|vietnam|viet nam|yemen|zambia|zimbabwe|emea|apac|latam",
    r"(?<!new )mexico|m[ée]xico|(?<!new )england|panama(?! city)",
    r"ontario|quebec|qu[ée]bec|british columbia|alberta|nova scotia|manitoba|saskatchewan|newfoundland",
    # cities that are not also US job towns
    r"bengaluru|bangalore|hyderabad|pune|mumbai|chennai|gurgaon|gurugram|noida|delhi|new delhi|lucknow|kolkata",
    r"calcutta|ahmedabad|jaipur|kochi|cochin|coimbatore|indore|chandigarh|mohali|trivandrum|thiruvananthapuram",
    r"vadodara|visakhapatnam|nagpur|bhubaneswar|mysore|mysuru|andhra pradesh|karnataka|tamil nadu|maharashtra|telangana",
    r"uttar pradesh|haryana|gujarat|kerala|haifa|jerusalem|herzliya|petah tikva|ra.?anana|yokneam|netanya|rehovot",
    r"tel aviv|shanghai|beijing|shenzhen|chengdu|wuhan|hangzhou|nanjing|suzhou|guangzhou|dalian|xi.?an|tianjin",
    r"chongqing|xiamen|qingdao|shenyang|sichuan|jiangsu|guangdong|zhejiang|tokyo|osaka|kyoto|yokohama|fukuoka",
    r"nagoya|seoul|busan|pangyo|incheon|taipei|hsinchu|kaohsiung|taichung|manila|quezon|makati|taguig|cebu|pasig",
    r"kuala lumpur|penang|johor|cyberjaya|jakarta|bangkok|ho chi minh|hanoi|da nang|kathmandu|dhaka|karachi|lahore",
    r"islamabad|colombo|phnom penh|yangon|sydney|brisbane|adelaide|canberra|auckland|amsterdam|rotterdam|the hague",
    r"eindhoven|utrecht|schiphol|toronto|montreal|montr[ée]al|ottawa|calgary|edmonton|winnipeg|mississauga|north york",
    r"kitchener|brampton|oakville|halifax|saskatoon|burnaby|gatineau|moncton|munich|m[üu]nchen|frankfurt|stuttgart",
    r"cologne|k[öo]ln|d[üu]sseldorf|hannover|leipzig|dresden|nuremberg|n[üu]rnberg|bonn|mainz|wiesbaden|darmstadt",
    r"karlsruhe|heidelberg|ulm|zurich|z[üu]rich|geneva|gen[èe]ve|zug|basel|lausanne|lugano|bern|vienna|wien|linz|graz",
    r"salzburg|gratkorn|warsaw|warszawa|krakow|krak[óo]w|gdansk|gda[ńn]sk|wroclaw|wroc[łl]aw|katowice|poznan|pozna[ńn]",
    r"lodz|[łl][óo]d[źz]|prague|praha|brno|ostrava|bratislava|budapest|bucharest|bucure[șs]ti|cluj|iasi|timisoara",
    r"brasov|vilnius|kaunas|riga|tallinn|belgrade|novi sad|zagreb|ljubljana|kyiv|kiev|lviv|kharkiv|istanbul|ankara",
    r"izmir|thessaloniki|madrid|barcelona|seville|sevilla|malaga|m[áa]laga|bilbao|las rozas|lisbon|lisboa|porto|braga",
    r"turin|torino|bologna|stockholm|gothenburg|g[öo]teborg|malm[öo]|uppsala|copenhagen|aarhus|oslo|trondheim",
    r"helsinki|espoo|tampere|reykjavik|brussels|bruxelles|antwerp|ghent|leuven|lyon|lille|marseille|toulouse|nantes",
    r"grenoble|strasbourg|rennes|cr[ée]teil|villeurbanne|sophia antipolis|edinburgh|glasgow|leeds|sheffield",
    r"nottingham|leicester|coventry|bournemouth|belfast|cardiff|swansea|galway|canary wharf|weybridge|surrey",
    r"guadalajara|monterrey|tijuana|quer[ée]taro|cdmx|s[ãa]o paulo|campinas|curitiba|porto alegre|belo horizonte",
    r"rio de janeiro|recife|barueri|florian[óo]polis|buenos aires|bogot[áa]|medell[íi]n|barranquilla|santiago|quito",
    r"guayaquil|montevideo|asunci[óo]n|caracas|santo domingo|san salvador|tegucigalpa|managua|heredia|sabana|escaz[úu]",
    r"dubai|duba[ïi]|abu dhabi|riyadh|jeddah|doha|manama|muscat|amman|beirut|casablanca|rabat|tunis|sfax|johannesburg",
    r"cape town|durban|pretoria|lagos|accra|nairobi|kigali|addis ababa|tbilisi"]) + r")\b", re.I)
FOREIGN_SHARED = re.compile(r"\b(london|paris|dublin|melbourne|vancouver|birmingham|manchester|athens|rome|berlin|milan|"
    r"lima|cairo|toledo|florence|naples|valencia|hamburg|hamilton|waterloo|windsor|kingston|bristol|reading|oxford|"
    r"liverpool|perth|cork|limerick|bergen|lund|sofia|lyon|bordeaux|rosario|cordoba|c[óo]rdoba|markham|regina|"
    r"new brunswick|jordan|lebanon|cuba|jamaica|poland|norway|denmark|belgium|sweden|peru|wales|malta)\b", re.I)
ISO3 = re.compile(r"(?:^|[;|]\s*)(?:GBR|IRL|DEU|GER|FRA|ESP|ITA|PRT|NLD|BEL|LUX|CHE|AUT|POL|CZE|SVK|HUN|ROU|BGR|GRC|HRV|"
    r"SRB|SVN|LTU|LVA|EST|FIN|SWE|NOR|DNK|ISL|UKR|TUR|ISR|ARE|SAU|QAT|KWT|OMN|BHR|EGY|MAR|TUN|ZAF|NGA|KEN|GHA|IND|PAK|"
    r"BGD|LKA|NPL|CHN|HKG|TWN|JPN|KOR|SGP|MYS|IDN|THA|VNM|PHL|AUS|NZL|CAN|MEX|CRI|PAN|COL|PER|CHL|ARG|BRA|URY|DOM|GTM|"
    r"SLV|HND|NIC|ECU|BOL|PRY|VEN|TTO)(?=[\s\-|,_])|(?:,\s*|\s|---)(?:GBR|IRL|DEU|GER|FRA|ESP|ITA|PRT|NLD|BEL|CHE|AUT|POL|"
    r"CZE|ROU|BGR|GRC|LTU|ISR|IND|CHN|JPN|KOR|SGP|MYS|PHL|AUS|CAN|MEX|CRI|COL|BRA|ARG)\s*$")
# ISO-3 country codes are read only as a prefix ("CRI-Sabana", "GBR MLTN 120", "IRL - Galway") or as the last word after a
# comma, space or Workday's "---" ("Sofia, BGR", "Manchester---GBR"). "NY06-01-Niskayuna-GRC" (a GE site in New York)
# and Cardinal Health's "IND07" stay US. Case-sensitive on purpose.
REGION = re.compile(r"\b(europe|latin america|asia pacific|middle east|south america|central america)\b", re.I)  # location only
CA_PROV = re.compile(r"(?:,\s*|\s)(ON|QC|BC|AB|NS|NB|MB|SK|NL|PE)(?:\b|$)")  # case-sensitive: "Laval, QC", "MONCTON NB"
US_COUNTRY = {"us", "usa", "u.s.", "u.s.a.", "united states", "united states of america", "america"}
GENERIC_LOC = re.compile(r"^\s*\d+\s+locations?\s*$|multiple locations|various locations|^\s*(hybrid|anywhere|"
                         r"flexible|headquarters|hq|corporate|nationwide)\b", re.I)
US_EVIDENCE = re.compile(US_WORDS.pattern + "|" + US_CITY.pattern + r"|\$\s?\d{2,3}(?:,\d{3}|\.\d{2}|k\b)|401\(?k\)?|"
                         r"e-verify|\b(?:equal opportunity|eeo)\b.{0,80}\b(?:veteran|disabilit)", re.I)


def us_place(t):
    """Words that put a posting in the US whatever else the location says (multi-location postings)."""
    return bool(US_WORDS.search(t) or US_TOKEN.search(t) or US_CITY.search(t))


def abroad(t):
    """A place that is only abroad: a foreign country, a foreign-only city, an ISO-3 code or a Canadian province."""
    return bool(FOREIGN.search(t) or REGION.search(t) or ISO3.search(t) or CA_PROV.search(t))


def us_loc(t):
    t = t or ""
    if us_place(t):
        return True
    if abroad(t):  # "Bengaluru, IN", "Haifa ... IL", "London United Kingdom remote": state codes and "remote" don't count
        return False
    if FOREIGN_SHARED.search(t):  # "Dublin, OH" and "Melbourne, FL" are US; "Dublin" or "Manchester" alone is not
        return bool(STATE.search(t))
    return bool(US_HINT.search(t) or STATE.search(t))


def country_foreign(country):
    c = (country or "").strip().lower()
    return bool(c) and c not in US_COUNTRY


def looks_foreign(loc, country=""):
    """True when the posting is outside the US. A stated non-US country wins unless a US place is also listed."""
    loc = loc or ""
    if country_foreign(country):
        return not us_place(loc)
    if not loc.strip() or us_loc(loc):
        return False
    return abroad(loc) or bool(FOREIGN_SHARED.search(loc))

BLOCK_RE = re.compile("|".join([
    r"u\.?s\.? citizens? only", r"must be a u\.?s\.? citizen", r"u\.?s\.? citizenship (is )?required",
    r"(united states|u\.?s\.?) citizens? or (lawful )?permanent residents?", r"citizenship is required",
    r"(will not|won'?t|cannot|can ?not|unable to|does not|do not|not able to|is not able to|are not able to)( be able to)? "
    r"(provide |offer |support |consider |sponsor )?(any )?(immigration |visa |employment |work )*(visa )?sponsor",
    r"not (be )?(able to )?sponsor", r"no (immigration |visa )?sponsorship", r"sponsorship (is )?not (available|provided|offered)",
    r"without (the need for )?(current or future |now or in the future )?(employer |visa )?sponsorship",
    r"(active |current |obtain a |eligible for a )?(secret|top secret|ts/sci|security) clearance", r"clearance (is )?required",
    r"\bitar\b", r"export control", r"green card holders?", r"not eligible for (opt|cpt|stem opt)",
    r"(opt|cpt) (candidates )?(are )?not (eligible|accepted|considered)"]), re.I)
YOE_RE = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|to|–)?\s*(?:\d{1,2})?\s*\+?\s*years?", re.I)

TECH = ["python", "sql", " r ", " r,", "statistic", "machine learning", "tableau", "power bi", "excel", "spark", "aws",
        "pandas", "regression", "forecast", "time series", "bigquery", "gcp", "postgres", "scikit", "pytorch", "tensorflow",
        "econometric", "probability", "a/b test", "hypothesis test", "dashboard", "etl", "data visualization", "llm", "nlp"]
DOMAIN = ["risk", "credit", "fraud", "model validation", "model risk", "backtest", "portfolio", "quantitative", "fx",
          "futures", "trading", "derivatives", "monte carlo", "healthcare", "research", "publication", "data quality",
          "validation", "calibration", "segmentation", "cohort", "kpi", "reporting", "data cleaning", "pipeline",
          "xgboost", "random forest", "classification", "deep learning", "docker", "kubernetes", "git", "lambda", "athena",
          "ai agent", "data mesh", "parity check", "data observability", "dimensional model", "llm evaluation"]
LACK = ["sas", "snowflake", "databricks", "airflow", "dbt", "looker", "java", "c\\+\\+", "scala", "kafka", "hadoop",
        "salesforce", "sap", "alteryx", "qlik", "matlab", "azure", "ssis", "informatica", "cfa", "actuar", "kdb", "golang",
        "phd required", "ph\\.d\\. required"]


def fit_estimate(text):
    t = " " + re.sub(r"\s+", " ", text.lower()) + " "
    tech = sorted({k.strip(" ,") for k in TECH if k in t})
    dom = sorted({k for k in DOMAIN if k in t})
    lack = sorted({k.replace("\\", "") for k in LACK if re.search(r"\b" + k, t)})
    if not tech:  # 10 Nov 2026: finance/research postings often name no tools; score them on domain words (capped)
        return (min(60, round(100 * len(dom) / (len(dom) + 3 * len(lack) + 6))) if len(dom) >= 3 else 0), dom, lack
    got = 2 * len(tech) + len(dom)
    return min(95, round(100 * got / (got + 3 * len(lack) + 6))), tech + dom, lack


# 24 Nov 2026 (Aryan): internships, contracts and temporary roles are in scope when a recent graduate can take them.
# A posting that needs the candidate to be enrolled now (or to graduate in the future) is a SKIP; one that is open to
# people who have already finished ("pursuing or completed", "recent graduates") stays in.
ENROLL_RE = re.compile(
    r"(must|should|required to|need to) be (currently )?(enrolled|a (current|matriculated|full-time) student|a student)|"
    r"currently (enrolled|attending|matriculated)|(active|current) (student )?enrollment|"
    r"enrolled (full-time |part-time )?in an? (accredited )?(college|university|degree|bachelor|master|undergraduate|graduate|ph\.?d)|"
    r"returning to (school|campus|your (degree|studies|program))|rising (sophomore|junior|senior|second|third|final)|"
    r"(expected|anticipated) (graduation|grad date|to graduate)[^.;]{0,40}20(2[6-9])|"
    r"graduat\w* (date )?(between|from)[^.;]{0,40}20(2[6-9])[^.;]{0,30}20(2[7-9])|"
    r"(pursuing|working toward)[^.;]{0,15}(a |an )?(bachelor|master|undergraduate|graduate|ph\.?d|degree)[^.;]{0,60}(required|must|throughout)",
    re.I)
ENROLL_OK = re.compile(r"or (have |has )?(recently )?(completed|graduated|earned|obtained|received)|recent(ly)? grad|"
                       r"recent graduates|graduated within|completed (a|your) (degree|bachelor|master)", re.I)
# 24 Nov 2026 (Aryan): genuine staffing firms are fine (W-2 with the agency, nothing paid by the candidate). Corp-to-corp
# or 1099-only contracts, and any posting that asks the candidate to pay (training, placement, marketing or bench fees),
# are not real jobs he can take.
FEE_RE = re.compile(r"\b(c2c|corp[- ]to[- ]corp)\b(?![^.;]{0,40}\b(not|no)\b)[^.;]{0,40}(only|required)|\b1099 only\b|"
                    r"only (c2c|corp[- ]to[- ]corp|1099)|\bno w-?2\b|w-?2 (is )?not (available|accepted|possible)|"
                    r"(training|placement|registration|processing|marketing|bench|onboarding) fee|pay (a |an )?(small |one[- ]time )?fee|"
                    r"\bbench (sales|marketing)\b|we market your (profile|resume)|h-?1b transfer (only|required)", re.I)
INTERN_RE = re.compile(r"\bintern(ship)?s?\b|\bfellowship\b", re.I)
# 25 Nov 2026 (Aryan: "if the JobRadar internships are mostly ones that ask for pursuing a bachelor's or master's, fix it
# or remove internships"). On 24 Nov 46 of the 49 internships that reached HOT or MAYBE were student-only, mostly TikTok
# lines such as "Currently pursuing an Undergraduate/Master's", "PhD internships ... provide students", "Undergraduate
# student in a quantitative field" and year-first titles ("2027 Start (PhD)", "2027 Summer Internship"); ENROLL_RE missed
# them because its "pursuing" branch needed "required/must/throughout" nearby. Internships are now judged by their own,
# stricter rule: any student-only line is a SKIP, a posting must show that graduates can apply to reach HOT, and one that
# says nothing either way is MAYBE at most with "confirm graduates can apply".
STUDENT_RE = re.compile(
    r"currently (pursuing|working towards?|completing|in (a|an|your) (degree|bachelor|master|undergraduate|graduate|ph\.?d))|"
    r"(pursuing|working towards?) (a |an |your )?(bachelor|master|undergraduate|graduate|ph\.?d|doctoral|b\.?s\.?|m\.?s\.?|mba|degree)|"
    r"\b(undergraduate|graduate|ph\.?d\.?|doctoral|master'?s|bachelor'?s|mba|college|university|current) (students?|candidates?)\b|"
    r"\bph\.?d\.? internships?\b|internships?\b[^.;]{0,60}\b(for|provide|offer)\w* (current )?students\b|"
    r"\bmust be (graduating|a student|enrolled)|\bgraduating (in|by|between|from|no later than)\b[^.;]{0,40}20(2[6-9]|3\d)|"
    r"class of 20(2[7-9]|3\d)|\bfinal[- ]year\b|\b(junior|senior|sophomore) year\b|return(ing)? to (school|campus|your (degree|studies|program))|"
    r"\bstudent status\b|enrolled (at least )?(part|full)[- ]time|degree[- ]seeking", re.I)
GRAD_OK_RE = re.compile(r"recent(ly)? grad|recent graduates?|have (recently )?(completed|graduated|earned|obtained)|"
                        r"has (recently )?(completed|graduated)|graduated within|(completed|conferred) (a |your )?(bachelor|master|degree)|"
                        r"or (have |has )?(recently )?(completed|graduated)|post[- ]?graduate|open to graduates|"
                        r"(students|graduates) (and|or) (recent )?graduates", re.I)
TERM_TITLE_RE = re.compile(r"\b20\d\d[ -]?(start|summer|fall|spring|winter|intake|cohort)\b|\(ph\.?d\)|\bph\.?d\.? intern|"
                           r"\bsummer (intern|internship|analyst|associate|program)|internship program\b", re.I)


def internship_status(title, desc):
    """25 Nov 2026: ("student", sentence) when the internship is for current students, ("grad", sentence) when it shows that
    graduates can apply, ("silent", "") when it says nothing either way."""
    m = TERM_TITLE_RE.search(title)
    if m:
        return "student", f"title names a future term: {m.group(0)}"
    for m in STUDENT_RE.finditer(desc or ""):
        a, b = max(0, m.start() - 120), m.end() + 120
        if not GRAD_OK_RE.search(desc[a:b]):
            return "student", desc[max(0, m.start() - 40):m.end() + 60].replace("\n", " ")
    g = GRAD_OK_RE.search(desc or "")
    if g:
        return "grad", desc[max(0, g.start() - 40):g.end() + 40].replace("\n", " ")
    return "silent", ""


def needs_enrollment(desc):
    """24 Nov 2026: the sentence that limits the role to current students, or None. A sentence that also welcomes people
    who have finished their degree does not count."""
    for m in ENROLL_RE.finditer(desc or ""):
        a, b = max(0, m.start() - 120), m.end() + 120
        if not ENROLL_OK.search(desc[a:b]):
            return desc[max(0, m.start() - 40):m.end() + 40].replace("\n", " ")
    return None


PART_RE = re.compile(r"part[- ]time|\bper[- ]diem\b|\bprn\b", re.I)
TEMP_RE = re.compile(r"\btemporary\b|\btemp\b|\bseasonal\b|\bcontract(or)?\b|fixed[- ]term|\bvisiting\b|limited[- ]term", re.I)
VOL_RE = re.compile(r"\bvolunteer\b|\bunpaid\b", re.I)
HOURS_RE = re.compile(r"(\d{1,2})\s*(?:(?:-|to|–)\s*(\d{1,2})\s*)?(?:hours|hrs)\s*(?:per|a|/|each)\s*week", re.I)


def job_type(title, desc):
    """2 Nov 2026 (Aryan): part-time and temporary roles are in scope. Returns (label, min weekly hours or None, note).
    STEM OPT counts a job only if it is paid, 20+ hours a week, degree-related and at an E-Verify employer (I-983)."""
    head = title + " " + desc[:1500]
    hrs = [int(m.group(1)) for m in HOURS_RE.finditer(desc) if 1 <= int(m.group(1)) <= 60]
    h = min(hrs) if hrs else None
    if VOL_RE.search(title) or re.search(r"\bunpaid\b", desc[:3000], re.I):
        return "volunteer/unpaid", h, "unpaid: does not count as STEM OPT employment"
    if PART_RE.search(head):
        if h is not None and h < 20:
            return "part-time", h, f"part-time, about {h} h/week: under the 20 h/week STEM OPT minimum"
        return "part-time", h, "part-time: confirm 20+ h/week and E-Verify (STEM OPT minimum)"
    if INTERN_RE.search(title):
        st, _ = internship_status(title, desc)
        if st == "grad":
            return "internship", h, "internship open to graduates: confirm paid, 20+ h/week, degree-related and the end date"
        return "internship", h, ("internship that says nothing on enrollment: confirm graduates can apply, paid, 20+ h/week, "
                                 "degree-related and the end date")
    if TEMP_RE.search(title):
        return "temporary/contract", h, ("temporary or contract: confirm W-2 (not corp-to-corp), no fees, the end client, "
                                         "and the end date against the OPT and STEM OPT dates")
    return "full-time", h, ""


def min_yoe(text):
    nums = [int(m.group(1)) for m in YOE_RE.finditer(text) if int(m.group(1)) <= 15]
    return min(nums) if nums else None


# ---------------- http helpers ----------------
import threading
LIMIT = {"careerpage": threading.Semaphore(4), "workable": threading.Semaphore(2), "rippling": threading.Semaphore(4), "bamboohr": threading.Semaphore(4),
         "radancy": threading.Semaphore(2), "successfactors": threading.Semaphore(4), "adp": threading.Semaphore(4)}


# 23 Nov 2026: Workday answered 429 to 8-139 boards a sweep (Mass General Brigham in 4 of 6 afternoon sweeps), because
# 48 workers hit the same host at once: wd1 alone serves ~700 of our tenants. Each Workday host now takes at most
# WORKDAY_PER_HOST requests at a time, a 429 waits for Retry-After (or 5, 20, 45 s), and main() retries 429 boards once.
HOST_LIMIT, _host_lock = {}, threading.Lock()
_task = threading.local()   # 2 Dec 2026: which board or page this thread works on, so bounded_map can see progress
PROGRESS = {}               # task key -> time its last request finished, or it last waited its turn for a host


def touch():
    k = getattr(_task, "key", None)
    if k is not None:
        PROGRESS[k] = time.time()


class SlotWait(Exception):
    """A host or ATS slot stayed taken too long (its holders are stuck): fail this board instead of waiting forever."""


def take(sem, cap=None):
    """Acquire sem, counting the wait as progress, but give up after SLOT_CAP seconds so a slot held by a stuck
    request cannot keep every other board on that host waiting until the sweep budget runs out."""
    cap = float(os.environ.get("SLOT_CAP", "300")) if cap is None else cap
    t = time.time()
    while not sem.acquire(timeout=10):
        if time.time() - t > cap:
            raise SlotWait(f"waited {cap:.0f}s for a free slot")
        touch()


def host_sem(url):
    m = re.search(r"\.(wd\d+)\.myworkdayjobs\.com", url)
    if not m:
        return None
    with _host_lock:
        return HOST_LIMIT.setdefault(m.group(1), threading.Semaphore(int(os.environ.get("WORKDAY_PER_HOST", "6"))))


def get(url, data=None, timeout=25, raw=False, extra=None):
    sem = host_sem(url)
    for attempt in range(4):
        try:
            if sem:
                take(sem)  # waiting its turn for a busy Workday host is progress, up to SLOT_CAP
            try:
                return _get(url, data, timeout, raw, extra)
            finally:
                touch()
                if sem:
                    sem.release()  # released before any back-off sleep
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                ra = (e.headers.get("Retry-After") or "") if e.headers else ""
                time.sleep(min(float(ra), 60) if ra.strip().isdigit() else 5 * (attempt + 1) ** 2); touch(); continue
            raise
        except (TimeoutError, ConnectionResetError, urllib.error.URLError):
            if attempt < 2:
                time.sleep(2); continue
            raise


def _get(url, data=None, timeout=25, raw=False, extra=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={**UA, **({"Content-Type": "application/json"} if data is not None else {}), **(extra or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        b = r.read()
    return b.decode("utf-8", "replace") if raw else json.loads(b)


def iso(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except Exception:
        return None


def strip(h):
    h = re.sub(r"(?is)<(script|style).*?</\1>", " ", h or "")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(h))).strip()


def J(**k):  # job record; detail = callable or None; dated = True if `posted` is trustworthy
    k.setdefault("desc", ""); k.setdefault("detail", None); k.setdefault("dated", True)
    return k


# ---------------- fetchers (list stage; descriptions fetched later only for matches) ----------------
def greenhouse(c, cut):
    s = c["slug"]
    for j in get(f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs").get("jobs", []):
        yield J(title=j["title"], location=(j.get("location") or {}).get("name", ""), url=j["absolute_url"],
                posted=iso(j.get("first_published") or j.get("updated_at")),
                detail=lambda i=j["id"]: strip(get(f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs/{i}").get("content")))


def lever(c, cut):
    for j in get(f"https://api.lever.co/v0/postings/{c['slug']}?mode=json"):
        cat = j.get("categories") or {}
        yield J(title=j["text"], location=f"{cat.get('location','')} {' '.join(cat.get('allLocations') or [])} {j.get('country','')}",
                country=j.get("country") or "", url=j["hostedUrl"], posted=datetime.fromtimestamp(j["createdAt"] / 1000, timezone.utc),
                desc=(j.get("descriptionPlain") or "") + " " + " ".join(strip(l.get("content")) for l in j.get("lists", [])) +
                " " + (j.get("additionalPlain") or ""))


def ashby(c, cut):
    for j in get(f"https://api.ashbyhq.com/posting-api/job-board/{c['slug']}").get("jobs", []):
        if not j.get("isListed", True):
            continue
        a = (j.get("address") or {}).get("postalAddress") or {}
        loc = " ".join([j.get("location", ""), a.get("addressCountry", "")] + [x.get("location", "") for x in j.get("secondaryLocations") or []])
        yield J(title=j["title"], location=loc + (" remote" if j.get("isRemote") else ""), url=j["jobUrl"],
                country=a.get("addressCountry") or "",
                posted=iso(j.get("publishedAt")), desc=j.get("descriptionPlain") or strip(j.get("descriptionHtml")))


def smartrecruiters(c, cut):
    s = c["slug"]
    rows, off = [], 0
    while True:  # page through everything (10 Nov: ServiceNow has 458 US postings); list is newest first
        r = get(f"https://api.smartrecruiters.com/v1/companies/{s}/postings?limit=100&offset={off}&country=us")
        page = r.get("content", [])
        rows += page
        off += 100
        if len(page) < 100 or off >= (r.get("totalFound") or 0) or off >= 2000:
            break
        if (iso(page[-1].get("releasedDate")) or cut) < cut:  # page ended in postings older than the window
            break
    for j in rows:
        loc = j.get("location") or {}
        def d(i=j["id"]):
            x = (get(f"https://api.smartrecruiters.com/v1/companies/{s}/postings/{i}").get("jobAd") or {}).get("sections") or {}
            return " ".join(strip((x.get(k) or {}).get("text")) for k in ("jobDescription", "qualifications", "additionalInformation"))
        yield J(title=j["name"], location=f"{loc.get('city','')} {loc.get('region','')} {loc.get('country','')} {'remote' if loc.get('remote') else ''}",
                url=f"https://jobs.smartrecruiters.com/{s}/{j['id']}", posted=iso(j.get("releasedDate")), detail=d)


def workday_detail(url):
    """23 Nov 2026: Workday's list shows only a site name ("CRI-Sabana", "Cork", "2 Locations"). The detail record
    carries the posting's own country and every location, so they are added to the record (load_detail)."""
    i = get(url)["jobPostingInfo"]
    rl = i.get("jobRequisitionLocation") or {}
    country = (i.get("country") or {}).get("descriptor") or (rl.get("country") or {}).get("descriptor") or ""
    locs = [x for x in [i.get("location") or ""] + list(i.get("additionalLocations") or []) if x]
    return {"desc": strip(i.get("jobDescription")), "country": country,
            "loc": " ; ".join(locs) + (f" ({country})" if country else "")}


WD_IDS = {}


def workday_ids(base, tenant, site):
    """23 Nov 2026: ~50 boards answered 422 every sweep because Workday's API wants the internal tenant id, which can differ
    from the host name (sallie-mae.wd5 -> "sallie_mae"). The board's public landing page states it ("tenant", "siteId")."""
    key = (base, site)
    if key not in WD_IDS:
        page = get(f"{base}/{site}", raw=True)
        t, s = re.search(r'tenant:\s*"([^"]+)"', page), re.search(r'siteId:\s*"([^"]+)"', page)
        WD_IDS[key] = (t.group(1) if t else tenant, s.group(1) if s else site)
    return WD_IDS[key]


def workday(c, cut):
    tenant, wd = c["slug"].split(".")
    base, site = f"https://{tenant}.{wd}.myworkdayjobs.com", c["site"]
    body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""}
    try:
        first = get(f"{base}/wday/cxs/{tenant}/{site}/jobs", body)
    except urllib.error.HTTPError as e:
        if e.code != 422:
            raise
        t2, s2 = workday_ids(base, tenant, site)
        if (t2, s2) == (tenant, site):
            raise
        tenant, site = t2, s2
        first = get(f"{base}/wday/cxs/{tenant}/{site}/jobs", body)
    for off in range(0, 400, 20):  # empty search is roughly newest first: read whole pages, stop when a page ends old
        d = first if off == 0 else get(f"{base}/wday/cxs/{tenant}/{site}/jobs", {**body, "offset": off})
        posts = d.get("jobPostings", [])
        for j in posts:
            p = (j.get("postedOn") or "").lower()
            if "today" in p:
                age = 0
            elif "yesterday" in p:
                age = 1
            else:  # some boards (hospitals, universities) pin old evergreen postings on top: skip them, don't stop
                continue
            yield J(day_only=True, title=j.get("title", ""), location=j.get("locationsText", ""), url=f"{base}/{site}{j['externalPath']}",
                    posted=datetime.now(timezone.utc) - timedelta(hours=12 if age == 0 else 23),
                    detail=lambda p=j["externalPath"]: workday_detail(f"{base}/wday/cxs/{tenant}/{site}{p}"))
        last = (posts[-1].get("postedOn") or "").lower() if posts else ""
        if len(posts) < 20 or not ("today" in last or "yesterday" in last):  # page ended in older postings: done
            return


def oracle(c, cut):
    host, site = c["slug"], c["site"]
    api = f"https://{host}/hcmRestApi/resources/latest"
    for off in range(0, 300, 25):
        q = f"{api}/recruitingCEJobRequisitions?onlyData=true&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},facetsList=NONE,limit=25,offset={off},sortBy=POSTING_DATES_DESC"
        items = get(q).get("items") or [{}]
        reqs = items[0].get("requisitionList") or []
        for j in reqs:
            posted = iso(j.get("PostedDate"))
            if posted and posted < cut - timedelta(hours=24):  # date-only field: allow one extra day, gate later
                return
            def d(i=j["Id"]):
                x = (get(f'{api}/recruitingCEJobRequisitionDetails?expand=all&onlyData=true&finder=ById;Id=%22{i}%22,siteNumber={site}').get("items") or [{}])[0]
                return " ".join(strip(x.get(k)) for k in ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr", "CorporateDescriptionStr"))
            yield J(day_only=True, title=j.get("Title", ""), country=j.get("PrimaryLocationCountry") or "",
                    location=f"{j.get('PrimaryLocation','')} {j.get('PrimaryLocationCountry','')} " +
                    " ".join(x.get("Name", "") for x in j.get("secondaryLocations") or []),
                    url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{j['Id']}",
                    posted=(posted + timedelta(hours=16)) if posted else None, detail=d)  # date-only: assume midday ET
        if len(reqs) < 25:
            return


def workable(c, cut):
    d = get(f"https://apply.workable.com/api/v1/widget/accounts/{c['slug']}?details=true")
    for j in d.get("jobs", []):
        yield J(day_only=True, title=j.get("title", ""), country=j.get("country") or "",
                location=f"{j.get('city','')} {j.get('state','')} {j.get('country','')} {'remote' if j.get('telecommuting') else ''}",
                url=j.get("url") or j.get("shortlink", ""), posted=iso(j.get("published_on")) and iso(j.get("published_on")) + timedelta(hours=16),
                desc=strip((j.get("description") or "") + " " + (j.get("requirements") or "")))


def rippling(c, cut):  # no dates: new = not seen before (board seeded on first sweep)
    s = c["slug"]
    for page in range(0, 10):
        d = get(f"https://ats.rippling.com/api/v2/board/{s}/jobs?page={page}")
        for j in d.get("items", []):
            yield J(title=j.get("name", ""), location=" ".join(f"{x.get('name','')} {x.get('country','')}" for x in j.get("locations") or []),
                    url=j["url"], posted=None, dated=False,
                    detail=lambda u=j["url"]: strip(get(u, raw=True))[:15000])
        if page + 1 >= (d.get("totalPages") or 1):
            return


def bamboohr(c, cut):
    s = c["slug"]
    for j in get(f"https://{s}.bamboohr.com/careers/list").get("result", []):
        loc = j.get("location") or {}
        yield J(title=j.get("jobOpeningName", ""), country=loc.get("addressCountry") or "",
                location=f"{loc.get('city','')} {loc.get('state','')} {loc.get('addressCountry','')}",
                url=f"https://{s}.bamboohr.com/careers/{j['id']}", posted=None, dated=False,
                detail=lambda i=j["id"]: strip(((get(f"https://{s}.bamboohr.com/careers/{i}/detail").get("result") or {}).get("jobOpening") or {}).get("description")))


KEYWORDS = ("data", "analyst", "scientist", "quantitative", "research", "machine learning", "analytics", "risk")


def amazon(c, cut):  # amazon.jobs public search, newest first
    seen_ids = set()
    for kw in KEYWORDS:
        for off in range(0, 300, 100):
            d = get(f"https://www.amazon.jobs/en/search.json?base_query={urllib.parse.quote(kw)}&country%5B%5D=USA"
                    f"&sort=recent&result_limit=100&offset={off}")
            jobs = d.get("jobs", [])
            stop = False
            for j in jobs:
                p = iso_date(j.get("posted_date"))
                if p and p < cut - timedelta(hours=24):
                    stop = True; break
                if j.get("id_icims") in seen_ids:
                    continue
                seen_ids.add(j.get("id_icims"))
                yield J(day_only=True, title=j.get("title", ""), location=j.get("normalized_location") or j.get("location", ""),
                        url="https://www.amazon.jobs" + j.get("job_path", ""), posted=(p + timedelta(hours=16)) if p else None,
                        desc=strip(" ".join(str(j.get(k) or "") for k in ("description", "basic_qualifications", "preferred_qualifications"))))
            if stop or len(jobs) < 100:
                break


def google(c, cut):  # careers.google.com results page carries the job data as JSON (ds:1)
    seen_ids = set()
    for kw in ("data", "analyst", "scientist", "quantitative", "research"):
        for page in range(1, 6):
            h = get(f"https://www.google.com/about/careers/applications/jobs/results/?q={urllib.parse.quote(kw)}"
                    f"&location=United%20States&sort_by=date&page={page}", raw=True)
            i = h.find("AF_initDataCallback({key: 'ds:1'")
            if i < 0:
                break
            s = h.find("data:", i) + 5
            jobs = (json.loads(h[s:h.find(", sideChannel", s)]) or [[]])[0] or []
            stop = False
            for j in jobs:
                ts = (j[12] or [None])[0] if len(j) > 12 else None
                p = datetime.fromtimestamp(ts, timezone.utc) if ts else None
                if p and p < cut:
                    stop = True; break
                if j[0] in seen_ids:
                    continue
                seen_ids.add(j[0])
                locs = " ; ".join(x[0] for x in (j[9] or []) if x)
                desc = " ".join(strip((x or [None, ""])[1]) for x in (j[10], j[3], j[4], j[19]) if isinstance(x, list))
                yield J(title=j[1], location=locs, url=f"https://www.google.com/about/careers/applications/jobs/results/{j[0]}",
                        posted=p, desc=desc)
            if stop or len(jobs) < 20:
                break


def eightfold(c, cut):  # Eightfold public API (Netflix, Microsoft, Qualcomm, ...); slug = host, site = domain
    host, dom = c["slug"], c["site"]
    for start in range(0, 1000, 100):
        d = get(f"https://{host}/api/apply/v2/jobs?domain={dom}&sort_by=timestamp&start={start}&num=100")
        pos = d.get("positions", [])
        for j in pos:
            p = datetime.fromtimestamp(int(j.get("t_create") or 0), timezone.utc) if j.get("t_create") else None
            if p and p < cut:
                continue
            yield J(title=j.get("name", ""), location=" ; ".join(j.get("locations") or [j.get("location", "")]),
                    url=j.get("canonicalPositionUrl") or f"https://{host}/careers/job/{j['id']}", posted=p,
                    detail=lambda i=j["id"]: strip(get(f"https://{host}/api/apply/v2/jobs/{i}?domain={dom}").get("job_description")))
        if len(pos) < 100:
            return


def tiktok(c, cut):  # TikTok / ByteDance public job API; no posting date: new = not seen before
    site = c.get("site") or "tiktok"
    host = {"tiktok": "lifeattiktok.com", "bytedance": "jobs.bytedance.com"}.get(site, "lifeattiktok.com")
    seen_ids = set()
    for kw in KEYWORDS:
        d = get("https://api.lifeattiktok.com/api/v1/public/supplier/search/job/posts",
                {"recruitment_id_list": [], "job_category_id_list": [], "subject_id_list": [], "location_code_list": [],
                 "keyword": kw, "limit": 100, "offset": 0},
                extra={"website-path": site, "Origin": f"https://{host}", "Referer": f"https://{host}/"})
        for j in (d.get("data") or {}).get("job_post_list", []):
            if j["id"] in seen_ids:
                continue
            seen_ids.add(j["id"])
            ci, chain = j.get("city_info") or {}, []
            while ci:
                chain.append(ci.get("en_name") or ""); ci = ci.get("parent") or {}
            yield J(title=j.get("title", ""), location=", ".join(chain), url=f"https://{host}/search/{j['id']}",
                    posted=None, dated=False, desc=(j.get("description") or "") + " " + (j.get("requirement") or ""))


def avature(c, cut):  # Avature career sites (Bloomberg, ...): HTML list, no dates: new = not seen before
    host = c["slug"]
    for kw in ("data", "analyst", "quantitative", "research"):
        page = get(f"https://{host}/careers/SearchJobs/?keyword={urllib.parse.quote(kw)}&jobRecordsPerPage=50", raw=True)
        for href, t in re.findall(r'<a[^>]+href="(https://[^"]+/careers/JobDetail/[^"]+)"[^>]*>\s*([^<]{3,160})', page):
            t = " ".join(t.split())
            if t.lower() in ("apply", "apply now", "view job"):
                continue
            yield J(title=t, location="", url=href, posted=None, dated=False, detail=lambda u=href: strip(get(u, raw=True))[:15000])


FANTASTIC_TITLES = ["data analyst", "data scientist", "data science", "business intelligence", "analytics", "decision scien:*",
                    "quantitative", "quant", "risk analyst", "credit risk", "market risk", "model risk", "model validation",
                    "fraud analyst", "research analyst", "research associate", "research assistant", "statistician",
                    "biostatistician", "machine learning", "applied scientist", "data engineer", "analytics engineer",
                    "economist", "predoctoral", "insights analyst", "reporting analyst", "pricing analyst", "investment analyst",
                    "forward deployed", "ai engineer", "ai solutions"]
# 23 Nov 2026 test ($0.55): limited to 200 missed sponsor employers the feed found 4 postings a day; unfiltered, 11 of 40
# were already on JobRadar (JobRadar first on 10) and 9 of the 20 new ones sat on hiring systems JobRadar cannot read.
# So by default the paid lane asks only for those systems. FANTASTIC_ATS overrides the list; FANTASTIC_MODE=orgs uses
# fantastic_orgs.txt instead; FANTASTIC_MODE=all drops both filters.
FANTASTIC_ATS = ["taleo", "csod", "dayforce", "successfactors", "phenompeople", "ultipro", "brassring", "jobvite", "paycom",
                 "paycor", "paylocity", "adp", "applicantpro", "hireology", "isolved", "jazzhr", "breezy", "pageup", "hirebridge",
                 "careerplug", "trinet", "teamtailor", "pinpoint", "zoho", "gem", "dover"]


def fantastic(c, cut):
    """fantastic.jobs career-site feed via Apify (paid, optional): 275k+ career sites incl. Taleo, SuccessFactors,
    Phenom, Eightfold, iCIMS, Oracle and Apple/Meta/Google/Amazon. Needs APIFY_TOKEN. Runs every 6 h for postings of the
    last ~7 h; FANTASTIC_LIMIT caps jobs per run, so the most it can bill per day is 4 x limit jobs."""
    tok = os.environ.get("APIFY_TOKEN")
    if not tok:
        return
    since = (datetime.now(timezone.utc) - timedelta(hours=float(os.environ.get("FANTASTIC_SINCE_H", "7")))).strftime("%Y-%m-%dT%H:%M:%S")
    inp = {"timeRange": "24h", "datePostedAfter": since, "limit": int(os.environ.get("FANTASTIC_LIMIT", "60")),
           "titleSearch": FANTASTIC_TITLES, "titleExclusionSearch": ["senior", "sr", "lead", "manager", "director", "principal",
           "staff", "head", "co-op", "summer"], "locationSearch": ["United States"], "aiExperienceLevelFilter": ["0-2"],
           # 24 Nov 2026: internships now come through (the enrollment gate in classify() drops student-only ones).
           # Staffing-firm postings stay out of this paid feed by default (each one would spend a paid slot on a repost);
           # set FANTASTIC_AGENCIES=1 to let them in. Staffing contracts are searched on Dice in each pass instead.
           "removeAgency": os.environ.get("FANTASTIC_AGENCIES") != "1", "descriptionType": "text"}
    mode = os.environ.get("FANTASTIC_MODE", "ats")
    orgs = ROOT / "fantastic_orgs.txt"  # optional: pay only for jobs at proven entry-level H-1B sponsors
    if mode == "orgs" and orgs.exists():
        inp["organizationSearch"] = [l.strip() for l in orgs.read_text(encoding="utf-8").splitlines() if l.strip()]
    elif mode == "ats":
        inp["ats"] = [x.strip() for x in os.environ.get("FANTASTIC_ATS", ",".join(FANTASTIC_ATS)).split(",") if x.strip()]
    items = get("https://api.apify.com/v2/acts/fantastic-jobs~career-site-job-listing-api/run-sync-get-dataset-items"
                f"?token={tok}&timeout=280", inp, timeout=300)
    for x in items if isinstance(items, list) else []:
        yield J(company=x.get("organization") or "", title=x.get("title") or "",
                location=" ; ".join(x.get("locations_derived") or []) or str(x.get("locations_raw") or "")[:200],
                url=x.get("url") or "", posted=iso(x.get("date_posted")), desc=x.get("description_text") or "",
                via=f"fantastic.jobs/{x.get('source', '')}")


def iso_date(s):
    try:
        return datetime.strptime(str(s).strip(), "%B %d, %Y").replace(tzinfo=timezone.utc)
    except Exception:
        return None


def jsonld_job(page):
    """The schema.org JobPosting block most career sites embed: title, place, country and description."""
    for blob in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page or ""):
        try:
            d = json.loads(blob.strip())
        except Exception:
            continue
        for x in (d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []):
            if isinstance(x, dict) and x.get("@type") == "JobPosting":
                locs = x.get("jobLocation") or []
                locs = locs if isinstance(locs, list) else [locs]
                addr = [(l.get("address") or {}) for l in locs if isinstance(l, dict)]
                addr = [a for a in addr if isinstance(a, dict)]
                cty = next((a.get("addressCountry") for a in addr if a.get("addressCountry")), "")
                cty = cty.get("name", "") if isinstance(cty, dict) else cty
                loc = " ; ".join(", ".join(str(a[k]) for k in ("addressLocality", "addressRegion", "addressCountry")
                                           if a.get(k) and isinstance(a[k], str)) for a in addr)
                return {"title": html.unescape(x.get("title") or ""), "desc": strip(x.get("description")),
                        "loc": loc, "country": cty or ""}
    return None


def page_detail(url, cap=15000):
    page = get(url, raw=True)
    return jsonld_job(page) or strip(page)[:cap]


def icims(c, cut):  # no dates: new = not seen before
    """23 Nov 2026: the search pages only showed page 1 (Enterprise Mobility's "data" search has 26 pages, so "Data
    Scientist 1" was missed). The board's sitemap lists every open job in one request; search pages are the fallback."""
    host = c["slug"]
    try:
        locs = re.findall(r"<loc>(https://[^<]+/jobs/\d+/([^/<]+)/job)</loc>", get(f"https://{host}/sitemap.xml", raw=True))
    except Exception:
        locs = []
    if locs:
        for href, slug in locs:
            t = re.sub(r"\s+", " ", urllib.parse.unquote(slug).replace("-", " ")).strip()
            yield J(title=t, location="", url=href, posted=None, dated=False, detail=lambda u=href: page_detail(u + "?in_iframe=1"))
        return
    for kw in ("analyst", "data", "research", "quantitative"):
        for pr in range(5):
            page = get(f"https://{host}/jobs/search?pr={pr}&ss=1&searchKeyword={kw}&searchRelation=keyword_all&in_iframe=1", raw=True)
            hits = re.findall(r'href="(https://[^"]+/jobs/\d+/[^"]+/job)\?in_iframe=1"[^>]*>(.*?)</a>', page, re.S)
            for href, inner in hits:
                t = strip(inner) or urllib.parse.unquote(href.split("/")[-2]).replace("-", " ")
                yield J(title=t, location="", url=href, posted=None, dated=False, detail=lambda u=href: page_detail(u + "?in_iframe=1"))
            if not re.search(rf"pr={pr + 1}\b", page):
                break


def jibe(c, cut):
    """iCIMS / Google "Jibe" career sites (jobs.keysight.com, careers.nisa.com): public JSON with posting dates.
    slug = host, site = the job path ("external/jobs" or "jobs")."""
    host, path = c["slug"], (c.get("site") or "jobs").strip("/")
    for page in range(1, 11):
        d = get(f"https://{host}/api/jobs?page={page}&sortBy=posted_date&descending=true&limit=100&internal=false")
        rows = [w.get("data", w) for w in d.get("jobs", [])]
        dates = []
        for x in rows:
            posted = iso(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", x.get("posted_date") or ""))
            dates.append(posted)
            yield J(title=x.get("title") or "", location=x.get("full_location") or x.get("location_name") or "",
                    country=x.get("country_code") or "", url=f"https://{host}/{path}/{x.get('slug') or x.get('req_id')}",
                    posted=posted, desc=" ".join(strip(x.get(k)) for k in ("description", "responsibilities", "qualifications")))
        newest_first = all(a and b and a >= b for a, b in zip(dates, dates[1:]))
        if len(rows) < 100 or (newest_first and dates and dates[-1] and dates[-1] < cut):
            return


def adp(c, cut):
    """ADP Workforce Now career centers (public JSON): slug = the cid in the board's URL."""
    cid = c["slug"]
    api = "https://workforcenow.adp.com/mascsr/default/careercenter/public/events/staffing/v1/job-requisitions"
    for skip in range(0, 400, 20):
        d = get(f"{api}?cid={cid}&lang=en_US&locale=en_US&$top=20&$skip={skip}")
        rows = d.get("jobRequisitions") or []
        for x in rows:
            cf_ = x.get("customFieldGroup") or {}
            posted = next((iso(f.get("dateValue")) for f in cf_.get("dateFields") or []
                           if (f.get("nameCode") or {}).get("codeValue") == "PostingDate"), None) or iso(x.get("postDate"))
            ext = next((f.get("stringValue") for f in cf_.get("stringFields") or []
                        if (f.get("nameCode") or {}).get("codeValue") == "ExternalJobID" and f.get("stringValue")), None)
            locs = [((l.get("nameCode") or {}).get("shortName") or "").strip() for l in x.get("requisitionLocations") or []]
            yield J(title=x.get("requisitionTitle") or "", location=" ; ".join(l for l in locs if l), url=
                    f"https://workforcenow.adp.com/mascsr/default/mdf/recruitment/recruitment.html?cid={cid}&jobId={ext or x['itemID']}&lang=en_US",
                    posted=posted, detail=lambda i=x["itemID"]: strip(get(f"{api}/{i}?cid={cid}&lang=en_US&locale=en_US").get("requisitionDescription")))
        if not rows or skip + 20 >= ((d.get("meta") or {}).get("totalNumber") or 0):  # pages can hold 19 of 20
            return


def paylocity(c, cut):
    """Paylocity job boards: the "All jobs" page carries the list as JSON. slug = the company GUID."""
    page = get(f"https://recruiting.paylocity.com/Recruiting/Jobs/All/{c['slug']}", raw=True)
    m = re.search(r"window\.pageData\s*=\s*(\{.*?\});\s*\n", page, re.S)
    for x in (json.loads(m.group(1)).get("Jobs") or []) if m else []:
        l = x.get("JobLocation") or {}
        url = f"https://recruiting.paylocity.com/Recruiting/Jobs/Details/{x['JobId']}"
        yield J(title=x.get("JobTitle") or "", url=url, posted=iso(x.get("PublishedDate")), country=l.get("Country") or "",
                location=" ".join(str(l.get(k) or "") for k in ("City", "State", "Country")) + (" remote" if x.get("IsRemote") else ""),
                detail=lambda u=url: page_detail(u))


def successfactors(c, cut):
    """SAP SuccessFactors career sites (careers.westpharma.com): public search page, newest first, date-only."""
    host = c["slug"]
    for start in range(0, 400, 50):
        page = get(f"https://{host}/search/?q=&sortColumn=referencedate&sortDirection=desc&startrow={start}", raw=True)
        rows = re.findall(r'<tr class="data-row">(.*?)</tr>', page, re.S)
        last = None
        for r in rows:
            a = re.search(r'href="(/job/[^"]+)"[^>]*>(.*?)</a>', r, re.S)
            d = re.search(r'class="jobDate[^"]*"[^>]*>\s*([A-Za-z]{3} \d{1,2}, \d{4})', r)
            loc = re.search(r'class="colLocation[^"]*"[^>]*>\s*<span class="jobLocation">\s*(.*?)\s*</span>', r, re.S)
            if not a:
                continue
            try:
                last = datetime.strptime(d.group(1), "%b %d, %Y").replace(tzinfo=timezone.utc) + timedelta(hours=16) if d else None
            except ValueError:
                last = None
            url = f"https://{host}{html.unescape(a.group(1))}"
            yield J(day_only=True, title=html.unescape(strip(a.group(2))), location=strip(loc.group(1)) if loc else "",
                    url=url, posted=last, detail=lambda u=url: page_detail(u))
        if len(rows) < 50 or (last and last < cut - timedelta(hours=24)):
            return


def radancy(c, cut):  # Radancy / TalentBrew career sites (careers.unitedhealthgroup.com); no dates: new = not seen before
    host = c["slug"]
    for p in range(1, 4):
        d = get(f"https://{host}/search-jobs/results?ActiveFacetID=0&CurrentPage={p}&RecordsPerPage=100&Distance=50&RadiusUnitType=0"
                "&Keywords=&Location=&ShowRadius=False&IsPagination=False&CustomFacetName=&FacetTerm=&FacetType=0"
                "&SearchResultsModuleName=Search+Results&SearchFiltersModuleName=Search+Filters&SortCriteria=1&SortDirection=1&SearchType=5",
                extra={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})
        res = d.get("results", "") if isinstance(d, dict) else ""
        items = re.findall(r'<a href="(/job/[^"]+)"[^>]*data-job-id="\d+"[^>]*>(.*?)</a>', res, re.S)
        for href, inner in items:
            t = re.search(r"<h2[^>]*>(.*?)</h2>", inner, re.S)
            loc = re.search(r'class="(?:job-)?location[^"]*">(.*?)</span>', inner, re.S)
            url = f"https://{host}{href}"
            yield J(title=html.unescape(strip(t.group(1))) if t else "", location=strip(loc.group(1)) if loc else "",
                    url=url, posted=None, dated=False, detail=lambda u=url: page_detail(u))
        if len(items) < 100:
            return


# ---------------- company career pages (10 Dec 2026) ----------------
# For employers with no public board JobRadar can read (careers.csv: company,url,lca,source). The page is read once per
# sweep. If it links or embeds a hiring system JobRadar knows (Greenhouse, Lever, Ashby, Workable, Rippling, BambooHR,
# SmartRecruiters, Workday), that board is read instead, with its dates. Otherwise every schema.org JobPosting block and
# every same-site link that looks like a job is listed; these have no dates, so "new" means not seen on an earlier sweep
# (the first sweep only remembers them). Pages built only by JavaScript show 0 jobs: `--careers-report` lists them so
# they can move to the board watchlist or get an alert instead.
EMBEDS = [
    ("greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([A-Za-z0-9_-]+)"),
    ("lever", r"jobs\.lever\.co/([A-Za-z0-9_.-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)"),
    ("workable", r"apply\.workable\.com/([A-Za-z0-9_-]+)"),
    ("rippling", r"ats\.rippling\.com/([A-Za-z0-9_-]+)"),
    ("bamboohr", r"([A-Za-z0-9_-]+)\.bamboohr\.com/(?:careers|jobs)"),
    ("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com/([A-Za-z0-9_-]+)"),
]
EMBED_SKIP = {"embed", "v1", "api", "jobs", "careers", "boards", "static", "assets", "js", "widget"}
WD_LINK = re.compile(r"https://([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)")
JOB_HREF = re.compile(r"/(jobs?|careers?|positions?|openings?|opportunit(y|ies)|vacanc(y|ies)|requisitions?)/", re.I)


def detect_board(page):
    """A hiring system the career page links or embeds, as a companies.csv-style dict, or None."""
    m = WD_LINK.search(page or "")
    if m:
        return {"ats": "workday", "slug": f"{m.group(1)}.{m.group(2)}", "site": m.group(3)}
    for ats, pat in EMBEDS:
        for m in re.finditer(pat, page or ""):
            slug = urllib.parse.unquote(m.group(1)).strip("./")
            if slug and slug.lower() not in EMBED_SKIP:
                return {"ats": ats, "slug": slug, "site": ""}
    return None


def page_jobs(page, base):
    """Jobs listed on a plain career page: JobPosting blocks first, then same-site links that look like jobs."""
    seen, out = set(), []
    for blob in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page or ""):
        try:
            d = json.loads(blob.strip())
        except Exception:
            continue
        items = d if isinstance(d, list) else (d.get("@graph") or d.get("itemListElement") or [d]) if isinstance(d, dict) else []
        for x in items:
            x = x.get("item", x) if isinstance(x, dict) else x
            if isinstance(x, dict) and x.get("@type") == "JobPosting" and x.get("title"):
                u = urllib.parse.urljoin(base, x.get("url") or base)
                if u not in seen:
                    seen.add(u); out.append((html.unescape(x["title"]).strip(), u, iso(x.get("datePosted"))))
    host = urllib.parse.urlparse(base).netloc.split(":")[0].removeprefix("www.")
    for href, inner in re.findall(r'(?is)<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', page or ""):
        u = urllib.parse.urljoin(base, html.unescape(href))
        h = urllib.parse.urlparse(u).netloc.split(":")[0].removeprefix("www.")
        t = strip(inner)
        if (h == host or h.endswith("." + host)) and JOB_HREF.search(urllib.parse.urlparse(u).path) and 6 <= len(t) <= 120 \
                and u.rstrip("/") != base.rstrip("/") and u not in seen:
            seen.add(u); out.append((t, u, None))
    return out


def careerpage(c, cut):
    url = c["slug"]
    page = get(url, raw=True, timeout=30)
    b = detect_board(page)
    if b and b["ats"] in FETCH and b["ats"] != "careerpage":
        yield from FETCH[b["ats"]]({**c, **b}, cut)
        return
    for title, u, posted in page_jobs(page, url):
        yield J(title=title, location="", url=u, posted=posted, dated=bool(posted),
                detail=lambda u=u: page_detail(u))


def load_careers(root):
    """careers.csv rows as companies.csv rows (ats = careerpage, slug = the careers URL)."""
    p = root / "careers.csv"
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return [{"company": r["company"], "ats": "careerpage", "slug": r["url"].strip(), "site": "", "lca": r.get("lca", ""),
                 "source": r.get("source", "")} for r in csv.DictReader(f)
                if r.get("url", "").startswith("http") and not r["company"].startswith("#")]


FETCH = dict(greenhouse=greenhouse, lever=lever, ashby=ashby, smartrecruiters=smartrecruiters, workday=workday,
             oracle=oracle, workable=workable, rippling=rippling, bamboohr=bamboohr, icims=icims,
             amazon=amazon, google=google, eightfold=eightfold, tiktok=tiktok, avature=avature, fantastic=fantastic,
             jibe=jibe, adp=adp, paylocity=paylocity, successfactors=successfactors, radancy=radancy,
             careerpage=careerpage)


# ---------------- pipeline ----------------
def board_key(c):
    k = f"{c['ats']}:{c['slug']}:{c.get('site','')}"
    # 23 Nov 2026: iCIMS moved from page-1 search results to the full sitemap. The new key makes all 318 iCIMS boards
    # seed once (remember every job, alert on none), so older jobs the search pages never showed don't flood HOT/MAYBE.
    return k + ":sitemap" if c["ats"] == "icims" else k


SWEEP_T0 = time.time()
BOARD_CAP = float(os.environ.get("BOARD_CAP", "180"))      # seconds a board or page may go with no request finishing
# Stage deadlines, seconds after the sweep starts (GitHub kills the job at 25 min; healthy fast-lane sweeps take ~7):
# boards stop at 15 min, the 429 retry pass at 17, job-page details at 20, the alert inbox at 21.5. The files, the
# phone alerts and the git commit then still finish inside the limit.
BOARDS_BY = float(os.environ.get("SWEEP_BUDGET", "900"))
RETRY_BY, DETAILS_BY, ALERTS_BY = BOARDS_BY + 120, BOARDS_BY + 300, BOARDS_BY + 390


def within(fn, deadline, default, what):
    """Run fn() in a helper thread and stop waiting at the deadline (seconds after SWEEP_T0)."""
    box = {}
    def go():
        try:
            box["r"] = fn()
        except Exception as e:
            box["e"] = e
    t = threading.Thread(target=go, daemon=True); t.start()
    t.join(max(5.0, deadline - (time.time() - SWEEP_T0)))
    if t.is_alive():
        log(f"{what}: gave up at the stage deadline")
        return default
    if "e" in box:
        raise box["e"]
    return box["r"]


def log(msg):
    print(f"[{time.time() - SWEEP_T0:6.0f}s] {msg}", file=sys.stderr, flush=True)


def bounded_map(fn, items, workers, label, name, fallback, deadline=None):
    """2 Dec 2026: every fast-lane run since 6 pm ET 1 Dec hung until GitHub's 25-minute limit killed it, and the
    buffered report never printed. Same as ex.map, but a board is given up (fallback(item)) only when none of its
    requests has finished for BOARD_CAP seconds: a big board paging slowly, backing off a 429 or waiting for a Workday
    host slot keeps going. The whole map stops at its stage deadline, boards over 90 s are logged with their time, and a
    heartbeat names what is still running, so a stalled site shows in the log."""
    ex = cf.ThreadPoolExecutor(workers)

    def wrapped(i, it):
        _task.key = (label, i)
        PROGRESS[_task.key] = t_start[i] = time.time()
        try:
            return fn(it)
        finally:
            took = time.time() - t_start[i]
            if took > 90:
                log(f"{label}: slow but finished: {name(it)} in {took:.0f}s")
            _task.key = None

    t_start = {}
    futs = {ex.submit(wrapped, i, it): i for i, it in enumerate(items)}
    res, pending, last = [None] * len(items), set(futs), 0.0
    t_map = time.time()
    while pending:
        done, pending = cf.wait(pending, timeout=15, return_when=cf.FIRST_COMPLETED)
        for f in done:
            i = futs[f]
            try:
                res[i] = f.result()
            except Exception as e:  # fn is expected to catch its own errors; keep the sweep alive regardless
                res[i] = fallback(items[i], f"{type(e).__name__} {str(e)[:60]}")
        now = time.time()
        stuck = [f for f in pending if (label, futs[f]) in PROGRESS and now - PROGRESS[(label, futs[f])] > BOARD_CAP]
        over = now - SWEEP_T0 > (BOARDS_BY if deadline is None else deadline)
        for f in (list(pending) if over else stuck):
            i = futs[f]
            why = "stage deadline reached" if over else f"no request finished for {BOARD_CAP:.0f}s"
            log(f"{label}: giving up on {name(items[i])} ({why})")
            res[i] = fallback(items[i], why)
            f.cancel()
            pending.discard(f)
        if now - last >= 60 and pending:
            slow = sorted((now - t_start[futs[f]], name(items[futs[f]])) for f in pending if futs[f] in t_start)[-5:]
            log(f"{label}: {len(items) - len(pending)}/{len(items)} done; longest running: "
                + ", ".join(f"{n} {t:.0f}s" for t, n in reversed(slow)))
            last = now
    ex.shutdown(wait=False, cancel_futures=True)
    log(f"{label}: finished {len(items)} in {time.time() - t_map:.0f}s")
    return res


def scan(c, cut, seeded):
    out, err = [], None
    sem = LIMIT.get(c["ats"])
    try:
        if sem:
            take(sem)
    except SlotWait as e:
        return c, [], f"{c['company']} ({board_key(c)}): SlotWait {e}"
    try:
        for j in FETCH[c["ats"]](c, cut):
            if not j["title"] or not TITLE_OK.search(j["title"]) or TITLE_BAD.search(j["title"]):
                continue
            j["soft_senior"] = bool(TITLE_SOFT.search(j["title"]))
            if looks_foreign(j["location"], j.get("country")):
                continue
            if j["dated"] and j["posted"] and j["posted"] < cut:
                continue
            if not j["dated"] and not seeded:  # first look at an undated board: remember, don't alert
                j["seed_only"] = True
            j["company"], j["lca_col"] = j.get("company") or c["company"], c.get("lca", "")
            out.append(j)
    except Exception as e:
        err = f"{c['company']} ({board_key(c)}): {type(e).__name__} {str(e)[:70]}"
    finally:
        if sem:
            sem.release()
    return c, out, err


BOILER = re.compile(r"(is an equal (employment )?opportunity|equal opportunity employer|we are an equal|\beeo\b|"
                    r"reasonable accommodation|e-verify|know your rights|pay transparency nondiscrimination)", re.I)


def trim(t, cap=7000):
    m = BOILER.search(t, int(len(t) * 0.5))
    t = t[:m.start()] if m else t
    return t if len(t) <= cap else t[:cap] + " [...]"


def load_detail(j):
    if not j["desc"] and j["detail"]:
        try:
            r = j["detail"]() or ""
            if isinstance(r, dict):  # Workday and JSON-LD pages: description plus the posting's own country and places
                j["desc"] = r.get("desc") or ""
                if r.get("title") and not j.get("dated", True):  # sitemap boards guessed the title from the URL
                    j["title"] = r["title"]
                if r.get("country"):
                    j["country"] = r["country"]
                if r.get("loc"):
                    j["location"] = " ; ".join(x for x in (j["location"], r["loc"]) if x and x.strip())
            else:
                j["desc"] = r
        except Exception:
            pass
    j.pop("detail", None)
    return j


def sponsors():
    p = ROOT / "sponsors.csv"
    if not p.exists():
        return {}
    with open(p, newline="", encoding="utf-8") as f:
        d = {}
        for r in csv.DictReader(f):  # value = filings in his occupations, or 1 if the employer sponsors 5+ in any role
            n, anyn = int(r["lca_count"]), int(r.get("lca_any") or 0)
            k = norm(r["employer"])
            if n or anyn >= 5:
                d[k] = max(d.get(k, 0), n if n else -anyn)
        return d


def norm(s):
    s = re.sub(r"\b(inc|llc|l\.?l\.?c|corp|corporation|co|company|n\.?a|na|lp|l\.?p|ltd|plc|group|holdings?|the|usa|us|america)\b\.?", " ", s.lower())
    return re.sub(r"[^a-z0-9]", "", s)


def tkey(title):
    t = re.split(r"\s+[-–|]\s+|\s*\(", title.lower())[0]
    return re.sub(r"[^a-z0-9]", "", t)[:40]


def jkey(company, title):
    return norm(company)[:12] + "|" + tkey(title)


def classify(j, spons):
    text = j["title"] + " " + j["desc"]
    ev, eq = elig_verdict(j["desc"])
    j["elig"] = (ev, eq[:2])
    if ev == "BLOCK":
        return "SKIP", f'eligibility: "{eq[0][:220]}"'
    m = BLOCK_RE.search(text)
    if m:
        a = max(0, m.start() - 50)
        return "SKIP", f'eligibility: "...{text[a:m.end() + 30]}..."'
    f = FEE_RE.search(text)
    if f:
        a = max(0, f.start() - 40)
        return "SKIP", f'not a W-2 job he can take (fee, corp-to-corp or 1099): "...{text[a:f.end() + 30]}..."'
    enr = needs_enrollment(j["desc"])
    if enr:
        return "SKIP", f'needs current enrollment: "...{enr[:200]}..."'
    if INTERN_RE.search(j["title"]):
        st, why = internship_status(j["title"], j["desc"])
        j["intern"] = st
        if st == "student":
            return "SKIP", f'student-only internship: "...{why[:200]}..."'
    y = min_yoe(j["desc"])
    j["yoe"] = y
    ref = is_referral(j.get("company"))
    j["referral"] = ref
    if y is not None and y >= (5 if ref else 4):
        return "SKIP", f"asks {y}+ years"
    loc = j["location"] or ""
    if looks_foreign(loc, j.get("country")):
        return "SKIP", "outside US" + (f" ({j['country']})" if country_foreign(j.get("country")) else "")
    if not us_loc(loc) and FOREIGN.search(j["title"] + " " + j["url"] + " " + j["desc"][:400]):
        return "SKIP", "outside US"
    # 23 Nov 2026: a location the gate cannot place ("Basel", "RMZ TITANIUM") stays only if the description names a US
    # place, a dollar pay range, 401(k), E-Verify or a US-style EEO line. Unreadable descriptions fall through to CHECK.
    # Workday is left out: its site names ("Medical Plaza North", "TARRYTOWN") are often US hospitals and campuses, and
    # its own country field (workday_detail) already decides those postings.
    if (loc.strip() and not j.get("country") and "myworkdayjobs" not in j["url"] and not us_loc(loc)
            and not GENERIC_LOC.search(loc) and len(j["desc"]) >= 200 and not US_EVIDENCE.search(j["desc"])):
        return "SKIP", "outside US (no US place in the location or description)"
    fit, have, lack = fit_estimate(text)
    if y == 3:
        fit = min(fit, 55)
    j.update(fit=fit, have=have, lack=lack)
    k = norm(j["company"])
    col = str(j.get("lca_col") or "").strip().lower()
    lca = "cap-exempt" if col == "cap-exempt" else (int(col) if col.isdigit() else None)
    if lca is None and k:
        lca = spons.get(k) or next((v for kk, v in spons.items() if len(k) > 4 and kk.startswith(k)), None)
    j["lca"] = lca
    if len(j["desc"]) < 200:
        return "CHECK", "description not readable by the scanner; open the link"
    sponsor_ok = bool(lca) or not spons
    early = early_program(j["title"], j["desc"])
    builder = not CORE.search(j["title"]) and builder_role(j["title"], j["desc"], y)
    entry_fin = not CORE.search(j["title"]) and entry_finance_analyst(j["title"], j["desc"])
    core = bool(CORE.search(j["title"])) or early or builder or entry_fin
    tech = any(k in " " + j["desc"].lower() for k in ("python", "sql", " r ", "statistic", "machine learning", "tableau", "power bi"))
    j["scope"] = "builder" if builder else ("core" if core else "broad")
    jt, hrs, jt_note = job_type(j["title"], j["desc"])
    j.update(jobtype=jt, hours=hrs)
    opt_ok = not (jt == "volunteer/unpaid" or (hrs is not None and hrs < 20 and jt == "part-time"))
    soft = j.get("soft_senior")
    notes = [("early-talent program" if early else ""), ("entry-level finance or risk analyst" if entry_fin else ""), ("builder role: Python and SQL asked, 0-2 years" if builder else ""),
             ("title says Senior/II: " + ("no years stated, check the level" if y is None else f"asks {y} years") if soft else ""),
             ("referral company: ask your referral" if ref else ""),
             (f"asks {y} years (referral stretch)" if ref and y == 4 else "")]
    intern_silent = j.get("intern") == "silent"  # 25 Nov 2026: an internship reaches HOT only when it shows graduates can apply
    if core and tech and fit >= 55 and sponsor_ok and opt_ok and not soft and not (ref and y == 4) and not intern_silent:
        return "HOT", " ".join(x for x in [jt_note] + notes if x)
    if soft and not ref and not (core and fit >= 55 and sponsor_ok):  # Senior/II titles: only strong core fits surface
        return "LOW", "senior title below the bar"
    if (core and fit >= 40) or (not core and tech and fit >= 62 and sponsor_ok) or (ref and fit >= 45 and opt_ok):
        return "MAYBE", " ".join(x for x in [("" if sponsor_ok else "no H-1B filings found for this employer"),
                                             ("" if core else "broad title"), jt_note] + notes if x)
    return "LOW", ""


def ntfy(topic, title, msg, url=None, prio="default"):
    h = {"Title": title.encode("ascii", "ignore").decode(), "Priority": prio, "Tags": "briefcase"}
    if url:
        h["Click"] = url
    try:
        within(lambda: urllib.request.urlopen(urllib.request.Request(f"https://ntfy.sh/{topic}", data=msg.encode(), headers=h), timeout=15),
               time.time() - SWEEP_T0 + 20, None, "phone push")
    except Exception as e:
        print("push failed:", e)


def et(d):
    return d.astimezone(ET).strftime("%b %d %H:%M ET") if d else "?"


def lca_text(v):
    if v == "cap-exempt":
        return "cap-exempt employer"
    if not v:
        return "none found (check myvisajobs)"
    return f"{v} in data/analytics/finance occupations" if v > 0 else f"0 in his occupations, {-v} in other roles"


def posted_text(j):
    if not j.get("dated") or not j.get("posted"):
        return "new since the previous sweep (board shows no date)"
    if j.get("day_only"):
        return j["posted"].astimezone(ET).strftime("%b %d (board gives the date only)")
    return et(j["posted"])


def entry(j, n):
    return (f"---\n\n## {n}. [{j['tier']}]{' [REFERRAL]' if j.get('referral') else ''} {j['company']} | {j['title']}\n"
            f"- Link: {j['url']}\n- Location: {' '.join(j['location'].split()) or 'see posting'}\n- Posted: {posted_text(j)}\n"
            f"- Scanner fit: ~{j.get('fit')} | Min YOE: {j.get('yoe')} | H-1B (certified LCAs, Oct 2024-Dec 2025): {lca_text(j.get('lca'))}\n"
            f"- Type: {j.get('jobtype','full-time')}{' (' + str(j['hours']) + ' h/week stated)' if j.get('hours') else ''}\n"
            f"- Title scope: {j.get('scope','-')} | Has: {', '.join(j.get('have', [])[:14]) or '-'} | Lacks: {', '.join(j.get('lack', [])) or '-'}"
            f"{'  | Note: ' + j['why'].strip() if j.get('why', '').strip() else ''}\n"
            f"- Eligibility: {(j.get('elig') or ('NONE', []))[0]}{' | ' + ' / '.join(q[:220] for q in (j.get('elig') or ('', []))[1]) if (j.get('elig') or ('', []))[1] else ' (no sponsorship or authorization sentence found: still read the employer page)'}\n\n### Job description\n\n{trim(j['desc']).strip() or '(not readable; open the link)'}\n")


def render(day, rows, tier_set, label):
    rows = [r for r in rows if r["tier"] in tier_set]
    rows.sort(key=lambda r: (not r.get("referral"), bool(r.get("soft_senior")), -(r.get("fit") or 0)))
    head = [f"# {label} postings for Aryan, {day} (JobRadar, posted in the last 24 h)\n",
            "Scanner fit is a keyword prefilter, not the Step 1 assessment. Eligibility wording was screened automatically; "
            "re-check it in Step 1.\n", "| # | Company | Title | Fit | H-1B | Posted |", "|---|---|---|---|---|---|"]
    for i, r in enumerate(rows, 1):
        head.append(f"| {i} | {r['company']} | {r['title']} | {r.get('fit')} | {lca_text(r.get('lca'))} | {posted_text(r)} |")
    return "\n".join(head) + "\n\n" + "".join(entry(r, i) + "\n" for i, r in enumerate(rows, 1))


def audit_alerts(a, now, day, out, index, alerts_seen):
    """Pull LinkedIn/HiringCafe/Glassdoor/Indeed/Jobright alert emails. Relevant postings JobRadar never saw go to
    out/jobs-DAY-alerts.md (and missing_companies.csv); every relevant one is logged to coverage.csv."""
    if a.dry_run or not os.environ.get("ALERTS_IMAP_USER"):
        return ""
    try:
        import alerts
        items = alerts.fetch()
    except Exception as e:
        return f"Alert inbox: error {type(e).__name__}: {str(e)[:80]}"
    rel = []
    for x in items:
        if x["url"] in alerts_seen or not (CORE.search(x["title"]) or BUILDER.search(x["title"])) or TITLE_BAD.search(x["title"]):
            continue
        if looks_foreign(x["location"]):
            continue
        alerts_seen[x["url"]] = now.isoformat()
        k = jkey(x["company"], x["title"])
        ck, tk = k.split("|")
        hit = index.get(k) or next((v for kk, v in index.items() if kk.split("|")[1] == tk and len(ck) >= 8
                                    and (kk.startswith(ck[:8]) or ck.startswith(kk.split("|")[0]))), None)
        x["caught"] = bool(hit)
        x["lead_min"] = round((x["received"] - iso(hit)).total_seconds() / 60) if hit else ""
        rel.append(x)
    if not rel:
        return "Alert inbox: no new relevant alert postings"
    cov = out / "coverage.csv"
    first = not cov.exists()
    with open(cov, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if first:
            w.writerow(["received_utc", "source", "company", "title", "caught_by_jobradar", "jobradar_lead_minutes", "url"])
        for x in rel:
            w.writerow([x["received"].isoformat(), x["source"], x["company"], x["title"], x["caught"], x["lead_min"], x["url"]])
    missed = [x for x in rel if not x["caught"]]
    if missed:
        mp = out / "missing_companies.csv"
        first = not mp.exists()
        with open(mp, "a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if first:
                w.writerow(["date", "company", "title", "source", "url"])
            for x in missed:
                w.writerow([day, x["company"], x["title"], x["source"], x["url"]])
        ap_ = out / f"jobs-{day}-alerts.md"
        new_file = not ap_.exists()
        with open(ap_, "a", encoding="utf-8") as f:
            if new_file:
                f.write(f"# Alert-only postings, {day}\n\nFound in your LinkedIn/HiringCafe/Glassdoor/Indeed/Jobright alert emails "
                        "but not on any JobRadar board. The description is not fetched: open the link, and paste the JD to "
                        "Claude if it looks right.\n\n| Source | Company | Title | Location | Link |\n|---|---|---|---|---|\n")
            for x in missed:
                f.write(f"| {x['source']} | {x['company']} | {x['title']} | {x['location']} | {x['url']} |\n")
    # rolling 7-day coverage
    rows = list(csv.DictReader(open(cov, encoding="utf-8")))
    wk = [r for r in rows if r["received_utc"] >= (now - timedelta(days=7)).isoformat()]
    hits = [r for r in wk if r["caught_by_jobradar"] == "True"]
    leads = sorted(int(r["jobradar_lead_minutes"]) for r in hits if str(r["jobradar_lead_minutes"]).lstrip("-").isdigit())
    med = leads[len(leads) // 2] if leads else None
    return (f"Coverage audit (7 days): JobRadar had {len(hits)}/{len(wk)} = {100 * len(hits) // max(1, len(wk))}% of relevant alert "
            f"postings; median {'lead' if (med or 0) >= 0 else 'lag'} {abs(med) if med is not None else '-'} min vs the alert email. "
            f"This sweep: {len(rel)} relevant alert postings, {len(missed)} not on JobRadar boards.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=WINDOW_H)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--skip", default="", help="ATS types to leave out, e.g. workable")
    ap.add_argument("--delay", type=float, default=0, help="seconds between boards (slow lane for rate-limited ATS)")
    ap.add_argument("--workers", type=int, default=48)
    a = ap.parse_args()
    t0, now = time.time(), datetime.now(timezone.utc)
    cut = now - timedelta(hours=a.hours)
    only, skip = set(a.only.split(",")) - {""}, set(a.skip.split(",")) - {""}
    with open(ROOT / "companies.csv", newline="", encoding="utf-8") as f:
        companies = [r for r in csv.DictReader(f) if r.get("ats") in FETCH and not r["company"].startswith("#")
                     and (not only or r["ats"] in only) and r["ats"] not in skip
                     and (r["ats"] != "fantastic" or "fantastic" in only)]
    known = {norm(r["company"]) for r in companies}
    companies += [r for r in load_careers(ROOT) if norm(r["company"]) not in known  # a real board row wins
                  and (not only or "careerpage" in only) and "careerpage" not in skip]
    if a.delay:
        a.workers = 1
    sp = ROOT / "state.json"
    state = json.loads(sp.read_text()) if sp.exists() else {}
    seen, boards = state.get("seen", {}), state.get("boards", {})
    index, alerts_seen = state.get("index", {}), state.get("alerts_seen", {})
    spons = sponsors()

    found, errs = [], []
    def run(c):
        if a.delay:
            time.sleep(a.delay)
        return scan(c, cut, board_key(c) in boards)
    bname = lambda c: f"{c['company']} ({board_key(c)})"
    bfail = lambda c, why: (c, [], f"{bname(c)}: {why}")
    log(f"scanning {len(companies)} boards with {a.workers} workers")
    retry = []
    for c, out, err in bounded_map(run, companies, a.workers, "boards", bname, bfail, BOARDS_BY):
        found += out
        if err and "429" in err:
            retry.append(c)
        elif err:
            errs.append(err)
        else:
            boards[board_key(c)] = now.isoformat()
    if retry:  # boards that were still rate-limited after back-off get one slower pass
        time.sleep(20)
        for c, out, err in bounded_map(lambda c: scan(c, cut, board_key(c) in boards), retry, 4, "retry", bname, bfail, RETRY_BY):
            found += out
            if err:
                errs.append(err)
            else:
                boards[board_key(c)] = now.isoformat()
    uniq, pair = {}, set()
    for j in found:
        p = (norm(j["company"]), j["title"].lower().strip())
        if j["url"] in uniq or p in pair:
            continue
        uniq[j["url"]] = j; pair.add(p)
    for j in uniq.values():  # every title-matched posting JobRadar has ever seen, for the coverage audit
        index.setdefault(jkey(j["company"], j["title"]), now.isoformat())
    new = [j for j in uniq.values() if j["url"] not in seen]
    alert = [j for j in new if not j.get("seed_only")]
    alert = bounded_map(load_detail, alert, a.workers, "details",
                        lambda j: f"{j['company']} | {j['title'][:40]}", lambda j, why: dict(j), DETAILS_BY)
    for j in alert:
        j["tier"], j["why"] = classify(j, spons)
    rank = {"HOT": 0, "CHECK": 1, "MAYBE": 2, "LOW": 3, "SKIP": 4}
    alert.sort(key=lambda j: (rank[j["tier"]], -(j.get("fit") or 0)))
    keep = [j for j in alert if j["tier"] in ("HOT", "CHECK", "MAYBE")]

    out = ROOT / "out"; out.mkdir(exist_ok=True)
    day = now.astimezone(ET).strftime("%Y-%m-%d")
    store = out / f"day-{day}.json"
    rows = json.loads(store.read_text()) if store.exists() and not a.dry_run else []
    for j in keep:
        r = {k: v for k, v in j.items() if k not in ("detail", "seed_only", "lca_col")}
        r["posted"] = j["posted"].isoformat() if j.get("posted") else None
        r["desc"] = trim(j["desc"])
        rows.append(r)
    for r in rows:
        r["posted"] = iso(r["posted"]) if isinstance(r["posted"], str) else r["posted"]
    suffix = "-dryrun" if a.dry_run else ""
    (out / f"jobs-{day}-hot{suffix}.md").write_text(render(day, rows, {"HOT", "CHECK"}, "HOT"), encoding="utf-8")
    (out / f"jobs-{day}-maybe{suffix}.md").write_text(render(day, rows, {"MAYBE"}, "MAYBE"), encoding="utf-8")
    if not a.dry_run:
        store.write_text(json.dumps([{**r, "posted": r["posted"].isoformat() if r["posted"] else None} for r in rows]), encoding="utf-8")
    daily = out / f"jobs-{day}-maybe.md"
    log("reading the alert inbox")
    cov_line = within(lambda: audit_alerts(a, now, day, out, index, alerts_seen), ALERTS_BY,
                      "Alert inbox: skipped this sweep (no answer before the stage deadline)", "alert inbox")
    log("alert inbox done")
    took = time.time() - t0
    summ = [f"# Sweep {now.astimezone(ET):%Y-%m-%d %H:%M ET}: {len(companies)} boards, {len(alert)} new matches, "
            f"{len(keep)} kept, {len(errs)} board errors, {took:.0f}s\n", cov_line]
    it = [j for j in alert if INTERN_RE.search(j["title"])]
    if it:  # 25 Nov 2026: keep the internship drop visible, so the lane can be judged on numbers
        stu = sum(1 for j in it if "student-only internship" in (j.get("why") or "") or "current enrollment" in (j.get("why") or ""))
        summ.append(f"Internships this sweep: {len(it)} new, {stu} student-only (SKIP), "
                    f"{sum(1 for j in it if j['tier'] in ('HOT', 'MAYBE'))} kept as HOT or MAYBE.")
    for j in alert:
        summ.append(f"- [{j['tier']}] {j['company']} | {j['title']} | fit~{j.get('fit','-')} | {j['url']}" +
                    (f" | {j['why']}" if j.get("why") else ""))
    if errs:
        summ.append("\n## Board errors\n" + "\n".join("- " + e for e in sorted(errs)[:300]))
    (out / "latest.md").write_text("\n".join(summ), encoding="utf-8")
    print("\n".join(summ[:80]))
    if a.dry_run:
        return

    topic = os.environ.get("NTFY_TOPIC")
    if topic:
        for j in [j for j in keep if j["tier"] == "HOT"][:15]:
            ntfy(topic, f"HOT: {j['company']}", f"{j['title']}\nfit~{j['fit']}  H-1B: {lca_text(j.get('lca'))}  {j['location'][:50]}", j["url"], "high")
        rest = [j for j in keep if j["tier"] != "HOT"]
        if rest:
            ntfy(topic, f"+{len(rest)} more to review", "\n".join(f"{j['company']}: {j['title']}" for j in rest[:12]),
                 f"https://github.com/{os.environ.get('GITHUB_REPOSITORY','')}/blob/main/out/{daily.name}" if os.environ.get("GITHUB_REPOSITORY") else None)
    for j in new:
        seen[j["url"]] = now.isoformat()
    old = (now - timedelta(days=90)).isoformat()
    old30 = (now - timedelta(days=30)).isoformat()
    sp.write_text(json.dumps({"seen": {k: v for k, v in seen.items() if v > old}, "boards": boards,
                              "index": {k: v for k, v in index.items() if v > old30},
                              "alerts_seen": {k: v for k, v in alerts_seen.items() if v > old30}}, indent=0))
    hist = out / "history.csv"
    first = not hist.exists()
    with open(hist, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if first:
            w.writerow(["found_utc", "posted_utc", "dated", "company", "title", "tier", "fit", "url"])
        for j in alert:
            w.writerow([now.isoformat(), j["posted"].isoformat() if j.get("posted") else "", j.get("dated"),
                        j["company"], j["title"], j["tier"], j.get("fit", ""), j["url"]])


if __name__ == "__main__":
    code = 0
    try:
        main()
    except BaseException:
        import traceback
        traceback.print_exc()
        code = 1
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(code)  # never wait on threads bounded_map gave up on (a normal exit joins every pool thread)
