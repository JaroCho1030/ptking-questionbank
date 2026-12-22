"""紙筆格式與申論混合卷的測試（題目都是自編的）。"""
import pymupdf
import pytest

from pipeline.paper_format import Line, is_paper_format, skip_essay, split_questions
from pipeline.parse import (PAPER_WORD_GAP, _find_question_y, assign_groups, chars_to_lines, fix_circled_by_glyph,
                            include_option_labels, parse_pages, ruled_tables)
from pipeline.textnorm import clean_text
A, B, C, D = "\ue18c", "\ue18d", "\ue18e", "\ue18f"
n = lambda t: Line(t, 41.0)      # 題號欄
b = lambda t: Line(t, 58.0)      # 內文
w = lambda t: Line(t, 70.0)      # 選項折行
OPTS = b(f"{A}一 {B}二 {C}三 {D}四")

def test_split_inline_and_wrapped_options():
    qs, warn = split_questions([[n("1 題幹甲"), b("續行"), b(f"{A}一 {B}二"), b(f"{C}三 {D}四")],
                                [n("2 題幹乙"), b(f"{A}一"), w("折行"), b(f"{B}二"), b(f"{C}三"), b(f"{D}四")]])
    assert [(q["number"], q["page"], q["intro"]) for q in qs] == [(1, 1, ""), (2, 2, "")]
    assert qs[0]["stem"] == "題幹甲\n續行"
    assert [qs[0]["options"][k].strip() for k in "ABCD"] == ["一", "二", "三", "四"]
    assert qs[1]["options"]["A"].strip() == "一\n折行"
    assert warn == []

def test_stem_line_starting_with_own_number():
    qs, _ = split_questions([[n("1 題幹"), OPTS, n("2 某病人接受治療後，"), b("2 天內出現發燒"), OPTS]])
    assert qs[0]["options"]["D"].strip() == "四"
    assert qs[1]["stem"] == "某病人接受治療後，\n2 天內出現發燒"

def test_option_d_wrap_starting_with_next_number():
    qs, _ = split_questions([[n("1 題幹"), b(f"{A}一 {B}二 {C}三"), b(f"{D}應於"), w("2 天內完成"), n("2 真正的題幹"), OPTS]])
    assert qs[0]["options"]["D"].strip() == "應於\n2 天內完成"
    assert qs[1]["stem"] == "真正的題幹"

def test_shared_intro_goes_to_next_question():
    qs, _ = split_questions([[n("1 題幹"), OPTS], [b("情況題：病人甲，請依上文回答第2題"), b("至第3題："), n("2 題幹乙"), OPTS]])
    assert qs[0]["options"]["D"].strip() == "四"
    assert qs[1]["intro"] == "情況題：病人甲，請依上文回答第2題\n至第3題："
    assert qs[1]["stem"] == "題幹乙"

def test_option_marks_out_of_order_warns():
    _, warn = split_questions([[n("1 題幹"), b(f"{A}一 {C}三 {B}二 {D}四")]])
    assert any("第 1 題" in x for x in warn)

def test_skip_essay_both_formats():
    for head in ("乙、測驗題部分：（50分） 代號：1107", "二、測驗題"):
        before, pages, warn = skip_essay([["一、申論題", "1.申論"], ["2.申論", head, "1.選擇"]])
        assert pages == [[], ["1.選擇"]] and head in before and warn == []

def test_essay_without_mc_heading_yields_nothing():
    _, pages, warn = skip_essay([["甲、申論題部分：（50分）", "1 題"]])
    assert pages == [[]] and len(warn) == 1

def test_pure_mc_untouched():
    src = [["考試時間：1小時", "1.題幹"]]
    assert skip_essay(src) == ([], src, [])
    assert not is_paper_format(src) and is_paper_format([[f"{A}一"]])


def test_parse_pages_paper_mixed():
    h, qs, w = parse_pages([["代號：10710 109年第二次考試", "類 科：測試師", "科 目：測試學（包括甲、乙）",
        "考試時間 ：2 小時 座號：", "甲、申論題部分：（50分）", "一、申論", "乙、測驗題部分：（50分） 代號：1107",
        n("1 題幹"), b(f"{A}一 {B}二"), b(f"{C}三 {D}四")]], 1)
    assert (h["format"], h["paper_code"], h["minutes"]) == ("paper", "1107", 120)
    assert (h["class_name"], h["subject_name"]) == ("測試師", "測試學（包括甲、乙）")
    assert qs[0]["options"] == {"A": "一", "B": "二", "C": "三", "D": "四"} and w == []

def test_parse_pages_computer_mixed_skips_essay_numbers():
    h, qs, _ = parse_pages([["代號：1111", "考試時間：2小時", "一、申論題", "1.申論甲", "2.申論乙", "二、測驗題",
        "1.選擇甲", "A.一", "B.二", "C.三", "D.四"]], 1)
    assert h["format"] == "computer" and [q["stem"] for q in qs] == ["選擇甲"]

def test_unknown_private_use_char_warns():
    _, _, warn = parse_pages([[n("1 體溫38\ue4b7C"), OPTS]], 1)
    assert any("U+E4B7" in x and "第 1 題" in x for x in warn)

def test_shared_intro_becomes_group():
    _, qs, _ = parse_pages([[n("1 題幹"), OPTS, b("情況題：病人甲。請依上文回答第2題至第3題："), n("2 乙"), OPTS, n("3 丙"), OPTS, n("4 丁"), OPTS]], 4)
    assign_groups(qs)
    assert qs[1]["stem"] == "情況題：病人甲。請依上文回答第2題至第3題：\n乙"
    assert [(q.get("group_lead"), q.get("group_pos")) for q in qs] == [(None, None), (2, 1), (2, 2), (None, None)]

def test_shared_intro_without_range_warns():
    _, _, warn = parse_pages([[n("1 題幹"), OPTS, b("情況題：病人甲。"), n("2 乙"), OPTS]], 2)
    assert any("第 2 題" in x for x in warn)

def test_find_question_y_paper_ignores_numbers_in_body():
    page = pymupdf.open().new_page()
    page.insert_text((58, 100), "7"); page.insert_text((41, 200), "7")
    assert 185 < _find_question_y(page, 7, body_x=58) < 201

def test_find_question_y_min_y_skips_essay():
    page = pymupdf.open().new_page()
    page.insert_text((41, 100), "1. essay"); page.insert_text((41, 300), "1. choice")
    assert _find_question_y(page, 1, min_y=250) > 280

def test_include_paper_option_marks():
    clip = include_option_labels((100, 100, 200, 200), (92, 92, 208, 208), [((80, 140, 95, 152), "\ue18c")])
    assert clip[0] < 80

def test_question_carries_intro_position():
    # 共用題幹可能從上一頁就開始（附圖也在那裡），裁圖要知道起點
    qs, _ = split_questions([[n("1 題幹"), OPTS, Line("請依下圖回答第2題至第3題", 58.0, 640.0)], [n("2 題幹乙"), OPTS]])
    assert (qs[1]["page"], qs[1]["intro_page"], qs[1]["intro_top"]) == (2, 1, 640.0)
    assert (qs[0]["intro_page"], qs[0]["intro_top"]) == (None, None)

def test_include_option_labels_ignores_axis_numbers_in_paper():
    # 圖下緣外的「0」「10」是座標刻度，不是題號；真的題號印在題號欄
    fig, clip = (100, 100, 200, 200), (92, 92, 208, 208)
    label = ((90, 215, 100, 227), "\ue18c")
    assert include_option_labels(fig, clip, [((120, 202, 130, 212), "10"), label], body_x=58)[3] > 227
    assert include_option_labels(fig, clip, [((41, 202, 50, 212), "10"), label], body_x=58)[3] == 208

def _paper_pdf(path, essay=False):
    import pymupdf as m
    doc = m.open(); page = doc.new_page()
    if essay:
        page.insert_text((41, 60), "1. essay")
    page.insert_text((41, 300), "1"); page.insert_text((58, 300), "first")
    page.insert_text((58, 400), "intro")
    page.draw_rect(m.Rect(100, 420, 200, 480))
    page.insert_text((41, 520), "2"); page.insert_text((58, 520), "second")
    doc.save(str(path)); return path

def test_crop_figure_in_intro_belongs_to_next_question(tmp_path):
    from pipeline.parse import _new_question, crop_figures
    q1, q2 = _new_question(1, "first", 1), _new_question(2, "second", 1)
    q2.update(intro_page=1, intro_top=390.0)
    crop_figures(_paper_pdf(tmp_path / "q.pdf"), [q1, q2], tmp_path / "fig", lambda i: f"Q{i}", body_x=58)
    assert (q1["has_figure"], q2["has_figure"]) == (False, True)

def test_page_header_filter_drops_essay_paper_code():
    # 混合卷每頁頁首印的是申論卷的 5 碼代號，也要當頁首濾掉，否則會黏進上一題的選項
    from pipeline.parse import _PAGE_HDR
    assert _PAGE_HDR.search("代號：10340") and _PAGE_HDR.search("代號：2106")
    assert not _PAGE_HDR.search("代號：103401")

@pytest.mark.parametrize("text", ["（請回答第2至第3題）", "請回答第 2 題至第 3 題。", "請依此回答第2題到第3題"])
def test_shared_intro_range_wordings(text):
    _, qs, warn = parse_pages([[n("1 題幹"), OPTS, b("情況：病人甲"), b(text), n("2 乙"), OPTS, n("3 丙"), OPTS]], 3)
    assign_groups(qs)
    assert [q["group_pos"] for q in qs] == [None, 1, 2] and warn == []

@pytest.mark.parametrize("bad,good", [("\uf077-6", "ω-6"), ("EP\uf0b4100%", "EP×100%"), ("甲\uf0e0乙", "甲→乙"),
                                      ("腔\ue4b6", "腔隙"), ("如下：\ue0c6甲\ue0c7乙", "如下：1.甲2.乙"), ("①甲\uf082", "①甲")])
def test_private_use_fixes(bad, good):
    assert clean_text(bad) == good

def test_repeated_circled_or_same_options_warn():
    # 圈號字碼表錯掉時題數、字數都對，只有選項內容不合理
    _, _, warn = parse_pages([[n("1 甲"), b(f"{A}①② {B}①① {C}②③ {D}③④"), n("2 乙"), b(f"{A}一 {B}二 {C}一 {D}四"), n("3 丙"), OPTS]], 3)
    assert [("第 1 題" in x, "第 2 題" in x) for x in warn] == [(True, False), (False, True)]
    # 順序題的選項本來就會重複圈號
    _, _, warn = parse_pages([[n("1 甲"), b(f"{A}①→②→① {B}①②同時→①"), b(f"{C}② {D}③")]], 1)
    assert warn == []

def _char(text, x0, x1, top=100.0, size=11.0):
    return {"text": text, "x0": x0, "x1": x1, "top": top, "bottom": top + size, "doctop": top, "size": size,
            "width": x1 - x0, "height": size, "upright": True, "fontname": "F"}

def test_circled_fixed_by_glyph_id():
    # MingLiU 的 ①–⑩ 字形編號固定是 33627–33636；PDF 的字碼表把 ③ 標成 ①，要依字形編號換回
    chars = [{**_char("①", x, x + 11), "fontname": "ABCDEF+MingLiU"} for x in (80, 91)]
    trace = [{"font": "ABCDEF+MingLiU", "chars": [(0x2460, 33627, (80, 109), (80, 100, 91, 111)),
                                                  (0x2460, 33629, (91, 109), (91, 100, 102, 111))]},
             {"font": "Other", "chars": [(0x2460, 33630, (80, 109), (80, 100, 91, 111))]}]
    assert [c["text"] for c in fix_circled_by_glyph(chars, trace)] == ["①", "③"]

@pytest.mark.parametrize("left,right,joined", [
    ("SA", "node", "SA node"), ("500", "mg", "500 mg"), ("PaO\u2082", "95", "PaO\u2082 95"),
    ("第", "3", "第3"), ("3", "腦", "3腦"),          # 中英數之間的細縫是排版，不是空白
    ("8", "0", "80"), ("1.", "5", "1.5"), ("P", "\u2080", "P\u2080")])   # 數字、小數、下標不拆
def test_paper_word_gap(left, right, joined):
    word = lambda s, x: [_char(ch, x + 5 * i, x + 5 * i + 5) for i, ch in enumerate(s)]   # noqa: E731
    chars = word(left, 58) + word(right, 58 + 5 * len(left) + 2)      # 中間只有 2pt
    assert [str(x) for x in chars_to_lines(chars, 3)] == [left + right]      # 電腦格式照舊（pdfplumber 預設）
    assert [str(x) for x in chars_to_lines(chars, 3, PAPER_WORD_GAP)] == [joined]

def test_ruled_table_from_separate_lines():
    # 三線表：每條線切成好幾段；單一底線、長短不同的底線不算表
    table = [(45, 153, 270, 154), (270, 153, 271, 154), (271, 153, 550, 154), (45, 185, 550, 186), (45, 340, 550, 341)]
    assert ruled_tables(table) == [(45, 153, 550, 341)]
    assert ruled_tables([(100, 200, 240, 200.6), (58, 214, 300, 214.6), (300, 230, 340, 230.6)]) == []

def test_spaced_title_is_not_question_one():
    # 表頭標題字距大又印在題號欄（「1 1 2 年第一次…」）：不猜哪個是第 1 題，保留原文並警告
    qs, warn = split_questions([[n("1 1 2年第一次考試"), b("類 科：測試師"), n("1 真的題幹"), OPTS, n("2 乙"), OPTS]])
    assert qs[0]["stem"].endswith("1 真的題幹") and qs[1]["stem"] == "乙" and any("第 1 題" in x for x in warn)

def test_ruled_table_crop_keeps_bottom_rule(tmp_path):
    # 表格下緣緊貼一行字時，收留白不可切掉表格自己的底線
    from PIL import Image
    from pipeline.parse import _new_question, crop_figures
    doc = pymupdf.open(); page = doc.new_page()
    page.insert_text((41, 100), "1"); page.insert_text((58, 100), "table")
    for y in (130, 160, 190):
        page.draw_line((70, y), (400, y), width=0.5)
    page.insert_text((76, 200), "R2 = 0.45")
    doc.save(str(tmp_path / "q.pdf"))
    q = _new_question(1, "table", 1)
    crop_figures(tmp_path / "q.pdf", [q], tmp_path, lambda i: "Q", body_x=58)
    im = Image.open(tmp_path / "Q.webp").convert("L")
    dark = [y for y in range(im.height) if sum(im.getpixel((x, y)) < 160 for x in range(100, 600, 5)) > 90]
    assert max(dark) - min(dark) >= 118     # 上緣線到下緣線 60pt × 2


# ---- 審查 S1～S11 的反例 ----
def test_option_d_wrap_near_number_column():
    # 題號印在內文左邊 16pt 以上；只偏左 5pt 的「2 天後」是歪掉的續行，不是第 2 題
    _, qs, warn = parse_pages([[n("1 甲"), OPTS, Line("2 天後", 53.0), n("2 真題"), OPTS]], 2)
    assert qs[1]["stem"].endswith("真題") and "天後" in qs[1]["stem"]
    assert any("第 2 題" in x and "看原卷" in x for x in warn)      # 續行還是共用題幹分不出來，要人看

def test_intro_not_at_body_column_warns():
    intro = b("請依上文回答第2題至第3題")
    _, _, warn = parse_pages([[n("1 甲"), OPTS, Line("2 天後", 61.0), intro, n("2 乙"), OPTS, n("3 丙"), OPTS]], 3)
    assert any("第 2 題" in x and "選項 D" in x for x in warn)
    for x0 in (58.0, 33.0):       # 共用題幹真正會出現的兩個位置：內文、題號欄
        _, _, warn = parse_pages([[n("1 甲"), OPTS, Line("請依上文回答第2題至第3題", x0), n("2 乙"), OPTS, n("3 丙"), OPTS]], 3)
        assert warn == []

def test_repeated_number_in_number_column_warns():
    qs, warn = split_questions([[n("1 甲"), OPTS, n("2 天後"), n("2 真題"), OPTS]])
    assert qs[1]["stem"] == "天後\n2 真題" and any("第 2 題" in x for x in warn)

def test_repeated_question_one_keeps_text():
    qs, warn = split_questions([[n("1 真題"), n("1 天後"), OPTS]])
    assert qs[0]["stem"] == "真題\n1 天後" and any("第 1 題" in x for x in warn)

def test_essay_words_in_question_are_not_heading():
    src = [["1.題目", "一、申論題的評量方式為何？", "A.甲"]]
    assert skip_essay(src) == ([], src, [])
    _, pages, _ = skip_essay([["一、申論題：（50 分）", "二、測驗題的優點為何？", "二、測驗題：（50 分）", "1.選擇"]])
    assert pages == [["1.選擇"]]

@pytest.mark.parametrize("text", ["請依上文回答第2題至第99題", "請依上文回答第2題至第4題"])
def test_bad_group_range_warns_and_does_not_group(text):
    # 超出題數、和下一組重疊：範圍不可信，先不分組
    last = [b("請依上文回答第3題至第4題")] if text.endswith("4題") else []
    _, qs, warn = parse_pages([[n("1 甲"), OPTS, b(text), n("2 乙"), OPTS, *last, n("3 丙"), OPTS, n("4 丁"), OPTS]], 4)
    assign_groups(qs)
    assert qs[1]["group_lead"] is None and any("第 2 題" in x and "範圍" in x for x in warn)

def test_circled_fix_needs_exact_font():
    c = {**_char("①", 80, 91), "fontname": "ABCDEF+MingLiU"}
    span = lambda font: [{"font": font, "chars": [(0x2460, 33629, (80, 109), (80, 100, 91, 111))]}]   # noqa: E731
    assert fix_circled_by_glyph([c], span("OtherMingLiU"))[0]["text"] == "①"
    assert fix_circled_by_glyph([{**c, "fontname": "X+Other"}], span("MingLiU"))[0]["text"] == "①"
    assert fix_circled_by_glyph([c], span("MingLiU"))[0]["text"] == "③"

@pytest.mark.parametrize("left,right", [("1", ".5"), ("2", ",000"), ("cm", "²"), ("m", "³"), ("SA", ")")])
def test_word_gap_not_before_punctuation_or_superscript(left, right):
    word = lambda s, x: [_char(ch, x + 5 * i, x + 5 * i + 5) for i, ch in enumerate(s)]   # noqa: E731
    chars = word(left, 58) + word(right, 58 + 5 * len(left) + 2)
    assert [str(x) for x in chars_to_lines(chars, 3, PAPER_WORD_GAP)] == [left + right]

def test_crop_when_number_touches_text(tmp_path):
    # 「2second」切題認得，裁圖也要認得，否則第 2 題的圖會跑到第 1 題
    from pipeline.parse import _new_question, crop_figures
    doc = pymupdf.open(); page = doc.new_page()
    for y, t in ((100, "1 first"), (210, "2second"), (360, "3 third")):
        page.insert_text((41, y), t)
    page.draw_rect((90, 240, 160, 320)); doc.save(str(tmp_path / "q.pdf"))
    qs = [_new_question(i, "stem", 1) for i in (1, 2, 3)]
    crop_figures(tmp_path / "q.pdf", qs, tmp_path, lambda i: f"Q{i}", body_x=58)
    assert [q["has_figure"] for q in qs] == [False, True, False]

def test_crop_falls_back_to_split_position_and_flags_unknown_end(tmp_path):
    from pipeline.parse import _new_question, crop_figures
    doc = pymupdf.open(); page = doc.new_page()
    page.insert_text((41, 100), "1 first"); page.draw_rect((90, 240, 160, 320)); doc.save(str(tmp_path / "q.pdf"))
    q1, q2 = _new_question(1, "stem", 1), _new_question(2, "stem", 1)
    crop_figures(tmp_path / "q.pdf", [q1, q2], tmp_path, lambda i: f"Q{i}", body_x=58)
    assert any("下一題" in f for f in q1["review_flags"]) and any("題號位置" in f for f in q2["review_flags"])
    q1, q2 = _new_question(1, "stem", 1), {**_new_question(2, "stem", 1), "top": 200.0}   # 切題時記下的位置
    crop_figures(tmp_path / "q.pdf", [q1, q2], tmp_path, lambda i: f"Q{i}", body_x=58)
    assert (q1["has_figure"], q2["has_figure"]) == (False, True)

def test_two_rules_need_side_borders():
    two = [(50, 100, 180, 101), (50, 130, 180, 131)]
    assert ruled_tables(two) == []                                                  # 兩行對齊的底線
    assert ruled_tables([*two, (50, 100, 51, 131)]) == [(50, 100, 180, 131)]        # 有直的框線才是表格

@pytest.mark.parametrize("opt", ["①，①", "①,①", "①和①", "僅①及①"])
def test_repeated_circled_with_other_separators_warns(opt):
    _, _, warn = parse_pages([[n("1 甲"), b(f"{A}{opt} {B}② {C}③ {D}④")]], 1)
    assert any("第 1 題" in x for x in warn)

def test_missing_number_warns():
    _, qs, warn = parse_pages([[n("1 甲"), OPTS, n("3 丙"), OPTS, n("4 丁"), OPTS]], 4)
    assert [q["options"]["D"] for q in qs] == ["四"] and any("只解析到 1 題" in x for x in warn)


# ---- 複審退回的反例 ----
@pytest.mark.parametrize("first,again", [("1 年齡為五歲的兒童", "1 天後出院"), ("1 2 年前曾住院", "1 天後出院"), ("1 1 2 年前曾住院", "1 天後")])
def test_year_words_in_stem_are_not_title(first, again):
    qs, warn = split_questions([[n(first), n(again), OPTS]])
    assert qs[0]["stem"] == f"{first[2:]}\n{again}" and any("第 1 題" in x for x in warn)

def test_essay_heading_bracket_must_be_score():
    src = [["1.題目", "一、申論題（簡答）", "A.甲"]]
    assert skip_essay(src) == ([], src, [])

@pytest.mark.parametrize("one,two,leads", [
    ("請回答以下2題", "請回答第2題至第3題", [None, 2, 2]), ("請回答第1題至第3題", "請回答以下2題", [None, 2, 2]),
    ("請回答以下3題", "請回答以下2題", [None, 2, 2]), ("請回答以下9題", "乙", [None, None, None])])
def test_overlapping_group_declarations(one, two, leads):
    _, qs, warn = parse_pages([[n(f"1 {one}"), OPTS, n(f"2 {two}"), OPTS, n("3 丙"), OPTS]], 3)
    assign_groups(qs)
    assert [q["group_lead"] for q in qs] == leads and any("第 1 題" in x and "範圍" in x for x in warn)

def test_crop_ignores_number_far_from_split_position(tmp_path):
    # 題號那行讀不到、下面又有單獨的「2」（座標刻度）：用切題時的位置，並標待確認
    from pipeline.parse import _new_question, crop_figures
    doc = pymupdf.open(); page = doc.new_page()
    for y, t in ((100, "1 first"), (340, "2"), (400, "3 third")):
        page.insert_text((41, y), t)
    page.draw_rect((90, 240, 160, 320)); doc.save(str(tmp_path / "q.pdf"))
    qs = [{**_new_question(i, "stem", 1), "top": top} for i, top in ((1, 90.0), (2, 200.0), (3, 390.0))]
    crop_figures(tmp_path / "q.pdf", qs, tmp_path, lambda i: f"Q{i}", body_x=58)
    assert [q["has_figure"] for q in qs] == [False, True, False]
    assert [any("題號位置" in f for f in q["review_flags"]) for q in qs] == [False, True, False]


def test_white_boxes_under_text_are_not_a_figure(tmp_path):
    # 有些卷在選項文字底下墊沒有框線的白色方塊，畫面上看不見
    from pipeline.parse import _new_question, crop_figures
    def crop(name, black):
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((41, 100), "1")
        page.insert_text((41, 300), "2")
        page.draw_rect(pymupdf.Rect(70, 120, 300, 160), color=None, fill=(1, 1, 1))
        if black:
            page.draw_rect(pymupdf.Rect(100, 170, 300, 240), color=(0, 0, 0))
        doc.save(tmp_path / name)
        qs = [dict(_new_question(n, "題幹", 1), top=top) for n, top in ((1, 88), (2, 288))]
        crop_figures(tmp_path / name, qs, tmp_path / "fig", lambda n: f"{name}-{n}", body_x=58)
        return [q["has_figure"] for q in qs]
    assert crop("white.pdf", black=False) == [False, False]
    assert crop("both.pdf", black=True) == [True, False]
