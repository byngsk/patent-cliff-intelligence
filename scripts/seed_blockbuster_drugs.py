#!/usr/bin/env python3
"""Top 12 글로벌 제약사 블록버스터 약품 시드 데이터 DB 적재 스크립트.

FY2024 연간 매출 기준 × 각사 Top 10 제품.
- drug_id:   "BB-{BRAND_SLUG}" (e.g. BB-KEYTRUDA)
- patent_id: "BB-PAT-{BRAND_SLUG}" (e.g. BB-PAT-KEYTRUDA)
- 중복 실행 안전 (idempotent upsert)

실행:
    DATABASE_URL=postgresql+psycopg2://byngsk@localhost/patent_cliff \\
    .venv/bin/python scripts/seed_blockbuster_drugs.py
"""
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parents[1] / "config" / ".env")

from loguru import logger
from src.db.connection import SessionLocal, init_db
from src.db.models import Drug, Patent

# ─── TA 매핑 ────────────────────────────────────────────────────────────────
# blockbuster 데이터의 ta 값 → DB 표준 TA
TA_MAP = {
    "diabetes":         "endocrinology",
    "obesity":          "endocrinology",
    "vaccines":         "infectious_disease",
    "antiviral":        "infectious_disease",
    "antifungal":       "infectious_disease",
    "CNS":              "psychiatry",
    "respiratory":      "pulmonology",
    "nephrology":       "rare_disease",
    "anesthesia":       "other",
    "aesthetics":       "other",
    "rare disease":     "rare_disease",
    "pulmonology":      "pulmonology",
    # pass-throughs
    "oncology":         "oncology",
    "cardiovascular":   "cardiovascular",
    "immunology":       "immunology",
    "neurology":        "neurology",
    "hematology":       "hematology",
    "ophthalmology":    "ophthalmology",
    "gastroenterology": "gastroenterology",
    "endocrinology":    "endocrinology",
    "dermatology":      "dermatology",
    "psychiatry":       "psychiatry",
    "infectious_disease": "infectious_disease",
    "rare_disease":     "rare_disease",
}

# ─── 블록버스터 데이터 ────────────────────────────────────────────────────────
# expiry=None  → 이미 특허 만료(바이오시밀러 진입) 또는 만료일 불명
# urgency: red(2025-26), orange(2027-28), yellow(2029-31), green(2032+)
BLOCKBUSTERS = [
    # ── Merck (MSD) ──────────────────────────────────────────────────────────
    dict(company="Merck", brand="KEYTRUDA",     api="pembrolizumab",              ta="oncology",      rev=29.5, expiry=2028, urgency="yellow"),
    dict(company="Merck", brand="GARDASIL 9",   api="HPV 9-valent vaccine",       ta="vaccines",      rev=7.7,  expiry=2029, urgency="yellow"),
    dict(company="Merck", brand="JANUVIA",      api="sitagliptin",                ta="diabetes",      rev=2.3,  expiry=2026, urgency="red"),
    dict(company="Merck", brand="WINREVAIR",    api="sotatercept",                ta="cardiovascular",rev=0.8,  expiry=2038, urgency="green"),
    dict(company="Merck", brand="BRIDION",      api="sugammadex",                 ta="anesthesia",    rev=1.4,  expiry=2026, urgency="red"),
    dict(company="Merck", brand="LAGEVRIO",     api="molnupiravir",               ta="antiviral",     rev=0.5,  expiry=2034, urgency="green"),
    dict(company="Merck", brand="LYNPARZA",     api="olaparib",                   ta="oncology",      rev=0.9,  expiry=2027, urgency="orange"),
    dict(company="Merck", brand="PREVYMIS",     api="letermovir",                 ta="antiviral",     rev=0.5,  expiry=2033, urgency="green"),
    dict(company="Merck", brand="WELIREG",      api="belzutifan",                 ta="oncology",      rev=0.3,  expiry=2038, urgency="green"),
    dict(company="Merck", brand="STEGLATRO",    api="ertugliflozin",              ta="diabetes",      rev=0.2,  expiry=2030, urgency="yellow"),

    # ── Pfizer ──────────────────────────────────────────────────────────────
    dict(company="Pfizer", brand="ELIQUIS",     api="apixaban",                   ta="cardiovascular",rev=7.4,  expiry=2026, urgency="red"),
    dict(company="Pfizer", brand="IBRANCE",     api="palbociclib",                ta="oncology",      rev=4.3,  expiry=2027, urgency="orange"),
    dict(company="Pfizer", brand="PREVNAR 20",  api="pneumococcal 20-valent vaccine", ta="vaccines",  rev=6.6,  expiry=2031, urgency="green"),
    dict(company="Pfizer", brand="VYNDAQEL",    api="tafamidis",                  ta="cardiovascular",rev=4.2,  expiry=2026, urgency="red"),
    dict(company="Pfizer", brand="COMIRNATY",   api="BNT162b2 COVID-19 mRNA vaccine", ta="vaccines",  rev=4.2,  expiry=2031, urgency="green"),
    dict(company="Pfizer", brand="XTANDI",      api="enzalutamide",               ta="oncology",      rev=3.6,  expiry=2027, urgency="orange"),
    dict(company="Pfizer", brand="PAXLOVID",    api="nirmatrelvir/ritonavir",     ta="antiviral",     rev=2.7,  expiry=2033, urgency="green"),
    dict(company="Pfizer", brand="XELJANZ",     api="tofacitinib",                ta="immunology",    rev=1.3,  expiry=2025, urgency="red"),
    dict(company="Pfizer", brand="NURTEC ODT",  api="rimegepant",                 ta="neurology",     rev=1.0,  expiry=2035, urgency="green"),
    dict(company="Pfizer", brand="INLYTA",      api="axitinib",                   ta="oncology",      rev=0.8,  expiry=2027, urgency="orange"),

    # ── Johnson & Johnson (Janssen) ──────────────────────────────────────────
    dict(company="Johnson & Johnson", brand="DARZALEX",       api="daratumumab",              ta="oncology",      rev=11.0, expiry=2029, urgency="yellow"),
    dict(company="Johnson & Johnson", brand="STELARA",         api="ustekinumab",              ta="immunology",    rev=10.4, expiry=2026, urgency="red"),
    dict(company="Johnson & Johnson", brand="TREMFYA",         api="guselkumab",               ta="immunology",    rev=3.7,  expiry=2030, urgency="yellow"),
    dict(company="Johnson & Johnson", brand="IMBRUVICA",       api="ibrutinib",                ta="oncology",      rev=2.5,  expiry=2027, urgency="orange"),
    dict(company="Johnson & Johnson", brand="ERLEADA",         api="apalutamide",              ta="oncology",      rev=2.4,  expiry=2031, urgency="green"),
    dict(company="Johnson & Johnson", brand="INVEGA SUSTENNA", api="paliperidone palmitate",   ta="psychiatry",    rev=2.7,  expiry=2025, urgency="red"),
    dict(company="Johnson & Johnson", brand="OPSUMIT",         api="macitentan",               ta="cardiovascular",rev=1.7,  expiry=2027, urgency="orange"),
    dict(company="Johnson & Johnson", brand="RYBREVANT",       api="amivantamab",              ta="oncology",      rev=1.0,  expiry=2037, urgency="green"),
    dict(company="Johnson & Johnson", brand="CARVYKTI",        api="ciltacabtagene autoleucel",ta="oncology",      rev=1.1,  expiry=2038, urgency="green"),
    dict(company="Johnson & Johnson", brand="SPRAVATO",        api="esketamine",               ta="psychiatry",    rev=0.9,  expiry=2033, urgency="green"),

    # ── AbbVie ──────────────────────────────────────────────────────────────
    dict(company="AbbVie", brand="SKYRIZI",          api="risankizumab",       ta="immunology",    rev=12.2, expiry=2032, urgency="green"),
    dict(company="AbbVie", brand="RINVOQ",           api="upadacitinib",       ta="immunology",    rev=5.9,  expiry=2030, urgency="yellow"),
    dict(company="AbbVie", brand="HUMIRA",           api="adalimumab",         ta="immunology",    rev=14.2, expiry=None, urgency=None),
    dict(company="AbbVie", brand="IMBRUVICA-ABBVIE", api="ibrutinib",          ta="oncology",      rev=2.8,  expiry=2027, urgency="orange"),
    dict(company="AbbVie", brand="VENCLEXTA",        api="venetoclax",         ta="oncology",      rev=2.3,  expiry=2026, urgency="red"),
    dict(company="AbbVie", brand="VRAYLAR",          api="cariprazine",        ta="psychiatry",    rev=2.4,  expiry=2029, urgency="yellow"),
    dict(company="AbbVie", brand="BOTOX THERAPEUTIC",api="onabotulinumtoxinA", ta="neurology",     rev=3.5,  expiry=None, urgency=None),
    dict(company="AbbVie", brand="QULIPTA",          api="atogepant",          ta="neurology",     rev=0.7,  expiry=2035, urgency="green"),
    dict(company="AbbVie", brand="UBRELVY",          api="ubrogepant",         ta="neurology",     rev=0.8,  expiry=2034, urgency="green"),
    dict(company="AbbVie", brand="VUITY",            api="pilocarpine HCl",    ta="ophthalmology", rev=0.2,  expiry=2031, urgency="green"),

    # ── Roche (Genentech) ───────────────────────────────────────────────────
    dict(company="Roche", brand="OCREVUS",   api="ocrelizumab",              ta="neurology",     rev=7.8,  expiry=2027, urgency="orange"),
    dict(company="Roche", brand="HEMLIBRA",  api="emicizumab",               ta="hematology",    rev=4.6,  expiry=2030, urgency="yellow"),
    dict(company="Roche", brand="VABYSMO",   api="faricimab",                ta="ophthalmology", rev=3.1,  expiry=2033, urgency="green"),
    dict(company="Roche", brand="PERJETA",   api="pertuzumab",               ta="oncology",      rev=4.0,  expiry=2025, urgency="red"),
    dict(company="Roche", brand="KADCYLA",   api="ado-trastuzumab emtansine",ta="oncology",      rev=2.2,  expiry=2028, urgency="yellow"),
    dict(company="Roche", brand="TECENTRIQ", api="atezolizumab",             ta="oncology",      rev=1.8,  expiry=2027, urgency="orange"),
    dict(company="Roche", brand="POLIVY",    api="polatuzumab vedotin",      ta="oncology",      rev=1.2,  expiry=2031, urgency="green"),
    dict(company="Roche", brand="COLUMVI",   api="glofitamab",               ta="oncology",      rev=0.5,  expiry=2036, urgency="green"),
    dict(company="Roche", brand="PHESGO",    api="pertuzumab/trastuzumab",   ta="oncology",      rev=2.5,  expiry=2025, urgency="red"),
    dict(company="Roche", brand="EVRYSDI",   api="risdiplam",                ta="rare_disease",  rev=1.5,  expiry=2034, urgency="green"),

    # ── AstraZeneca ─────────────────────────────────────────────────────────
    dict(company="AstraZeneca", brand="TAGRISSO",  api="osimertinib",                     ta="oncology",      rev=7.2,  expiry=2027, urgency="orange"),
    dict(company="AstraZeneca", brand="FARXIGA",   api="dapagliflozin",                   ta="cardiovascular",rev=5.7,  expiry=2027, urgency="orange"),
    dict(company="AstraZeneca", brand="ULTOMIRIS", api="ravulizumab",                     ta="hematology",    rev=5.0,  expiry=2027, urgency="orange"),
    dict(company="AstraZeneca", brand="IMFINZI",   api="durvalumab",                      ta="oncology",      rev=3.5,  expiry=2028, urgency="yellow"),
    dict(company="AstraZeneca", brand="ENHERTU",   api="trastuzumab deruxtecan",          ta="oncology",      rev=3.1,  expiry=2031, urgency="green"),
    dict(company="AstraZeneca", brand="CALQUENCE", api="acalabrutinib",                   ta="oncology",      rev=3.4,  expiry=2031, urgency="green"),
    dict(company="AstraZeneca", brand="LYNPARZA-AZ",api="olaparib",                       ta="oncology",      rev=2.0,  expiry=2027, urgency="orange"),
    dict(company="AstraZeneca", brand="BRILINTA",  api="ticagrelor",                      ta="cardiovascular",rev=1.5,  expiry=2024, urgency="red"),
    dict(company="AstraZeneca", brand="LOKELMA",   api="sodium zirconium cyclosilicate",  ta="nephrology",    rev=0.6,  expiry=2030, urgency="yellow"),
    dict(company="AstraZeneca", brand="BREYANZI",  api="lisocabtagene maraleucel",        ta="oncology",      rev=0.7,  expiry=2036, urgency="green"),

    # ── Novartis ────────────────────────────────────────────────────────────
    dict(company="Novartis", brand="ENTRESTO",  api="sacubitril/valsartan",             ta="cardiovascular",rev=7.4,  expiry=2025, urgency="red"),
    dict(company="Novartis", brand="COSENTYX",  api="secukinumab",                      ta="immunology",    rev=6.3,  expiry=2025, urgency="red"),
    dict(company="Novartis", brand="KISQALI",   api="ribociclib",                       ta="oncology",      rev=3.7,  expiry=2027, urgency="orange"),
    dict(company="Novartis", brand="KESIMPTA",  api="ofatumumab",                       ta="neurology",     rev=2.1,  expiry=2030, urgency="yellow"),
    dict(company="Novartis", brand="ZOLGENSMA", api="onasemnogene abeparvovec",          ta="rare_disease",  rev=1.5,  expiry=2034, urgency="green"),
    dict(company="Novartis", brand="PLUVICTO",  api="lutetium PSMA-617",                ta="oncology",      rev=1.5,  expiry=2031, urgency="green"),
    dict(company="Novartis", brand="LEQVIO",    api="inclisiran",                       ta="cardiovascular",rev=1.2,  expiry=2032, urgency="green"),
    dict(company="Novartis", brand="SCEMBLIX",  api="asciminib",                        ta="oncology",      rev=1.0,  expiry=2036, urgency="green"),
    dict(company="Novartis", brand="LUTATHERA", api="lutetium Lu 177 dotatate",         ta="oncology",      rev=0.9,  expiry=2030, urgency="yellow"),
    dict(company="Novartis", brand="KYMRIAH",   api="tisagenlecleucel",                 ta="oncology",      rev=0.6,  expiry=2034, urgency="green"),

    # ── Bristol Myers Squibb ────────────────────────────────────────────────
    dict(company="Bristol Myers Squibb", brand="ELIQUIS-BMS", api="apixaban",                       ta="cardiovascular",rev=12.5, expiry=2026, urgency="red"),
    dict(company="Bristol Myers Squibb", brand="OPDIVO",       api="nivolumab",                      ta="oncology",      rev=9.3,  expiry=2026, urgency="red"),
    dict(company="Bristol Myers Squibb", brand="REVLIMID",     api="lenalidomide",                   ta="oncology",      rev=5.1,  expiry=2026, urgency="red"),
    dict(company="Bristol Myers Squibb", brand="ORENCIA",      api="abatacept",                      ta="immunology",    rev=2.9,  expiry=2026, urgency="red"),
    dict(company="Bristol Myers Squibb", brand="YERVOY",       api="ipilimumab",                     ta="oncology",      rev=2.7,  expiry=2026, urgency="red"),
    dict(company="Bristol Myers Squibb", brand="SOTYKTU",      api="deucravacitinib",                ta="immunology",    rev=1.3,  expiry=2034, urgency="green"),
    dict(company="Bristol Myers Squibb", brand="CAMZYOS",      api="mavacamten",                     ta="cardiovascular",rev=1.2,  expiry=2033, urgency="green"),
    dict(company="Bristol Myers Squibb", brand="POMALYST",     api="pomalidomide",                   ta="oncology",      rev=1.5,  expiry=2026, urgency="red"),
    dict(company="Bristol Myers Squibb", brand="SPRYCEL",      api="dasatinib",                      ta="oncology",      rev=1.0,  expiry=2026, urgency="red"),
    dict(company="Bristol Myers Squibb", brand="REBLOZYL",     api="luspatercept",                   ta="hematology",    rev=1.5,  expiry=2033, urgency="green"),

    # ── Eli Lilly ────────────────────────────────────────────────────────────
    dict(company="Eli Lilly", brand="MOUNJARO",  api="tirzepatide",   ta="diabetes",      rev=13.8, expiry=2036, urgency="green"),
    dict(company="Eli Lilly", brand="ZEPBOUND",  api="tirzepatide",   ta="obesity",       rev=4.9,  expiry=2036, urgency="green"),
    dict(company="Eli Lilly", brand="VERZENIO",  api="abemaciclib",   ta="oncology",      rev=4.4,  expiry=2028, urgency="yellow"),
    dict(company="Eli Lilly", brand="TRULICITY", api="dulaglutide",   ta="diabetes",      rev=4.0,  expiry=2027, urgency="orange"),
    dict(company="Eli Lilly", brand="TALTZ",     api="ixekizumab",    ta="immunology",    rev=2.9,  expiry=2026, urgency="red"),
    dict(company="Eli Lilly", brand="JARDIANCE", api="empagliflozin", ta="cardiovascular",rev=2.0,  expiry=2025, urgency="red"),
    dict(company="Eli Lilly", brand="OLUMIANT",  api="baricitinib",   ta="immunology",    rev=1.2,  expiry=2028, urgency="yellow"),
    dict(company="Eli Lilly", brand="CYRAMZA",   api="ramucirumab",   ta="oncology",      rev=0.8,  expiry=2028, urgency="yellow"),
    dict(company="Eli Lilly", brand="RETEVMO",   api="selpercatinib", ta="oncology",      rev=0.8,  expiry=2036, urgency="green"),
    dict(company="Eli Lilly", brand="EBGLYSS",   api="lebrikizumab",  ta="immunology",    rev=0.5,  expiry=2033, urgency="green"),

    # ── Sanofi ──────────────────────────────────────────────────────────────
    dict(company="Sanofi", brand="DUPIXENT",    api="dupilumab",                  ta="immunology",    rev=13.5, expiry=2031, urgency="green"),
    dict(company="Sanofi", brand="BEYFORTUS",   api="nirsevimab",                 ta="vaccines",      rev=1.7,  expiry=2036, urgency="green"),
    dict(company="Sanofi", brand="TOUJEO",      api="insulin glargine U-300",     ta="diabetes",      rev=1.7,  expiry=2032, urgency="green"),
    dict(company="Sanofi", brand="ALTUVIIIO",   api="efanesoctocog alfa",          ta="hematology",    rev=1.5,  expiry=2038, urgency="green"),
    dict(company="Sanofi", brand="SARCLISA",    api="isatuximab",                 ta="oncology",      rev=0.8,  expiry=2033, urgency="green"),
    dict(company="Sanofi", brand="KEVZARA",     api="sarilumab",                  ta="immunology",    rev=0.9,  expiry=2033, urgency="green"),
    dict(company="Sanofi", brand="PRALUENT",    api="alirocumab",                 ta="cardiovascular",rev=0.8,  expiry=2030, urgency="yellow"),
    dict(company="Sanofi", brand="JEVTANA",     api="cabazitaxel",                ta="oncology",      rev=0.3,  expiry=2025, urgency="red"),
    dict(company="Sanofi", brand="TZIELD",      api="teplizumab",                 ta="diabetes",      rev=0.2,  expiry=2033, urgency="green"),
    dict(company="Sanofi", brand="AUBAGIO",     api="teriflunomide",              ta="neurology",     rev=1.2,  expiry=2026, urgency="red"),

    # ── Novo Nordisk ─────────────────────────────────────────────────────────
    dict(company="Novo Nordisk", brand="OZEMPIC",    api="semaglutide",              ta="diabetes",      rev=17.3, expiry=2033, urgency="green"),
    dict(company="Novo Nordisk", brand="WEGOVY",     api="semaglutide",              ta="obesity",       rev=9.3,  expiry=2033, urgency="green"),
    dict(company="Novo Nordisk", brand="RYBELSUS",   api="oral semaglutide",         ta="diabetes",      rev=3.6,  expiry=2033, urgency="green"),
    dict(company="Novo Nordisk", brand="TRESIBA",    api="insulin degludec",         ta="diabetes",      rev=2.5,  expiry=2030, urgency="yellow"),
    dict(company="Novo Nordisk", brand="LEVEMIR",    api="insulin detemir",          ta="diabetes",      rev=1.2,  expiry=2030, urgency="yellow"),
    dict(company="Novo Nordisk", brand="NORDITROPIN",api="somatropin",               ta="endocrinology", rev=1.6,  expiry=None, urgency=None),
    dict(company="Novo Nordisk", brand="VICTOZA",    api="liraglutide",              ta="diabetes",      rev=1.7,  expiry=None, urgency=None),
    dict(company="Novo Nordisk", brand="SOGROYA",    api="somapacitan",              ta="endocrinology", rev=0.2,  expiry=2035, urgency="green"),
    dict(company="Novo Nordisk", brand="AWIQLI",     api="insulin icodec",           ta="diabetes",      rev=0.1,  expiry=2037, urgency="green"),
    dict(company="Novo Nordisk", brand="MIRCERA",    api="methoxy polyethylene glycol-epoetin beta", ta="hematology", rev=0.5, expiry=2031, urgency="green"),

    # ── GSK ─────────────────────────────────────────────────────────────────
    dict(company="GSK", brand="SHINGRIX",       api="zoster vaccine recombinant adjuvanted", ta="vaccines",      rev=4.3, expiry=2029, urgency="yellow"),
    dict(company="GSK", brand="TRELEGY ELLIPTA",api="fluticasone/umeclidinium/vilanterol",   ta="respiratory",   rev=3.5, expiry=2029, urgency="yellow"),
    dict(company="GSK", brand="NUCALA",         api="mepolizumab",                           ta="respiratory",   rev=2.3, expiry=2028, urgency="yellow"),
    dict(company="GSK", brand="DOVATO",         api="dolutegravir/lamivudine",               ta="antiviral",     rev=2.0, expiry=2027, urgency="orange"),
    dict(company="GSK", brand="BENLYSTA",       api="belimumab",                             ta="immunology",    rev=1.5, expiry=2026, urgency="red"),
    dict(company="GSK", brand="AREXVY",         api="RSV vaccine adjuvanted",                ta="vaccines",      rev=1.2, expiry=2035, urgency="green"),
    dict(company="GSK", brand="JEMPERLI",       api="dostarlimab",                           ta="oncology",      rev=0.8, expiry=2033, urgency="green"),
    dict(company="GSK", brand="CABENUVA",       api="cabotegravir/rilpivirine",              ta="antiviral",     rev=1.0, expiry=2030, urgency="yellow"),
    dict(company="GSK", brand="ZEJULA",         api="niraparib",                             ta="oncology",      rev=0.7, expiry=2029, urgency="yellow"),
    dict(company="GSK", brand="OJJAARA",        api="momelotinib",                           ta="oncology",      rev=0.5, expiry=2034, urgency="green"),
]


def slugify(s: str) -> str:
    """브랜드명 → ID용 슬러그 변환."""
    return re.sub(r"[^A-Z0-9]+", "-", s.upper()).strip("-")


def make_drug_id(brand: str) -> str:
    slug = slugify(brand)[:44]
    return f"BB-{slug}"


def make_patent_id(brand: str) -> str:
    # patent_id 최대 30자: "BBPAT-{BRAND_SLUG}"
    slug = slugify(brand)[:24]          # "BBPAT-" = 6자, 나머지 24자
    return f"BBPAT-{slug}"[:30]


def seed(db):
    inserted_drugs = 0
    updated_drugs = 0
    inserted_patents = 0
    skipped = 0

    for item in BLOCKBUSTERS:
        brand    = item["brand"]
        api      = item["api"]
        company  = item["company"]
        ta_raw   = item["ta"]
        rev      = item["rev"]
        expiry_y = item["expiry"]
        urgency  = item["urgency"]

        ta = TA_MAP.get(ta_raw, "other")
        drug_id = make_drug_id(brand)

        # ── Drug upsert ──────────────────────────────────────────────────────
        drug = db.get(Drug, drug_id)
        if drug is None:
            drug = Drug(
                drug_id=drug_id,
                brand_name=brand,
                api_name=api,
                therapeutic_area=ta,
                originator=company,
                revenue_usd_bn=rev,
            )
            db.add(drug)
            inserted_drugs += 1
        else:
            # 항상 최신 매출/정보로 업데이트
            drug.api_name = api
            drug.therapeutic_area = ta
            drug.originator = company
            drug.revenue_usd_bn = rev
            updated_drugs += 1

        # ── Patent upsert (만료일이 있는 경우만) ─────────────────────────────
        if expiry_y is None:
            skipped += 1
            continue

        patent_id = make_patent_id(brand)
        patent = db.get(Patent, patent_id)
        expiry_date = date(expiry_y, 12, 31)   # 연도 말일로 저장

        if patent is None:
            patent = Patent(
                patent_id=patent_id,
                drug_id=drug_id,
                assignee=company,
                country="US",
                expiry_date_nominal=expiry_date,
                expiry_date_effective=expiry_date,
            )
            db.add(patent)
            inserted_patents += 1
        else:
            patent.drug_id = drug_id
            patent.assignee = company
            patent.expiry_date_nominal = expiry_date
            patent.expiry_date_effective = expiry_date

    db.commit()
    return inserted_drugs, updated_drugs, inserted_patents, skipped


def main():
    init_db()
    db = SessionLocal()
    try:
        ins_d, upd_d, ins_p, skip = seed(db)
        logger.info(
            f"블록버스터 시드 완료: "
            f"Drug 신규={ins_d} 업데이트={upd_d} | "
            f"Patent 신규={ins_p} | 만료일없음(skip)={skip}"
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
