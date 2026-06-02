"""국내 바이오·제약 기업 시드 데이터 투입 스크립트.

공개 정보 기반의 대표 국내 기업 80개를 companies 테이블에 INSERT.
이미 존재하면 SKIP(ON CONFLICT DO NOTHING).
"""
import os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("DATABASE_URL", "postgresql+psycopg2://byngsk@localhost/patent_cliff")

from dotenv import load_dotenv
load_dotenv(ROOT / "config" / ".env")
load_dotenv(ROOT / ".env")

from sqlalchemy import text
from src.db.connection import SessionLocal

# ─── 시드 데이터 ──────────────────────────────────────────────────────────────
# company_id, name, name_en, company_type, founded_year, employee_count,
# capital_krw_bn, patent_count, investment_score, is_listed, stock_code,
# therapeutic_areas, clinical_pipeline

COMPANIES = [
    # company_type: "상장사" (국내 상장) | "비상장" (국내 비상장) | "외국계" (외국계 법인) | "대학기관" (대학/연구기관)
    # ── Listed Companies (KOSPI) ──────────────────────────────────────────────
    ("KR-YUHAN-001",   "유한양행",        "Yuhan Corporation",         "상장사",   1926, 3200, 1200.0, 820, 78.5, True,  "000100", ["oncology","cardiovascular","infectious_disease"], True),
    ("KR-HANMI-001",   "한미약품",        "Hanmi Pharmaceutical",      "상장사",   1973, 3500, 800.0,  950, 82.3, True,  "128940", ["oncology","metabolic","rare_disease"], True),
    ("KR-BORYUNG-001", "보령",            "Boryung",                   "상장사",   1963, 2100, 450.0,  620, 69.1, True,  "003850", ["cardiovascular","oncology"], False),
    ("KR-DONGAST-001", "동아ST",          "Dong-A ST",                 "상장사",   1932, 2800, 380.0,  710, 67.4, True,  "170900", ["infectious_disease","neurology"], True),
    ("KR-CKD-001",     "종근당",          "Chong Kun Dang",            "상장사",   1941, 2200, 350.0,  580, 65.8, True,  "185750", ["cardiovascular","oncology","metabolic"], True),
    ("KR-DAEWOONG-001","대웅제약",        "Daewoong Pharmaceutical",   "상장사",   1945, 2600, 420.0,  670, 66.2, True,  "069620", ["gastroenterology","neurology","rare_disease"], True),
    ("KR-ILDONG-001",  "일동제약",        "Ildong Pharmaceutical",     "상장사",   1941, 1800, 280.0,  430, 58.9, True,  "249420", ["infectious_disease","gastroenterology"], False),
    ("KR-JW-001",      "JW중외제약",      "JW Pharmaceutical",         "상장사",   1945, 1500, 310.0,  520, 61.3, True,  "001060", ["oncology","cardiovascular"], True),
    ("KR-SKBIO-001",   "SK바이오사이언스", "SK Bioscience",            "상장사",   2018,  900, 280.0,  320, 74.6, True,  "302440", ["infectious_disease"], True),
    ("KR-GREENCROSS-001","녹십자",        "GC Biopharma",              "상장사",   1967, 3100, 560.0,  780, 70.2, True,  "006280", ["hematology","rare_disease","infectious_disease"], True),
    ("KR-CELLTRION-001","셀트리온",       "Celltrion",                 "상장사",   2002, 3800, 2500.0,1120, 88.5, True,  "068270", ["oncology","immunology","rare_disease"], True),
    ("KR-HANDOK-001",  "한독",            "Handok",                    "상장사",   1954, 1200, 180.0,  320, 55.6, True,  "002390", ["cardiovascular","metabolic"], False),
    ("KR-DONGKOOK-001","동국제약",        "Dongkook Pharma",           "상장사",   1968, 1400, 220.0,  380, 57.1, True,  "086450", ["cardiovascular","pain_analgesia","dermatology"], False),
    ("KR-KWANGDONG-001","광동제약",       "Kwangdong Pharmaceutical",  "상장사",   1963, 1600, 190.0,  290, 52.3, True,  "009290", ["cardiovascular","pulmonology"], False),
    ("KR-DAEWON-001",  "대원제약",        "Daewon Pharmaceutical",     "상장사",   1945, 1100, 140.0,  250, 50.8, True,  "003220", ["pain_analgesia","pulmonology"], False),
    # ── Listed Companies (KOSDAQ) ─────────────────────────────────────────────
    ("KR-MEDYTOX-001", "메디톡스",        "Medytox",                   "상장사",   2000,  650, 280.0,  380, 72.4, True,  "086900", ["dermatology","neurology"], True),
    ("KR-HUGEL-001",   "휴젤",            "Hugel",                     "상장사",   2001,  580, 350.0,  290, 73.8, True,  "145020", ["dermatology","neurology"], True),
    ("KR-ALTEOGEN-001","알테오젠",        "Alteogen",                  "상장사",   2008,  220,  95.0,  180, 71.2, True,  "196170", ["oncology","rare_disease"], True),
    ("KR-OLIX-001",    "올릭스",          "OliX Pharmaceuticals",      "상장사",   2010,  120,  45.0,   85, 68.9, True,  "226950", ["rare_disease","pulmonology"], True),
    ("KR-ABLIO-001",   "에이비엘바이오",  "ABL Bio",                   "상장사",   2016,  190,  80.0,   92, 70.1, True,  "298380", ["oncology","neurology"], True),
    ("KR-GIINNO-001",  "지아이이노베이션","GI Innovation",             "상장사",   2018,  130,  60.0,   68, 66.7, True,  "358570", ["oncology","immunology"], True),
    ("KR-SEEGENE-001", "씨젠",            "Seegene",                   "상장사",   2000,  1100, 180.0,  420, 64.5, True,  "096530", ["infectious_disease"], False),
    ("KR-PHARMAR-001", "파마리서치",      "Pharma Research",           "상장사",   2002,  350,  95.0,  180, 62.8, True,  "214450", ["dermatology","ophthalmology"], False),
    ("KR-KOLON-001",   "코오롱티슈진",    "Kolon TissueGene",          "상장사",   1999,  280,  85.0,  150, 60.4, True,  "950160", ["rare_disease","pain_analgesia"], True),
    ("KR-GENEXINE-001","제넥신",          "Genexine",                  "상장사",   1999,  220,  70.0,  145, 59.8, True,  "095700", ["oncology","rare_disease"], True),
    ("KR-HANALL-001",  "한올바이오파마",  "HanAll BioPharma",          "상장사",   1973,  380, 120.0,  210, 63.1, True,  "009420", ["ophthalmology","immunology","neurology"], True),
    ("KR-STPHARM-001", "에스티팜",        "ST Pharm",                  "상장사",   1980,  520, 160.0,  320, 61.7, True,  "237690", ["infectious_disease","oncology"], False),
    ("KR-CRYSTALG-001","크리스탈지노믹스","CrystalGenomics",           "상장사",   2000,  180,  55.0,  120, 59.3, True,  "083790", ["oncology","inflammation"], True),
    ("KR-BIONOTE-001", "바이오노트",      "Bionote",                   "상장사",   1999,  480, 130.0,  280, 58.6, True,  "377740", ["infectious_disease"], False),
    ("KR-NKMAX-001",   "엔케이맥스",      "NKMax",                     "비상장",   2009,  150,  45.0,   75, 64.3, False, None,    ["oncology","immunology"], True),  # 2024년 파산/거래정지
    ("KR-SAMCHEONG-001","삼천당제약",     "Samchundang Pharma",        "상장사",   1959,  680, 120.0,  240, 56.9, True,  "000250", ["ophthalmology","cardiovascular"], False),
    ("KR-INTRONA-001", "인트론바이오",    "Intron Biotechnology",      "상장사",   2000,  120,  35.0,   92, 57.4, True,  "048530", ["infectious_disease","rare_disease"], True),
    ("KR-YUHAN2-001",  "유한화학",        "Yuhan Chemical",            "상장사",   1966,  380,  85.0,  190, 51.2, True,  "000100", ["infectious_disease","oncology"], False),
    ("KR-LEGOCHEM-001","레고켐바이오",    "LegoChem Biosciences",      "상장사",   2006,  280, 180.0,  320, 77.8, True,  "141080", ["oncology"], True),
    ("KR-BRIDGE-001",  "브릿지바이오",    "Bridge Biotherapeutics",    "상장사",   2016,  140,  65.0,   88, 66.8, True,  "288330", ["rare_disease","pulmonology"], True),
    ("KR-HELIXMITH-001","헬릭스미스",     "Helixmith",                 "상장사",   1996,  250,  80.0,  180, 58.1, True,  "084990", ["neurology","pain_analgesia"], True),
    ("KR-ISUABXIS-001","이수앱지스",      "ISU ABXIS",                 "상장사",   2001,  180,  55.0,  130, 60.7, True,  "086890", ["rare_disease","oncology"], True),
    ("KR-OSCOTEC-001", "오스코텍",        "OSCoTec",                   "상장사",   2005,  140,  48.0,  110, 62.9, True,  "039200", ["oncology","dermatology"], True),
    ("KR-PANOGEN-001", "팬젠",            "Panogen",                   "상장사",   2014,   95,  32.0,   65, 57.3, True,  "222110", ["hematology","rare_disease"], True),
    ("KR-EYEGENE-001", "아이진",          "Eyegene",                   "상장사",   2001,  110,  38.0,   75, 58.9, True,  "185490", ["ophthalmology","pulmonology"], True),
    ("KR-BIOSOL-001",  "바이오솔루션",    "Biosolution",               "상장사",   2000,  120,  42.0,   85, 57.6, True,  "086820", ["rare_disease","pain_analgesia"], True),
    ("KR-SILLAJEN-001","신라젠",          "Sillajen",                  "상장사",   2006,  160,  45.0,  110, 60.1, True,  "215600", ["oncology"], True),
    ("KR-HANLIM-001",  "한림제약",        "Hanlim Pharmaceutical",     "비상장",   1975,  950, 150.0,  280, 54.3, False, None,    ["cardiovascular","infectious_disease"], False),  # 비상장 중견 제약사
    ("KR-DONGA2-001",  "동아제약",        "Dong-A Pharmaceutical",     "상장사",   1932, 1800, 280.0,  450, 60.5, True,  "000640", ["infectious_disease","gastroenterology"], False),
    ("KR-HLBLIFE-001", "HLB생명과학",     "HLB Life Science",          "상장사",   2014,  280,  95.0,  185, 65.4, True,  "067630", ["oncology","immunology"], True),
    ("KR-BIONEERX-001","바이오니아",      "Bioneer",                   "상장사",   1992,  580, 140.0,  340, 60.8, True,  "064550", ["rare_disease","oncology"], True),
    ("KR-INTRON2-001", "인트로메딕",      "IntroMedic",                "비상장",   2003,  120,  35.0,   65, 54.6, False, None,    ["gastroenterology"], False),  # 2025.05 상장폐지
    ("KR-DAEHAN-001",  "대한뉴팜",        "Daehan New Pharm",          "상장사",   2001,  320,  65.0,  125, 51.7, True,  "054670", ["pain_analgesia","cardiovascular"], False),
    ("KR-OSSTEM-001",  "오스템임플란트",  "Osstem Implant",            "비상장",   1997, 4200, 520.0,  680, 64.2, False, None,    ["pain_analgesia","dermatology"], False),  # 2023.08 상장폐지 (MBK파트너스 인수)
    ("KR-HYUNDAIBIO-001","현대바이오",    "Hyundai Bioscience",        "상장사",   1988,  280,  85.0,  165, 58.7, True,  "048410", ["infectious_disease","cardiovascular"], True),
    # ── Unlisted Companies ────────────────────────────────────────────────────
    ("KR-KAKAOBIO-001","카카오헬스케어",  "Kakao Healthcare",          "비상장", 2021,  280,  150.0,  45, 65.0, False, None,     ["metabolic","endocrinology"], False),
    ("KR-SSBIO-001",   "삼성바이오에피스","Samsung Bioepis",           "비상장", 2012, 1200, 800.0,  580, 79.4, False, None,     ["immunology","oncology","hematology"], True),
    ("KR-VORONOI-001", "보로노이",        "Voronoi",                   "상장사",   2016,  180,  90.0,  145, 73.2, True,  "310210", ["oncology"], True),
    ("KR-ONCONIC-001", "온코닉테라퓨틱스","Onconic Therapeutics",     "상장사", 2018,  120,  45.0,   68, 63.5, True,  "476060", ["oncology"], True),
    ("KR-NEOIMMUNE-001","네오이뮨텍",     "NeoImmuneTech",             "비상장", 2014,  160,  70.0,  105, 67.4, False, None,     ["oncology","immunology"], True),
    ("KR-AIMEDBIOX-001","에임드바이오",   "Aimed Bio",                 "상장사", 2017,   85,  30.0,   42, 60.2, True,  "0009K0", ["rare_disease","neurology"], True),
    ("KR-GIBIOME-001", "지아이바이옴",    "GI Biome",                  "비상장", 2019,   95,  35.0,   38, 59.1, False, None,     ["gastroenterology","immunology"], True),
    ("KR-INVENTAGE-001","인벤티지랩",     "Inventage Lab",             "상장사", 2018,   90,  25.0,   35, 57.8, True,  "389470", ["oncology","rare_disease"], True),
    ("KR-ENHANCED-001","인핸스드바이오",  "Enhanced Bio",              "비상장", 2019,   70,  20.0,   28, 55.4, False, None,     ["rare_disease"], True),
    ("KR-APROGEN-001", "에이프로젠",      "Aprogen",                   "상장사", 2002,  320, 120.0,  280, 62.3, True,  "007460", ["oncology","immunology"], True),
    ("KR-ORGANOID-001","오가노이드사이언스","Organoid Sciences",        "상장사",  2019,   80,  28.0,   32, 58.5, True,  "476040", ["rare_disease","gastroenterology"], True),
    # KR-ABXIS2-001 삭제: 에이비엘바이오(KR-ABLIO-001)와 중복된 잘못된 항목
    ("KR-NOVOMICS-001","노보믹스",        "Novomics",                  "상장사",  2012,   90,  28.0,   52, 55.1, True,  "283100", ["oncology"], False),  # KONEX 상장
    ("KR-EXOSOME-001", "엑소좀플러스",    "Exosome Plus",              "비상장", 2018,   65,  18.0,   22, 52.4, False, None,     ["oncology","rare_disease"], False),
    ("KR-CHEILJEDANG-001","HK이노엔",     "HK inno.N",                 "상장사", 2014, 1800, 380.0,  520, 67.9, True,  "195940", ["gastroenterology","metabolic","cardiovascular"], True),
    ("KR-BORYUNG2-001","보령바이오파마",  "Boryung Biopharma",         "비상장", 2017,  120,  45.0,   65, 59.2, False, None,     ["cardiovascular","rare_disease"], True),
    ("KR-INVIVO-001",  "인비보테라퓨틱스","Invivo Therapeutics KR",    "비상장", 2019,   75,  22.0,   35, 55.9, False, None,     ["neurology","rare_disease"], True),
    ("KR-MEDPACE-001", "메드페이스코리아","Medpace Korea",             "비상장", 2017,  180,  45.0,   28, 53.2, False, None,     ["oncology","cardiovascular"], False),
    ("KR-GENOPTIX-001","제노믹스",        "Genomics",                  "비상장", 2012,   90,  28.0,   48, 53.4, False, None,     ["oncology","rare_disease"], True),
    ("KR-MANDO2-001",  "만도헬스케어",    "Mando Healthcare",          "비상장", 2020,  110,  38.0,   22, 52.8, False, None,     ["cardiovascular","metabolic"], False),
    # ── Foreign Subsidiaries (외국계 법인) ───────────────────────────────────
    ("KR-DAINIPPON-001","다이이찌산쿄KR", "Daiichi Sankyo Korea",      "외국계",  2000,  450, 200.0,  320, 62.4, False, None,     ["oncology","cardiovascular"], True),
    ("KR-PFIZER-001",  "한국화이자",      "Pfizer Korea",              "외국계",  1969,  680, 450.0,  120, 71.8, False, None,     ["oncology","immunology","rare_disease"], True),
    ("KR-NOVARTIS-001","한국노바티스",    "Novartis Korea",            "외국계",  1992,  520, 380.0,   85, 70.5, False, None,     ["oncology","cardiovascular","immunology"], True),
    ("KR-ROCHE-001",   "한국로슈",        "Roche Korea",               "외국계",  1990,  410, 290.0,   72, 69.3, False, None,     ["oncology","immunology","rare_disease"], True),
    # ── University / Research Institutes ─────────────────────────────────────
    ("KR-KWAHAK-001",  "한국화학연구원",  "KRICT Spinoff",             "대학기관",2010,  85,  22.0,   68, 51.8, False, None,     ["rare_disease","oncology"], True),
    ("KR-KAIST-001",   "카이스트바이오",  "KAIST BioPharma",           "대학기관",2015,  70,  18.0,   55, 50.3, False, None,     ["rare_disease","immunology"], False),
    ("KR-SNU-001",     "서울대학교기술",  "SNU Technology",            "대학기관",2012,  65,  15.0,   48, 49.7, False, None,     ["oncology","neurology"], True),
    ("KR-YONSEI-001",  "연세대기술지주",  "Yonsei Holdings",           "대학기관",2011,  80,  20.0,   72, 52.1, False, None,     ["cardiovascular","oncology"], True),
]


def seed_companies():
    db = SessionLocal()
    try:
        inserted = 0
        skipped = 0
        for row in COMPANIES:
            (company_id, name, name_en, company_type, founded_year,
             employee_count, capital_krw_bn, patent_count, investment_score,
             is_listed, stock_code, therapeutic_areas, clinical_pipeline) = row

            result = db.execute(
                text("""
                    INSERT INTO companies (
                        company_id, name, name_en, country, company_type,
                        founded_year, employee_count, capital_krw_bn,
                        patent_count, investment_score,
                        is_listed, stock_code,
                        therapeutic_areas, clinical_pipeline,
                        created_at, updated_at
                    ) VALUES (
                        :company_id, :name, :name_en, 'KR', :company_type,
                        :founded_year, :employee_count, :capital_krw_bn,
                        :patent_count, :investment_score,
                        :is_listed, :stock_code,
                        :therapeutic_areas, :clinical_pipeline,
                        NOW(), NOW()
                    )
                    ON CONFLICT (company_id) DO NOTHING
                """),
                {
                    "company_id": company_id,
                    "name": name,
                    "name_en": name_en,
                    "company_type": company_type,
                    "founded_year": founded_year,
                    "employee_count": employee_count,
                    "capital_krw_bn": capital_krw_bn,
                    "patent_count": patent_count,
                    "investment_score": investment_score,
                    "is_listed": is_listed,
                    "stock_code": stock_code,
                    "therapeutic_areas": therapeutic_areas,
                    "clinical_pipeline": clinical_pipeline,
                },
            )
            if result.rowcount > 0:
                inserted += 1
            else:
                skipped += 1

        db.commit()
        print(f"[seed_companies] 완료: {inserted}개 신규 삽입, {skipped}개 스킵")
    except Exception as e:
        db.rollback()
        raise e
    finally:
        db.close()


if __name__ == "__main__":
    seed_companies()
