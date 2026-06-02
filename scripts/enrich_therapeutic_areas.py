"""FDA Orange Book 약물에 치료영역(therapeutic_area)을 자동 태깅하는 스크립트.

성분명(api_name)과 브랜드명(brand_name)의 키워드를 기반으로
11개 치료영역으로 분류한다.
"""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from loguru import logger
from sqlalchemy import text
from src.db.connection import SessionLocal

# 치료영역 키워드 매핑 (우선순위 순서대로)
AREA_KEYWORDS: list[tuple[str, list[str]]] = [
    ("oncology", [
        "cancer", "tumor", "carcinoma", "leukemia", "lymphoma", "sarcoma",
        "melanoma", "myeloma", "rituximab", "trastuzumab", "bevacizumab",
        "imatinib", "erlotinib", "gefitinib", "sunitinib", "sorafenib",
        "lapatinib", "dasatinib", "nilotinib", "ibrutinib", "venetoclax",
        "pembrolizumab", "nivolumab", "atezolizumab", "capecitabine",
        "oxaliplatin", "carboplatin", "cisplatin", "paclitaxel", "docetaxel",
        "pemetrexed", "gemcitabine", "fluorouracil", "leucovorin",
        "tamoxifen", "letrozole", "anastrozole", "exemestane",
        "enzalutamide", "abiraterone", "bortezomib", "lenalidomide",
        "pomalidomide", "carfilzomib", "ixazomib", "olaparib", "niraparib",
        "rucaparib", "crizotinib", "alectinib", "lorlatinib", "osimertinib",
        "antineoplastic", "cytotoxic", "alkylating", "anthracycline",
        "doxorubicin", "cyclophosphamide", "vincristine", "vinblastine",
        "etoposide", "irinotecan", "topotecan", "methotrexate",
    ]),
    ("immunology", [
        "adalimumab", "infliximab", "etanercept", "golimumab", "certolizumab",
        "ustekinumab", "secukinumab", "ixekizumab", "dupilumab", "vedolizumab",
        "natalizumab", "abatacept", "belimumab", "baricitinib", "tofacitinib",
        "upadacitinib", "filgotinib", "rheumatoid", "psoriasis", "crohn",
        "colitis", "arthritis", "lupus", "multiple sclerosis",
        "immunosuppressant", "cyclosporine", "tacrolimus", "mycophenolate",
        "sirolimus", "azathioprine", "hydroxychloroquine", "sulfasalazine",
        "methotrexate", "leflunomide",
    ]),
    ("cardiovascular", [
        "atorvastatin", "rosuvastatin", "simvastatin", "pravastatin",
        "lovastatin", "fluvastatin", "pitavastatin", "ezetimibe",
        "amlodipine", "lisinopril", "ramipril", "enalapril", "captopril",
        "valsartan", "losartan", "irbesartan", "candesartan", "olmesartan",
        "metoprolol", "carvedilol", "bisoprolol", "atenolol", "propranolol",
        "furosemide", "hydrochlorothiazide", "spironolactone", "eplerenone",
        "warfarin", "rivaroxaban", "apixaban", "dabigatran", "edoxaban",
        "clopidogrel", "prasugrel", "ticagrelor", "aspirin",
        "digoxin", "amiodarone", "diltiazem", "verapamil",
        "nitrate", "nitroglycerin", "isosorbide",
        "sacubitril", "ivabradine",
        "statin", "fibrate", "antihypertensive", "anticoagulant",
        "antiplatelet", "heart failure", "hypertension", "cardiac",
        "arrhythmia", "atrial fibrillation",
    ]),
    ("neurology", [
        "levodopa", "carbidopa", "pramipexole", "ropinirole", "rotigotine",
        "entacapone", "rasagiline", "selegiline", "amantadine",
        "donepezil", "rivastigmine", "galantamine", "memantine",
        "sumatriptan", "rizatriptan", "eletriptan", "zolmitriptan",
        "valproic", "lamotrigine", "levetiracetam", "carbamazepine",
        "oxcarbazepine", "phenytoin", "topiramate", "gabapentin", "pregabalin",
        "interferon", "glatiramer", "natalizumab", "alemtuzumab",
        "ocrelizumab", "siponimod", "cladribine",
        "parkinson", "alzheimer", "epilepsy", "migraine",
        "multiple sclerosis", "seizure", "neuropathy", "neurological",
        "dementia", "cognitive",
    ]),
    ("psychiatry", [
        "fluoxetine", "sertraline", "paroxetine", "escitalopram", "citalopram",
        "venlafaxine", "duloxetine", "desvenlafaxine", "levomilnacipran",
        "mirtazapine", "bupropion", "trazodone", "nefazodone",
        "lithium", "quetiapine", "olanzapine", "risperidone", "aripiprazole",
        "clozapine", "ziprasidone", "lurasidone", "brexpiprazole",
        "methylphenidate", "amphetamine", "lisdexamfetamine", "atomoxetine",
        "diazepam", "alprazolam", "lorazepam", "clonazepam", "zolpidem",
        "buspirone", "hydroxyzine",
        "depression", "schizophrenia", "bipolar", "anxiety", "adhd",
        "antidepressant", "antipsychotic", "anxiolytic", "sedative",
        "psychiatric", "mental",
    ]),
    ("infectious_disease", [
        "amoxicillin", "ampicillin", "piperacillin", "oxacillin", "cloxacillin",
        "cephalexin", "cefazolin", "cefuroxime", "ceftriaxone", "cefepime",
        "meropenem", "imipenem", "ertapenem", "doripenem",
        "vancomycin", "teicoplanin", "linezolid", "daptomycin",
        "ciprofloxacin", "levofloxacin", "moxifloxacin",
        "azithromycin", "clarithromycin", "erythromycin", "doxycycline",
        "trimethoprim", "sulfamethoxazole", "metronidazole", "clindamycin",
        "fluconazole", "voriconazole", "itraconazole", "amphotericin",
        "oseltamivir", "zanamivir", "baloxavir", "remdesivir",
        "tenofovir", "emtricitabine", "abacavir", "lamivudine", "zidovudine",
        "efavirenz", "nevirapine", "lopinavir", "ritonavir", "darunavir",
        "raltegravir", "dolutegravir", "bictegravir",
        "sofosbuvir", "ledipasvir", "daclatasvir", "glecaprevir",
        "antibiotic", "antiviral", "antifungal", "antimicrobial",
        "hiv", "hepatitis", "tuberculosis", "malaria", "infection",
    ]),
    ("endocrinology", [
        "insulin", "metformin", "glipizide", "glibenclamide", "glyburide",
        "glimepiride", "pioglitazone", "rosiglitazone",
        "sitagliptin", "saxagliptin", "linagliptin", "alogliptin",
        "exenatide", "liraglutide", "semaglutide", "dulaglutide",
        "dapagliflozin", "empagliflozin", "canagliflozin", "ertugliflozin",
        "levothyroxine", "liothyronine", "methimazole", "propylthiouracil",
        "hydrocortisone", "prednisone", "prednisolone", "dexamethasone",
        "fludrocortisone", "testosterone", "estradiol", "progesterone",
        "leuprolide", "goserelin", "triptorelin",
        "diabetes", "thyroid", "adrenal", "pituitary", "hormonal",
        "endocrine", "hypoglycemic", "antidiabetic", "insulin resistance",
    ]),
    ("pulmonology", [
        "albuterol", "salbutamol", "levalbuterol", "salmeterol", "formoterol",
        "indacaterol", "vilanterol", "olodaterol",
        "tiotropium", "umeclidinium", "aclidinium", "glycopyrronium",
        "fluticasone", "budesonide", "beclomethasone", "ciclesonide",
        "montelukast", "zafirlukast", "zileuton",
        "roflumilast", "theophylline", "aminophylline",
        "nintedanib", "pirfenidone",
        "ivacaftor", "lumacaftor", "tezacaftor", "elexacaftor",
        "asthma", "copd", "bronchitis", "emphysema", "pulmonary",
        "respiratory", "bronchodilator", "corticosteroid",
        "fibrosis", "cystic fibrosis",
    ]),
    ("gastroenterology", [
        "omeprazole", "esomeprazole", "lansoprazole", "pantoprazole",
        "rabeprazole", "dexlansoprazole",
        "ranitidine", "famotidine", "cimetidine",
        "mesalazine", "mesalamine", "sulfasalazine", "olsalazine",
        "budesonide", "prednisone",
        "alosetron", "ondansetron", "granisetron", "palonosetron",
        "metoclopramide", "domperidone", "erythromycin",
        "lactulose", "polyethylene glycol", "bisacodyl",
        "loperamide", "diphenoxylate",
        "pancrelipase", "linaclotide", "lubiprostone", "plecanatide",
        "gastric", "ulcer", "gerd", "reflux", "colitis", "crohn",
        "irritable bowel", "constipation", "diarrhea", "gastroenterology",
        "hepatology", "cirrhosis", "hepatic",
    ]),
    ("hematology", [
        "erythropoietin", "epoetin", "darbepoetin", "methoxy polyethylene",
        "filgrastim", "pegfilgrastim", "lenograstim", "sargramostim",
        "eltrombopag", "romiplostim", "avatrombopag",
        "factor viii", "factor ix", "factor vii", "von willebrand",
        "emicizumab", "fitusiran",
        "hydroxyurea", "voxelotor", "crizanlizumab", "l-glutamine",
        "luspatercept", "sotatercept",
        "anemia", "neutropenia", "thrombocytopenia", "hemophilia",
        "sickle cell", "thalassemia", "myelodysplastic", "hematologic",
    ]),
    ("ophthalmology", [
        "ranibizumab", "bevacizumab", "aflibercept", "brolucizumab",
        "faricimab", "pegaptanib",
        "latanoprost", "bimatoprost", "travoprost", "tafluprost",
        "timolol", "dorzolamide", "brimonidine", "brinzolamide",
        "pilocarpine", "acetazolamide",
        "cyclosporine ophthalmic", "lifitegrast",
        "verteporfin", "triamcinolone intravitreal",
        "glaucoma", "macular degeneration", "retinal", "ophthalmic",
        "ocular", "eye", "intraocular",
    ]),
]

# 기본 치료영역
DEFAULT_AREA = "other"


def classify_drug(api_name: str, brand_name: str) -> str:
    """API 성분명과 브랜드명을 기반으로 치료영역을 분류한다."""
    text = f"{(api_name or '').lower()} {(brand_name or '').lower()}"
    for area, keywords in AREA_KEYWORDS:
        for kw in keywords:
            if kw in text:
                return area
    return DEFAULT_AREA


def enrich_therapeutic_areas():
    """DB의 모든 약물에 치료영역을 자동 태깅한다."""
    db = SessionLocal()
    try:
        # therapeutic_area가 NULL인 약물 조회
        rows = db.execute(text(
            "SELECT drug_id, api_name, brand_name FROM drugs WHERE therapeutic_area IS NULL LIMIT 100000"
        )).fetchall()

        logger.info(f"치료영역 미분류 약물: {len(rows)}건")

        classified: dict[str, int] = {}
        updates = []

        for drug_id, api_name, brand_name in rows:
            area = classify_drug(api_name or "", brand_name or "")
            updates.append({"drug_id": drug_id, "area": area})
            classified[area] = classified.get(area, 0) + 1

        # 배치 업데이트
        batch_size = 1000
        for i in range(0, len(updates), batch_size):
            batch = updates[i:i+batch_size]
            db.execute(
                text("UPDATE drugs SET therapeutic_area = :area WHERE drug_id = :drug_id"),
                batch
            )
            db.commit()
            if i % 10000 == 0:
                logger.info(f"  {i}/{len(updates)} 업데이트 완료...")

        logger.info("=== 치료영역 분류 결과 ===")
        for area, count in sorted(classified.items(), key=lambda x: -x[1]):
            logger.info(f"  {area:25s}: {count:5d}건")
        logger.info(f"총 {len(updates)}건 업데이트 완료")

    finally:
        db.close()


if __name__ == "__main__":
    enrich_therapeutic_areas()
