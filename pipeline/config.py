"""題庫管線共用設定。

程式路徑以 questionbank/ 為根（ROOT）；類科的資料（data/、taxonomy/、dist/、docs/TAXONOMY.md、class.yaml）
以類科資料夾為根（CLASS_DIR）。物治的類科資料夾就是 questionbank/；其他類科用環境變數 QB_CLASS_DIR 指到
banks/{類科}/（docs/PIPELINE.md「類科設定檔」）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CLASS_DIR = Path(os.environ.get("QB_CLASS_DIR") or ROOT).resolve()
CLASS_CONFIG_PATH = CLASS_DIR / "class.yaml"
DATA_DIR = CLASS_DIR / "data"
RAW_DIR = DATA_DIR / "raw"          # 考選部原始 PDF（gitignore）
JSON_DIR = DATA_DIR / "json"        # 解析後的結構化題目（進 git）
FIGURE_DIR = DATA_DIR / "figures"   # 附圖 WebP（進 git）
FIGURE_ZOOM = 2.0                   # 裁圖解析度：PDF 1pt → 2px，全寬圖約 1100px（接近 iPhone @3x 全寬）
FIGURE_WEBP_QUALITY = 85            # 2026-10 實測：113 年 29 張 6.6 MB(PNG) → 0.6 MB，表格字與 X 光細節目視無差
MANUAL_DIR = DATA_DIR / "manual_text"   # 掃描卷的人工謄本 {年-次}/{科目}.txt（進 git）
REVIEW_DIR = DATA_DIR / "review"    # 待人工檢查清單（進 git）
EXPLANATION_DIR = DATA_DIR / "explanations"  # AI 詳解（進 git；.batches/ 是 explain 的中間檔，不進 git）
KEY_POINTS_DIR = DATA_DIR / "key_points"      # 申論題參考要點 {年-次}.md（進 git）
DIST_DIR = CLASS_DIR / "dist"       # build 產物（gitignore）
TAXONOMY_PATH = CLASS_DIR / "taxonomy" / "taxonomy.yaml"
TAXONOMY_DOC_PATH = CLASS_DIR / "docs" / "TAXONOMY.md"

# 考選部考畢試題查詢平臺
MOEX_BASE = "https://wwwq.moex.gov.tw/exam/"
SEARCH_URL = MOEX_BASE + "wFrmExamQandASearch.aspx"
FILE_URL = MOEX_BASE + "wHandExamQandA_File.ashx"
# HTTP header 只能用 latin-1，這裡不可放中文
USER_AGENT = "ptking-questionbank/0.1 (+https://github.com/JaroCho1030/ptking-questionbank; personal exam-practice app, low-frequency access)"
REQUEST_DELAY_SEC = 1.0  # 對考選部溫柔一點



# ---------------------------------------------------------------- 類科設定檔（class.yaml）

def _exam_key(spec: str) -> tuple[int, int]:
    """「112-3」→ (112, 3)。"""
    y, r = str(spec).split("-")
    return int(y), int(r)


# AI 詳解的字數上限（字數算法見 explain.text_len）；類科可用 class.yaml 的 explain_limits 蓋過
EXPLAIN_LIMITS_DEFAULT = {
    "why_correct": 120,
    "why_correct_multi": 160,   # 多正解題的 why_correct（每個承認答案都要說）
    "why_others": 40,           # why_others 每個選項的上限
    "takeaway": 50,
}


def explain_limits(cfg: dict) -> dict[str, int]:
    """這個類科的詳解字數上限；沒寫的項目用預設。"""
    return {**EXPLAIN_LIMITS_DEFAULT, **(cfg.get("explain_limits") or {})}


def load_class_config(path: Path) -> dict:
    """讀類科設定檔並檢查必要欄位；格式錯就直接丟錯，不讓管線帶著錯的規則跑。"""
    cfg = yaml.safe_load(path.read_text("utf-8"))
    for k in ("code", "name", "discipline", "moex", "paper", "passing", "subjects"):
        if k not in cfg:
            raise ValueError(f"{path}: 缺 {k}")
    codes = [s["code"] for s in cfg["subjects"]]
    if len(set(codes)) != len(codes):
        raise ValueError(f"{path}: 科目代碼重複")
    def positive_int(v) -> bool:
        return isinstance(v, int) and not isinstance(v, bool) and v > 0

    for k in ("questions", "minutes"):
        if not positive_int(cfg["paper"].get(k)):
            raise ValueError(f"{path}: paper.{k} 要是正整數")
    if "essay_points" in cfg["paper"] and not positive_int(cfg["paper"]["essay_points"]):
        raise ValueError(f"{path}: paper.essay_points 要是正整數")
    if not positive_int(cfg["passing"].get("pass_score")):
        raise ValueError(f"{path}: passing.pass_score 要是正整數")
    if not isinstance(cfg["passing"].get("zero_fails"), bool):
        raise ValueError(f"{path}: passing.zero_fails 要是 true 或 false（不加引號）")
    for s in cfg["subjects"]:
        if s.get("min_score") is not None and not positive_int(s["min_score"]):
            raise ValueError(f"{path}: 科目 {s.get('code')} 的 min_score 要是正整數")
        for k in ("code", "match", "name", "full_name", "short_name"):
            if not s.get(k):
                raise ValueError(f"{path}: 科目 {s.get('code')} 缺 {k}")
        if s.get("until") is not None and not re.fullmatch(r"\d{3}-\d", str(s["until"])):
            raise ValueError(f"{path}: 科目 {s.get('code')} 的 until 要是「年-次」，例 \"114-2\"")
        if "-" in s["code"]:
            raise ValueError(f"{path}: 科目代碼不可含 -：{s['code']}")
    for o in cfg["paper"].get("overrides") or []:
        if not ({"questions", "minutes", "essay_points"} & o.keys()):
            raise ValueError(f"{path}: overrides 每筆要有 questions、minutes 或 essay_points：{o}")
        for k in ("questions", "minutes", "essay_points"):
            if k in o and not positive_int(o[k]):
                raise ValueError(f"{path}: overrides 的 {k} 要是正整數：{o}")
        for s in o.get("subjects") or []:
            if s not in codes:
                raise ValueError(f"{path}: overrides 的科目 {s} 不在 subjects")
        for k in ("from", "until"):
            if k in o:
                _exam_key(o[k])
    limits = cfg.get("explain_limits")
    if limits is not None and (not isinstance(limits, dict) or not limits.keys() <= EXPLAIN_LIMITS_DEFAULT.keys()
                               or not all(positive_int(v) for v in limits.values())):
        raise ValueError(f"{path}: explain_limits 只能有 {'、'.join(EXPLAIN_LIMITS_DEFAULT)}，值是正整數")
    skip = cfg["moex"].get("exclude_exam_codes")
    if skip is not None and (not isinstance(skip, list) or not all(isinstance(c, str) for c in skip)):
        raise ValueError(f"{path}: moex.exclude_exam_codes 要是加引號的考試代碼清單，例 [\"106111\"]")
    rounds = cfg["moex"].get("rounds")
    if rounds is not None and (not isinstance(rounds, list) or len(set(rounds)) != len(rounds)
                               or not all(re.fullmatch(r"\d{3}-\d", str(r)) for r in rounds)):
        raise ValueError(f"{path}: moex.rounds 要是不重複的「年-次」清單，例 [\"106-1\", \"106-2\"]")
    return cfg


CLASS = load_class_config(CLASS_CONFIG_PATH)
CLASS_CODE: str = CLASS["code"]
CLASS_NAME: str = CLASS["name"]                 # 考選部類科名稱，例：物理治療師
DISCIPLINE: str = CLASS["discipline"]           # 提示詞用的學系名，例：物理治療
CLASS_NAME_PATTERN: str = CLASS["moex"]["class_name"]   # 結果頁的群組標題會長得像「專技高考_物理治療師」
EXAM_TITLE_RE = re.compile(CLASS["moex"]["exam_title_regex"])
# 選填：符合的考試名稱略過（例：同一次考試另外補辦的場次，題目 ID 會撞）
EXAM_EXCLUDE_RE = re.compile(CLASS["moex"]["exclude_title_regex"]) if CLASS["moex"].get("exclude_title_regex") else None
# 選填：要略過的考試代碼（名稱被網站截斷、看不出是補辦場次時用）
EXAM_EXCLUDE_CODES: list[str] = CLASS["moex"].get("exclude_exam_codes") or []
# 選填：應有的考試回合，validate 用來查缺卷；沒寫就不檢查
EXPECTED_ROUNDS: list[str] | None = CLASS["moex"].get("rounds")
# 選填：build 只收這一年（民國年）起的試卷；資料照留在 data/，不寫就全收
BUILD_MIN_YEAR: int = CLASS.get("build_min_year") or 0
PASS_SCORE: int = CLASS["passing"]["pass_score"]
ZERO_FAILS: bool = CLASS["passing"]["zero_fails"]

# 科目：題目 ID 用代碼：{民國年}-{次}-{代碼}-{題號三位}，例如 108-1-NEURO-023；sort 依設定檔順序從 1 起
SUBJECTS: list[dict] = [{**s, "sort": i} for i, s in enumerate(CLASS["subjects"], start=1)]
SUBJECT_BY_CODE = {s["code"]: s for s in SUBJECTS}
QUESTIONS_PER_PAPER: int = CLASS["paper"]["questions"]   # 沒有 overrides 時的每卷題數
MINUTES_PER_PAPER: int = CLASS["paper"]["minutes"]
ESSAY_POINTS: int = CLASS["paper"].get("essay_points", 50)   # 混合卷的申論題配分合計（validate 用來抓切錯題）；沒寫就是 50


def subject_code_for(name: str) -> str | None:
    """把考選部的科目名稱（可能含括號補充）對到科目代碼。
    一科的名稱可能是另一科的開頭（「社會工作」和「社會工作直接服務」），取對得最長的。"""
    hits = [s for s in SUBJECTS if name.startswith(s["match"])]
    return max(hits, key=lambda s: len(s["match"]))["code"] if hits else None


def subjects_in(roc_year: int, rnd: int) -> list[dict]:
    """這一次考試應有的科目；科目有寫 until 的，那次之後就停考。"""
    return [s for s in SUBJECTS if not s.get("until") or (roc_year, rnd) <= _exam_key(s["until"])]


def paper_rule(roc_year: int, rnd: int, subject_code: str) -> dict:
    """這份試卷的 {"questions": 題數, "minutes": 考試時間, "essay_points": 混合卷的申論配分}；overrides 依序套用，後面的蓋前面的。"""
    rule = {"questions": QUESTIONS_PER_PAPER, "minutes": MINUTES_PER_PAPER, "essay_points": ESSAY_POINTS}
    key = (roc_year, rnd)
    for o in CLASS["paper"].get("overrides") or []:
        if o.get("subjects") and subject_code not in o["subjects"]:
            continue
        if "from" in o and key < _exam_key(o["from"]):
            continue
        if "until" in o and key > _exam_key(o["until"]):
            continue
        rule.update({k: o[k] for k in ("questions", "minutes", "essay_points") if k in o})
    return rule


def load_taxonomy() -> dict:
    """讀分類表，科目名稱（name、full_name、short_name）從類科設定檔補上（分類表只放主題）。
    分類表的科目代碼與順序要和設定檔一致。"""
    tax = yaml.safe_load(TAXONOMY_PATH.read_text("utf-8"))
    codes = [s["code"] for s in tax["subjects"]]
    if codes != [s["code"] for s in SUBJECTS]:
        raise ValueError(f"taxonomy.yaml 的科目 {codes} 與 class.yaml 不一致")
    for s in tax["subjects"]:
        cfg = SUBJECT_BY_CODE[s["code"]]
        for k in ("name", "full_name", "short_name"):
            if k in s:
                raise ValueError(f"taxonomy.yaml 科目 {s['code']} 不可寫 {k}；科目名稱只寫在 class.yaml")
            s[k] = cfg[k]
    return tax


OPTION_LETTERS = ("A", "B", "C", "D")

# 標主題用的模型（可用環境變數覆蓋）
TAG_MODEL = os.environ.get("TAG_MODEL", "claude-sonnet-5-5")  # 2026-10：Sonnet 4.5 已標 deprecated，5.5 較便宜
TAG_BATCH_SIZE = int(os.environ.get("TAG_BATCH_SIZE", "20"))
TAG_LOW_CONFIDENCE = 0.45          # 2026-10-19：只審「可能標錯」的（< 0.45）；0.5 =「兩個主題都合理」自動接受，第二候選存 alt_topic

# AI 詳解（docs/PIPELINE.md「詳解生成」）
EXPLAIN_MODEL = os.environ.get("EXPLAIN_MODEL", "claude-opus-5-5")
EXPLAIN_EFFORT = os.environ.get("EXPLAIN_EFFORT", "medium")   # low／medium／high／xhigh／max；試跑看品質與用量再調
EXPLAIN_MIN_YEAR = 105              # 105-1 起（2026-11-03 起全部年份都做）
EXPLAIN_LIMITS = explain_limits(CLASS)
EXPLAIN_MAX_CORRECT = EXPLAIN_LIMITS["why_correct"]
EXPLAIN_MAX_CORRECT_MULTI = EXPLAIN_LIMITS["why_correct_multi"]
EXPLAIN_MAX_OTHER = EXPLAIN_LIMITS["why_others"]
EXPLAIN_MAX_TAKEAWAY = EXPLAIN_LIMITS["takeaway"]
EXPLAIN_LONG = EXPLAIN_MAX_CORRECT > EXPLAIN_LIMITS_DEFAULT["why_correct"]   # 放寬的類科：提示詞不限句數，改要求寫清楚推理
EXPLAIN_LENGTH_TOLERANCE = 0.20     # 格式檢查容許超過上限 20%（給寫手的提示仍是上面的上限）
EXPLAIN_MAX_TOKENS = 16000          # 含思考的輸出上限
EXPLAIN_POLL_SEC = 60               # 輪詢批次狀態的間隔


def exam_dirname(roc_year: int, rnd: int) -> str:
    return f"{roc_year}-{rnd}"


def question_id(roc_year: int, rnd: int, subject_code: str, number: int) -> str:
    return f"{roc_year}-{rnd}-{subject_code}-{number:03d}"


def essay_id(roc_year: int, rnd: int, subject_code: str, number: int) -> str:
    """申論題也從 1 編號，題號加 E 才不會和選擇題撞；發布後不可變。"""
    return f"{roc_year}-{rnd}-{subject_code}-E{number:02d}"


def exam_id(roc_year: int, rnd: int, subject_code: str) -> str:
    return f"{roc_year}-{rnd}-{subject_code}"


# 行內「圖片字」與壞字形的對照（缺字對照）各類科不同，寫在 class.yaml；說明見物治的 class.yaml。
INLINE_GLYPH_MAX = 17   # 寬、高都小於這個（pt）才當成行內字，不當附圖
GLYPH_IMAGES: dict[str, str] = CLASS.get("glyph_images") or {}
LINE_IMAGE_MAX_H = 19    # 高度在這以下、寬 5–120pt 的圖片視為「一行字」大小：沒見過就發 warning
LINE_IMAGE_MAX_W = 120

# 字型 cmap 壞掉、PyMuPDF 只讀得到 U+FFFD 的字：以「字型:字形編號(gid)」對回原字；值 "" 表示不是字、略過不警告。
BROKEN_GLYPHS: dict[str, str] = CLASS.get("broken_glyphs") or {}
