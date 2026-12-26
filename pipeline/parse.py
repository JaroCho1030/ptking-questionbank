"""把考選部試題 PDF 解析成結構化 JSON，並合併答案。

用法：
    python -m pipeline.parse                 # 解析 index.json 裡 needs_parse 或還沒有 JSON 的科目
    python -m pipeline.parse --all           # 全部重新解析（會保留既有的 topic/tags 標記）
    python -m pipeline.parse --only 108-1/NEURO
    python -m pipeline.parse --dump data/raw/108-1/NEURO.Q.pdf   # 印出抽出的文字行，調 regex 用

輸出 data/json/{年}-{次}/{科目}.json，格式見 docs/PIPELINE.md「題庫 JSON」。

版面假設（105 年起的 PDF 皆符合）：
    N.題幹…            題號後面接半形句點，題幹可跨行
    A.選項 / B. / C. / D.   各自一行，可跨行
    題幹提到「如下圖」「下表」「圖中」等 → has_figure，用 PyMuPDF 把該題區域裁成 PNG
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import config as C
from .answers import build_answer_map, extract_text as extract_answer_text, identity_problems
from .paper_format import (OPTION_MARKS, Line, body_left, has_essay, in_number_column, is_mc_heading, is_paper_format,
                           skip_essay, split_essays, split_questions)
from .textnorm import (clean_text, count_circled, fix_broken_circled, fix_radicals,
                       has_broken_circled, has_cyrillic)

# pdfminer（pdfplumber 底層）遇到字型描述缺欄位會印「Could not get FontBBox…」等提醒，
# 不影響抽字結果，只留真正的錯誤。
logging.getLogger("pdfminer").setLevel(logging.ERROR)

_Q_START = re.compile(r"^\s*(\d{1,3})[\.．]\s*(.*)$")
_OPT_START = re.compile(r"^\s*([A-DＡ-Ｄ])[\.．]\s*(.*)$")
_PAGE_HDR = re.compile(r"(頁次[:：]|^代\s*號[:：]\s*\d{4,5}\s*$)")
_PAPER_CODE = re.compile(r"代\s*號[:：]\s*(\d{4})(?!\d)")   # 選擇題卷是 4 位；5 位是申論卷的代號
_SUBJECT_NAME = re.compile(r"科\s*目(?:名稱)?\s*[:：]\s*(\S+)")
_CLASS_NAME = re.compile(r"類\s*科(?:名稱)?\s*[:：]\s*(\S+)")
_EXAM_TIME = re.compile(r"考試時間\s*[:：]\s*(?:(\d+)\s*小\s*時)?\s*(?:(\d+)\s*分)?")
_FIGURE_HINTS = ("如下圖", "如圖", "下圖", "圖中", "附圖", "如右圖", "見圖", "依圖", "圖示", "此圖",
                 "如下表", "下表", "表中", "附表", "如右表", "見表", "影像判斷", "光影像", "光片", "示意圖")
_FW = {"Ａ": "A", "Ｂ": "B", "Ｃ": "C", "Ｄ": "D"}
_GROUP_FOLLOW = re.compile(r"^\s*承上")                                  # 「承上題，…」「承上題之…」
_GROUP_LEAD_N = re.compile(r"回答(?:以下|下列|下面)\s*([0-9０-９一二三四五六七八九])\s*題")  # 「請依下表回答以下3題」
_GROUP_RANGE = re.compile(r"第\s*(\d+)\s*題?\s*[至到]\s*第?\s*(\d+)\s*題")   # 「請依上文回答第11題至第13題」「第22至第24題」
_CIRCLED = re.compile(r"[\u2460-\u2473]")
_CIRCLED_SET = re.compile(r"^僅?[\u2460-\u2473、，,和與及\s]+$")   # 「①③」「僅①、②」這種組合選項；順序題（①→②→①）本來就會重複
_PRIVATE_USE = re.compile(r"[\ue000-\uf8ff]")
_CN_NUM = {**{c: i for i, c in enumerate("一二三四五六七八九", start=1)},
           **{c: i for i, c in enumerate("０１２３４５６７８９")}}
_BARE_OPT = re.compile(r"^\s*[A-DＡ-Ｄ][\.．]\s*$", re.M)  # 只有「A.」、文字跑到另一行
_LOOSE_Y_TOLERANCE = 5


# ---------------------------------------------------------------- 文字抽取

def _mupdf_pages(pdf_path: Path):
    try:
        import pymupdf
    except ImportError:  # 舊版只有 fitz 這個名字
        import fitz as pymupdf
    return list(pymupdf.open(str(pdf_path)))


def _broken_glyphs(mpage) -> list[tuple[str, tuple[float, float, float, float], float]]:
    """PyMuPDF 看得到、但 pdfplumber 會丟掉的壞圈號：回傳 (修正後的字, bbox, 字級)。"""
    out = []
    for block in mpage.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for c in span["chars"]:
                    if has_broken_circled(c["c"]):
                        out.append((fix_broken_circled(c["c"]), tuple(c["bbox"]), span["size"]))
    return out


def _fffd_glyphs(mpage, unknown: list[tuple[str, tuple]]):
    """字型 cmap 壞掉、只剩 U+FFFD 的字（pdfplumber 會丟掉）：依「字型:gid」查 config.BROKEN_GLYPHS 補回。

    回傳 [(字, bbox, 字級)]；查不到的（排除寬度為 0 的）以 (key, bbox) 記進 unknown 讓上層發 warning。
    """
    out = []
    for span in mpage.get_texttrace():
        font = span["font"]
        for uni, gid, _origin, bbox in span["chars"]:
            if uni != 0xFFFD:
                continue
            key = f"{font}:{gid}"
            text = C.BROKEN_GLYPHS.get(key)
            if text is None:
                if bbox[2] - bbox[0] > 1:
                    unknown.append((key, tuple(bbox)))
                continue
            if text:
                out.append((text, tuple(bbox), span["size"]))
    return out


def is_inline_glyph(bbox) -> bool:
    x0, y0, x1, y1 = bbox
    return x1 - x0 < C.INLINE_GLYPH_MAX and 5 < y1 - y0 < C.INLINE_GLYPH_MAX


def is_line_image(bbox) -> bool:
    """一行字高度的小圖（行內公式，例：V̇E/V̇CO₂）。沒見過的要發 warning，否則字會默默消失。"""
    x0, y0, x1, y1 = bbox
    return 5 < x1 - x0 < C.LINE_IMAGE_MAX_W and 5 < y1 - y0 < C.LINE_IMAGE_MAX_H


def is_invisible(drawing: dict) -> bool:
    """沒有框線的純白色塊（PyMuPDF get_drawings 的一筆）：畫面上看不見。"""
    return drawing.get("color") is None and drawing.get("fill") == (1.0, 1.0, 1.0)


def _inside(box, outer, pad: float = 1.0) -> bool:
    return (box[0] >= outer[0] - pad and box[1] >= outer[1] - pad
            and box[2] <= outer[2] + pad and box[3] <= outer[3] + pad)


def _image_glyphs(mpage, page_chars: list[dict], unknown: list[str]):
    """行內圖片字 → (字, bbox, 字級)。bbox 的上下緣對齊同一行的文字，排版時才會落在同一行。"""
    out = []
    for info in mpage.get_image_info(hashes=True):
        bbox = tuple(info["bbox"])
        digest = info["digest"].hex()
        text = C.GLYPH_IMAGES.get(digest)
        if text is None:
            if is_inline_glyph(bbox) or is_line_image(bbox):
                unknown.append(digest)
            continue
        cy, cx = (bbox[1] + bbox[3]) / 2, (bbox[0] + bbox[2]) / 2
        near = [c for c in page_chars if abs((c["top"] + c["bottom"]) / 2 - cy) < 6]
        if near:
            ref = min(near, key=lambda c: abs((c["x0"] + c["x1"]) / 2 - cx))
            bbox = (bbox[0], ref["top"], bbox[2], ref["bottom"])
            size = ref["size"]
        else:
            size = bbox[3] - bbox[1]
        out.append((text, bbox, size))
    return out


_SUB = dict(zip("0123456789+-=()aehijklmnoprstuvx",
               "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"))
_SUP = dict(zip("0123456789+-=()abcdefghijklmnoprstuvwxyzABDEGHIJKLMNOPRTUVW",
               "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻᴬᴮᴰᴱᴳᴴᴵᴶᴷᴸᴹᴺᴼᴾᴿᵀᵁⱽᵂ"))
_SUB.update({"−": "₋", "–": "₋"})
_SUP.update({"−": "⁻", "–": "⁻"})


def _is_cjk(ch: str) -> bool:
    return ord(ch[:1] or " ") >= 0x2E80


def normalize_scripts(chars: list[dict]) -> list[dict]:
    """把上下標換成 Unicode 上下標，位置拉回大字那一行（純函式，測試用）。

    判定（都要成立，避免把「A.」後面字級較小的選項文字當成上標）：
    - 一段連續、同字級、同高度的小字（≤ 左邊字的 87%），裡面沒有中文/全形字，最多 8 個字；
    - 緊貼在左邊的字比較大，而且小字的底往下（下標）或頂往上（上標）偏超過字高 25%；
      左邊是上一段上下標時（HCO₃⁻ 的 ⁻），以那一段的基準字比。
    整段都有對應的 Unicode 才轉換（VO₂max → VO₂ₘₐₓ）；有一個字沒有（下標 b、%、~）
    就整段保持原字、只拉回同一行（FEF25~75%），避免半套轉換。
    """
    import bisect
    if not chars:
        return chars
    by_top = sorted(chars, key=lambda c: c["top"])
    tops = [c["top"] for c in by_top]

    def near(c):
        lo = bisect.bisect_left(tops, c["top"] - 3 * c["size"])
        hi = bisect.bisect_right(tops, c["bottom"] + c["size"])
        return [r for r in by_top[lo:hi] if r is not c]

    def overlaps(a, b):
        return a["top"] < b["bottom"] and a["bottom"] > b["top"]

    base_of: dict[int, dict] = {}   # 上下標字 → 基準字
    replaced: dict[int, dict] = {}
    done: set[int] = set()
    for c in sorted(chars, key=lambda c: c["x0"]):
        if id(c) in done or not c["text"].strip() or _is_cjk(c["text"]):
            continue
        cand = near(c)
        left = [r for r in cand if r["text"].strip() and c["x0"] - 0.3 * c["size"] <= r["x1"] <= c["x0"] + 1
                and r["x0"] < c["x0"] and overlaps(base_of.get(id(r), r), c)]
        if not left:
            continue
        L = max(left, key=lambda r: r["x1"])
        base = base_of.get(id(L), L)
        if base["size"] < c["size"] / 0.87:
            continue
        h = c["bottom"] - c["top"]
        bh = base["bottom"] - base["top"]
        tiny = c["size"] <= 0.7 * base["size"]  # 半大小的下標（111-2 BASIC「PCO₂」：5.5pt 對 11pt，底線沒低於基準字）
        if c["bottom"] - base["bottom"] > 0.25 * h or (tiny and c["top"] - base["top"] > 0.3 * bh):
            kind = "sub"
        elif base["top"] - c["top"] > 0.25 * h or (tiny and base["bottom"] - c["bottom"] > 0.3 * bh):
            kind = "sup"
        else:
            continue
        run, cur = [c], c
        while len(run) <= 8:
            nxt = [r for r in cand if r is not cur and cur["x1"] - 1 <= r["x0"] <= cur["x1"] + 0.5 * c["size"]
                   and abs(r["top"] - c["top"]) < 0.5 and abs(r["size"] - c["size"]) < 0.3 and r["text"].strip()]
            if not nxt:
                break
            cur = min(nxt, key=lambda r: r["x0"])
            run.append(cur)
        done.update(id(r) for r in run)
        if len(run) > 8 or any(_is_cjk(r["text"]) for r in run):
            continue
        table = _SUB if kind == "sub" else _SUP
        convert = all(r["text"] in table for r in run)
        for r in run:
            d = dict(r)
            if convert:
                d["text"] = table[r["text"]]
            d.update(top=base["top"], bottom=base["bottom"], doctop=base["doctop"], size=base["size"])
            replaced[id(r)] = d
            base_of[id(r)] = base
    return [replaced.get(id(c), c) for c in chars]


def glyphs_to_chars(glyphs, template: dict) -> list[dict]:
    """把補回的字做成 pdfplumber 的 char dict（複製同頁一個字當樣板，只改文字與位置）。"""
    chars = []
    for text, (x0, y0, x1, y1), size in glyphs:
        d = dict(template)
        d.update(text=text, x0=x0, x1=x1, top=y0, bottom=y1, width=x1 - x0, height=y1 - y0, size=size,
                 doctop=template["doctop"] - template["top"] + y0)
        chars.append(d)
    return chars


def circled_warnings(final_texts: list[str], mupdf_texts: list[str]) -> list[str]:
    """逐頁比對圈號數量（純函式）。不一致代表某個抽取器漏字，寧可發 warning 也不要默默少字。"""
    warnings = []
    if len(final_texts) != len(mupdf_texts):
        warnings.append(f"兩個抽取器頁數不同（pdfplumber {len(final_texts)}、PyMuPDF {len(mupdf_texts)}）")
    for i, (a, b) in enumerate(zip(final_texts, mupdf_texts), start=1):
        b = fix_broken_circled(b)
        if count_circled(a) != count_circled(b):
            warnings.append(f"第 {i} 頁圈號數量不一致（pdfplumber {count_circled(a)}、PyMuPDF {count_circled(b)}），可能有字被吃掉")
        if has_cyrillic(a):
            warnings.append(f"第 {i} 頁有西里爾字母，可能是新的字型對應錯誤")
    return warnings


PAPER_WORD_GAP = 1.5   # 紙筆格式的英文單字間只留約 2pt、沒有空白字元；pdfplumber 預設 3pt 才算空白，會黏成「SAnode」

# MingLiU、PMingLiU 的 ①–⑩ 字形編號固定從這裡起算（2026-12 掃 506 卷，字碼表正常的卷都是這組編號）
_CIRCLED_GLYPH_BASE = 33627


def fix_circled_by_glyph(chars: list[dict], trace: list[dict]) -> list[dict]:
    """字碼表（ToUnicode）把 ③④ 標成 ①② 的 PDF（106-1、107-1 有幾份）：依字形編號換回正確的圈號。

    兩個抽取器都讀同一張錯的字碼表，數量也對，比對不出來；只有字形編號是對的。
    chars 是 pdfplumber 的字元，trace 是同一頁 PyMuPDF 的 get_texttrace()（有字形編號與位置）。
    """
    base = lambda font: font.split("+")[-1]   # noqa: E731  去掉子集前綴「ABCDEF+」
    fixes = []
    for span in trace:
        if base(span["font"]) not in ("MingLiU", "PMingLiU"):
            continue
        for uni, gid, _origin, bbox in span["chars"]:
            i = gid - _CIRCLED_GLYPH_BASE
            if 0 <= i < 10 and uni != 0x2460 + i:
                fixes.append(((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2, base(span["font"]), chr(0x2460 + i)))
    if not fixes:
        return chars
    out = []
    for c in chars:
        if count_circled(c["text"]):
            x, y = (c["x0"] + c["x1"]) / 2, (c["top"] + c["bottom"]) / 2
            hit = next((good for fx, fy, font, good in fixes
                        if font == base(c["fontname"]) and abs(fx - x) < 2 and abs(fy - y) < 4), None)
            if hit:
                c = {**c, "text": hit}
        out.append(c)
    return out


def _split_latin(word: dict, gap: float) -> str:
    """pdfplumber 當成一個字的一段：英數字之間空隙 > gap 的地方補空白。

    中文與英數之間的細縫是排版，不補；數字中間（80、1.5、2,000）、標點與上下標前面也不補。
    """
    from pdfplumber.utils.text import LIGATURES
    latin = lambda ch: ch.isprintable() and ord(ch) < 0x2100 and ch != "\u2044"   # noqa: E731  含 ₂⁺ 與希臘字母，不含分數線
    out, prev, changed = [], None, False
    for c in word["chars"]:
        ch = c["text"]
        if (prev and c["x0"] - prev["x1"] > gap and latin(prev["text"][-1:] or "\n") and latin(ch[:1] or "\n")
                and not 0x2070 <= ord(ch[0]) <= 0x209F and ch[0] not in ".,;:)²³¹"
                and not (ch[0].isascii() and ch[0].isdigit() and (prev["text"][-1] in ".," or (
                    prev["text"][-1].isascii() and prev["text"][-1].isdigit())))):
            out.append(" ")
            changed = True
        out.append(LIGATURES.get(ch, ch))
        prev = c
    return "".join(out) if changed else word["text"]


def chars_to_lines(chars: list[dict], y_tolerance: float, word_gap: float | None = None) -> list[Line]:
    """字元排成文字行並記下每行的 x0。排法和 pdfplumber.utils.extract_text 相同（文字內容必須一致），
    只是它不回傳位置，所以自己排；紙筆格式要靠 x0 分辨題號欄與內文。
    word_gap：英數字之間的空隙超過這個就補空白（紙筆格式用 PAPER_WORD_GAP）。"""
    from operator import itemgetter

    from pdfplumber.utils import cluster_objects
    from pdfplumber.utils.text import WordExtractor
    words = WordExtractor(y_tolerance=y_tolerance).extract_words(chars, return_chars=word_gap is not None)
    if word_gap is not None:
        for w in words:
            w["text"] = _split_latin(w, word_gap)
    out: list[Line] = []
    for row in cluster_objects(words, itemgetter("top"), y_tolerance):
        x0, top = min(w["x0"] for w in row), min(w["top"] for w in row)
        out.extend(Line(s, x0, top) for s in " ".join(w["text"] for w in row).splitlines())
    return out


def extract_pages(pdf_path: Path, warnings: list[str] | None = None) -> list[list[Line]]:
    """每頁一個 list，list 裡是去掉頁首頁尾的文字行（帶 x0）。抽取時的警告會附加到 warnings。

    以 pdfplumber 為主，另外兩個補強：
    - dedupe_chars()：部分 PDF 用「疊印」做粗體，同一個字畫好幾次，不去重會變成「殘殘留留」。
    - 圈號字型壞掉的 PDF（例：113-1 NEURO），pdfplumber 會把 ①② 整個丟掉；
      從 PyMuPDF 取回這些字的位置，塞回 pdfplumber 的字元清單再排版。
    - 上下標（H₂O、FEV₁、Ca²⁺）：normalize_scripts() 換成 Unicode 上下標並拉回同一行，
      否則下標會被排到下一行（「cmH O\n2」）。
    """
    import pdfplumber

    mpages = _mupdf_pages(pdf_path)
    page_lines: list[list[Line]] = []
    recovered = 0
    unknown_glyphs: list[str] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        paper = any(c["text"] in OPTION_MARKS for page in pdf.pages for c in page.chars)
        word_gap = PAPER_WORD_GAP if paper else None
        for i, page in enumerate(pdf.pages):
            # 字級比對用浮點數，疊印的同一個字字級可能差 1e-14 → 只比字型（105-2 BASIC「（（gomphoses））」）
            page = page.dedupe_chars(extra_attrs=("fontname",))
            glyphs = _broken_glyphs(mpages[i]) if i < len(mpages) else []
            if i < len(mpages):
                fffd_unknown: list[tuple[str, tuple]] = []
                # 壞圈號（113-1 NEURO）在 texttrace 也是 U+FFFD，已由 _broken_glyphs 補回，不算未知
                circled = [((b[0] + b[2]) / 2, (b[1] + b[3]) / 2) for _t, b, _s in glyphs]
                glyphs += _fffd_glyphs(mpages[i], fffd_unknown)
                unknown_glyphs.extend(
                    f"{key}（第 {i + 1} 頁）" for key, b in fffd_unknown
                    if not any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for cx, cy in circled))
            if i < len(mpages) and page.chars:
                glyphs += _image_glyphs(mpages[i], page.chars, unknown_glyphs)
            chars = list(page.chars)
            if i < len(mpages) and any(count_circled(c["text"]) for c in chars):
                chars = fix_circled_by_glyph(chars, mpages[i].get_texttrace())
            if glyphs and chars:
                recovered += len(glyphs)
                chars += glyphs_to_chars(glyphs, chars[0])
            chars = normalize_scripts(chars)
            lines = chars_to_lines(chars, 3, word_gap)
            text = "\n".join(lines)
            # 行內有圖片字（例：105-2 BASIC 第 72 題的「拇」）時，選項代號會比文字低一點，
            # 預設 y_tolerance=3 會把「A.」和文字拆成兩行，選項整個錯位。只有這種頁面才放寬重抽。
            if _BARE_OPT.search(text):
                loose_lines = chars_to_lines(chars, _LOOSE_Y_TOLERANCE, word_gap)
                loose = "\n".join(loose_lines)
                if len(_BARE_OPT.findall(loose)) < len(_BARE_OPT.findall(text)):
                    print(f"  [info] {pdf_path.name} 第 {i + 1} 頁：選項代號與文字分行，放寬 y_tolerance 重抽", file=sys.stderr)
                    lines = loose_lines
            page_lines.append([Line(fix_radicals(ln), ln.x0, ln.top) for ln in lines])
    if recovered:
        print(f"  [info] {pdf_path.name}：補回 {recovered} 個圈號／圖片字", file=sys.stderr)
    if warnings is not None:
        for d in sorted(set(unknown_glyphs)):
            warnings.append(f"沒見過的圖片字／壞字形 {d}（字會不見），確認後加進 config.GLYPH_IMAGES 或 BROKEN_GLYPHS")
        warnings.extend(circled_warnings(["\n".join(lines) for lines in page_lines], [m.get_text() for m in mpages]))

    pages: list[list[Line]] = []
    for lines in page_lines:
        lines = [Line(ln.rstrip(), ln.x0, ln.top) for ln in lines]
        pages.append([ln for ln in lines if ln.strip() and not _PAGE_HDR.search(ln)])
    return pages


# ---------------------------------------------------------------- 結構化（純函式）

# 原卷有意分行的題：{題目 ID: {欄位: (下一行開頭的字串, …)}}；那幾處的換行保留，其他折行照常接回（textnorm.join_wraps）。
# 只收「接回去會讓清單或問句黏成一團」的題；新增前先確認原卷（python -m pipeline.parse --dump <Q.pdf>）。
KEEP_BREAKS: dict[str, dict[str, tuple[str, ...]]] = {
    "115-2-INTRO-050": {"stem": ("①", "②", "③", "根據上述指標")},   # 三個財務指標各一行、問句另起一行
    "114-1-BASIC-078": {"stem": ("①屈服點",)},                      # 提示句與清單之間
    "115-2-BASIC-034": {"stem": ("Phase Ⅰ",)},                      # 冒號後列四個階段
}


def exam_minutes(header_text: str) -> int | None:
    """表頭「考試時間：1 小時」「1 小時 30 分」「90 分鐘」→ 分鐘數；找不到回 None。"""
    m = _EXAM_TIME.search(header_text)
    if not m or not (m.group(1) or m.group(2)):
        return None
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def parse_pages(pages: list[list[str]], paper_questions: int | None = None) -> tuple[dict, list[dict], list[str]]:
    """paper_questions：這卷應有的題數（class.yaml 的 paper 規則）；省略用預設每卷題數。"""
    paper_questions = paper_questions or C.QUESTIONS_PER_PAPER
    paper = is_paper_format(pages)
    essays, essay_end = split_essays(pages)
    before, pages, warnings = skip_essay(pages)
    body_x = body_left(pages) if paper else None
    if paper:
        header_lines, questions, w = _paper_questions(pages)
        warnings += w
    else:
        header_lines, questions = _computer_questions(pages)
        for q in questions:
            if "情況題" in q["options"]["D"] or _GROUP_RANGE.search(q["options"]["D"]):
                warnings.append(f"第 {q['number']} 題的選項 D 裡有共用題幹的文字（看原卷確認）")

    header_text = "\n".join([*before, *header_lines])
    codes = _PAPER_CODE.findall(header_text)
    header = {
        "format": "paper" if paper else "computer",
        "body_x": body_x,                          # 紙筆格式的內文左緣，裁圖時找題號用
        "paper_code": codes[-1] if codes else None,
        "subject_name": (_SUBJECT_NAME.search(header_text) or [None, None])[1],
        "class_name": (_CLASS_NAME.search(header_text) or [None, None])[1],
        "minutes": exam_minutes(header_text),
        "essays": None if essays is None else [_new_essay(e) for e in essays],     # None＝沒有申論題的卷
        "essay_end": None if essay_end is None else (essay_end[0] - 1, essay_end[1]),
    }
    for e in header["essays"] or []:
        if unknown := _unknown_chars(e["stem"]):
            warnings.append(f"申論第 {e['number']} 題有沒見過的私用區字元 {unknown}，看原卷確認後加進 textnorm._PUA_FIXES")
    for q in questions:
        missing = [k for k in C.OPTION_LETTERS if not q["options"].get(k)]
        if missing:
            q["review_flags"].append(f"缺選項 {''.join(missing)}")
        if has_figure_hint(q["stem"]):
            q["has_figure"] = True
        if unknown := _unknown_chars(q["stem"] + "".join(q["options"].values())):
            warnings.append(f"第 {q['number']} 題有沒見過的私用區字元 {unknown}，看原卷確認後加進 textnorm._PUA_FIXES")
        last = _declared_last(q)
        if last and not _range_ok(q["number"], last, questions):
            warnings.append(f"第 {q['number']} 題寫的題組範圍（到第 {last} 題）超出題數或和別組重疊，沒有分組（看原卷確認）")
        filled = [v for v in q["options"].values() if v]
        if len(set(filled)) < len(filled) or any(_CIRCLED_SET.match(v) and len(set(c := _CIRCLED.findall(v))) < len(c) for v in filled):
            warnings.append(f"第 {q['number']} 題有相同的選項或同一選項裡圈號重複，可能是字碼表錯（看原卷確認）")
    if len(questions) != paper_questions:
        warnings.append(f"只解析到 {len(questions)} 題（預期 {paper_questions}）")
    return header, questions, warnings


def _unknown_chars(text: str) -> str:
    return "、".join(f"U+{ord(c):04X}" for c in sorted(set(_PRIVATE_USE.findall(text))))


def _new_essay(e: dict) -> dict:
    """split_essays 的一題 → 清理過文字、可以交給 crop_figures 的申論題。"""
    stem = "\n".join(re.sub(r"^(（[一二三四五六七八九十]）)\s+", r"\1", clean_text(p)) for p in e["paragraphs"])
    return {"number": e["number"], "stem": stem, "points": e["points"], "page": e["page"],
            "start": (e["page"] - 1, e["top"]),
            "has_figure": has_figure_hint(stem), "figure": None, "figure_kind": None, "review_flags": []}


def _finish_question(q: dict) -> dict:
    """留下原始文字（assemble 對 KEEP_BREAKS 的題從這裡重做），再清理題幹與選項。"""
    q["raw"] = {"stem": q["stem"], **q["options"]}
    q["stem"] = clean_text(q["stem"])
    for k in C.OPTION_LETTERS:
        q["options"][k] = clean_text(q["options"].get(k, ""))
    return q


def _paper_questions(pages: list[list[Line]]) -> tuple[list[str], list[dict], list[str]]:
    """紙筆格式：回傳 (表頭行, questions, warnings)。共用題幹接在該組第一題的題幹前面。"""
    header_lines: list[str] = []
    for line in (line for lines in pages for line in lines):
        if is_paper_format([[line]]):
            break
        header_lines.append(line)
    found, warnings = split_questions(pages)
    questions = []
    for f in found:
        q = _finish_question({**_new_question(f["number"], f["stem"], f["page"]), "top": f["top"], "options": f["options"]})
        if f["intro"]:
            intro = clean_text(f["intro"])
            q["intro_page"], q["intro_top"] = f["intro_page"], f["intro_top"]
            q["raw"]["stem"] = f["intro"] + "\n" + f["stem"]
            q["stem"] = intro + "\n" + q["stem"]
            m = _GROUP_RANGE.search(intro)
            if not m or int(m[1]) != f["number"] or int(m[2]) <= f["number"]:
                warnings.append(f"第 {f['number']} 題前面有共用題幹，但沒寫範圍或範圍不從本題開始：{intro[:20]}")
        questions.append(q)
    return header_lines, questions, warnings


def _computer_questions(pages: list[list[str]]) -> tuple[list[str], list[dict]]:
    """電腦格式：回傳 (表頭行, questions)。"""
    header_lines: list[str] = []
    questions: list[dict] = []
    cur: dict | None = None
    cur_field: str | None = None  # "stem" 或 "A".."D"
    expected = 1
    started = False

    def flush():
        nonlocal cur
        if cur:
            questions.append(_finish_question(cur))
        cur = None

    for pno, lines in enumerate(pages, start=1):
        for line in lines:
            qm = _Q_START.match(line)
            # 「22.75歲…」是題號 22；「2.5公分」是續行。數字後面接數字時，只有在上一題四個選項都齊了才當新題。
            if qm and int(qm.group(1)) == expected and (
                not qm.group(2)[:1].isdigit() or cur is None or _next_option_letter(cur) is None
            ):
                flush()
                cur = _new_question(expected, qm.group(2), pno)
                cur_field = "stem"
                expected += 1
                started = True
                continue
            if not started:
                header_lines.append(line)
                continue
            om = _OPT_START.match(line)
            if om and cur is not None:
                letter = _FW.get(om.group(1), om.group(1))
                want = _next_option_letter(cur)
                if letter == want:
                    cur["options"][letter] = om.group(2)
                    cur_field = letter
                    continue
                # 不是預期的字母（例如題幹裡的「A.」），當成續行
            if cur is None:
                continue
            if cur_field == "stem":
                cur["stem"] += "\n" + line
            else:
                cur["options"][cur_field] += "\n" + line
    flush()
    return header_lines, questions


def _declared_last(q: dict) -> int | None:
    """題幹宣告從本題開始的題組，回傳末題題號：「回答以下 N 題」或「第（本題）題至第 M 題」。"""
    if m := _GROUP_LEAD_N.search(q["stem"]):
        return q["number"] + int(_CN_NUM.get(m[1], m[1])) - 1
    m = _GROUP_RANGE.search(q["stem"])
    return int(m[2]) if m and int(m[1]) == q["number"] else None


def _range_ok(first: int, last: int, questions: list[dict]) -> bool:
    """宣告的範圍可信：末題存在，範圍裡沒有另一組的開頭。"""
    inside = [q for q in questions if first <= q["number"] <= last]
    return any(q["number"] == last for q in inside) and not any(
        _declared_last(q) for q in inside if q["number"] != first)


def assign_groups(questions: list[dict]) -> None:
    """標出題組（純函式，測試用）：同一組的題目要一起出，後面的題目離開前題就看不懂。

    - 「承上…」開頭 → 跟上一題同組（可連續好幾題，例 110-2 NEURO 78–80）。
    - 「…回答以下 N 題」→ 本題起連續 N 題同組（例 108-2 INTRO 78–80，後兩題沒寫承上題）。
    - 「…第 N 題至第 M 題」且 N 就是本題 → 本題到第 M 題同組（紙筆格式的共用題幹）。
    每題加上 group_lead（組內第一題題號，非題組為 None）與 group_pos（1 起算）。
    """
    for q in questions:
        q["group_lead"], q["group_pos"] = None, None
    by_number = {q["number"]: q for q in questions}

    def join(lead: dict, q: dict) -> None:
        if lead["group_lead"] is None:
            lead["group_lead"], lead["group_pos"] = lead["number"], 1
        lead_q = by_number[lead["group_lead"]]
        size = sum(1 for x in questions if x["group_lead"] == lead_q["number"])
        q["group_lead"], q["group_pos"] = lead_q["number"], size + 1

    for i, q in enumerate(questions):
        last = _declared_last(q)
        if last and _range_ok(q["number"], last, questions):
            for follower in questions[i + 1:]:
                if follower["number"] <= last and follower["group_lead"] is None:
                    join(q, follower)
        if i > 0 and q["group_lead"] is None and _GROUP_FOLLOW.match(q["stem"]):
            join(questions[i - 1], q)


def has_figure_hint(stem: str) -> bool:
    """題幹有沒有提到圖表。「量表中」「森林圖」這類詞不算。"""
    s = stem.replace("量表", "")
    return any(h in s for h in _FIGURE_HINTS)


def _new_question(number: int, first_line: str, page: int) -> dict:
    return {
        "number": number, "stem": first_line, "options": {}, "page": page,
        "has_figure": False, "figure": None, "review_flags": [],
    }


def _next_option_letter(q: dict) -> str | None:
    for k in C.OPTION_LETTERS:
        if k not in q["options"]:
            return k
    return None


# ---------------------------------------------------------------- 附圖裁切

def figure_boxes(boxes: list[tuple[float, float, float, float]], region: tuple[float, float, float, float],
                 page_area: float) -> list[tuple[float, float, float, float]]:
    """從頁面上所有圖形/圖片框，挑出屬於這一題的（純函式，測試用）。

    - 太小的（線條、雜點）不算：寬 > 20 且高 > 10。
    - 跟頁面差不多大的（例如外框）不算：面積 < 頁面 60%。
    - 至少 60% 面積落在這題的範圍內才算 —— 只「碰到」不夠，否則整頁外框會讓每題都被裁成整頁。
    """
    rx0, ry0, rx1, ry1 = region
    out = []
    for x0, y0, x1, y1 in boxes:
        w, h = x1 - x0, y1 - y0
        if w <= 20 or h <= 10 or w * h >= 0.6 * page_area:
            continue
        ix = max(0.0, min(x1, rx1) - max(x0, rx0))
        iy = max(0.0, min(y1, ry1) - max(y0, ry0))
        if ix * iy >= 0.6 * w * h:
            out.append((x0, y0, x1, y1))
    return out


def merge_strips(boxes: list[tuple[float, float, float, float]], gap: float = 1.0
                 ) -> list[tuple[float, float, float, float]]:
    """把相鄰（上下左右相距 ≤ gap）的圖片框合併成一個（純函式，測試用）。

    部分早期 PDF（例：105-1、106-1 TECH 第 1 頁）把一張圖切成上百條 1pt 高的圖片條，
    單條會被 figure_boxes 當雜點濾掉，整張圖就消失了。
    """
    merged: list[list[float]] = []
    for b in sorted(boxes, key=lambda b: (b[1], b[0])):
        cur = list(b)
        changed = True
        while changed:
            changed = False
            for m in merged:
                if (cur[0] <= m[2] + gap and m[0] <= cur[2] + gap
                        and cur[1] <= m[3] + gap and m[1] <= cur[3] + gap):
                    cur = [min(cur[0], m[0]), min(cur[1], m[1]), max(cur[2], m[2]), max(cur[3], m[3])]
                    merged.remove(m)
                    changed = True
                    break
        merged.append(cur)
    return [tuple(m) for m in merged]


def ruled_tables(rects: list[tuple[float, float, float, float]], min_width: float = 80.0
                 ) -> list[tuple[float, float, float, float]]:
    """只有格線的表格：從細橫線找出表格範圍（純函式，測試用）。

    紙筆格式的表格是一段一段的細線（三線表連直線都沒有），每條都會被 figure_boxes 當雜點濾掉。
    同高度相接的線段先接成一條；左右緣都對齊（差 ≤ 4pt）、長度 ≥ min_width 的橫線有兩條以上才算表格，
    只有兩條時還要有直的框線（題幹裡兩行底線也可能剛好對齊）。只傳同一題範圍內的線，否則會把兩題的表格連成一張。
    """
    sides = [r for r in rects if r[2] - r[0] <= 2.5 and r[3] - r[1] > 10]
    rules: list[list[float]] = []
    for x0, y0, x1, y1 in sorted((r for r in rects if r[3] - r[1] <= 2.5), key=lambda r: (round(r[1]), r[0])):
        last = rules[-1] if rules else None
        if last and abs(y0 - last[1]) <= 1 and x0 <= last[2] + 2:
            last[2], last[3] = max(last[2], x1), max(last[3], y1)
        else:
            rules.append([x0, y0, x1, y1])
    tables: list[list[float]] = []
    for x0, y0, x1, y1 in rules:
        if x1 - x0 < min_width:
            continue
        t = next((t for t in tables if abs(t[0] - x0) <= 4 and abs(t[2] - x1) <= 4), None)
        if t:
            t[1], t[3], t[4] = min(t[1], y0), max(t[3], y1), t[4] + 1
        else:
            tables.append([x0, y0, x1, y1, 1])
    bordered = lambda t: any(t[0] - 4 <= s[0] <= t[2] + 4 and s[1] < t[3] and s[3] > t[1] for s in sides)   # noqa: E731
    return [tuple(t[:4]) for t in tables if t[3] - t[1] > 10 and (t[4] > 2 or bordered(t))]


def trim_clip(fig: tuple[float, float, float, float], clip: tuple[float, float, float, float],
              lines: list[tuple[float, float, float, float]], gap: float = 1.0, tol: float = 3.0
              ) -> tuple[float, float, float, float]:
    """把裁切框的上下留白收回，不讓留白裁進圖外的文字行（純函式，測試用）。

    fig 是圖形本身的範圍，clip 是外擴留白後的框。完全在圖下方（或上方）、但碰到留白的文字行
    ——通常是選項 A 或題幹最後一行——會把 clip 的下緣（上緣）收到那行之外 gap 處。
    圖片框本身可能壓到文字行幾點（例：106-2-CARDPED-019 心電圖下緣壓進選項 A 1.8pt），
    所以重疊不超過 tol 的行也算在圖外，最多收進圖 tol。
    跟圖垂直範圍重疊更多的字（圖旁標籤、選項是照片時的 A/B 代號）不動。
    """
    _, fy0, _, fy1 = fig
    cx0, cy0, cx1, cy1 = clip
    for x0, y0, x1, y1 in lines:
        if x1 <= cx0 or x0 >= cx1 or y1 <= cy0 or y0 >= cy1:
            continue  # 沒碰到裁切框
        if y0 >= fy1 - tol:
            cy1 = min(cy1, max(fy1 - tol, y0 - gap))
        elif y1 <= fy0 + tol:
            cy0 = max(cy0, min(fy0 + tol, y1 + gap))
    return (cx0, cy0, cx1, cy1)


_OPTION_LABEL = re.compile(r"^\s*(?:[A-DＡ-Ｄ][\.．]|[\ue18c-\ue18f])")
_BARE_LABEL = re.compile(r"^\s*(?:[A-DＡ-Ｄ][\.．]\s*|(?:[\ue18c-\ue18f]\s*)+)$")
_QUESTION_NO = re.compile(r"^\s*\d{1,2}[\.．](?!\d)")
_PAPER_QUESTION_NO = re.compile(r"^\s*\d{1,3}(?!\d)")


def _is_question_no(text: str, x0: float, body_x: float | None) -> bool:
    """這行是不是題號行。紙筆格式的題號沒有句點，圖表的座標刻度也是單獨的數字，所以只認印在題號欄的。"""
    if body_x is None:
        return bool(_QUESTION_NO.match(text))
    return in_number_column(x0, body_x) and bool(_PAPER_QUESTION_NO.match(text))


def include_option_labels(fig: tuple[float, float, float, float], clip: tuple[float, float, float, float],
                          lines: list[tuple[tuple[float, float, float, float], str]], reach: float = 24.0,
                          gap: float = 1.0, y_limits: tuple[float, float] | None = None,
                          body_x: float | None = None
                          ) -> tuple[float, float, float, float]:
    """選項是圖片時，選項代號「A.」要整個框進來（純函式，測試用）。

    2026-10-19 人工抽查：9 題的「A.」左半被切掉（留白 8pt 只框到右半），114-2-ORTHO-028 的「B.」
    印在頁底、圖在下一頁，被 trim_clip 當成圖下方的選項文字收掉。
    - 圖旁：以選項代號開頭、垂直方向一半以上落在圖範圍內、離裁切框 ≤ reach → 左右放寬。
    - 圖上下：只有代號沒有文字的行（「B.」）、離裁切框 ≤ reach → 上下放寬。
      有文字的選項行（「A.雙側對稱性…」）是題目選項，仍由 trim_clip 排除；
      但圖範圍「中間」夾著選項行時（115-2-ORTHO-033：每個選項是「A.文字」接一張圖），
      選項和圖交錯排，圖上下緣的選項行也要框進來，否則 A、C 的代號會不見。
    - 上下放寬不越過這題的範圍（y_limits：本題題號到下一題題號）與圖上下別題的題號行。
      2026-11-03 實測：107-2-TECH-076 第 13 頁交錯模式把第 77、78 題的選項一行接一行框進來。
    """
    fx0, fy0, fx1, fy1 = fig
    cx0, cy0, cx1, cy1 = clip
    lo, hi = y_limits if y_limits else (float("-inf"), float("inf"))
    for (x0, y0, x1, y1), text in lines:
        if _is_question_no(text, x0, body_x):
            if y0 >= fy1:
                hi = min(hi, y0)
            elif y1 <= fy0:
                lo = max(lo, y1)
    interleaved = any(_OPTION_LABEL.match(t) and y0 > fy0 and y1 < fy1 and x1 > cx0 and x0 < cx1
                      and not (min(y1, fy1) - max(y0, fy0) >= 0.5 * (y1 - y0) and (x1 <= fx0 or x0 >= fx1))
                      for (x0, y0, x1, y1), t in lines)
    for (x0, y0, x1, y1), text in lines:
        if not _OPTION_LABEL.match(text):
            continue
        beside = min(y1, fy1) - max(y0, fy0) >= 0.5 * (y1 - y0)
        if beside:
            if x0 < cx0 and x1 > cx0 - reach:
                cx0 = min(cx0, x0 - gap)
            if x1 > cx1 and x0 < cx1 + reach:
                cx1 = max(cx1, x1 + gap)
        elif ((interleaved or _BARE_LABEL.match(text)) and x1 > cx0 - reach and x0 < cx1 + reach
              and y0 >= lo and y1 <= hi):
            if y0 >= fy1 and y0 < cy1 + reach:
                cy1 = max(cy1, y1 + gap)
                cx0 = min(cx0, x0 - gap)
            elif y1 <= fy0 and y1 > cy0 - reach:
                cy0 = min(cy0, y0 - gap)
                cx0 = min(cx0, x0 - gap)
    return (cx0, cy0, cx1, cy1)


def crop_figures(pdf_path: Path, questions: list[dict], out_dir: Path, id_for,
                 body_x: float | None = None, end_at: tuple[int, float | None] | None = None) -> None:
    """找出每題範圍內的圖形/圖片並裁成 WebP。

    題目範圍 = 從本題題號到下一題題號，可以跨頁（圖常被排到下一頁頂端，或選項是照片、分在兩頁）。
    has_figure 以「範圍內真的有圖形物件」為準（表格、照片、線圖），題幹提到「如下圖」只是輔助：
    - 有圖形 → 裁圖；分在多頁就上下拼成一張。
    - 有提示字但找不到圖形 → 不裁圖、標記人工確認。
    有共用題幹的題從共用題幹開始算（圖表常印在那裡），不算進上一題。body_x：紙筆格式的內文左緣。
    申論題自己帶位置 start＝(頁碼 0 起算, y)；end_at 是最後一題的結尾（選擇題段的標題），省略就到卷尾。
    重新裁切時會刪掉不再需要的舊圖檔。
    """
    try:
        import pymupdf as fitz
    except ImportError:  # 舊版只有 fitz 這個名字
        import fitz
    doc = fitz.open(str(pdf_path))
    out_dir.mkdir(parents=True, exist_ok=True)
    by_number = {q["number"]: q for q in questions}
    mc_page, mc_y = _mc_heading_position(doc)

    def question_start(q: dict) -> tuple[int, float | None]:
        """這題開始的 (頁碼 0 起算, y)。

        紙筆格式切題時記下了題號位置 top；兩個抽取器的行高差約 1pt，所以仍以 PyMuPDF 的為準，
        但只在 top 附近找（遠處的單獨數字是座標刻度），找不到就用 top 並標待確認。"""
        if q.get("start"):
            return q["start"]
        if q.get("intro_page") and q.get("intro_top") is not None:
            return q["intro_page"] - 1, q["intro_top"]
        pno = q["page"] - 1
        min_y, top = mc_y if pno == mc_page else 0.0, q.get("top")
        if top is None:
            return pno, _find_question_y(doc[pno], q["number"], body_x, min_y)
        y = _find_question_y(doc[pno], q["number"], body_x, max(min_y, top - 8))
        if y is not None and y <= top + 8:
            return pno, y
        flag = "附圖：切題的題號位置在頁面上對不到題號，確認有沒有裁錯題"
        if flag not in q["review_flags"]:
            q["review_flags"].append(flag)
        return pno, top

    prev = None
    for q in questions:
        prev, q_prev = q, prev
        hinted = q["has_figure"]
        q["has_figure"], q["figure"], q["figure_kind"] = False, None, None
        out_path = out_dir / f"{id_for(q['number'])}.webp"
        start, y0 = question_start(q)
        if y0 is None:
            q["review_flags"].append("附圖：找不到題號位置")
            continue
        nxt = by_number.get(q["number"] + 1)
        end, y_end = question_start(nxt) if nxt else (end_at or (len(doc) - 1, None))
        if nxt and y_end is None:
            q["review_flags"].append("附圖：找不到下一題的位置，可能裁到下一題的圖")

        clips = []  # [(頁碼, 裁切框)]
        for pno in range(start, end + 1):
            page = doc[pno]
            top = y0 - 4 if pno == start else page.rect.y0 + 10
            bottom = (y_end - 2) if (pno == end and y_end is not None) else page.rect.y1 - 36
            if bottom <= top:
                continue
            region = (page.rect.x0 + 24, top, page.rect.x1 - 24, bottom)
            infos = page.get_image_info(hashes=True)
            glyphs = [tuple(i["bbox"]) for i in infos
                      if is_inline_glyph(i["bbox"]) or i["digest"].hex() in C.GLYPH_IMAGES]
            drawings = page.get_drawings()
            visible = {tuple(d["rect"]) for d in drawings if not is_invisible(d)} | {tuple(i["bbox"]) for i in infos}
            hidden = {tuple(d["rect"]) for d in drawings} - visible
            raw = [tuple(d["rect"]) for d in drawings] + merge_strips(
                [tuple(i["bbox"]) for i in infos if tuple(i["bbox"]) not in glyphs])
            raw = [b for b in raw if not any(_inside(b, g) for g in glyphs)]  # 行內字圖片底下的白底框也不算圖
            tables = [] if body_x is None else ruled_tables([b for b in raw if b[1] >= top and b[3] <= bottom])
            raw += tables
            boxes = figure_boxes(raw, region, page.rect.width * page.rect.height)
            if not all(b in hidden for b in boxes):      # 只有墊在文字底下的白方塊＝沒有圖
                u = fitz.Rect(boxes[0])
                for bx in boxes[1:]:
                    u |= fitz.Rect(bx)
                padded = (u + (-8, -8, 8, 8)) & page.rect
                text_lines = [(tuple(ln["bbox"]), "".join(sp["text"] for sp in ln["spans"]))
                              for blk in page.get_text("dict")["blocks"] for ln in blk.get("lines", [])]
                text_lines = [(b, t) for b, t in text_lines if t.strip()]
                clip = trim_clip(tuple(u), tuple(padded), [b for b, _ in text_lines])
                clip = include_option_labels(tuple(u), clip, text_lines, y_limits=(top, bottom), body_x=body_x)
                clip = fitz.Rect(clip)
                for t in tables:
                    clip |= fitz.Rect(t)      # 表格範圍是準的，收留白時不可切掉它的上下框線
                clips.append((pno, clip & page.rect))

        if clips:
            _render_clips(fitz, doc, clips, out_path)
            q["has_figure"], q["figure"] = True, f"figures/{out_path.name}"
            q["figure_kind"] = "graphic" if len(clips) == 1 else "graphic_multipage"
            continue
        if out_path.exists():
            out_path.unlink()  # 舊版裁錯的圖
        # 「承上題，此圖…」：圖印在上一題，共用同一張
        if hinted and q["stem"].lstrip().startswith("承上題") and q_prev and q_prev.get("figure"):
            q["has_figure"], q["figure"], q["figure_kind"] = True, q_prev["figure"], "inherited"
            continue
        if hinted:
            q["review_flags"].append("附圖：題幹提到圖表但本題範圍內找不到圖形")
    doc.close()


def _render_clips(fitz, doc, clips, out_path: Path, zoom: float = C.FIGURE_ZOOM,
                  quality: int = C.FIGURE_WEBP_QUALITY) -> None:
    """把一或多個裁切框（可能在不同頁）由上而下拼成一張 WebP。"""
    from PIL import Image
    width = max(c.width for _, c in clips)
    height = sum(c.height for _, c in clips)
    canvas_doc = fitz.open()
    canvas = canvas_doc.new_page(width=width, height=height)
    y = 0.0
    for pno, clip in clips:
        canvas.show_pdf_page(fitz.Rect(0, y, clip.width, y + clip.height), doc, pno, clip=clip)
        y += clip.height
    pix = canvas.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(
        str(out_path), "WEBP", quality=quality, method=6)
    canvas_doc.close()


def _page_lines(page):
    """PyMuPDF 的 (文字, bbox)，一行一個。"""
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            yield fix_radicals("".join(span["text"] for span in line.get("spans", []))), line["bbox"]


def _mc_heading_position(doc) -> tuple[int | None, float]:
    """混合卷選擇題段標題的 (頁碼 0 起算, y)；不是混合卷回 (None, 0)。
    和標題同一頁的題號要從標題以下找，否則會找到申論的「1.」。"""
    pages = [list(_page_lines(p)) for p in doc]
    if has_essay([[t for t, _ in lines] for lines in pages]):
        for pno, lines in enumerate(pages):
            for text, bbox in lines:
                if is_mc_heading(text):
                    return pno, bbox[1]
    return None, 0.0


def _find_question_y(page, number: int, body_x: float | None = None, min_y: float = 0.0) -> float | None:
    """題號那一行的 y；只看 min_y 以下。

    電腦格式（body_x=None）：先找「N.」後面不接數字的；找不到再放寬（題幹以數字開頭，例如「47.38 歲」）。
    紙筆格式：題號欄（x0 小於內文左緣 body_x）裡的「N」。
    """
    strict = re.compile(rf"^\s*{number}[\.．](?!\d)")
    loose = re.compile(rf"^\s*{number}[\.．]")
    paper = re.compile(rf"^\s*{number}(?!\d)")
    fallback = None
    for text, bbox in _page_lines(page):
        if bbox[1] < min_y:
            continue
        if body_x is not None:
            if in_number_column(bbox[0], body_x) and paper.match(text):
                return bbox[1]
            continue
        if strict.match(text):
            return bbox[1]
        if fallback is None and loose.match(text) and bbox[0] < 60:
            fallback = bbox[1]
    return fallback


# ---------------------------------------------------------------- 主流程

TAG_FIELDS = ("topic", "tags", "topic_confidence", "topic_source", "secondary_topics", "alt_topic")


def _load_existing_tags(json_path: Path) -> dict[str, dict]:
    if not json_path.exists():
        return {}
    data = json.loads(json_path.read_text("utf-8"))
    return {q["id"]: {k: q.get(k) for k in TAG_FIELDS} for q in data.get("questions", []) + (data.get("essays") or [])}


def manual_pages(text: str, pdf_sha256: str) -> list[list[Line]]:
    """人工謄本 → 和 extract_pages 相同的 pages（紙筆格式）。

    第一行「sha256: 原卷 PDF 的雜湊」，不符就丟錯（原卷換過，謄本要重對）。其餘同 --dump：「=== PAGE n ===」分頁，
    題號寫「N.」、選項寫「A.」～「D.」；每個題幹、選項各一行、不折行；選項 D 與下一題之間的行是共用題幹。
    """
    first, *lines = text.splitlines()
    if first.strip() != f"sha256: {pdf_sha256}":
        raise ValueError(f"人工謄本的原卷雜湊不符（目前的 PDF 是 {pdf_sha256}），確認原卷後重新校對謄本")
    marks = {letter: mark for mark, letter in OPTION_MARKS.items()}
    body_x, pages = 100.0, []
    for line in lines:
        if line.startswith("=== PAGE "):
            pages.append([])
        elif m := _OPT_START.match(line):
            pages[-1].append(Line(marks[m[1]] + m[2], body_x))
        elif m := _Q_START.match(line):
            pages[-1].append(Line(f"{m[1]} {m[2]}", 0.0))
        elif line.strip():
            pages[-1].append(Line(line, body_x))
    return pages


def parse_one(key: str, subj: str, sub: dict, exam_code: str) -> dict:
    roc_year, rnd = (int(x) for x in key.split("-"))
    q_pdf = C.CLASS_DIR / sub["q"]["path"]
    extract_warnings: list[str] = []
    manual = C.MANUAL_DIR / key / f"{subj}.txt"
    if manual.exists():
        pages = manual_pages(manual.read_text("utf-8"), hashlib.sha256(q_pdf.read_bytes()).hexdigest())
    else:
        pages = extract_pages(q_pdf, extract_warnings)
    rule = C.paper_rule(roc_year, rnd, subj)
    header, questions, warnings = parse_pages(pages, rule["questions"])
    if header.get("minutes") is None:
        warnings.append("無法辨識表頭的考試時間（看原卷確認；表頭寫法新的話補 parse._EXAM_TIME）")
    elif header["minutes"] != rule["minutes"]:
        warnings.append(f"表頭考試時間 {header['minutes']} 分鐘 != class.yaml 的 {rule['minutes']} 分鐘（確認原卷後改 paper.overrides）")
    assign_groups(questions)
    warnings = extract_warnings + warnings

    s_text = extract_answer_text(C.CLASS_DIR / sub["s_file"]["path"]) if sub.get("s_file") else ""
    m_text = extract_answer_text(C.CLASS_DIR / sub["m_file"]["path"]) if sub.get("m_file") else None
    q_text = "\n".join(line for lines in pages for line in lines)
    problems = [p for kind, text in (("S", s_text), ("M", m_text)) if text is not None and sub.get(f"{kind.lower()}_file")
                for p in identity_problems(q_text, text, kind)]
    if problems:
        raise ValueError(f"{key}/{subj}：{'；'.join(problems)}（沒有寫 JSON，確認下載的檔案）")
    answer_map, a_warn = build_answer_map(s_text, m_text, rule["questions"]) if s_text else ({}, ["沒有答案檔"])
    warnings += a_warn

    qid = lambda n: C.question_id(roc_year, rnd, subj, n)  # noqa: E731
    if not manual.exists():
        crop_figures(q_pdf, questions, C.FIGURE_DIR, qid, header["body_x"])
        if header["essays"]:
            crop_figures(q_pdf, header["essays"], C.FIGURE_DIR, lambda n: C.essay_id(roc_year, rnd, subj, n),
                         header["body_x"], header["essay_end"])

    out_path = C.JSON_DIR / key / f"{subj}.json"
    keep = _load_existing_tags(out_path)
    data = assemble(header, questions, answer_map, warnings, roc_year, rnd, subj, sub, exam_code, keep)
    overrides = load_text_overrides()
    apply_text_overrides(data, overrides, hashlib.sha256(q_pdf.read_bytes()).hexdigest())
    for r in overrides:
        if r["field"] == "figure" and r["id"].startswith(data["exam"]["id"] + "-"):
            (C.FIGURE_DIR / f"{r['id']}.webp").unlink(missing_ok=True)
    return data


def assemble(header: dict, questions: list[dict], answer_map: dict, warnings: list[str],
             roc_year: int, rnd: int, subj: str, sub: dict, exam_code: str, keep: dict | None = None) -> dict:
    """把解析結果 + 答案組成最終 JSON（純函式，測試用）。"""
    keep = keep or {}
    qid = lambda n: C.question_id(roc_year, rnd, subj, n)  # noqa: E731
    result_questions = []
    for q in questions:
        a = answer_map.get(q["number"])
        if not a:
            q["review_flags"].append("沒有答案")
            a = {"official": None, "accepted": [], "voided": False, "note": None, "needs_review": True}
        if a.get("needs_review"):
            q["review_flags"].append("答案需人工確認")
        tags = keep.get(qid(q["number"]), {})
        stem, options = q["stem"], {k: q["options"].get(k, "") for k in C.OPTION_LETTERS}
        for field, prefixes in KEEP_BREAKS.get(qid(q["number"]), {}).items():
            raw = q.get("raw", {}).get(field, "")
            if field == "stem":
                stem = clean_text(raw, prefixes)
            else:
                options[field] = clean_text(raw, prefixes)
        result_questions.append({
            "id": qid(q["number"]),
            "number": q["number"],
            "stem": stem,
            "options": options,
            "official_answer": a["official"],
            "accepted_answers": a["accepted"],
            "is_voided": a["voided"],
            "correction_note": a.get("note"),
            "has_figure": q["has_figure"],
            "figure": q.get("figure"),
            "figure_kind": q.get("figure_kind"),
            "group_id": qid(q["group_lead"]) if q.get("group_lead") else None,
            "group_pos": q.get("group_pos"),
            "page": q["page"],
            "topic": tags.get("topic"),
            "tags": tags.get("tags") or [],
            "topic_confidence": tags.get("topic_confidence"),
            "topic_source": tags.get("topic_source"),
            "secondary_topics": tags.get("secondary_topics") or [],
            "alt_topic": tags.get("alt_topic"),
            "review_flags": q["review_flags"],
        })

    return {
        "exam": {
            "id": C.exam_id(roc_year, rnd, subj),
            "roc_year": roc_year, "round": rnd,
            "subject_code": subj, "subject_name": C.SUBJECT_BY_CODE[subj]["name"],
            "exam_code": exam_code, "class_code": sub.get("class_code"), "subject_param": sub.get("s"),
            "paper_code": header.get("paper_code"),
            "source_q": sub.get("q", {}).get("url"), "source_s": sub.get("s_file", {}).get("url"), "source_m": sub.get("m_file", {}).get("url"),
            "answer_sha256": sub.get("s_file", {}).get("sha256"), "correction_sha256": sub.get("m_file", {}).get("sha256"),
            "parsed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "warnings": warnings,
        },
        "questions": result_questions,
        **({} if header.get("essays") is None else {"essays": [
            {"id": C.essay_id(roc_year, rnd, subj, e["number"]),
             **{k: e[k] for k in ("number", "stem", "points", "has_figure", "figure", "figure_kind", "page", "review_flags")},
             **_kept_tags(keep.get(C.essay_id(roc_year, rnd, subj, e["number"])))}
            for e in header["essays"]]}),
    }


def _kept_tags(tags: dict | None) -> dict:
    """申論題沿用的主題標記；還沒標過就不加欄位。"""
    return dict(tags) if tags and tags.get("topic") else {}


def load_text_overrides() -> list[dict]:
    """data/review/text_overrides.csv（id,field,text,pdf_sha256）：抽不出來的公式由人工改寫、拿掉多餘的附圖；沒有檔案回空清單。"""
    path = C.REVIEW_DIR / "text_overrides.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def apply_text_overrides(data: dict, rows: list[dict], pdf_sha256: str) -> None:
    """用人工改寫的文字取代本卷抽出的題幹或選項（原地修改）。原卷換過、id 或欄位寫錯就丟錯，不默默略過。

    field=figure、text=remove：附圖內容題幹或選項已經有文字，拿掉附圖（圖檔由呼叫端刪）。
    """
    prefix = data["exam"]["id"] + "-"
    questions = {q["id"]: q for q in data["questions"]}
    essays = {e["id"]: e for e in data.get("essays") or []}
    for r in rows:
        if not r["id"].startswith(prefix):
            continue
        where = f"text_overrides.csv：{r['id']} {r['field']}"
        if r["pdf_sha256"] != pdf_sha256:
            raise ValueError(f"{where} 的 pdf_sha256 和目前原卷不符，看過原卷後更新")
        if not r["text"]:
            raise ValueError(f"{where} 沒有文字")
        q = questions.get(r["id"])
        if q and r["field"] in C.OPTION_LETTERS:
            q["options"][r["field"]] = r["text"]
        elif r["field"] == "figure" and r["text"] == "remove" and (q or essays.get(r["id"]) or {}).get("figure"):
            (q or essays[r["id"]]).update(has_figure=False, figure=None, figure_kind=None)
        elif r["field"] == "stem" and (q or r["id"] in essays):
            (q or essays[r["id"]])["stem"] = r["text"]
        else:
            raise ValueError(f"{where}：找不到這一題或欄位")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="全部重新解析")
    ap.add_argument("--only", help="只解析某科，例如 108-1/NEURO")
    ap.add_argument("--dump", help="印出某個 Q PDF 抽出的文字行後結束")
    args = ap.parse_args(argv)

    if args.dump:
        for i, lines in enumerate(extract_pages(Path(args.dump)), start=1):
            print(f"=== PAGE {i} ===")
            print("\n".join(lines))
        return

    from .fetch import load_index, save_index
    index = load_index()
    done = 0
    for key, entry in sorted(index["exams"].items()):
        for subj, sub in entry["subjects"].items():
            if not sub.get("q"):
                continue
            out_path = C.JSON_DIR / key / f"{subj}.json"
            if args.only and args.only != f"{key}/{subj}":
                continue
            if not (args.all or args.only or sub.get("needs_parse") or not out_path.exists()):
                continue
            print(f"parse {key}/{subj}")
            data = parse_one(key, subj, sub, entry["exam_code"])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
            for w in data["exam"]["warnings"]:
                print(f"  [warn] {w}")
            sub["needs_parse"] = False
            sub["answers_changed"] = False
            done += 1
    save_index(index)
    print(f"完成 {done} 科。接著跑 python -m pipeline.validate")


if __name__ == "__main__":
    main()
