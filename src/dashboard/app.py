"""Patent Cliff Intelligence — Streamlit 대시보드.

4개 주요 뷰:
  1. Patent Cliff Timeline     — 연도별 특허 만료 타임라인
  2. Therapeutic Area Heatmap  — 치료 영역별 위험도 히트맵
  3. Company Scouting Table    — 투자 후보 기업 목록
  4. Opportunity Matrix        — 기술 수요 × 기업 역량 매트릭스
"""
import os
import sys
from pathlib import Path

# 프로젝트 루트를 sys.path에 추가
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import streamlit as st
import pandas as pd
import numpy as np
import plotly.express as px
import plotly.graph_objects as go
from datetime import date
from sqlalchemy import text

# 환경 변수 로드: config/.env(실제 키) → 루트 .env(템플릿) 순서
from dotenv import load_dotenv
load_dotenv(ROOT / "config" / ".env")   # 실제 키 우선
load_dotenv(ROOT / ".env")              # 템플릿 fallback

from src.db.connection import SessionLocal, init_db
from src.db.models import Patent, Drug, Company, PatentCliffScore


# ── Page config ──────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Patent Cliff Intelligence",
    page_icon="🔬",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Custom CSS ───────────────────────────────────────────────────────────────
st.markdown("""
<style>
    .main-title { font-size: 2rem; font-weight: 700; color: #1F497D; }
    .sub-title  { font-size: 1rem; color: #666; margin-bottom: 1.5rem; }
    .metric-card {
        background: #f0f4f8; border-radius: 8px;
        padding: 1rem; text-align: center;
    }
    .priority-high   { color: #d62728; font-weight: bold; }
    .priority-medium { color: #ff7f0e; font-weight: bold; }
    .priority-low    { color: #2ca02c; }
</style>
""", unsafe_allow_html=True)


# ── DB Session ───────────────────────────────────────────────────────────────
@st.cache_resource
def get_session():
    init_db()
    return SessionLocal()


db = get_session()


# ── Therapeutic Area 재분류 (FDA 'other' → 세분화) ────────────────────────────
_TA_KEYWORDS: dict[str, list[str]] = {
    "oncology": [
        "everolimus", "temsirolimus", "sirolimus", "brigatinib", "alectinib",
        "osimertinib", "gefitinib", "erlotinib", "afatinib", "lorlatinib",
        "ceritinib", "crizotinib", "copanlisib", "idelalisib", "ibrutinib",
        "zanubrutinib", "acalabrutinib", "venetoclax", "navitoclax",
        "lenvatinib", "sorafenib", "sunitinib", "pazopanib", "axitinib",
        "cabozantinib", "regorafenib", "vandetanib", "midostaurin",
        "gilteritinib", "enasidenib", "ivosidenib", "pexidartinib",
        "trametinib", "dabrafenib", "vemurafenib", "binimetinib", "cobimetinib",
        "olaparib", "niraparib", "rucaparib", "talazoparib",
        "carfilzomib", "ixazomib", "selinexor", "belantamab",
        "vorinostat", "romidepsin", "panobinostat", "belinostat",
        "bortezomib", "lenalidomide", "pomalidomide", "thalidomide",
        "asparaginase", "arsenic trioxide", "tretinoin", "decitabine",
        "azacitidine", "clofarabine", "nelarabine", "cladribine",
        "mitapivat", "luspatercept", "sotatercept",
        "casimersen", "golodirsen", "eteplirsen", "viltolarsen",
        "alunbrig",
        # ── 추가 ──
        "abemaciclib", "adagrasib", "alpelisib", "asciminib", "avapritinib",
        "avutometinib", "belumosudil", "belzutifan", "bendamustine", "bosutinib",
        "cabazitaxel", "capivasertib", "capmatinib", "cytarabine", "daunorubicin",
        "dacomitinib", "darolutamide", "degarelix", "duvelisib", "elacestrant",
        "encorafenib", "ensartinib", "entrectinib", "erdafitinib", "eribulin",
        "fedratinib", "fruquintinib", "futibatinib", "glasdegib", "imlunestrant",
        "inavolisib", "infigratinib", "larotrectinib", "lazertinib", "lurbinectedin",
        "lutetium", "mechlorethamine", "melphalan", "mirdametinib", "mitomycin",
        "mobocertinib", "momelotinib", "motixafortide", "neratinib", "nirogacestat",
        "olutasidenib", "omacetaxine", "pacritinib", "palbociclib", "pemigatinib",
        "pirtobrutinib", "ponatinib", "pralsetinib", "quizartinib", "relugolix",
        "repotrectinib", "revumenib", "ribociclib", "rilzabrutinib", "ripretinib",
        "selumetinib", "selpercatinib", "sonidegib", "sotorasib", "sunvozertinib",
        "taletrectinib", "tazemetostat", "tepotinib", "tivozanib", "tovorafenib",
        "trabectedin", "trilaciclib", "tucatinib", "umbralisib", "vimseltinib",
        "vismodegib", "vorasidenib", "ziftomenib", "zongertinib", "apalutamide",
        "enzalutamide", "tipiracil", "trifluridine", "pafolacianine",
        "fluciclovine", "piflufolastat", "flotufolastat",
        "aprepitant", "rolapitant", "fosaprepitant",
        "lutetium lu", "gallium ga", "technetium tc",
    ],
    "cardiovascular": [
        "riociguat", "macitentan", "ambrisentan", "bosentan", "selexipag",
        "epoprostenol", "treprostinil", "iloprost",
        "bivalirudin", "argatroban", "cangrelor", "ticagrelor", "vorapaxar",
        "icosapent ethyl", "eicosapentaenoic", "omega-3",
        "alirocumab", "evolocumab", "inclisiran", "lomitapide", "mipomersen",
        "ivabradine", "ranolazine", "sacubitril", "vericiguat",
        "angiomax",
        # ── 추가 ──
        "aficamten", "aliskiren", "angiotensin ii", "aprocitentan", "atrasentan", "azilsartan", "bempedoic acid",
        "betrixaban", "bexagliflozin", "clevidipine", "colchicine",
        "dronedarone", "etripamil", "finerenone", "mavacamten",
        "regadenoson", "sotagliflozin", "vasopressin", "vorapaxar",
        "nitric oxide", "omega-3-carboxylic", "olezarsen", "plozasiran",
    ],
    "hematology": [
        "ferric maltol", "ferric carboxymaltose", "ferumoxytol", "ferric derisomaltose",
        "iron sucrose", "iron dextran", "sodium ferric gluconate",
        "eltrombopag", "romiplostim", "avatrombopag", "lusutrombopag", "fostamatinib",
        "emicizumab", "fitusiran", "concizumab",
        "voxelotor", "crizanlizumab", "l-glutamine",
        "luspatercept", "sotatercept", "roxadustat", "daprodustat",
        "mitapivat", "etavopivat",
        "accrufer",
        # ── 추가 ──
        "deferasirox", "deferiprone", "defibrotide", "ferric oxyhydroxide",
        "imetelstat", "iptacopan", "vadadustat", "ferric pyrophosphate",
        "ferric citrate", "heparin sodium; taurolidine",
    ],
    "rare_disease": [
        "vutrisiran", "patisiran", "inotersen", "givosiran", "lumasiran",
        "nusinersen", "onasemnogene", "risdiplam",
        "vestronidase", "laronidase", "idursulfase", "elosulfase",
        "alglucosidase", "agalsidase", "taliglucerase", "velaglucerase",
        "sebelipase", "cerliponase", "asfotase",
        "migalastat", "miglustat", "eliglustat",
        "pegvaliase", "sapropterin",
        "nitisinone", "trientine", "penicillamine",
        "betaine", "carglumic acid", "glycerol phenylbutyrate",
        "ravulizumab", "eculizumab", "avacopan",
        "tafamidis", "maralixibat", "odevixibat",
        "vamorolone", "ataluren",
        "amvuttra", "amondys", "gattex",
        # ── 추가 ──
        "amifampridine", "afamelanotide", "arimoclomol", "berotralstat", "cysteamine",
        "danicopan", "defibrotide", "donidalorsen", "elamipretide",
        "eplontersen", "fosdenopterin", "ganaxolone", "givinostat",
        "leniolisib", "lonafarnib", "mavorixafor", "nedosiran",
        "olezarsen", "palovarotene", "plozasiran", "sebetralstat",
        "sepiapterin", "sodium phenylbutyrate", "terlipressin",
        "triheptanoin", "trofinetide", "uridine triacetate",
        "vosoritide", "zilucoplan", "odevixibat", "maralixibat",
        "sparsentan",
    ],
    "infectious_disease": [
        "cabotegravir", "rilpivirine", "dolutegravir", "bictegravir",
        "tenofovir", "emtricitabine", "lamivudine", "abacavir",
        "darunavir", "lopinavir", "ritonavir", "cobicistat", "atazanavir",
        "maraviroc", "ibalizumab", "fostemsavir", "lenacapavir",
        "isavuconazonium", "isavuconazole", "voriconazole", "posaconazole",
        "micafungin", "anidulafungin", "caspofungin",
        "retapamulin", "ozenoxacin", "oritavancin", "dalbavancin", "tedizolid",
        "delafloxacin", "omadacycline", "lefamulin", "cefiderocol",
        "ceftazidime avibactam", "ceftolozane tazobactam",
        "imipenem cilastatin relebactam", "meropenem vaborbactam",
        "sofosbuvir", "ledipasvir", "velpatasvir", "glecaprevir", "pibrentasvir",
        "elbasvir", "grazoprevir", "daclatasvir",
        "molnupiravir", "nirmatrelvir", "remdesivir",
        "baloxavir", "oseltamivir",
        "pretomanid", "bedaquiline", "delamanid",
        "apretude", "altabax", "cresemba",
        # ── 추가 ──
        "acyclovir", "amikacin", "artesunate", "avibactam", "besifloxacin", "brincidofovir",
        "ceftaroline", "doravirine", "durlobactam", "eravacycline",
        "fidaxomicin", "finafloxacin", "ganciclovir", "gepotidacin",
        "ibrexafungerp", "letermovir", "maribavir", "oteseconazole",
        "peramivir", "plazomicin", "rezafungin", "secnidazole",
        "tafenoquine", "tecovirimat", "valganciclovir", "zoliflodacin",
        "sulopenem", "durlobactam",
    ],
    "neurology": [
        "eslicarbazepine", "brivaracetam", "perampanel", "cenobamate",
        "fenfluramine", "cannabidiol", "stiripentol", "everolimus",
        "erenumab", "fremanezumab", "galcanezumab", "eptinezumab",
        "rimegepant", "ubrogepant", "lasmiditan", "atogepant", "zavegepant",
        "florbetapir", "flortaucipir", "florbetaben", "florbetapir f-18",
        "lecanemab", "aducanumab",
        "deutetrabenazine", "valbenazine", "tetrabenazine",
        "dextromethorphan quinidine",
        "siponimod", "ozanimod", "ponesimod",
        "ofatumumab", "ublituximab", "ocrelizumab",
        "aptiom", "amyvid", "anzupgo",
        # ── 추가 ──
        "baclofen", "daridorexant", "dimethyl fumarate", "diroximel fumarate",
        "edaravone", "fingolimod", "istradefylline", "lacosamide",
        "lemborexant", "monomethyl fumarate", "omaveloxolone", "opicapone",
        "safinamide", "sodium oxybate", "calcium oxybate", "suvorexant",
        "tasimelteon", "teriflunomide", "tofersen", "vigabatrin",
        "zonisamide", "florbetaben", "florbetapir", "flortaucipir",
        "viloxazine", "ganaxolone",
    ],
    "psychiatry": [
        "loxapine", "brexpiprazole", "cariprazine", "lumateperone",
        "pimavanserin",
        "flibanserin", "bremelanotide",
        "esketamine", "zuranolone", "brexanolone",
        "vilazodone", "vortioxetine", "levomilnacipran",
        "buprenorphine naloxone", "naltrexone bupropion",
        "pitolisant", "solriamfetol",
        "adasuve", "addyi",
        # ── 추가 ──
        "amisulpride", "asenapine", "dexmedetomidine", "gepirone", "iloperidone",
        "paliperidone", "sodium oxybate", "suvorexant", "daridorexant",
        "lemborexant", "viloxazine", "xanomeline", "remimazolam",
    ],
    "pulmonology": [
        "acetylcysteine", "dornase alfa",
        "ivacaftor", "lumacaftor", "tezacaftor", "elexacaftor",
        "nintedanib", "pirfenidone",
        "benralizumab", "mepolizumab", "tezepelumab", "itepekimab",
        "indacaterol", "vilanterol", "olodaterol",
        "umeclidinium", "tiotropium", "aclidinium", "glycopyrrolate",
        "roflumilast", "ensifentrine",
        "acetadote",
        # ── 추가 ──
        "brensocatib", "nerandomilast", "nitric oxide", "revefenacin",
        "treprostinil",
    ],
    "dermatology": [
        "trifarotene", "adapalene",
        "minocycline", "clindamycin", "dapsone",
        "delgocitinib", "ruxolitinib",
        "ixekizumab", "secukinumab", "brodalumab",
        "guselkumab", "risankizumab", "tildrakizumab",
        "retapamulin", "ozenoxacin",
        "aminolevulinic acid",
        "tapinarof", "roflumilast cream",
        "aklief", "altabax", "ameluz", "amzeeq", "anzupgo",
        # ── 추가 ──
        "abametapir", "apremilast", "abrocitinib", "azelaic acid", "berdazimer", "calcipotriene",
        "cantharidin", "clascoterone", "clobetasol", "crisaborole",
        "desonide", "deucravacitinib", "deuruxolitinib", "efinaconazole",
        "halobetasol", "imiquimod", "ingenol", "ivermectin",
        "naftifine", "oxymetazoline", "ritlecitinib", "sarecycline",
        "sinecatechins", "sofpironium", "tazarotene", "tirbanibulin",
        "betamethasone dipropionate", "hydrogen peroxide",
    ],
    "ophthalmology": [
        "ketorolac tromethamine", "ketorolac",
        "ketotifen fumarate", "ketotifen",
        "brolucizumab", "faricimab", "ranibizumab", "aflibercept",
        "travoprost", "latanoprost", "bimatoprost", "tafluprost",
        "netarsudil", "latanoprostene bunod",
        "loteprednol", "difluprednate",
        "cyclosporine ophthalmic", "lifitegrast",
        "olopatadine", "alcaftadine", "bepotastine",
        "pegcetacoplan", "avacincaptad",
        "acular", "acuvail", "akten",
        # ── 추가 ──
        "lotilaner", "omidenepag", "perfluorohexyloctane", "varenicline tartrate",
        "fluorescein", "oxymetazoline hydrochloride; tetracaine",
    ],
    "gastroenterology": [
        "teduglutide", "glepaglutide",
        "eluxadoline", "rifaximin", "linaclotide", "plecanatide",
        "lubiprostone", "tenapanor", "naloxegol", "methylnaltrexone",
        "obeticholic acid", "lanifibranor", "resmetirom",
        "upadacitinib", "etrasimod",
        "vedolizumab",
        "gattex kit",
        # ── 추가 ──
        "balsalazide", "crofelemer", "elafibranor", "lactitol",
        "seladelpar", "vonoprazan", "alvimopan", "sodium zirconium",
    ],
    "pain_analgesia": [
        "acetaminophen", "paracetamol",
        "benzhydrocodone", "hydrocodone", "oxycodone",
        "meloxicam", "celecoxib", "diclofenac",
        "lidocaine hydrochloride", "lidocaine", "bupivacaine", "ropivacaine",
        "tapentadol", "tramadol",
        "ziconotide", "capsaicin",
        "apadaz", "anjeso", "akten",
        # ── 추가 ──
        "buprenorphine", "dihydroergotamine", "fentanyl", "hydromorphone",
        "morphine", "oliceridine", "oxycodone", "oxymorphone",
        "sufentanil", "suzetrigine", "tapentadol", "naloxone",
        "naltrexone", "naldemedine", "methylnaltrexone", "naloxegol",
    ],
    "immunology": [
        "anifrolumab", "belimumab", "voclosporin",
        "satralizumab", "inebilizumab",
        "avacopan",
        "baricitinib", "filgotinib", "upadacitinib",
        # ── 추가 ──
        "deucravacitinib", "abrocitinib", "etrasimod", "leniolisib",
        "zilucoplan", "iptacopan",
    ],
    "endocrinology": [
        "macimorelin", "pasireotide", "lanreotide",
        "glucagon", "dasiglucagon", "diazoxide",
        "setmelanotide",
        # ── 추가 ──
        "abaloparatide", "alendronate", "bromocriptine", "calcifediol", "cinacalcet",
        "crinecerfont", "desmopressin", "elagolix", "etelcalcetide",
        "fezolinetant", "histrelin", "levoketoconazole", "mifepristone",
        "octreotide", "osilodrostat", "palopegteriparatide", "paltusotine",
        "tirzepatide", "tolvaptan", "vadadustat", "febuxostat",
    ],
}

# 브랜드명 직접 매핑 (api_name 매칭이 어려운 케이스)
_BRAND_TO_TA: dict[str, str] = {
    "LENVIMA": "oncology", "AFINITOR": "oncology", "ALIQOPA": "oncology",
    "ALUNBRIG": "oncology", "AMVUTTRA": "rare_disease",
    "AMONDYS 45": "rare_disease", "AQVESME": "hematology",
    "ACCRUFER": "hematology", "ACETADOTE": "pulmonology",
    "ACULAR LS": "ophthalmology", "ACUVAIL": "ophthalmology",
    "ACUVUE THERAVISION WITH KETOTIFEN": "ophthalmology",
    "ADASUVE": "psychiatry", "ADDYI": "psychiatry",
    "ADEMPAS": "cardiovascular", "AGAMREE": "rare_disease",
    "AKLIEF": "dermatology", "AKTEN": "ophthalmology",
    "ALTABAX": "dermatology", "AMELUZ": "dermatology",
    "AMZEEQ": "dermatology", "ANGIOMAX": "cardiovascular",
    "ANJESO": "pain_analgesia", "ANTIZOL": "toxicology",
    "ANZUPGO": "dermatology", "APADAZ": "pain_analgesia",
    "APRETUDE": "infectious_disease", "APTIOM": "neurology",
    "GATTEX KIT": "gastroenterology", "GATTEX": "gastroenterology",
    "CRESEMBA": "infectious_disease", "KUVAN": "rare_disease",
    "OPSYNVI": "cardiovascular",
    # ── 추가 (oncology) ──
    "VERZENIO": "oncology", "KRAZATI": "oncology", "PIQRAY": "oncology",
    "VIJOICE": "oncology", "SCEMBLIX": "oncology", "AYVAKIT": "oncology",
    "INLYTA": "oncology", "BALVERSA": "oncology", "INREBIC": "oncology",
    "FRUZAQLA": "oncology", "LYTGOBI": "oncology", "DAURISMO": "oncology",
    "INLURIYO": "oncology", "ITOVEBI": "oncology", "TRUSELTIQ": "oncology",
    "VITRAKVI": "oncology", "LAZCLUZE": "oncology", "ZEPZELCA": "oncology",
    "LUTATHERA": "oncology", "PLUVICTO": "oncology", "VALCHLOR": "oncology",
    "EVOMELA": "oncology", "HEPZATO": "oncology", "IVRA": "oncology",
    "GOMEKLI": "oncology", "OGSIVEO": "oncology", "TAZVERIK": "oncology",
    "TEPMETKO": "oncology", "FOTIVDA": "oncology", "OJEMDA": "oncology",
    "YONDELIS": "oncology", "COSELA": "oncology", "TUKYSA": "oncology",
    "NERLYNX": "oncology", "REZLIDHIA": "oncology", "VOYDEYA": "oncology",
    "WELIREG": "oncology", "BRAFTOVI": "oncology", "STIVARGA": "oncology",
    "GAVRETO": "oncology", "RETEVMO": "oncology", "KOSELUGO": "oncology",
    "ODOMZO": "oncology", "ERIVEDGE": "oncology", "LUMAKRAS": "oncology",
    "ZEGFROVY": "oncology", "IBTROZI": "oncology", "KOMZIFTI": "oncology",
    "HERNEXEOS": "oncology", "AUGTYRO": "oncology", "REVUFORJ": "oncology",
    "VANFLYTA": "oncology", "VORANIGO": "oncology", "ROMVIMZA": "oncology",
    "ORGOVYX": "oncology", "NUBEQA": "oncology", "ERLEADA": "oncology",
    "VERQUVO": "cardiovascular", "KERENDIA": "cardiovascular",
    "LONSURF": "oncology", "VYXEOS": "oncology", "SYNRIBO": "oncology",
    "HALAVEN": "oncology", "BELEODAQ": "oncology", "FARYDAK": "oncology",
    "IBRANCE": "oncology", "KISQALI": "oncology", "PEMAZYRE": "oncology",
    "JAYPIRCA": "oncology", "COPIKTRA": "oncology", "OJJAARA": "oncology",
    "VONJO": "oncology", "ENSACOVE": "oncology", "BOSULIF": "oncology",
    "ICLUSIG": "oncology", "JEVTANA KIT": "oncology", "APHEXDA": "oncology",
    "KLISYRI": "oncology", "CYTALUX": "oncology", "JELMYTO": "oncology",
    "ORSERDU": "oncology", "AXUMIN": "oncology", "PYLARIFY": "oncology",
    "POSLUMA": "oncology", "GOZELLIX": "oncology", "LOCAMETZ": "oncology",
    # ── cardiovascular ──
    "CAMZYOS": "cardiovascular", "TRYVIO": "cardiovascular",
    "ADEMPAS": "cardiovascular", "EDARBYCLOR": "cardiovascular",
    "EDARBI": "cardiovascular", "NEXLETOL": "cardiovascular",
    "BEVYXXA": "cardiovascular", "BRENZAVVY": "cardiovascular",
    "CLEVIPREX": "cardiovascular", "MULTAQ": "cardiovascular",
    "INPEFA": "cardiovascular", "VERQUVO": "cardiovascular",
    "VASOSTRICT": "cardiovascular", "CARDAMYST": "cardiovascular",
    "RAPIBLYK": "cardiovascular", "LEXISCAN": "cardiovascular",
    # ── dermatology ──
    "CIBINQO": "dermatology", "FINACEA": "dermatology",
    "ZELSUVMI": "dermatology", "YCANTH": "dermatology",
    "WINLEVI": "dermatology", "EUCRISA": "dermatology",
    "SOTYKTU": "dermatology", "LEQSELVI": "dermatology",
    "JUBLIA": "dermatology", "SOFDRA": "dermatology",
    "ARAZLO": "dermatology", "FABIOR": "dermatology",
    "TWYNEO": "dermatology", "KLISYRI": "dermatology",
    "BRYHALI": "dermatology", "LEXETTE": "dermatology",
    "ULTRAVATE": "dermatology", "DUOBRII": "dermatology",
    "SEYSARA": "dermatology", "FILSUVEZ": "dermatology",
    "LITFULO": "dermatology", "SOOLANTRA": "dermatology",
    "VEREGEN": "dermatology", "ESKATA": "dermatology",
    "NAFTIN": "dermatology", "PICATO": "dermatology",
    # ── neurology ──
    "RADICAVA ORS": "neurology", "QALSODY": "neurology",
    "DAYBUE STIX": "neurology", "SKYCLARYS": "neurology",
    "ONGENTYS": "neurology", "XADAGO": "neurology",
    "TASCENSO ODT": "neurology", "GILENYA": "neurology",
    "ZEPOSIA": "neurology", "PONVORY": "neurology",
    "AUBAGIO": "neurology", "FYCOMPA": "neurology",
    "MOTPOLY XR": "neurology", "BRIVIACT": "neurology",
    "BELSOMRA": "neurology", "QUVIVIQ": "neurology",
    "DAYVIGO": "neurology", "HETLIOZ": "neurology", "HETLIOZ LQ": "neurology",
    "XYREM": "neurology", "LUMRYZ": "neurology",
    "ZTALMY": "neurology", "NOURIANZ": "neurology",
    "VIGAFYDE": "neurology", "ZONISADE": "neurology",
    "TECFIDERA": "neurology", "VUMERITY": "neurology", "BAFIERTAM": "neurology",
    # ── psychiatry ──
    "SAPHRIS": "psychiatry", "SECUADO": "psychiatry",
    "FANAPT": "psychiatry", "EXXUA": "psychiatry",
    "QELBREE": "psychiatry", "COBENFY": "psychiatry",
    "BYFAVO": "psychiatry", "SPRAVATO": "psychiatry",
    "ZURZUVAE": "psychiatry", "NUPLAZID": "psychiatry",
    "VRAYLAR": "psychiatry", "WAKIX": "psychiatry",
    "SUNOSI": "psychiatry", "IGALMI": "psychiatry",
    "CAPLYTA": "psychiatry", "INVEGA SUSTENNA": "psychiatry",
    "INVEGA TRINZA": "psychiatry", "INVEGA HAFYERA": "psychiatry",
    "ERZOFRI": "psychiatry",
    # ── rare_disease ──
    "GALAFOLD": "rare_disease", "PROCYSBI": "rare_disease",
    "ORLADEYO": "rare_disease", "TAVNEOS": "rare_disease",
    "EKTERLY": "rare_disease", "DAWNZERA (AUTOINJECTOR)": "rare_disease",
    "MIPLYFFA": "rare_disease", "NULIBRY": "rare_disease",
    "FORZINITY": "rare_disease", "WAINUA (AUTOINJECTOR)": "rare_disease",
    "BYLVAY": "rare_disease", "LIVMARLI": "rare_disease",
    "VOXZOGO": "rare_disease", "SOHONOS": "rare_disease",
    "ZOKINVY": "rare_disease", "XOLREMDI": "rare_disease",
    "RIVFLOZA": "rare_disease", "REDEMPLO": "rare_disease",
    "JOENJA": "rare_disease", "DOJOLVI": "rare_disease",
    "VISTOGARD": "rare_disease", "DEFITELIO": "rare_disease",
    "TERLIVAZ": "rare_disease", "ZILBRYSQ": "rare_disease",
    "IMCIVREE": "rare_disease", "SEPHIENCE": "rare_disease",
    "AGAMREE": "rare_disease", "AQNEURSA": "neurology",
    # ── infectious disease ──
    "SIRTURO": "infectious_disease", "ARTESUNATE": "infectious_disease",
    "TEMBEXA": "infectious_disease", "TPOXX": "infectious_disease",
    "PREVYMIS": "infectious_disease", "LIVTENCITY": "infectious_disease",
    "VIVJOA": "infectious_disease", "BLUJEPA": "infectious_disease",
    "NUZOLVENCE": "infectious_disease", "REZZAYO": "infectious_disease",
    "BREXAFEMME": "infectious_disease", "XENLETA": "infectious_disease",
    "BAXDELA": "infectious_disease", "ZEMDRI": "infectious_disease",
    "DIFICID": "infectious_disease", "XTORO": "infectious_disease",
    "AVYCAZ": "infectious_disease", "EMBLAVEO": "infectious_disease",
    "XACDURO (COPACKAGED)": "infectious_disease",
    "ORLYNVAH": "infectious_disease", "SOLOSEC": "infectious_disease",
    "ARAKODA": "infectious_disease", "RAPIVAB": "infectious_disease",
    # ── endocrinology ──
    "TYMLOS": "endocrinology", "RAYALDEE": "endocrinology",
    "SENSIPAR": "endocrinology", "PARSABIV": "endocrinology",
    "MACRILEN": "endocrinology", "SIGNIFOR LAR KIT": "endocrinology",
    "KORLYM": "endocrinology", "ISTURISA": "endocrinology",
    "RECORLEV": "endocrinology", "CRENESSITY": "endocrinology",
    "LYNKUET": "endocrinology", "JYNARQUE": "endocrinology",
    "MOUNJARO (AUTOINJECTOR)": "endocrinology", "MOUNJARO KWIKPEN": "endocrinology",
    "ZEPBOUND": "endocrinology", "ZEPBOUND (AUTOINJECTOR)": "endocrinology",
    "YORVIPATH": "endocrinology", "PALSONIFY": "endocrinology",
    "CYCLOSET": "endocrinology", "ULORIC": "endocrinology",
    "VAFSEO": "endocrinology", "JESDUVROQ": "hematology",
    "SUPPRELIN LA": "endocrinology", "FIRMAGON": "oncology",
    "NOCDURNA": "endocrinology", "NOCTIVA": "endocrinology",
    # ── gastroenterology ──
    "COLAZAL": "gastroenterology", "GIAZO": "gastroenterology",
    "MYTESI": "gastroenterology", "VIBERZI": "gastroenterology",
    "PIZENSY": "gastroenterology", "OCALIVA": "gastroenterology",
    "LIVDELZI": "gastroenterology", "IQIRVO": "gastroenterology",
    "REZDIFFRA": "gastroenterology", "VOQUEZNA": "gastroenterology",
    "IBSRELA": "gastroenterology", "XPHOZAH": "gastroenterology",
    "ENTEREG": "gastroenterology", "LOKELMA": "gastroenterology",
    # ── pain ──
    "IONSYS": "pain_analgesia", "SUBSYS": "pain_analgesia",
    "FENTORA": "pain_analgesia", "LAZANDA": "pain_analgesia",
    "ONSOLIS": "pain_analgesia", "OLINVYK": "pain_analgesia",
    "XTAMPZA ER": "pain_analgesia", "OXYCONTIN": "pain_analgesia",
    "ROXYBOND": "pain_analgesia", "OPANA ER": "pain_analgesia",
    "DILAUDID-HP": "pain_analgesia", "ARYMO ER": "pain_analgesia",
    "MORPHABOND ER": "pain_analgesia", "EMBEDA": "pain_analgesia",
    "TROXYCA ER": "pain_analgesia", "BRIXADI": "pain_analgesia",
    "SUBLOCADE": "pain_analgesia", "BELBUCA": "pain_analgesia",
    "SUBOXONE": "pain_analgesia", "ZUBSOLV": "pain_analgesia",
    "BUNAVAIL": "pain_analgesia", "QDOLO": "pain_analgesia",
    "JOURNAVX": "pain_analgesia", "DSUVIA": "pain_analgesia",
    "TRUDHESA": "pain_analgesia", "ATZUMI": "pain_analgesia",
    "BREKIYA (AUTOINJECTOR)": "pain_analgesia", "SEGLENTIS": "pain_analgesia",
    "CAMBIA": "pain_analgesia", "ZIPSOR": "pain_analgesia",
    "LICART": "pain_analgesia", "PENNSAID": "pain_analgesia",
    "DYLOJECT": "pain_analgesia", "ZORVOLEX": "pain_analgesia",
    "KORSUVA": "pain_analgesia", "RELISTOR": "pain_analgesia",
    "SYMPROIC": "pain_analgesia", "MOVANTIK": "pain_analgesia",
    # ── pulmonology ──
    "BRINSUPRI": "pulmonology", "JASCAYD": "pulmonology",
    "OHTUVAYRE": "pulmonology", "YUPELRI": "pulmonology",
    "LONHALA MAGNAIR KIT": "pulmonology",
    "REMODULIN": "pulmonology", "TYVASO": "pulmonology",
    "TYVASO DPI": "pulmonology", "ORENITRAM": "pulmonology",
    "YUTREPIA": "pulmonology", "AURLUMYN": "pulmonology",
    # ── hematology ──
    "RYTELO": "hematology", "FABHALTA": "hematology",
    "MONOFERRIC": "hematology", "INJECTAFER": "hematology",
    "AURYXIA": "hematology", "TRIFERIC": "hematology",
    "VELPHORO": "hematology", "JADENU": "hematology",
    "FERRIPROX": "hematology", "DEFITELIO": "rare_disease",
    # ── ophthalmology ──
    "IZERVAY": "ophthalmology", "MIEBO": "ophthalmology",
    "XDEMVY": "ophthalmology", "OMLONTI": "ophthalmology",
    "EYSUVIS": "ophthalmology", "INVELTYS": "ophthalmology",
    "LOTEMAX SM": "ophthalmology", "RHOPRESSA": "ophthalmology",
    "TYRVAYA": "ophthalmology", "LUMISIGHT": "ophthalmology",
}


def _reclassify_ta(api_name: str | None, current_ta: str | None) -> str:
    """'other' 약물을 api_name 키워드 기반으로 세분화. 나머지는 원래 값 유지."""
    if current_ta not in (None, "other", "unknown", ""):
        return str(current_ta)
    if not api_name:
        return current_ta or "other"
    api_lower = str(api_name).lower()
    for ta, keywords in _TA_KEYWORDS.items():
        if any(kw in api_lower for kw in keywords):
            return ta
    return "other"


# ── Data loaders ─────────────────────────────────────────────────────────────
@st.cache_data(ttl=300)
def load_cliff_scores() -> pd.DataFrame:
    sql = text("""
        SELECT therapeutic_area, year, cliff_score, patent_count, total_revenue_usd_bn
        FROM patent_cliff_scores
        ORDER BY year, cliff_score DESC
    """)
    rows = db.execute(sql).fetchall()
    if not rows:
        return pd.DataFrame(columns=["therapeutic_area", "year", "cliff_score", "patent_count", "total_revenue_usd_bn"])
    return pd.DataFrame(rows, columns=["therapeutic_area", "year", "cliff_score", "patent_count", "total_revenue_usd_bn"])


@st.cache_data(ttl=300)
def load_expiring_patents(start_year: int, end_year: int) -> pd.DataFrame:
    sql = text("""
        SELECT p.patent_id, p.assignee, p.expiry_date_effective,
               p.citation_count, p.country,
               d.brand_name, d.therapeutic_area, d.revenue_usd_bn, d.originator,
               d.api_name
        FROM patents p
        JOIN drugs d ON d.drug_id = p.drug_id
        WHERE p.expiry_date_effective BETWEEN :start AND :end
          AND d.drug_id LIKE 'BB-%'
        ORDER BY p.expiry_date_effective
    """)
    rows = db.execute(sql, {
        "start": date(start_year, 1, 1),
        "end": date(end_year, 12, 31),
    }).fetchall()
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=[
        "patent_id", "assignee", "expiry_date", "citation_count", "country",
        "drug_name", "therapeutic_area", "revenue_usd_bn", "originator", "api_name"
    ])
    df["therapeutic_area"] = df.apply(
        lambda r: _reclassify_ta(r["api_name"], r["therapeutic_area"]), axis=1
    )
    return df


@st.cache_data(ttl=300)
def load_companies() -> pd.DataFrame:
    sql = text("""
        SELECT company_id, name, company_type, founded_year, patent_count,
               investment_score, is_listed, clinical_pipeline, therapeutic_areas
        FROM companies
        WHERE country = 'KR'
        ORDER BY investment_score DESC NULLS LAST
        LIMIT 200
    """)
    rows = db.execute(sql).fetchall()
    if not rows:
        return pd.DataFrame(columns=["company_id", "name", "company_type", "founded_year",
                                      "patent_count", "investment_score", "is_listed",
                                      "clinical_pipeline", "therapeutic_areas"])
    return pd.DataFrame(rows, columns=["company_id", "name", "company_type", "founded_year",
                                        "patent_count", "investment_score", "is_listed",
                                        "clinical_pipeline", "therapeutic_areas"])


@st.cache_data(ttl=300)
def load_opportunity_patents() -> pd.DataFrame:
    """블록버스터 약품 특허 목록 (Cliff Patent 선택 드롭다운용).

    Top 12 글로벌 제약사 × 각 Top 10 제품 (FY2024 매출 기준).
    정렬 기준: revenue_usd_bn × urgency_weight (만료 긴박도)

      urgency_weight = GREATEST(0, 1 - (만료까지 남은 연수 - 1) / 7)
        · 1년 이내 만료 → 1.0
        · 4년 후   만료 → 0.57
        · 8년 이상 만료 → 0.0

    BB- 접두사 특허(블록버스터 시드) + TA별 최대 3개 제한
    """
    sql = text("""
        WITH scored AS (
            SELECT
                p.patent_id,
                d.originator                     AS assignee,
                p.expiry_date_effective,
                d.brand_name,
                d.api_name,
                d.therapeutic_area,
                d.originator,
                COALESCE(d.revenue_usd_bn, 0)    AS revenue_usd_bn,
                GREATEST(0.0,
                    1.0 - (
                        EXTRACT(YEAR FROM p.expiry_date_effective)
                        - EXTRACT(YEAR FROM CURRENT_DATE) - 1
                    ) / 7.0
                ) * COALESCE(d.revenue_usd_bn, 0) AS priority_score,
                ROW_NUMBER() OVER (
                    PARTITION BY d.therapeutic_area
                    ORDER BY
                        GREATEST(0.0,
                            1.0 - (
                                EXTRACT(YEAR FROM p.expiry_date_effective)
                                - EXTRACT(YEAR FROM CURRENT_DATE) - 1
                            ) / 7.0
                        ) * COALESCE(d.revenue_usd_bn, 0) DESC,
                        p.expiry_date_effective ASC
                ) AS rank_in_ta
            FROM patents p
            JOIN drugs d ON d.drug_id = p.drug_id
            WHERE d.drug_id LIKE 'BB-%'
              AND p.expiry_date_effective >= :today
              AND d.therapeutic_area IS NOT NULL
              AND d.therapeutic_area != 'other'
        )
        SELECT patent_id, assignee, expiry_date_effective,
               brand_name, api_name, therapeutic_area, originator,
               ROUND(revenue_usd_bn::numeric, 1) AS revenue_usd_bn,
               ROUND(priority_score::numeric,  2) AS priority_score
        FROM scored
        WHERE rank_in_ta <= 3
        ORDER BY priority_score DESC, expiry_date_effective ASC
        LIMIT 30
    """)
    rows = db.execute(sql, {"today": date.today()}).fetchall()
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows, columns=[
        "patent_id", "assignee", "expiry_date", "brand_name",
        "api_name", "therapeutic_area", "originator",
        "revenue_usd_bn", "priority_score",
    ])


def _demo_data_notice():
    st.info("💡 데이터가 아직 없습니다. 사이드바에서 **데이터 파이프라인 실행**을 클릭하거나 "
            "`FDA Orange Book` 파이프라인을 먼저 실행하세요.", icon="ℹ️")


# ── Sidebar ───────────────────────────────────────────────────────────────────
with st.sidebar:
    st.image("https://upload.wikimedia.org/wikipedia/commons/thumb/4/4e/Laplace_transform_illustration.svg/200px-Laplace_transform_illustration.svg.png",
             width=50, use_container_width=False)
    st.markdown("## Patent Cliff Intelligence")
    st.markdown("**Laplace Partners Inc.**")
    st.divider()

    view = st.radio(
        "뷰 선택",
        ["📅 Patent Cliff Timeline", "🗺️ Therapeutic Area Heatmap",
         "🏢 Company Scouting", "🎯 Opportunity Matrix",
         "🔍 Licensing Opportunity Finder"],
        index=0,
    )
    st.divider()

    year_range = st.slider(
        "분석 연도 범위",
        min_value=2024, max_value=2035,
        value=(2025, 2032),
    )

    therapeutic_areas = ["전체"] + [
        "oncology", "cardiovascular", "immunology", "neuroscience",
        "metabolic", "infectious disease", "respiratory", "rare disease",
    ]
    selected_area = st.selectbox("치료 영역 필터", therapeutic_areas)

    st.divider()
    if st.button("🔄 데이터 파이프라인 실행", use_container_width=True):
        with st.spinner("FDA Orange Book 수집 중..."):
            try:
                from pathlib import Path as P
                from src.ingestion import fda_orange_book
                from src.analysis import cliff_scorer
                fda_orange_book.run(db, P(os.getenv("DATA_DIR", "./data")))
                cliff_scorer.compute_cliff_scores(db)
                st.cache_data.clear()
                st.success("파이프라인 완료!")
            except Exception as e:
                st.error(f"오류: {e}")


# ── Main title ────────────────────────────────────────────────────────────────
st.markdown('<div class="main-title">🔬 Patent Cliff Intelligence System</div>', unsafe_allow_html=True)
st.markdown('<div class="sub-title">바이오테크 초기기업 투자 인텔리전스 · Laplace Partners Inc.</div>', unsafe_allow_html=True)

# Summary metrics
col1, col2, col3, col4 = st.columns(4)
cliff_df = load_cliff_scores()
expiring_df = load_expiring_patents(*year_range)
companies_df = load_companies()

with col1:
    cnt = len(expiring_df)
    st.metric("만료 예정 특허", f"{cnt:,}건", f"{year_range[0]}~{year_range[1]}")
with col2:
    areas = cliff_df["therapeutic_area"].nunique() if not cliff_df.empty else 0
    st.metric("분석 치료 영역", f"{areas}개")
with col3:
    n_companies = len(companies_df[companies_df["company_type"] != "외국계"])
    st.metric("국내 후보 기업", f"{n_companies}개")
with col4:
    high_priority = len(cliff_df[cliff_df["cliff_score"] >= 80]) if not cliff_df.empty else 0
    st.metric("High Priority 영역", f"{high_priority}개", delta_color="off")

st.caption(
    "📊 분석 범위: **FY2024 글로벌 매출 기준 상위 12개 제약사 × 각 상위 10개 제품** "
    "(Merck · Pfizer · J&J · AbbVie · Roche · AstraZeneca · Novartis · BMS · Eli Lilly · Sanofi · Novo Nordisk · GSK)"
)

st.divider()


# ── View 1: Patent Cliff Timeline ────────────────────────────────────────────
if view == "📅 Patent Cliff Timeline":
    st.header("📅 Patent Cliff Timeline")
    st.caption("연도별 주요 의약품의 특허 만료 일정")

    if expiring_df.empty:
        _demo_data_notice()
    else:
        df = expiring_df.copy()
        if selected_area != "전체":
            df = df[df["therapeutic_area"] == selected_area]

        df["expiry_year"] = pd.to_datetime(df["expiry_date"]).dt.year
        df["revenue_usd_bn"] = df["revenue_usd_bn"].fillna(0.0)
        df["therapeutic_area"] = df["therapeutic_area"].fillna("unknown")

        palette = px.colors.qualitative.Set2
        areas = sorted(df["therapeutic_area"].unique())
        color_map = {a: palette[i % len(palette)] for i, a in enumerate(areas)}

        # ── 차트 1: 치료영역별 분포 (Pie) + 연도별 추이 (Stacked Bar) ──────────
        pie_col, bar_col = st.columns([1, 1])

        pie_df = df.groupby("therapeutic_area").size().reset_index(name="count")
        pie_df = pie_df.sort_values("count", ascending=False)
        with pie_col:
            fig_pie = go.Figure(go.Pie(
                labels=pie_df["therapeutic_area"],
                values=pie_df["count"],
                hole=0.4,
                marker=dict(colors=[color_map.get(a, "#ccc") for a in pie_df["therapeutic_area"]]),
                textinfo="label+percent",
                hovertemplate="<b>%{label}</b><br>%{value}건 (%{percent})<extra></extra>",
            ))
            fig_pie.update_layout(
                title=f"치료영역별 분포  ({year_range[0]}~{year_range[1]}, 총 {len(df):,}건)",
                height=420,
                font_family="Arial",
                showlegend=False,
            )
            st.plotly_chart(fig_pie, use_container_width=True)

        bar_df = (
            df.groupby(["expiry_year", "therapeutic_area"])
            .size()
            .reset_index(name="count")
        )
        with bar_col:
            fig_bar = go.Figure()
            for area in areas:
                sub = bar_df[bar_df["therapeutic_area"] == area]
                fig_bar.add_trace(go.Bar(
                    x=sub["expiry_year"],
                    y=sub["count"],
                    name=area,
                    marker_color=color_map[area],
                    hovertemplate=f"<b>{area}</b><br>%{{x}}년: %{{y}}건<extra></extra>",
                ))
            fig_bar.update_layout(
                barmode="stack",
                title="연도별 만료 특허 수",
                xaxis_title="연도",
                yaxis_title="만료 특허 수",
                plot_bgcolor="white",
                paper_bgcolor="white",
                font_family="Arial",
                height=420,
                showlegend=False,
            )
            st.plotly_chart(fig_bar, use_container_width=True)

        # ── 차트 2: 약물별 Scatter (drug 기준 dedup, y=치료영역) ─────────────
        st.subheader("💊 약물별 만료 일정 (약물당 1점)")
        # 약물당 가장 이른 만료일 + 최대 매출 기준으로 dedup
        drug_df = (
            df.sort_values("expiry_date")
            .groupby("drug_name", as_index=False)
            .agg(
                expiry_date=("expiry_date", "first"),
                therapeutic_area=("therapeutic_area", "first"),
                revenue_usd_bn=("revenue_usd_bn", "max"),
                patent_count=("patent_id", "count"),
                originator=("originator", "first"),
            )
        )
        rev_max = drug_df["revenue_usd_bn"].max() or 1.0
        drug_df["_marker_size"] = (drug_df["revenue_usd_bn"] / rev_max * 20 + 5).clip(5, 25)

        fig_sc = go.Figure()
        for area in areas:
            sub = drug_df[drug_df["therapeutic_area"] == area]
            if sub.empty:
                continue
            fig_sc.add_trace(go.Scattergl(
                x=sub["expiry_date"],
                y=sub["therapeutic_area"],
                mode="markers",
                name=area,
                showlegend=False,
                marker=dict(
                    size=sub["_marker_size"],
                    color=color_map[area],
                    opacity=0.7,
                    line=dict(width=0.5, color="white"),
                ),
                customdata=sub[["drug_name", "originator", "revenue_usd_bn", "patent_count"]].values,
                hovertemplate=(
                    "<b>%{customdata[0]}</b><br>"
                    "만료일: %{x}<br>"
                    "개발사: %{customdata[1]}<br>"
                    "매출: $%{customdata[2]:.1f}B<br>"
                    "관련 특허: %{customdata[3]}건"
                    "<extra></extra>"
                ),
            ))
        fig_sc.update_layout(
            title=f"약물별 최초 특허 만료일  —  {len(drug_df):,}개 약물",
            xaxis_title="만료일",
            yaxis_title="치료 영역",
            plot_bgcolor="white",
            paper_bgcolor="white",
            font_family="Arial",
            height=500,
        )
        st.plotly_chart(fig_sc, use_container_width=True)

        st.subheader("만료 예정 특허 상세")
        st.dataframe(
            df[["patent_id", "drug_name", "therapeutic_area", "expiry_date",
                "revenue_usd_bn", "originator", "assignee"]].rename(columns={
                "patent_id": "특허번호",
                "drug_name": "의약품명",
                "therapeutic_area": "치료영역",
                "expiry_date": "만료일",
                "revenue_usd_bn": "매출(십억$)",
                "originator": "개발사",
                "assignee": "출원인",
            }),
            use_container_width=True,
            hide_index=True,
        )


# ── View 2: Therapeutic Area Heatmap ─────────────────────────────────────────
elif view == "🗺️ Therapeutic Area Heatmap":
    st.header("🗺️ Therapeutic Area Heatmap")
    st.caption("치료 영역 × 연도별 Patent Cliff 위험도")

    if cliff_df.empty:
        _demo_data_notice()
    else:
        # ── DB에 이미 log-정규화된 cliff_score 사용 (cliff_scorer.py에서 계산됨) ─
        scored = cliff_df.copy()
        scored["display_score"] = scored["cliff_score"].round(1)

        pivot = scored.pivot_table(
            index="therapeutic_area",
            columns="year",
            values="display_score",
            fill_value=0,
        )
        # 연도 범위 필터
        cols = [c for c in pivot.columns if year_range[0] <= c <= year_range[1]]
        pivot = pivot[cols] if cols else pivot

        fig = go.Figure(data=go.Heatmap(
            z=pivot.values.tolist(),
            x=[str(c) for c in pivot.columns],
            y=pivot.index.tolist(),
            colorscale="Blues",
            zmin=0,
            zmax=100,
            colorbar=dict(title="Cliff Score<br>(log-normalized)"),
            hoverongaps=False,
            hovertemplate=(
                "<b>%{y}</b><br>"
                "연도: %{x}<br>"
                "Cliff Score: %{z:.1f}<extra></extra>"
            ),
        ))
        fig.update_layout(
            title="치료 영역별 Patent Cliff Score 히트맵 (log-정규화)",
            xaxis_title="연도",
            yaxis_title="치료 영역",
            height=500,
            font_family="Arial",
        )
        st.plotly_chart(fig, use_container_width=True)

        # ── 상위 우선순위 테이블 ────────────────────────────────────────────
        st.subheader("Priority 순위")
        display_df = scored[
            (scored["year"] >= year_range[0]) & (scored["year"] <= year_range[1])
        ].copy()
        display_df["Priority"] = display_df["display_score"].apply(
            lambda s: "🔴 High" if s >= 66 else ("🟡 Medium" if s >= 33 else "🟢 Low")
        )
        display_df = display_df.sort_values("display_score", ascending=False)
        st.dataframe(
            display_df[[
                "therapeutic_area", "year", "display_score",
                "patent_count", "total_revenue_usd_bn", "Priority"
            ]].rename(columns={
                "therapeutic_area": "치료 영역",
                "year": "연도",
                "display_score": "Cliff Score (정규화)",
                "patent_count": "만료 특허 수",
                "total_revenue_usd_bn": "총 매출(십억$)",
            }),
            use_container_width=True,
            hide_index=True,
        )


# ── View 3: Company Scouting Table ───────────────────────────────────────────
elif view == "🏢 Company Scouting":
    st.header("🏢 Company Scouting Table")
    st.caption("투자 후보 국내 바이오·스타트업 기업 목록 (투자 매력도 점수 순)")

    if companies_df.empty:
        _demo_data_notice()
    else:
        # 외국계 법인은 국내 투자 대상 아님 — 항상 제외
        df = companies_df[companies_df["company_type"] != "외국계"].copy()

        # 필터 UI
        col_a, col_b = st.columns(2)
        with col_a:
            type_filter = st.multiselect(
                "기업 유형",
                ["상장사", "비상장", "대학기관"],
                default=[],
                format_func=lambda x: {
                    "상장사": "🟢 국내 상장사",
                    "비상장": "⚪ 국내 비상장",
                    "대학기관": "🎓 대학/연구기관",
                }.get(x, x),
            )
        with col_b:
            min_score = st.slider("최소 투자 점수", 0, 100, 0)

        if type_filter:
            df = df[df["company_type"].isin(type_filter)]
        df = df[df["investment_score"].fillna(0) >= min_score]

        df["투자매력도"] = df["investment_score"].apply(
            lambda s: "⭐⭐⭐" if (s or 0) >= 70 else ("⭐⭐" if (s or 0) >= 40 else "⭐")
        )
        df["상장여부"] = df["is_listed"].apply(lambda x: "✅" if x else "—")
        df["임상파이프라인"] = df["clinical_pipeline"].apply(lambda x: "✅" if x else "—")

        # company_type 값이 이미 한글이므로 아이콘만 붙임
        _type_icon = {"상장사": "🟢 상장사", "비상장": "⚪ 비상장", "외국계": "🌐 외국계", "대학기관": "🎓 대학기관"}
        df["유형"] = df["company_type"].apply(lambda x: _type_icon.get(x, x or "—"))
        st.dataframe(
            df[["name", "유형", "founded_year", "patent_count",
                "investment_score", "상장여부", "임상파이프라인", "투자매력도"]].rename(columns={
                "name": "기업명",
                "founded_year": "설립연도",
                "patent_count": "보유특허",
                "investment_score": "투자점수",
            }),
            use_container_width=True,
            hide_index=True,
        )
        st.caption(f"총 {len(df)}개 기업 표시")


# ── View 4: Opportunity Matrix ───────────────────────────────────────────────
elif view == "🎯 Opportunity Matrix":
    st.header("🎯 Opportunity Matrix")
    st.caption("기술 수요(Cliff Score) × 국내 기업 역량 — 우상단이 최우선 투자 후보")

    if companies_df.empty or cliff_df.empty:
        _demo_data_notice()
    else:
        # 연도 선택
        sel_year = st.selectbox("기준 연도", list(range(year_range[0], year_range[1] + 1)))
        year_cliff = cliff_df[cliff_df["year"] == sel_year][["therapeutic_area", "cliff_score"]]

        df = companies_df.copy()
        df["investment_score"] = df["investment_score"].fillna(0)
        df["patent_count"] = df["patent_count"].fillna(1)

        # 치료 영역별 Cliff Score를 기업과 연결 (therapeutic_areas 배열의 첫 번째 영역 기준)
        def get_cliff(areas):
            if not areas:
                return 1.0
            for a in (areas if isinstance(areas, list) else []):
                match = year_cliff[year_cliff["therapeutic_area"] == a]
                if not match.empty:
                    return float(match.iloc[0]["cliff_score"])
            return 1.0

        df["cliff_demand"] = df["therapeutic_areas"].apply(get_cliff)

        fig = px.scatter(
            df,
            x="cliff_demand",
            y="investment_score",
            size="patent_count",
            color="company_type",
            hover_name="name",
            hover_data=["founded_year", "patent_count", "is_listed"],
            title=f"Opportunity Matrix ({sel_year}년 기준)",
            labels={
                "cliff_demand": "기술 수요 (Patent Cliff Score)",
                "investment_score": "기업 역량 (투자 매력도 점수)",
                "company_type": "기업 유형",
                "patent_count": "보유 특허 수",
            },
            height=600,
            color_discrete_map={
                "상장사": "#2E75B6",
                "비상장": "#1F497D",
                "외국계": "#70AD47",
                "대학기관": "#FFC000",
            },
        )

        # 사분면 구분선
        fig.add_hline(y=50, line_dash="dash", line_color="gray", opacity=0.5)
        fig.add_vline(x=50, line_dash="dash", line_color="gray", opacity=0.5)

        # 사분면 레이블
        for (x, y, label) in [
            (75, 80, "🎯 최우선 투자 후보"),
            (20, 80, "역량 강화 필요"),
            (75, 20, "시장 모니터링"),
            (20, 20, "관찰 대상"),
        ]:
            fig.add_annotation(x=x, y=y, text=label, showarrow=False,
                               font=dict(size=11, color="gray"), opacity=0.7)

        fig.update_layout(plot_bgcolor="white", paper_bgcolor="white", font_family="Arial")
        st.plotly_chart(fig, use_container_width=True)

        # 상위 후보 목록 (외국계 제외)
        top = df[df["company_type"] != "외국계"].nlargest(10, "investment_score")[
            ["name", "company_type", "cliff_demand", "investment_score", "patent_count"]
        ].rename(columns={
            "name": "기업명", "company_type": "유형",
            "cliff_demand": "기술수요", "investment_score": "투자점수",
            "patent_count": "보유특허",
        })
        st.subheader("Top 10 투자 후보")
        st.dataframe(top, use_container_width=True, hide_index=True)


# ── View 5: Licensing Opportunity Finder ──────────────────────────────────────
# ─── Pipeline helpers (lazy imports to keep startup fast) ────────────────────

def _run_stages_1_to_3(cliff_patent_id: str) -> dict:
    """Stage 1-3 실행 — DB에서 cliff patent 조회 후 파이프라인 수행.

    Returns:
        dict with keys: cliff_patent, stage3_results, stage3_patents, opp_type_map
    """
    from src.db.models import Patent as PatentModel
    from src.analysis.technical_scorer import run_stage1, run_stage2
    from src.analysis.commercial_scorer import stage3_filter
    from src.analysis.opportunity_ranker import OPPORTUNITY_TYPE_SUBSTITUTE

    cliff_patent = db.get(PatentModel, cliff_patent_id)
    if not cliff_patent:
        raise ValueError(f"특허 ID '{cliff_patent_id}'를 데이터베이스에서 찾을 수 없습니다.")

    # Stage 1: 후보 필터링
    substitute, lifecycle = run_stage1(cliff_patent, db, include_filter_d=True)

    # Stage 2: 점수 산출 + 기회 유형 분류
    stage2_results = run_stage2(cliff_patent, substitute, lifecycle, db, client=None)

    # Stage 3 입력 형식으로 변환
    stage2_tuples = [(d["candidate"], d["total"]) for d in stage2_results]
    opp_type_map  = {
        d["patent_id"]: d.get("opportunity_type", OPPORTUNITY_TYPE_SUBSTITUTE)
        for d in stage2_results
    }

    # Stage 3: 상업성 필터
    stage3_results = stage3_filter(stage2_tuples, cliff_patent, db)
    stage3_patents = [p for p, _, _ in stage3_results]

    return {
        "cliff_patent":   cliff_patent,
        "stage3_results": stage3_results,
        "stage3_patents": stage3_patents,
        "opp_type_map":   opp_type_map,
    }


def _run_stages_4_to_5() -> None:
    """Stage 4-5 실행 후 session_state에 opp_ranked / opp_enrichment_map 저장.

    yfinance 로 상장 여부만 판별하며, 재무 데이터는 점수에 반영하지 않는다.
    """
    from src.analysis.strategic_scorer import stage4_score_all
    from src.analysis.valuation_enricher import build_enrichment_map
    from src.analysis.opportunity_ranker import rank_opportunities, persist_opportunities

    inputs         = st.session_state.opp_inputs
    stage3_results = st.session_state.opp_stage3_results
    stage3_patents = st.session_state.opp_stage3_patents
    opp_type_map   = st.session_state.opp_opp_type_map
    cliff_patent   = st.session_state.opp_cliff_patent

    # 상장 여부 판별 (yfinance) + 전략 보강 맵 빌드
    enrichment_map = build_enrichment_map(stage3_patents, db)

    # Stage 4: 전략 점수
    stage4_results = stage4_score_all(
        stage3_results, cliff_patent, db, enrichment_map=enrichment_map
    )

    # Stage 5: 랭킹
    ranked = rank_opportunities(
        stage4_results, cliff_patent, db,
        opportunity_type_map=opp_type_map,
        enrichment_map=enrichment_map,
        top_n=inputs.get("top_n", 5),
    )

    # 기회 유형 필터
    opp_type_filter = inputs.get("opp_type", "all")
    if opp_type_filter != "all":
        ranked = [r for r in ranked if r.opportunity_type == opp_type_filter]

    # DB 저장 (옵션)
    if inputs.get("save_to_db") and ranked:
        persist_opportunities(ranked, db)
        db.commit()

    st.session_state.opp_ranked        = ranked
    st.session_state.opp_enrichment_map = enrichment_map


def _build_text_report(ranked: list, cliff_patent) -> str:
    """Plain-text 투자 기회 보고서 생성."""
    lines = [
        "=" * 70,
        "  Patent Cliff Intelligence — Licensing Opportunity Report",
        "  Laplace Partners Inc.",
        "=" * 70,
        f"\n기준 특허 (Cliff Patent): {cliff_patent.patent_id if cliff_patent else 'N/A'}",
        f"출원인: {cliff_patent.assignee or 'N/A'}" if cliff_patent else "",
        f"보고서 생성: {date.today().isoformat()}",
        f"총 기회 수: {len(ranked)}건",
        "\n" + "-" * 70,
    ]
    for opp in ranked:
        deal_label = {
            "MA": "M&A", "licensing": "라이센싱", "co-development": "공동개발",
        }.get(opp.deal_type, opp.deal_type)
        type_label = {
            "lifecycle_ext": "라이프사이클 연장", "substitute": "대체 라이센싱",
        }.get(opp.opportunity_type, opp.opportunity_type)
        lines += [
            f"\n[#{opp.rank}] {opp.candidate_patent.assignee or '미상'}  |  {opp.candidate_patent_id}  |  {type_label}",
            f"  최종 점수: {opp.final_score:.1f}/100  |  딜: {deal_label}"
            f"  |  예상 가치: ${opp.estimated_value_usd_m:,.0f}M",
            f"  기술: {opp.technical_score:.1f}"
            f"  | 상업성: {opp.commercial_score:.1f}"
            f"  | 전략성: {opp.strategic_score:.1f}",
            "  추천:",
        ]
        for rec_line in opp.recommendation.split("\n"):
            lines.append(f"    {rec_line}")
        lines.append("-" * 70)
    return "\n".join(lines)


# ─── KR 사전 매칭 미리보기 ────────────────────────────────────────────────────

def _show_precomputed_preview(cliff_patent_id: str) -> None:
    """licensing_opportunities에서 사전 계산된 KR 후보 목록을 표시."""
    if not cliff_patent_id:
        return

    sql = text("""
        SELECT
            lo.rank,
            lo.candidate_patent_id,
            p.assignee,
            c.name             AS company_name,
            c.name_en          AS company_name_en,
            lo.opportunity_type,
            lo.technical_score,
            lo.evergreen_patterns,
            lo.recommendation
        FROM licensing_opportunities lo
        JOIN patents p ON p.patent_id = lo.candidate_patent_id
        LEFT JOIN companies c ON c.company_id = lo.candidate_company_id
        WHERE lo.cliff_patent_id = :cliff_id
        ORDER BY lo.rank ASC
        LIMIT 10
    """)
    try:
        rows = db.execute(sql, {"cliff_id": cliff_patent_id}).fetchall()
    except Exception:
        return

    if not rows:
        st.info("📭 사전 계산된 KR 매칭 결과가 없습니다. 분석을 실행하거나 `kr_match` 파이프라인을 먼저 실행하세요.")
        return

    with st.expander(f"📋 KR 사전 매칭 결과 ({len(rows)}건) — `kr_match` 파이프라인 기준", expanded=False):
        data = []
        for r in rows:
            patterns = r.evergreen_patterns or []
            company  = r.company_name or r.company_name_en or r.assignee or "-"
            opp_icon = "🔬" if r.opportunity_type == "lifecycle_ext" else "🔄"
            data.append({
                "순위":       r.rank,
                "KR 특허번호": r.candidate_patent_id,
                "출원인(기업)": company,
                "유형":       f"{opp_icon} {r.opportunity_type}",
                "기술점수":   f"{r.technical_score:.1f}",
                "검출 패턴":  ", ".join(patterns[:2]) if patterns else "-",
            })
        import pandas as _pd
        st.dataframe(_pd.DataFrame(data), use_container_width=True, hide_index=True)
        st.caption("⚠️ 기술 점수만 반영. 상업성·전략 점수는 '분석 실행' 후 추가됩니다.")


# ─── Screen renderers ────────────────────────────────────────────────────────

def _render_opp_screen1() -> None:
    """Screen 1 — 분석 조건 입력."""
    st.markdown("**1단계** — 분석 조건 설정")
    st.progress(0.33)

    cliff_patents_df = load_opportunity_patents()
    have_db_data     = not cliff_patents_df.empty

    col1, col2 = st.columns(2)
    with col1:
        if have_db_data:
            opts = [
                f"${r['revenue_usd_bn']:.1f}B | {r['brand_name']} ({r['originator']})  만료 {str(r['expiry_date'])[:4]}  [{r['therapeutic_area']}]"
                for _, r in cliff_patents_df.iterrows()
            ]
            sel_opt         = st.selectbox(
                "블록버스터 특허 (Cliff Patent) — FY2024 매출 × 만료 긴박도 순",
                opts,
                help="Top 12 글로벌 제약사 × 각 Top 10 제품. 매출 × 만료 긴박도 점수 순 정렬. TA별 최대 3개.",
            )
            sel_idx         = opts.index(sel_opt)
            cliff_patent_id = cliff_patents_df.iloc[sel_idx]["patent_id"]
        else:
            cliff_patent_id = st.text_input(
                "만료 특허 ID 직접 입력",
                placeholder="예: US9876543",
                help="DB에 특허-약품 연결 데이터가 없으면 직접 입력하세요.",
            )
            sel_idx = None

    with col2:
        top_n = st.slider("상위 N개 기회", min_value=1, max_value=20, value=5)

    col3, col4 = st.columns(2)
    with col3:
        opp_type = st.selectbox(
            "기회 유형",
            ["all", "lifecycle_ext", "substitute"],
            format_func=lambda x: {
                "all":           "전체 (라이프사이클 + 대체)",
                "lifecycle_ext": "🔬 라이프사이클 연장",
                "substitute":    "🔄 대체 라이센싱",
            }[x],
        )
    with col4:
        save_to_db = st.checkbox(
            "결과 DB 저장", value=False,
            help="분석 결과를 licensing_opportunities 테이블에 Upsert 저장합니다.",
        )

    # 선택된 특허 요약
    if have_db_data and sel_idx is not None:
        row = cliff_patents_df.iloc[sel_idx]
        st.caption(
            f"📌 **{row['brand_name']}** ({row['api_name']}) | 개발사: {row['originator']}"
            f" | 만료일: {row['expiry_date']} | 치료영역: {row['therapeutic_area']}"
            f" | FY2024 매출: ${row['revenue_usd_bn']:.1f}B"
        )
        # 사전 계산된 KR 매칭 결과 미리보기
        _show_precomputed_preview(cliff_patent_id)

    st.divider()

    if st.button("🚀 분석 실행", type="primary", use_container_width=True):
        cid = (cliff_patent_id or "").strip()
        if not cid:
            st.error("만료 특허 ID를 선택하거나 입력하세요.")
            return

        st.session_state.opp_inputs = {
            "cliff_patent_id": cid,
            "top_n":           top_n,
            "opp_type":        opp_type,
            "save_to_db":      save_to_db,
        }

        # Stage 1~3
        with st.spinner("Stage 1~3 후보 탐색 중… (수십 초 소요될 수 있습니다)"):
            try:
                res = _run_stages_1_to_3(cid)
            except ValueError as e:
                st.error(str(e))
                return
            except Exception as e:
                st.error(f"분석 오류 (Stage 1~3): {e}")
                return

        st.session_state.opp_stage3_results = res["stage3_results"]
        st.session_state.opp_stage3_patents  = res["stage3_patents"]
        st.session_state.opp_opp_type_map    = res["opp_type_map"]
        st.session_state.opp_cliff_patent    = res["cliff_patent"]

        n3 = len(res["stage3_results"])
        st.info(f"Stage 3 완료 — {n3}건 후보 통과")

        with st.spinner("Stage 4~5 점수 산출 중…"):
            try:
                _run_stages_4_to_5()
            except Exception as e:
                st.error(f"분석 오류 (Stage 4~5): {e}")
                return
        st.session_state.opp_screen = "results"
        st.rerun()




def _render_opp_screen2() -> None:
    """Screen 2 — 랭킹 결과 테이블."""
    ranked       = st.session_state.get("opp_ranked", [])
    cliff_patent = st.session_state.get("opp_cliff_patent")
    inputs       = st.session_state.get("opp_inputs", {})

    st.markdown("**2단계** — 분석 결과")
    st.progress(0.83)

    if not ranked:
        st.warning("분석 결과가 없습니다. 필터 조건을 완화하거나 처음으로 돌아가세요.")
        if st.button("← 처음으로"):
            st.session_state.opp_screen = "input"
            st.rerun()
        return

    # Summary metrics
    m1, m2, m3, m4 = st.columns(4)
    with m1:
        st.metric("발굴된 기회", f"{len(ranked)}건")
    with m2:
        st.metric("최고 점수", f"{ranked[0].final_score:.1f} / 100")
    with m3:
        ma_cnt = sum(1 for r in ranked if r.deal_type == "MA")
        st.metric("M&A 추천", f"{ma_cnt}건")
    with m4:
        total_val = sum(r.estimated_value_usd_m for r in ranked)
        st.metric("총 예상 딜 가치", f"${total_val:,.0f}M")

    st.divider()

    # Opportunity table
    _deal_icon = {"MA": "🏆", "licensing": "📄", "co-development": "🤝"}
    _type_kr   = {"lifecycle_ext": "라이프사이클 연장", "substitute": "대체 라이센싱"}
    rows = [
        {
            "순위":          r.rank,
            "회사명":        r.candidate_patent.assignee or "미상",
            "특허 ID":       r.candidate_patent_id,
            "기회 유형":     _type_kr.get(r.opportunity_type, r.opportunity_type),
            "기술점수":      round(r.technical_score,  1),
            "상업점수":      round(r.commercial_score, 1),
            "전략점수":      round(r.strategic_score,  1),
            "최종점수":      round(r.final_score,       1),
            "딜 유형":       f"{_deal_icon.get(r.deal_type, '')} {r.deal_type}",
            "예상가치($M)":  f"{r.estimated_value_usd_m:,.0f}",
            "상장여부":      "🟢 상장" if r.is_listed else "⚪ 비상장",
        }
        for r in ranked
    ]
    df = pd.DataFrame(rows)

    st.markdown("💡 **행을 클릭**하면 상세 분석 화면으로 이동합니다.")
    event = st.dataframe(
        df,
        use_container_width=True,
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
    )

    if event.selection and event.selection.rows:
        st.session_state.opp_selected_idx = event.selection.rows[0]
        st.session_state.opp_screen       = "detail"
        st.rerun()

    st.divider()

    # Export + Navigation
    cliff_id = inputs.get("cliff_patent_id", "result")
    btn1, btn2, btn3 = st.columns(3)
    with btn1:
        st.download_button(
            "📥 결과 CSV 다운로드",
            data=df.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"opportunities_{cliff_id}.csv",
            mime="text/csv",
            use_container_width=True,
        )
    with btn2:
        report_txt = _build_text_report(ranked, cliff_patent)
        st.download_button(
            "📄 텍스트 보고서",
            data=report_txt.encode("utf-8"),
            file_name=f"report_{cliff_id}.txt",
            mime="text/plain",
            use_container_width=True,
        )
    with btn3:
        if st.button("← 처음으로", use_container_width=True):
            st.session_state.opp_screen = "input"
            st.rerun()


def _render_opp_screen3() -> None:
    """Screen 3 — 개별 기회 상세 분석."""
    ranked = st.session_state.get("opp_ranked", [])
    idx    = st.session_state.get("opp_selected_idx", 0)

    if not ranked or idx >= len(ranked):
        st.session_state.opp_screen = "results"
        st.rerun()
        return

    opp = ranked[idx]

    st.markdown("**3단계** — 기회 상세 분석")
    st.progress(1.0)

    # Navigation bar (top)
    nav1, nav2, nav3 = st.columns([2, 4, 2])
    with nav1:
        if st.button("← 결과 목록으로", use_container_width=True):
            st.session_state.opp_screen = "results"
            st.rerun()
    with nav3:
        p1, p2 = st.columns(2)
        with p1:
            if idx > 0 and st.button(f"◀ #{idx}", use_container_width=True):
                st.session_state.opp_selected_idx = idx - 1
                st.rerun()
        with p2:
            if idx < len(ranked) - 1 and st.button(f"#{idx + 2} ▶", use_container_width=True):
                st.session_state.opp_selected_idx = idx + 1
                st.rerun()

    st.divider()

    # Header
    _deal_icon_map  = {"MA": "🏆", "licensing": "📄", "co-development": "🤝"}
    _deal_label_map = {"MA": "M&A 추천", "licensing": "라이센싱", "co-development": "공동개발"}
    _type_label_map = {
        "lifecycle_ext": "🔬 라이프사이클 연장",
        "substitute":    "🔄 대체 라이센싱",
    }

    h1, h2, h3 = st.columns([2, 4, 2])
    with h1:
        st.metric("최종 점수", f"{opp.final_score:.1f}", delta=f"순위 #{opp.rank}")
    with h2:
        st.markdown(f"## {opp.candidate_patent_id}")
        deal_icon  = _deal_icon_map.get(opp.deal_type, "")
        deal_label = _deal_label_map.get(opp.deal_type, opp.deal_type)
        type_label = _type_label_map.get(opp.opportunity_type, opp.opportunity_type)
        st.markdown(f"**{type_label}** &nbsp;|&nbsp; {deal_icon} **{deal_label}**")
        if opp.candidate_company_id:
            st.caption(f"기업 ID: {opp.candidate_company_id}")
    with h3:
        st.metric("예상 딜 가치", f"${opp.estimated_value_usd_m:,.0f}M")

    st.divider()

    # Score breakdown + Finance info
    score_col, finance_col = st.columns([3, 2])

    with score_col:
        categories = ["기술 연관성", "상업성", "전략 실행가능성"]
        scores     = [opp.technical_score, opp.commercial_score, opp.strategic_score]
        radar_fig  = go.Figure(data=go.Scatterpolar(
            r=scores + [scores[0]],       # polygon 닫기
            theta=categories + [categories[0]],
            fill="toself",
            name="점수",
            line_color="#1F497D",
            fillcolor="rgba(31, 73, 125, 0.25)",
        ))
        radar_fig.update_layout(
            polar=dict(radialaxis=dict(visible=True, range=[0, 100])),
            title="점수 구성 레이더 차트",
            height=360,
            showlegend=False,
            margin=dict(t=60, b=20, l=30, r=30),
        )
        st.plotly_chart(radar_fig, use_container_width=True)

    with finance_col:
        st.markdown("#### 📊 점수 상세")
        score_rows = pd.DataFrame([
            {"항목": "기술 연관성",       "점수": opp.technical_score,  "가중치": "40%"},
            {"항목": "상업성",             "점수": opp.commercial_score, "가중치": "35%"},
            {"항목": "전략 실행가능성",   "점수": opp.strategic_score,  "가중치": "25%"},
            {"항목": "최종 점수 (가중합)", "점수": opp.final_score,       "가중치": "100%"},
        ])
        st.dataframe(score_rows, hide_index=True, use_container_width=True)

        st.markdown("#### 🏢 기업 정보")
        listed_badge = "🟢 **상장사**" if opp.is_listed else "⚪ **비상장 / 스타트업**"
        st.markdown(f"- **상장 여부:** {listed_badge}")
        st.caption("상장 여부는 yfinance 자동 조회 결과이며 점수에 반영되지 않습니다.")

        if opp.evergreen_patterns:
            st.markdown("#### ⚠️ Evergreen 패턴 감지")
            for ep in opp.evergreen_patterns:
                st.warning(ep, icon="⚠️")

    st.divider()

    # Recommendation text
    st.markdown("#### 📋 추천 요약")
    st.text_area(
        label="",
        value=opp.recommendation,
        height=150,
        disabled=True,
        label_visibility="collapsed",
    )


# ─── Main Opportunity Finder renderer ────────────────────────────────────────

def _render_opportunity_finder() -> None:
    """Licensing Opportunity Finder — 4-screen wizard."""
    st.header("🔍 Licensing Opportunity Finder")
    st.caption("만료 특허(Cliff Patent) 기반 라이센싱·M&A·공동개발 기회 발굴")

    # Wizard state 초기화
    if "opp_screen" not in st.session_state:
        st.session_state.opp_screen = "input"

    screen = st.session_state.get("opp_screen", "input")

    # 브레드크럼 네비게이터
    _step_map  = {"input": 0, "results": 1, "detail": 2}
    _step_lbls = ["1. 조건 입력", "2. 결과 목록", "3. 상세 분석"]
    cur_step   = _step_map.get(screen, 0)
    bc_cols    = st.columns(4)
    for i, lbl in enumerate(_step_lbls):
        with bc_cols[i]:
            if i < cur_step:
                st.markdown(f"<span style='color:#999'>✔ {lbl}</span>", unsafe_allow_html=True)
            elif i == cur_step:
                st.markdown(f"**▶ {lbl}**")
            else:
                st.markdown(f"<span style='color:#ccc'>{lbl}</span>", unsafe_allow_html=True)

    st.divider()

    if screen == "input":
        _render_opp_screen1()
    elif screen == "results":
        _render_opp_screen2()
    elif screen == "detail":
        _render_opp_screen3()
    else:
        st.error(f"알 수 없는 화면 상태: {screen}")
        st.session_state.opp_screen = "input"
        st.rerun()


if view == "🔍 Licensing Opportunity Finder":
    _render_opportunity_finder()
