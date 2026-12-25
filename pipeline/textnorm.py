"""文字正規化。

考選部部分 PDF 的字型 cmap 會把常用字對到「康熙部首」區段（U+2F00–U+2FD5）或
「CJK 部首補充」（U+2E80–U+2EF3），例如 ⽤ (U+2F64) 其實是 用 (U+7528)。
這些字對 NFKC 正規化會回到正常的 CJK 統一表意文字，但我們不能整段做 NFKC，
因為 NFKC 也會把 ①②③ 變成 1 2 3、全形括號變半形，這些在題目裡是有意義的。
所以只對部首區段逐字做 NFKC。
"""
from __future__ import annotations

import re
import unicodedata

_RADICAL_RANGES = ((0x2E80, 0x2EF3), (0x2F00, 0x2FD5))

_FULLWIDTH_LETTER = {
    "Ａ": "A", "Ｂ": "B", "Ｃ": "C", "Ｄ": "D", "Ｅ": "E",
    "ａ": "A", "ｂ": "B", "ｃ": "C", "ｄ": "D", "ｅ": "E",
}


def _is_radical(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _RADICAL_RANGES)


# CJK 部首補充區大多沒有 NFKC 對應（只有 ⺟ ⻳），常用字手動對照。2026-10 全題庫出現過：⻑ 76、⺠ 8、⻄ 5。
# validate 會把殘留的部首字列進審核清單，遇到新的再加。
_RADICAL_SUPPLEMENT = {
    "⻑": "長", "⺠": "民", "⻄": "西", "⻝": "食", "⻘": "青", "⻆": "角", "⻣": "骨", "⻤": "鬼",
    "⻨": "麥", "⻩": "黃", "⻬": "齊", "⻯": "龍", "⻲": "龜", "⺩": "王", "⺼": "肉", "⻊": "足",
}


def fix_radicals(text: str) -> str:
    out = []
    for ch in text:
        if ch in _RADICAL_SUPPLEMENT:
            out.append(_RADICAL_SUPPLEMENT[ch])
        elif _is_radical(ch):
            out.append(unicodedata.normalize("NFKC", ch))
        else:
            out.append(ch)
    return "".join(out)


# 部分 PDF（例：113-1 NEURO）的圈號字型 ToUnicode 對錯：①–⑥ 被對到西里爾字母
# U+045B–U+0460（ћ ќ ѝ ў џ Ѡ），pdfplumber 甚至直接丟掉這些字。①–⑥ 已對照 PDF 畫面確認，
# ⑦–⑩ 依同樣位移推定。考題不會出現西里爾字母，所以整段替換是安全的。
_BROKEN_CIRCLED_BASE = 0x045B
_BROKEN_CIRCLED = {_BROKEN_CIRCLED_BASE + i: chr(0x2460 + i) for i in range(10)}
_CIRCLED_RE = re.compile(r"[\u2460-\u2473]")  # ①–⑳
_CYRILLIC_RE = re.compile(r"[\u0400-\u04FF]")


def has_broken_circled(text: str) -> bool:
    return any(ord(ch) in _BROKEN_CIRCLED for ch in text)


def fix_broken_circled(text: str) -> str:
    return text.translate(_BROKEN_CIRCLED)


def count_circled(text: str) -> int:
    return len(_CIRCLED_RE.findall(text))


def has_cyrillic(text: str) -> bool:
    return bool(_CYRILLIC_RE.search(text))


def normalize_answer_letter(ch: str) -> str:
    """Ａ→A，容忍全形/半形/小寫。"""
    ch = ch.strip()
    return _FULLWIDTH_LETTER.get(ch, ch.upper())


_WS = re.compile(r"[ \t　]+")


def squash_spaces(text: str) -> str:
    """把連續空白壓成一個，並去掉 CJK 字元之間多餘的空白（新版 PDF 會在中英數之間插空白，保留那些）。"""
    text = _WS.sub(" ", text).strip()
    # CJK 與 CJK 之間的單一空白是換行接合造成的，移除
    text = re.sub(r"(?<=[一-鿿　-〿＀-￯])\s+(?=[一-鿿　-〿＀-￯])", "", text)
    return text


# 私用區（PUA）裡的字：字型自造字，對回標準字。112-1 BASIC 的「𧿹」(拇) 用 U+EEE7。
# 2026-12 對原卷畫面逐一確認：SymbolMT 的 ω ×、Wingdings 的 →、EUDC 的 隙、斜體「1.」～「4.」、MingLiU 的空白字形。
# 是全域對照：同一碼位出現在兩種字型時不能加在這裡，要改成依字型對照（banks 的 check_corpus.py 會列出來）。
_PUA_FIXES = {"\ueee7": "拇", "\uf077": "ω", "\uf0b4": "×", "\uf0e0": "→", "\ue4b6": "隙", "\uf082": "", "\uf8f8": "",
              "\ue0c6": "1.", "\ue0c7": "2.", "\ue0c8": "3.", "\ue0c9": "4.",
              "\ue129": "（一）", "\ue12a": "（二）", "\ue12b": "（三）", "\ue12c": "（四）", "\ue12d": "（五）",      # 申論小題「㈠」
              "\uf061": "α", "\uf063": "χ", "\uf06d": "μ", "\uf0b0": "°", "\uf02b": "+", "\uf03d": "=",
              "\uf02d": "−", "\uf03e": ">", "\uf062": "β", "\uf073": "σ", "\uf0b3": "≥", "\uf0b9": "≠", "\uf0e5": "∑"}   # Symbol 字型
# 控制字元（例：\x81，零寬的壞字形被 pdfplumber 當成 C1 控制碼），保留換行與 tab
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


# 英文撇號用彎引號（Crohn’s）時，中文字型（PingFang、Noto Sans TC）會把 ’ 畫成全形，看起來像「Crohn’ s」。
# 前後接英文字母的一律換成直撇號 '（題庫裡其他地方本來就用直撇號，例：Romberg's）。
_LATIN_APOS = re.compile(r"(?<=[A-Za-z])[’‘]|[’‘](?=[A-Za-z])")


_CIRCLED = "①②③④⑤⑥⑦⑧⑨⑩"
# 一次折行＝夾著至少一個換行的空白（半形空格、tab、全形空格、連續換行都算同一段）
_WRAP = re.compile(r"[ \t\u3000]*(?:\n[ \t\u3000]*)+")
_SPACES = " \t\u3000"
_BREAK = "\ue000"   # 原卷有意分行的暫時記號（squash_spaces 會吃掉中文之間的換行，先用它擋住）


def _base_char(text: str, i: int) -> str:
    """text[i] 往前找第一個不是結合符號的字元（V̇ 的最後一個碼位是結合點，要看它附著的 V）。"""
    while i > 0 and unicodedata.combining(text[i]):
        i -= 1
    return text[i]


def join_wraps(text: str, keep: tuple[str, ...] = (), brk: str = "\n") -> str:
    """PDF 折行留下的換行接回去（App 照原樣顯示換行，題幹會斷在奇怪的地方）。
    換行前一字 a（結合符號改看它附著的字）、後一字 b：
    - 下一行開頭是 keep 裡的某個字串 → 原卷有意分行，換成 brk
    - 兩側沒有字（開頭、結尾）→ 去掉
    - 行尾是獨立連字號（前面是空白，例：Toddlers -）→ 補一個空格；詞內連字號、斜線 → 直接接
    - b 是 ①–⑩：a 是 ①–⑩ 或頓號 → 直接接；其餘補一個空格
    - a 是 ①–⑩ → 直接接；行尾的 ×（前面是空白）→ 補一個空格
    - 兩側都是 ASCII → 補一個空格（英文單字間的折行）
    - 其餘（中文、全形標點、中英數相鄰、～等符號）→ 直接接"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    def rep(m: "re.Match[str]") -> str:
        if m.start() == 0 or m.end() >= len(text):
            return ""
        rest = text[m.end():]
        if any(rest.startswith(k) for k in keep):
            return brk
        a, b = _base_char(text, m.start() - 1), text[m.end()]
        if a == "-":
            return " " if m.start() >= 2 and text[m.start() - 2] in _SPACES else ""
        if a == "/":
            return ""
        if b in _CIRCLED:
            return "" if a in _CIRCLED or a == "、" else " "
        if a in _CIRCLED:
            return ""
        if a == "×":
            return " " if m.start() >= 2 and text[m.start() - 2] in _SPACES else ""
        if a.isascii() and b.isascii():
            return " "
        return ""
    return _WRAP.sub(rep, text)


def clean_text(text: str, keep: tuple[str, ...] = ()) -> str:
    """keep：原卷有意分行處（下一行開頭的字串），那裡的換行保留（見 parse.KEEP_BREAKS）。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")   # 單獨的 CR 會被 _CONTROL 吃掉，先統一成 LF
    text = join_wraps(_CONTROL.sub("", text), keep, _BREAK)
    text = _LATIN_APOS.sub("'", text)
    for bad, good in _PUA_FIXES.items():
        text = text.replace(bad, good)
    return squash_spaces(fix_radicals(text)).replace(_BREAK, "\n")
