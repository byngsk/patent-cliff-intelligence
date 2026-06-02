"""Patent Cliff Score 산출 모듈.

Patent Cliff Score = log1p(patent_count × total_revenue_usd_bn) 기반 0~100 정규화

점수 해석:
  66+: High Priority   — 즉각적 투자 탐색 필요
  33~65: Medium Priority — 모니터링 및 선제적 스카우팅
  <33: Low Priority    — 정기 모니터링 유지
"""
import math
import uuid
from datetime import date
from typing import Optional
import pandas as pd
from loguru import logger
from sqlalchemy import text
from sqlalchemy.orm import Session
from ..db.models import Patent, Drug, PatentCliffScore

WINDOW_YEARS = 3  # 3년 윈도우
DEFAULT_REVENUE = 0.5  # 매출 정보 없는 경우 기본값 (십억 달러)

# _reclassify_ta 키워드 매핑 (cliff_scorer 내부용 — app.py와 동기화)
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
        "abemaciclib", "adagrasib", "alpelisib", "asciminib", "avapritinib",
        "avutometinib", "belumosudil", "belzutifan", "bendamustine", "bosutinib",
        "cabazitaxel", "capivasertib", "capmatinib", "cytarabine", "daunorubicin",
        "dacomitinib", "darolutamide", "degarelix", "duvelisib", "elacestrant",
        "encorafenib", "ensartinib", "entrectinib", "erdafitinib", "eribulin",
        "fedratinib", "fruquintinib", "futibatinib", "glasdegib", "imlunestrant",
        "inavolisib", "infigratinib", "larotrectinib", "lazertinib", "lurbinectedin",
        "lutetium lu", "mechlorethamine", "melphalan", "mirdametinib", "mitomycin",
        "mobocertinib", "momelotinib", "motixafortide", "neratinib", "nirogacestat",
        "olutasidenib", "omacetaxine", "pacritinib", "palbociclib", "pemigatinib",
        "pirtobrutinib", "ponatinib", "pralsetinib", "quizartinib", "relugolix",
        "repotrectinib", "revumenib", "ribociclib", "ripretinib", "selumetinib",
        "selpercatinib", "sonidegib", "sotorasib", "tazemetostat", "tepotinib",
        "tipiracil", "tivozanib", "tovorafenib", "trabectedin", "trilaciclib",
        "tucatinib", "umbralisib", "vimseltinib", "vismodegib", "vorasidenib",
        "apalutamide", "enzalutamide", "aprepitant", "gallium ga", "technetium tc",
        "fluciclovine", "piflufolastat", "flotufolastat", "pafolacianine",
    ],
    "cardiovascular": [
        "riociguat", "macitentan", "ambrisentan", "bosentan", "selexipag",
        "epoprostenol", "treprostinil", "iloprost", "bivalirudin", "argatroban",
        "cangrelor", "ticagrelor", "vorapaxar", "icosapent ethyl", "omega-3",
        "alirocumab", "evolocumab", "inclisiran", "lomitapide", "mipomersen",
        "ivabradine", "ranolazine", "sacubitril", "vericiguat",
        "aficamten", "aliskiren", "angiotensin ii", "aprocitentan", "atrasentan",
        "azilsartan", "bempedoic acid", "betrixaban", "bexagliflozin",
        "clevidipine", "colchicine", "dronedarone", "etripamil", "finerenone",
        "mavacamten", "regadenoson", "sotagliflozin", "vasopressin",
        "omega-3-carboxylic", "olezarsen", "plozasiran",
    ],
    "hematology": [
        "ferric maltol", "ferric carboxymaltose", "ferumoxytol", "ferric derisomaltose",
        "iron sucrose", "iron dextran", "sodium ferric gluconate",
        "eltrombopag", "romiplostim", "avatrombopag", "lusutrombopag", "fostamatinib",
        "emicizumab", "fitusiran", "concizumab",
        "voxelotor", "crizanlizumab", "l-glutamine",
        "luspatercept", "sotatercept", "roxadustat", "daprodustat",
        "mitapivat", "etavopivat",
        "deferasirox", "deferiprone", "defibrotide", "ferric oxyhydroxide",
        "imetelstat", "iptacopan", "vadadustat", "ferric pyrophosphate", "ferric citrate",
    ],
    "rare_disease": [
        "vutrisiran", "patisiran", "inotersen", "givosiran", "lumasiran",
        "nusinersen", "onasemnogene", "risdiplam",
        "vestronidase", "laronidase", "idursulfase", "elosulfase",
        "alglucosidase", "agalsidase", "taliglucerase", "velaglucerase",
        "sebelipase", "cerliponase", "asfotase",
        "migalastat", "miglustat", "eliglustat", "pegvaliase", "sapropterin",
        "nitisinone", "trientine", "penicillamine", "betaine", "carglumic acid",
        "glycerol phenylbutyrate", "ravulizumab", "eculizumab", "avacopan",
        "tafamidis", "maralixibat", "odevixibat", "vamorolone", "ataluren",
        "amifampridine", "afamelanotide", "arimoclomol", "berotralstat",
        "cysteamine", "danicopan", "donidalorsen", "elamipretide", "eplontersen",
        "fosdenopterin", "ganaxolone", "givinostat", "leniolisib", "lonafarnib",
        "mavorixafor", "nedosiran", "olezarsen", "palovarotene", "plozasiran",
        "sebetralstat", "sepiapterin", "sodium phenylbutyrate", "terlipressin",
        "triheptanoin", "trofinetide", "uridine triacetate", "vosoritide",
        "zilucoplan", "sparsentan",
    ],
    "infectious_disease": [
        "cabotegravir", "rilpivirine", "dolutegravir", "bictegravir",
        "tenofovir", "emtricitabine", "lamivudine", "abacavir",
        "darunavir", "lopinavir", "ritonavir", "cobicistat", "atazanavir",
        "maraviroc", "ibalizumab", "fostemsavir", "lenacapavir",
        "isavuconazonium", "isavuconazole", "voriconazole", "posaconazole",
        "micafungin", "anidulafungin", "caspofungin",
        "oritavancin", "dalbavancin", "tedizolid", "delafloxacin",
        "omadacycline", "lefamulin", "cefiderocol",
        "ceftazidime avibactam", "ceftolozane tazobactam",
        "imipenem cilastatin relebactam", "meropenem vaborbactam",
        "sofosbuvir", "ledipasvir", "velpatasvir", "glecaprevir", "pibrentasvir",
        "elbasvir", "grazoprevir", "daclatasvir",
        "molnupiravir", "nirmatrelvir", "remdesivir", "baloxavir", "oseltamivir",
        "pretomanid", "bedaquiline", "delamanid",
        "acyclovir", "amikacin", "artesunate", "avibactam", "besifloxacin",
        "brincidofovir", "ceftaroline", "doravirine", "durlobactam",
        "eravacycline", "fidaxomicin", "finafloxacin", "ganciclovir",
        "gepotidacin", "ibrexafungerp", "letermovir", "maribavir",
        "oteseconazole", "peramivir", "plazomicin", "rezafungin",
        "secnidazole", "tafenoquine", "tecovirimat", "valganciclovir",
        "zoliflodacin", "sulopenem",
    ],
    "neurology": [
        "eslicarbazepine", "brivaracetam", "perampanel", "cenobamate",
        "fenfluramine", "cannabidiol", "stiripentol",
        "erenumab", "fremanezumab", "galcanezumab", "eptinezumab",
        "rimegepant", "ubrogepant", "lasmiditan", "atogepant", "zavegepant",
        "lecanemab", "aducanumab",
        "deutetrabenazine", "valbenazine", "tetrabenazine",
        "dextromethorphan quinidine", "siponimod", "ozanimod", "ponesimod",
        "ofatumumab", "ublituximab", "ocrelizumab",
        "baclofen", "daridorexant", "dimethyl fumarate", "diroximel fumarate",
        "edaravone", "fingolimod", "istradefylline", "lacosamide",
        "lemborexant", "monomethyl fumarate", "omaveloxolone", "opicapone",
        "safinamide", "sodium oxybate", "calcium oxybate", "suvorexant",
        "tasimelteon", "teriflunomide", "tofersen", "vigabatrin", "zonisamide",
        "florbetaben", "florbetapir", "flortaucipir", "viloxazine",
    ],
    "psychiatry": [
        "loxapine", "brexpiprazole", "cariprazine", "lumateperone", "pimavanserin",
        "flibanserin", "bremelanotide", "esketamine", "zuranolone", "brexanolone",
        "vilazodone", "vortioxetine", "levomilnacipran",
        "buprenorphine naloxone", "naltrexone bupropion",
        "pitolisant", "solriamfetol",
        "amisulpride", "asenapine", "dexmedetomidine", "gepirone", "iloperidone",
        "paliperidone", "suvorexant", "daridorexant", "lemborexant",
        "viloxazine", "xanomeline", "remimazolam",
    ],
    "pulmonology": [
        "acetylcysteine", "dornase alfa",
        "ivacaftor", "lumacaftor", "tezacaftor", "elexacaftor",
        "nintedanib", "pirfenidone",
        "benralizumab", "mepolizumab", "tezepelumab", "itepekimab",
        "indacaterol", "vilanterol", "olodaterol",
        "umeclidinium", "tiotropium", "aclidinium", "glycopyrrolate",
        "roflumilast", "ensifentrine",
        "brensocatib", "nerandomilast", "nitric oxide", "revefenacin", "treprostinil",
    ],
    "dermatology": [
        "trifarotene", "adapalene", "minocycline", "clindamycin", "dapsone",
        "delgocitinib", "ruxolitinib", "ixekizumab", "secukinumab", "brodalumab",
        "guselkumab", "risankizumab", "tildrakizumab", "retapamulin", "ozenoxacin",
        "aminolevulinic acid", "tapinarof",
        "abametapir", "apremilast", "abrocitinib", "azelaic acid", "berdazimer",
        "calcipotriene", "cantharidin", "clascoterone", "clobetasol", "crisaborole",
        "desonide", "deucravacitinib", "deuruxolitinib", "efinaconazole",
        "halobetasol", "imiquimod", "ingenol", "ivermectin", "naftifine",
        "ritlecitinib", "sarecycline", "sinecatechins", "sofpironium",
        "tazarotene", "tirbanibulin", "betamethasone dipropionate",
    ],
    "ophthalmology": [
        "ketorolac", "ketotifen", "brolucizumab", "faricimab",
        "ranibizumab", "aflibercept", "travoprost", "latanoprost",
        "bimatoprost", "tafluprost", "netarsudil", "latanoprostene bunod",
        "loteprednol", "difluprednate", "cyclosporine ophthalmic", "lifitegrast",
        "olopatadine", "alcaftadine", "bepotastine", "pegcetacoplan", "avacincaptad",
        "lotilaner", "omidenepag", "perfluorohexyloctane",
    ],
    "gastroenterology": [
        "teduglutide", "glepaglutide", "eluxadoline", "rifaximin",
        "linaclotide", "plecanatide", "lubiprostone", "tenapanor",
        "naloxegol", "methylnaltrexone", "obeticholic acid", "lanifibranor",
        "resmetirom", "upadacitinib", "etrasimod", "vedolizumab",
        "balsalazide", "crofelemer", "elafibranor", "lactitol",
        "seladelpar", "vonoprazan", "alvimopan", "sodium zirconium",
    ],
    "pain_analgesia": [
        "acetaminophen", "paracetamol", "benzhydrocodone", "hydrocodone",
        "oxycodone", "meloxicam", "celecoxib", "diclofenac",
        "lidocaine", "bupivacaine", "ropivacaine", "tapentadol", "tramadol",
        "ziconotide", "capsaicin",
        "buprenorphine", "dihydroergotamine", "fentanyl", "hydromorphone",
        "morphine", "oliceridine", "oxymorphone", "sufentanil",
        "suzetrigine", "naloxone", "naltrexone", "naldemedine",
        "methylnaltrexone", "naloxegol",
    ],
    "immunology": [
        "anifrolumab", "belimumab", "voclosporin", "satralizumab", "inebilizumab",
        "avacopan", "baricitinib", "filgotinib", "upadacitinib",
        "deucravacitinib", "abrocitinib", "leniolisib", "zilucoplan", "iptacopan",
    ],
    "endocrinology": [
        "macimorelin", "pasireotide", "lanreotide", "glucagon",
        "dasiglucagon", "diazoxide", "setmelanotide",
        "abaloparatide", "alendronate", "bromocriptine", "calcifediol",
        "cinacalcet", "crinecerfont", "desmopressin", "elagolix",
        "etelcalcetide", "fezolinetant", "histrelin", "levoketoconazole",
        "mifepristone", "octreotide", "osilodrostat", "palopegteriparatide",
        "paltusotine", "tirzepatide", "tolvaptan", "febuxostat",
    ],
}

_BRAND_TO_TA: dict[str, str] = {
    "LENVIMA": "oncology", "AFINITOR": "oncology", "ALIQOPA": "oncology",
    "ALUNBRIG": "oncology", "AMVUTTRA": "rare_disease", "ACCRUFER": "hematology",
    "ADEMPAS": "cardiovascular", "KERENDIA": "cardiovascular",
    "VERQUVO": "cardiovascular", "CAMZYOS": "cardiovascular",
    "GATTEX KIT": "gastroenterology", "GATTEX": "gastroenterology",
    "CRESEMBA": "infectious_disease", "KUVAN": "rare_disease",
    "OPSYNVI": "cardiovascular",
}


def _reclassify_ta_scorer(api_name: str | None, current_ta: str | None) -> str:
    """cliff_scorer 내부용 치료영역 재분류."""
    if current_ta not in (None, "other", "unknown", ""):
        return str(current_ta)
    if not api_name:
        return current_ta or "other"
    api_lower = str(api_name).lower()
    brand_upper = str(api_name).upper()
    if brand_upper in _BRAND_TO_TA:
        return _BRAND_TO_TA[brand_upper]
    for ta, keywords in _TA_KEYWORDS.items():
        if any(kw in api_lower for kw in keywords):
            return ta
    return "other"


def score_label(score: float) -> str:
    if score >= 66:
        return "High Priority"
    elif score >= 33:
        return "Medium Priority"
    return "Low Priority"


def compute_cliff_scores(db: Session, base_year: Optional[int] = None) -> pd.DataFrame:
    """전체 치료 영역 × 연도의 Patent Cliff Score를 계산하고 DB에 저장한다.

    Scoring formula (log-normalized):
      raw = patent_count × total_revenue_usd_bn (3년 윈도우 기준)
      cliff_score = log1p(raw) / log1p(max_raw) × 100

    이 방식으로 소수 대형 약물이 100점을 독점하는 포화 현상을 해소한다.
    """
    if base_year is None:
        base_year = date.today().year

    sql = text("""
        SELECT
            p.patent_id,
            p.expiry_date_effective,
            p.citation_count,
            d.therapeutic_area,
            d.api_name,
            d.revenue_usd_bn,
            d.brand_name
        FROM patents p
        JOIN drugs d ON p.drug_id = d.drug_id
        WHERE p.expiry_date_effective IS NOT NULL
          AND d.drug_id LIKE 'BB-%'
          AND EXTRACT(YEAR FROM p.expiry_date_effective) BETWEEN :start AND :end
    """)

    rows = db.execute(sql, {"start": base_year, "end": base_year + 9}).fetchall()
    if not rows:
        logger.warning("No expiring patents found. Run FDA Orange Book pipeline first.")
        return pd.DataFrame()

    df = pd.DataFrame(rows, columns=[
        "patent_id", "expiry_date", "citation_count",
        "therapeutic_area", "api_name", "revenue_usd_bn", "brand_name"
    ])

    df["expiry_year"] = pd.to_datetime(df["expiry_date"]).dt.year
    df["revenue_usd_bn"] = df["revenue_usd_bn"].fillna(DEFAULT_REVENUE)

    # ── 치료영역 재분류 (other → 세분화) ──────────────────────────────────────
    df["therapeutic_area"] = df.apply(
        lambda r: _reclassify_ta_scorer(r["api_name"], r["therapeutic_area"]), axis=1
    )
    df["therapeutic_area"] = df["therapeutic_area"].fillna("unknown")

    # ── 1단계: raw score 전체 집계 (정규화 기준값 계산용) ────────────────────
    raw_values = []
    for year in range(base_year, base_year + 10):
        window_df = df[
            (df["expiry_year"] >= year) & (df["expiry_year"] < year + WINDOW_YEARS)
        ]
        for area, group in window_df.groupby("therapeutic_area"):
            raw = int(len(group)) * float(group["revenue_usd_bn"].sum())
            raw_values.append(raw)

    max_raw = max(raw_values) if raw_values else 1.0

    # ── 2단계: log-normalized cliff score 계산 및 저장 ──────────────────────
    results = []
    for year in range(base_year, base_year + 10):
        window_df = df[
            (df["expiry_year"] >= year) & (df["expiry_year"] < year + WINDOW_YEARS)
        ]
        for area, group in window_df.groupby("therapeutic_area"):
            total_rev = float(group["revenue_usd_bn"].sum())
            pat_count = int(len(group))
            raw = pat_count * total_rev

            # log-normalization: 0~100 실질 차별화
            cliff_score = math.log1p(raw) / math.log1p(max_raw) * 100

            top_drug = (
                group.sort_values("revenue_usd_bn", ascending=False)
                .iloc[0]["brand_name"]
                if not group.empty else ""
            )

            # score_id = 결정론적 키 (TA + year) → 같은 키 재실행 시 UPDATE
            score_id = f"{str(area)[:30]}_{year}"

            record = PatentCliffScore(
                score_id=score_id,
                therapeutic_area=str(area),
                year=int(year),
                cliff_score=float(round(cliff_score, 2)),
                patent_count=pat_count,
                total_revenue_usd_bn=float(round(total_rev, 2)),
            )
            db.merge(record)

            results.append({
                "therapeutic_area": area,
                "year": year,
                "cliff_score": round(cliff_score, 2),
                "patent_count": pat_count,
                "total_revenue_usd_bn": round(total_rev, 2),
                "top_drug": top_drug,
                "priority": score_label(cliff_score),
            })

    db.commit()
    result_df = pd.DataFrame(results)
    logger.info(
        f"Computed {len(result_df)} cliff scores (log-normalized, max_raw={max_raw:.0f})"
    )
    return result_df


def get_top_cliff_areas(db: Session, year: int, top_n: int = 10) -> list[dict]:
    """특정 연도의 상위 N개 Patent Cliff 치료 영역을 반환한다."""
    scores = (
        db.query(PatentCliffScore)
        .filter(PatentCliffScore.year == year)
        .order_by(PatentCliffScore.cliff_score.desc())
        .limit(top_n)
        .all()
    )
    return [
        {
            "therapeutic_area": s.therapeutic_area,
            "cliff_score": s.cliff_score,
            "patent_count": s.patent_count,
            "priority": score_label(s.cliff_score),
        }
        for s in scores
    ]
