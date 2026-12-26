"""申論題參考要點：data/key_points/{年-次}.md 的解析、檢查與進題庫。題目都是自編的。"""
import pytest

from pipeline import config as C
from pipeline.key_points import load_key_points, parse_key_points
from tests.test_essay import built, mixed

GOOD = """說明文字，第一個 ## 之前都略過

## {id}
# （一）定義
甲的定義

乙的定義
# （二）計算
1 ＋ 1 ＝ 2
> 來源：自編
"""


def test_parse():
    points, errors = parse_key_points(GOOD.format(id="X-E01"), "x.md")
    assert errors == []
    assert points == {"X-E01": "# （一）定義\n甲的定義\n乙的定義\n# （二）計算\n1 ＋ 1 ＝ 2"}


@pytest.mark.parametrize("text, word", [
    ("## A-E01\n# 只有標題\n", "沒有要點"),
    ("## A-E01\n# 甲\n# 乙\n要點\n", "沒有要點"),
    ("## A-E01\n> 只有備註\n", "沒有要點"),
    ("## A-E01\n要點\n## A-E01\n要點\n", "重複"),
    ("## A-E01\n#甲\n要點\n", "開頭"),
    ("## A-E01\n- 要點\n", "開頭"),
    ("## A-E01\n要點\n要點\n", "相同"),
])
def test_bad_format(text, word):
    errors = parse_key_points(text, "x.md")[1]
    assert len(errors) == 1 and word in errors[0]


def write(tmp_path, monkeypatch, name, text):
    folder = tmp_path / "key_points"
    folder.mkdir(exist_ok=True)
    monkeypatch.setattr(C, "KEY_POINTS_DIR", folder)
    (folder / name).write_text(text, "utf-8")


def test_unknown_question_and_wrong_file(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, "113-2.md", GOOD.format(id="113-1-NEURO-E01"))
    assert "放錯檔" in load_key_points({"113-1-NEURO-E01"})[1][0]
    assert "不存在" in load_key_points(set())[1][0]


def test_build_writes_key_points(tmp_path, monkeypatch):
    data = mixed()
    qid = data["essays"][0]["id"]
    write(tmp_path, monkeypatch, "-".join(qid.split("-")[:2]) + ".md", GOOD.format(id=qid))
    rows = dict(built(tmp_path, monkeypatch, data).execute("SELECT id, key_points FROM essay_questions"))
    assert rows.pop(qid).startswith("# （一）定義\n甲的定義")
    assert all(v is None for v in rows.values())


def test_build_rejects_bad_key_points(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, "113-2.md", GOOD.format(id="113-2-NEURO-E99"))
    with pytest.raises(ValueError, match="不存在"):
        built(tmp_path, monkeypatch, mixed())
