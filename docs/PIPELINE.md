# 題庫管線說明

指令用法見 [DEVELOPMENT.md](DEVELOPMENT.md)；這份記錄**資料格式、主題標記規則**，以及考選部網站與 PDF 的各種坑。
App 端怎麼使用題庫（篩選、統計、更新）不在這裡。

## 題目 ID 與科目代碼

`{民國年}-{第幾次}-{科目代碼}-{題號三位}`，例如 `113-2-ORTHO-045`。**發布後不改**：題目內容修正（錯字、答案更正）只改欄位。

申論題（混合卷才有）也從 1 編號，題號加 `E` 才不會撞：`{民國年}-{第幾次}-{科目代碼}-E{題號兩位}`，例如 `113-2-ORTHO-E01`；小題不另編 ID。同樣發布後不改。

| 代碼 | 考選部科目名稱 |
|---|---|
| BASIC | 物理治療基礎學（包括解剖學、生理學、肌動學與生物力學） |
| INTRO | 物理治療學概論（包括物理治療史、物理治療倫理學與物理治療行政管理學） |
| TECH | 物理治療技術學（包括電療學、熱療學、操作治療學與輔具學） |
| NEURO | 神經疾病物理治療學 |
| ORTHO | 骨科疾病物理治療學 |
| CARDPED | 心肺疾病與小兒疾病物理治療學 |

## 類科設定檔（`class.yaml`）

管線不寫死類科：科目（代碼、考選部名稱、全名、簡稱、順序）、類科名稱、考選部的考試／類科比對、每卷題數與考試時間、及格方式、缺字對照（`glyph_images`、`broken_glyphs`）都寫在類科資料夾的 `class.yaml`。物治的類科資料夾就是 `questionbank/`；其他類科放在總 repo 的 `banks/{類科}/`（自己的 `class.yaml`、`data/`、`taxonomy/`、`docs/TAXONOMY.md`、`dist/`），每個指令前加 `QB_CLASS_DIR=../banks/{類科}`。

- 科目名稱只寫在 `class.yaml`；`taxonomy.yaml` 只放主題，科目代碼與順序要和 `class.yaml` 一致（`config.load_taxonomy` 檢查）。`TAXONOMY.md` 開頭的歸類通則寫在 `taxonomy.yaml` 的 `doc_rules`。
- **每卷題數與時間**依考試回合分段：`paper` 是預設，`overrides` 依「年-次」（`from`／`until`，含頭尾）與科目蓋過（例：護理 111–112 年起各科由 80 題減為 50 題，實際回合抓 PDF 時再對）。`parse` 會比對 PDF 表頭的「考試時間」，和設定不同就發 warning；`validate` 依同一規則檢查題數。
- **及格方式**依專技高考醫事人員考試規則第 12 條：各科平均滿 `pass_score`（60）及格；任一科 0 分不及格（`zero_fails`）；科目的 `min_score` 是單科門檻（物治：神經、骨科、心肺小兒未滿 60 不及格；職治：生理障礙、心理障礙、小兒未滿 60 不及格；護理沒有單科門檻）。
- `moex.exclude_title_regex`（選填）：符合的考試名稱略過，例如同一次考試另外補辦的場次（回合相同，題目 ID 會撞）。名稱被網站截斷、看不出是補辦時，改用 `moex.exclude_exam_codes`（考試代碼清單，要加引號）。
- `moex.rounds`（選填）：應有的考試回合，例 `["106-1", "106-2"]`。`validate` 拿它乘上科目查缺卷，多出來的回合也算錯誤；沒寫就不查。新的一次考完要補。
- `paper.essay_points`（選填）：混合卷的申論配分合計，沒寫是 50；中途改制用 `overrides` 蓋過，例 `{from: "115-1", essay_points: 40}`。`validate` 用它抓切錯題，題庫的 `exams.essay_points` 是各題配分加總。
- 科目的 `until`（選填）：停考的科目最後一次的「年-次」，例 `until: "114-2"`。之後的回合不算缺卷，多出來反而報錯；舊卷照收。
- `explain_limits`（選填）：這個類科的 AI 詳解字數上限，可寫 `why_correct`、`why_correct_multi`、`why_others`、`takeaway`，沒寫的用預設（見「詳解生成」）。`why_correct` 比預設大時，寫手提示詞改成不限句數、要求寫出推理與辨析。
- 科目比對取 `match` 對得最長的：一科的名稱可以是另一科的開頭（「社會工作」和「社會工作直接服務」）。
- AI 提示詞的「台灣{類科}國家考試」「{學系}系的資深教師」讀 `name`、`discipline`。`tag.py` 提示詞規則 3–5 的類科專屬例子（解剖跨科、典型次要主題、籠統主題、跨科與留本科例）寫在該類科 `taxonomy.yaml` 的 `tag_prompt`；沒寫的項目提示詞就不放例子。例子裡的主題 code 要在分類表裡（測試檢查）。


## 題庫 JSON（中間格式，進 git）

`data/json/{年}-{次}/{科目}.json`：

```json
{
  "exam": {"id": "108-1-NEURO", "roc_year": 108, "round": 1, "subject_code": "NEURO", "exam_code": "108030",
           "class_code": "311", "paper_code": "4311", "source_q": "...", "source_s": "...", "source_m": "...",
           "answer_sha256": "...", "correction_sha256": "...", "parsed_at": "...", "warnings": []},
  "questions": [{
    "id": "108-1-NEURO-027", "number": 27, "stem": "關於小洞中風…", "options": {"A": "…", "B": "…", "C": "…", "D": "…"},
    "official_answer": "C", "accepted_answers": ["A", "C"], "is_voided": false, "correction_note": "第27題答Ａ、Ｃ給分。",
    "has_figure": false, "figure": null, "figure_kind": null, "page": 5,
    "group_id": null, "group_pos": null,
    "topic": "NEURO-STROKE", "secondary_topics": ["BASIC-ANA-NEU"], "tags": ["lacunar stroke"], "topic_confidence": 0.92, "topic_source": "llm",
    "review_flags": []
  }]
}
```

- `accepted_answers` 是最終承認的答案（可能多個）；送分題為空、`is_voided = true`。`official_answer` 是原公布答案。
- `tags` 是自由標籤（搜尋與顯示用），和主題無關、不參與統計。
- **選項是圖片的題目**（例：113-1-NEURO-031）：選項文字為空字串、附圖是 A→D 由上而下拼好的圖；App 顯示「A（見附圖）」。不手動改 JSON（`parse --all` 會覆蓋，只保留主題標記）。
- SQLite 的完整 DDL 在 `pipeline/build.py`（`schema_version` 只在表結構不相容時 +1）。已安裝的 App 只吃 1：只能往後加欄位、加表，不能改名、刪除或換順序（`tests/test_battle_pool.py` 的 `V1_COLUMNS`）。
- 考試規則（13.4，`class.yaml` 來的）：`exam_rules(class_code, class_name, pass_score, zero_fails)` 一列；`subjects` 加 `min_score`（單科門檻，NULL＝沒有）、`paper_questions`、`paper_minutes`（題庫裡最新一次考試的每卷題數與分鐘，隨機組卷用）；`exams` 加 `duration_minutes`（那份試卷的考試時間）。舊卷的題數以 `exams.question_count` 為準。
- **申論題**：混合卷的試卷 JSON 多一個 `essays`，沒有申論題的卷沒有這個欄位。每題 `id`、`number`、`stem`（含小題，段落以換行分開）、`points`（配分）、`has_figure`、`figure`、`figure_kind`、`page`、`review_flags`。
  - SQLite：題庫裡有申論題才加 `essay_questions` 表（附圖直接放 `figure` 欄；`key_points` 是參考要點，還沒整理是 NULL）與 `exams.essay_points`（申論配分，選擇題滿分＝100 減它）；沒有申論題的題庫結構不變，`schema_version` 維持 1。
  - 參考要點寫在 `data/key_points/{年-次}.md`，一期一檔：`## 題目ID` 開始一題，`# ` 是分組標題（小題或面向，可省），其餘一行一點、不折行、不加項目符號；`> ` 開頭是出處與審核備註，不進題庫。`build` 把去掉備註的文字放進 `key_points`。ID 不存在、放錯考期、標題底下沒有要點、兩點相同，`validate` 是結構錯誤、`build` 會停下（`pipeline/key_points.py`）。
  - 主題：欄位和選擇題相同（`topic`、`secondary_topics`、`tags`、`topic_confidence`、`topic_source`、`alt_topic`），還沒標的題沒有這些欄位；`parse` 重跑會保留。SQLite 放 `essay_question_topics(question_id, topic_code, rank)`，和 `essay_questions` 一起建，不進 `question_topics`。
    - 標記：`tag --export-batches <資料夾> --essays` 一科一個批次檔 `essays_{科目}.md`（跨全部考期），`--check-results`、`--import-results`、`--apply-overrides` 照用；`validate` 的主題檢查也相同。
    - 規則同選擇題，另加：主要主題選配分最多的考點，配分相同或沒寫就選最核心的；其他小題真的在考別的主題才放次要主題。附圖給路徑，讓代理打開看。
  - `question_count`、`question_catalog.json`、`battle_pool.json`、全文搜尋都不含申論題。

## 對戰題目池（`battle_pool.json`）

App 的對戰模式只從這份清單出題，伺服器用它判分。`pipeline.build` 和 `questions.sqlite`、`manifest.json` 一起產生，隨 Release 發布。

- 排除：題組題（`group_id` 不是 null）、送分題（`is_voided`）、有附圖的題（`has_figure`）、題目過長的題。
- 過長＝`stem` 加四個選項文字的字元數超過 150（Python `len`，不去空白、不正規化）。
- 答案可複數的題照收，`accepted_answers` 原樣帶上。
- 每題帶 `chars`（`stem` 加四個選項的字元數，同篩選口徑）：伺服器用它估電腦對手的作答時間，不影響判分。
- 答案被更正 → 下一版 Release 的清單跟著變；題目 ID 不變。
- `questions` 依 ID 排序；`subject_counts` 依科目代碼表的順序。
- 不改 `manifest.json`、`questions.sqlite` 的格式（舊版 App 照常更新）；`schema_version` 不變。

```json
{
  "bank_version": "2026.11.04-1",
  "max_chars": 150,
  "question_count": 7367,
  "subject_counts": {"BASIC": 1250, "INTRO": 1355, "TECH": 1244, "NEURO": 1185, "ORTHO": 1123, "CARDPED": 1210},
  "questions": [{"id": "105-1-BASIC-001", "accepted_answers": ["A"]}]
}
```

（數字是 `2026.11.04-1` 的資料算出來的；`questions` 只示意一筆。）

## 全部題目清單（`question_catalog.json`）

`pipeline.build` 同時產生 `dist/question_catalog.json`，隨 GitHub Release 作為附件發布，供後端檢查題號與選項。從同一批寫入 `questions.sqlite` 的題目產生，包含送分、附圖及題組，依 ID 排序；不含題幹、答案、詳解或作者資料。不改 manifest、SQLite schema 或對戰池。

```json
{
  "bank_version": "2026.11.22-1",
  "question_count": 1,
  "questions": [{"id": "108-1-NEURO-001", "option_count": 4}]
}
```

選項數按鍵計算，空文字的附圖選項也算；現有 SQLite 固定 A–D，因此全部為 4。重複 ID 或不是 A–D 的選項結構會讓 build 失敗。新 schema 若支援其他選項數，需同步調整這項檢查。

發布順序：本機以預定版本執行 `python -m pipeline.build --version <版本>` → 在後端 repo 執行 `npm run prepare-question-data -- <question_catalog.json>`，檢查版本／題數、測試 → 對目標 D1 套 migration，並用同版清單執行選項統計預建腳本直到完成（用到每日寫入預算，大量新題要分日做；細節見後端 `server/README.md`）→ 部署 Worker → 才在題庫 main 打 tag、push 發布 GitHub Release。預部署清單與 Release 必須來自相同題庫 commit、相同版本；其間若改題庫，需重新 build 與更新 Worker。Worker 將清單打包進程式，不會在請求時連 GitHub；新增題目未進清單前上傳會被略過、留言／許願寫入會被拒絕。

## 主題標記

### 複數主題的規則

有些題目橫跨兩個知識點（例：神經科試卷考步態週期的肌肉活動，既是步態、也是基礎學的肌動學），單一主題會讓分類搖擺。

- 每題 **1 個主要主題 + 0–2 個次要主題**。次要主題**只給真的橫跨兩個知識點**的題目；目標全題庫帶次要主題的 **< 10%**（全標結果 1.2%）。
- **低信心不加次要主題**：主要主題拿不準時只給低信心，不拿次要主題當備案（備案會讓只考 X 的題被算進 Y，污染統計）。
- **看考點、情境不算**：考量表內容或計分 → 只標評估主題；考疾病特徵或病程 → 只標疾病主題；題幹出現哪種病人只是情境，不另掛。
- **純解剖跨科**：本科試卷單純問構造或支配範圍（例：食指掌側感覺由哪條神經支配）→ 主要主題放本科（NEURO-PNI）、次要掛 `BASIC-ANA-NEU`；問損傷後的表現就只標本科。
- 主要主題**先看本科**：本科有「專門」涵蓋這個考點的主題就留本科；本科只有籠統或勉強相關的主題（概論類、「基礎與原理」、內外科概論、兒童發展這類大類），而別科有專門講這個考點的主題時，選別科。
  - 跨科例：概論試卷考良性陣發性姿勢性眩暈 → NEURO-VESTIB；心肺小兒試卷考站姿動作控制 → NEURO-BALANCE；骨科試卷考 Kaltenborn 肩關節鬆動 → TECH-JOINTMOB；骨科試卷考小孩腳趾內向 → CARDPED-PED-OTHER；心肺試卷考洗手時機 → INTRO-SAFETY；技術學試卷考 Wernicke 失語症 → BASIC-ANA-NEU。
  - 留本科例：心肺試卷考冠狀動脈分支 → CARDPED-CV-FOUND；骨科試卷考脊椎韌帶扭傷 → ORTHO-LUMBAR；神經解剖 → NEURO-FOUND；食指感覺支配 → NEURO-PNI＋次要 BASIC-ANA-NEU。
  - 跨科的題不另掛本科次要主題。次要主題不限科，但不可與主要主題相同、不可重複。`questions.topic_code` 可以是別科的 code。
  - 規則文字還沒完全抓到人工判斷（2026-10-19）：信心 0.5 且第二候選在別科的 198 題由人工逐題判（改用別科 102 題），模型照規則判同一批只有約一半一致，所以這類題不交給模型重判；信心 0.6 的同型 346 題維持模型結果。
- 資料：JSON 的 `secondary_topics`；SQLite 的 `question_topics(question_id, topic_code, rank)`，rank 0 = 主要、1–2 = 次要。
- 給人看的分類表：[TAXONOMY.md](TAXONOMY.md)（由 `taxonomy/taxonomy.yaml` 產生）。

### 標記流程

模型回傳主要主題、0–2 個次要主題（可跨科，enum 為全部 topic code）、信心分數與 `alt_topic`（第二可能的主題，只存 JSON、給人工審核二選一）。兩種跑法共用同一份提示詞與同一套結果檢查（`tag.apply_result`）：

- **子代理分批（全標用這個，不需要 API key）**：`tag --export-batches` 每份試卷產一個批次檔（提示詞＋分類表＋題目＋輸出格式）→ 一份試卷一個 Sonnet 子代理，只讀批次、寫結果 JSON，不直接改 `data/json` → `tag --check-results <results> --batches-dir <batches> --fix` 收件檢查（每批都有結果檔、題號不缺不多不重複、confidence 是數字、code 都在分類表；有問題結束碼 1）→ `tag --import-results <results> --batches-dir <batches>` 檢查（code 必須在分類表、次要主題清理、缺題列出）後寫進 JSON。
  - 模型常誤植 code（省略科目前綴、大小寫、全形或底線連字號，例 `NEURO-STROKE` 寫成 `STROKE`）。兩個步驟都先用 `tag.normalize_code` 對回分類表：只在後綴唯一對到一個 code（多個時取本科唯一的那個）才改，否則當錯誤，不猜。`--fix` 改回結果檔前把原檔備份到結果資料夾同層的 `raw/`。`data/tagging/` 不進 git。好處：Mac 睡著不影響、多個代理不會同時改同一個 JSON。
- **Claude API + tool use**（enum 限制 code）：備用，需要 `ANTHROPIC_API_KEY`。
- `parse` 重跑會保留 topic、tags、topic_confidence、topic_source、secondary_topics、alt_topic。
- 人工覆寫：`data/review/topic_overrides.csv`（多一欄 `secondary`，用 `|` 分隔）→ `tag --apply-overrides`，寫成 `topic_source = human`、信心 1.0；人工覆寫的題目 `--force` 不會動。
- **信心刻度**：0.95 只可能是這個／0.8 主要是這個／0.6 較核心但另一個也說得通／0.5 兩個同樣合理選較核心的／0.3 拿不準可能標錯。
  審核門檻 `TAG_LOW_CONFIDENCE = 0.45`：只審「可能標錯」的（目標全題庫 ≤ 500 題）；0.5–0.6「兩個都合理」自動接受，想抽查可依 alt_topic 篩。
- **分類表欄位**：每個主題有 `definition`（包含什麼）與選填的 `excludes`（容易混淆、要歸別處的內容，寫成「內容 → 該歸的 code」），App 顯示的名稱只留內容提示。這兩欄連同 keywords 放進標記提示詞（本科主題才放；別科只給 code 與名稱）。
- **全標結果（2026-10-19）**：10556 題子代理＋4 題人工。信心 0.95×4864、0.8×3132、0.6×1870、0.5×663、0.3×26；跨科主要主題 183 題、帶次要主題 129 題；100 個主題都有題目（最少 NEURO-INFECTION 12 題、最多 CARDPED-PED-NEURO 302 題）。

## 交付檢查

- `fetch`：同一回合有兩場考試都有本類科就停下，不改 `index.json`；沒有本類科的候選場不影響既有回合。
- `parse`：試題和答案檔、更正檔要是同一場（年次、是否補考）、同一科（科目名稱、試題代號），不符就丟錯、不寫 JSON（`answers.identity_problems`）；一年只辦一次的考試名稱沒有「第X次」，改比年次。
- `validate`：缺卷、多出來的回合、非送分題沒有答案都是結構錯誤；有申論段卻沒有申論題、申論題號不連續、配分合計和 `class.yaml` 不同（預設 50）也是；`exam.warnings` 一則一列進審核清單，id 是試卷 id。
- **掃描卷**（沒有文字層）：人工謄成 `data/manual_text/{年-次}/{科目}.txt`，`parse` 就讀它、不抽 PDF 也不裁圖；答案仍來自答案檔。第一行 `sha256: <原卷 PDF 的雜湊>`，不符就丟錯。其餘同 `--dump`：`=== PAGE n ===` 分頁、表頭照抄、題號寫 `N.`、選項寫 `A.`～`D.`；每個題幹、選項各一行不折行，共用題幹自成一行、放在兩題之間。改了謄本要用 `parse --only` 重跑。
- **抽不出來的公式與表格**：`data/review/text_overrides.csv`（`id,field,text,pdf_sha256`），`field` 是 `stem` 或 `A`～`D`（申論題只能改 `stem`）。`parse` 最後套用，`--all` 重跑也保留；附圖的內容題幹或選項已經有文字時，`field` 填 `figure`、`text` 填 `remove` 拿掉附圖（不要直接改 JSON，重跑會回來）。原卷雜湊不符、id 或欄位不對、文字空白都丟錯。根號、分數線、上橫線和部分數學字型的符號會**無聲消失**，含公式的卷子要對原卷畫面看。

## 人工審核

- `validate` 產 `data/review/review_queue.csv`；審過的記在 `data/review/reviewed.csv`（id, reasons, reviewed_at, note），**同 id 同原因**下次不再列出，原因變了（例如重新 parse 多了新問題）會再出現。
- 主題審核不靠這個：人工改過或確認過的主題寫進 `topic_overrides.csv`，本來就不會再進清單。

## 答案更正

考選部可能在公布答案後再公告更正，甚至更正多次。`fetch` 每次執行都重新掃描最近 4 回合的結果頁、重抓 S/M 檔比對 sha256；有變動寫 `changes.log` 並標 `needs_parse`，`parse` 保留既有主題標記、只更新答案欄位。

- 「除未作答者不給分外，其餘均給分」= 四個選項都算對、未作答算錯（不是送分）；`is_voided` 只用於「一律給分」。
- 更正備註措辭不固定，`answers.py` 的 regex 涵蓋目前看過的寫法；解析不了的標 `needs_review`。

## 詳解生成

每題一則 AI 寫的三段詳解，隨題庫一起發布；App 離線顯示，並標示「AI 產生，可能有誤」。審稿沒通過的題分兩種：推理有錯、格式不符的不進 SQLite，App 就沒有詳解鈕；只有盲解不符或答案有疑義的進 `explanations_flagged`，App 照出並在背面加標示（見「流程」）。

### 範圍與格式

- 範圍：全部收錄年份（`EXPLAIN_MIN_YEAR = 105`，2026-11-03 起）。送分題、多正解、題組、附圖題都生成。
- 三段（JSON 欄位）：`why_correct`（為什麼是這個答案，2–3 句、≤ 120 字；多正解 ≤ 160 字）、`why_others`（其他每個選項各一句為什麼不對，`{"A": "…"}`，只含非正解選項、每項 ≤ 40 字）、`takeaway`（考點或記法一句，≤ 50 字）。
  - 字數算法（`explain.text_len`）：中文字與標點各算 1，一個英文單字或一串數字算 1，空白不算。預設上限在 `config.py`（`EXPLAIN_LIMITS_DEFAULT`），類科可用 `class.yaml` 的 `explain_limits` 蓋過。格式檢查容許超過上限 20%（`EXPLAIN_LENGTH_TOLERANCE`；120 → 144、160 → 192、40 → 48、50 → 60），給寫手的提示仍寫原上限。人工詳解（`source = human` 且 `label` 不是 `ai`）不限字數，上限只當建議值。只因格式不通過的題，規則放寬後變合格的會自動重跑（沒審過，不能直接改成通過）。
- 精確細節（量表第幾項、清單項數、天數或年齡範圍）沒把握就不寫；考點不列不完整的清單（試跑時審稿者擋下的錯多半是這類）。
- 繁體中文，專有名詞第一次出現附英文；一般詳解不引用書名、頁碼、指引年份。標示【爭議】的詳解依下節附上已查證的出處。詳解不出現「AI」「我」「考選部指出」。
- 特殊題：送分題 `why_correct` 寫「考選部公告一律給分」＋爭議點、`why_others` 可空；多正解每個承認答案各說一遍、`why_others` 只含未承認的選項；答案被更正的以 `accepted_answers` 為準、可提一句原公布答案為何不對；題組整組題幹背景一起給、每題各一則；附圖題把圖一起給（寫手與審稿者都看），題組裡掛在前面題目的附圖也一起給、標「同組第 N 題的附圖」（`explain.figure_sources`；2026-11-04 補，之前後面的題看不到前題的圖，19 題重做後 18 題通過）。

### 【爭議】詳解的參考資料

- 凡標示【爭議】的詳解，初稿、改寫與人工修訂都必須附來源。多正解或送分本身不代表有爭議。
- 在 `why_correct` 先交代官方採計方式，再用【爭議】說明有疑義的選項與理由，緊接 `〔來源：…〕`。簡短出處須能離線辨識，例如論文 DOI，或規範名稱及條號，並計入原字數上限（人工詳解不限）。保留 `accepted_answers` 與 `is_voided`，不因爭議改變計分。
- 詳解 JSON 另以 `references` 陣列保存至少一筆完整來源。每筆包含 `title`（資料名稱）、`url`（原文或 DOI 永久連結）、`locator`（適用版本及章節、條號、頁碼或研究段落）、`note`（支持哪項主張及其限制）。每個爭議點都要能對應到來源。
- 離線檢查涵蓋三段詳解。任何一段出現【爭議】，都會檢查 `why_correct` 的標示順序與簡短出處、`references` 每筆必填文字及 HTTP(S) 網址格式。缺漏時，生成與匯入判為格式錯誤；已標 `pass` 的詳解會使 `validate --strict` 和直接執行 `build` 失敗。完整來源保存在詳解 JSON，SQLite 沿用三段文字，保留簡短出處。
- 離線檢查不連線。審稿時逐筆核對原文，優先使用主管機關公告、原始研究或專業教材。法規題核對考試當時適用的版本。官方答案只能證明採計方式，不能單獨作為爭議主張的依據。
- 缺來源、無法查證或原文不支持主張時，詳解不得發布，交人工複核。補上來源後仍須依原流程審稿；`answer_disputed` 不會因附有來源而自動通過。

### 流程（`python -m pipeline.explain`，Claude API，需 `ANTHROPIC_API_KEY`）

每題三個呼叫，走 Message Batches API（半價、不佔前景）。第一批送全部寫手與盲解（互不依賴），完成後第二批送比對。
三個呼叫都用 tool use 固定輸出欄位（`strict: true`）；Opus 5.5 不接受強制 `tool_choice`，所以用 `auto`、提示詞指定工具，沒呼叫工具當該呼叫失敗。

1. **寫手**：題目（＋題組背景、附圖）、`accepted_answers`、`correction_note`、主題名稱 → 照格式輸出 JSON（tool use 限制欄位）。
2. **審稿者盲解**：只給題目（＋附圖），**不給答案與詳解** → 回 `answer`（可多個）與 `confidence`。
3. **審稿者比對**：再給 `accepted_answers`、自己的盲解結果與寫手的詳解 → `verdict`：`pass`／`reasoning_error`（推理或事實有錯）／`answer_disputed`（認為官方答案本身有問題），附一句理由。寫手輸出格式不合格（缺選項、超過字數）的題不送比對，直接不通過。

通過＝盲解答案 ⊆ `accepted_answers`（送分題不比答案）**且** `verdict = pass` **且**格式合格。其餘 `status = rejected`，原因（`review.fails`：`blind_mismatch`／`reasoning_error`／`answer_disputed`／`format`）留在 JSON 給人工看。
某個呼叫在批次裡出錯（errored、沒呼叫工具）→ 寫手有產出就存成 `pending`，下次執行自動重跑三個呼叫。

- 模型：`EXPLAIN_MODEL`（`config.py`）；寫手與審稿者同一個模型但各自獨立對話。思考深度 `EXPLAIN_EFFORT`（預設 `medium`，可用環境變數覆蓋）。
- `--dry-run` 只印會送出的題數與第一題的三個提示詞；`--limit N` 最多送 N 題；`--years 113-115` 只做這幾年。
- 續跑：批次 id 與中間結果存 `data/explanations/.batches/state.json`（不進 git）；中途斷掉再執行一次就從斷掉的批次接續（不重送），跑完改名成 `run-<時間>.json` 留底。
- 先用 `--only 114-2/NEURO` 跑一份試卷看品質與用量，再全跑。`--force` 重跑已通過的題；人工寫的（`source = human`）不會被動到。
- 重生成條件：JSON 存的 `answers_hash`（`sha256("{排序後的 accepted_answers 以逗號連接}|{is_voided 0/1}")` 前 12 碼）和 `data/json` 現況不同（答案被更正）→ 下次執行自動重寫、重審。`rejected` 且 hash 一致的不會自動重跑（改了提示詞要重跑用 `--force`）。

### 子代理分批（不需要 API key；`python -m pipeline.explain_batches`）

規則、提示詞、通過條件都和 API 版相同，只是三個角色各自是一個子代理批次，結果寫成 JSON 檔再匯入：

1. `--export DIR --years 105-109 [--only 110-1/NEURO] [--limit N] [--force] [--batch-size 40] [--ids a,b,c --batch-name 名字]`（`--ids` 只做這幾題、一律重做；`--batch-name` 讓這幾題跨試卷合成一批）：每份試卷切成 40 題一批（`<年-次>_<科目>_<序號>`），產生 `DIR/writer/*.md`（題目＋答案＋主題）與 `DIR/blind/*.md`（**只有題目**），附圖轉成 `DIR/figures/<id>.png` 讓子代理用 Read 看；`DIR/manifest.json` 記每批的題目 id 與 `answers_hash`。
2. 一批一個子代理（寫手與盲解互不依賴，可同時開）：只讀那份批次檔與附圖，結果寫到 `DIR/results/<角色>/<批次>.json`（`{"batch": …, "results": [{id, …}]}`；寫手的 `why_others` 是 `{"A": "…"}` 物件）。盲解的批次檔沒有答案，子代理也被要求不讀題庫與其他檔案。
3. `--export-check DIR`：寫手格式合格、盲解有結果的題才產生 `DIR/check/*.md`（含承認答案、盲解結果與待審詳解）；格式不合格的直接不通過。再開一批子代理審。
4. `--import DIR [--model 標示]`：三種結果合併、照同一套 `judge` 判定後寫進 `data/explanations`；缺題、多題、格式不對只列警告、那題不寫（重跑那份批次再匯入即可）。寫手有、審稿還沒有的題先存成 `pending`。
   `model` 欄位預設 `subagent writer=sonnet review=opus`（2026-11 跑 105–112 用的組合：寫手 Sonnet、盲解與比對 Opus）。
   一次最多開 20 個子代理；寫手一批約 1.5–2 分鐘，盲解與比對約 0.5–1.5 分鐘。匯入前先重跑一次 `--export-check`（新完成的寫手＋盲解才會有比對批次），`--import` 可重複執行，結果檔沒變的題只會更新 `generated_at`。

用這個方式跑的結果：110–112 年（2,880 題）通過 2,581（90%）、不通過 299（推理有錯 167、盲解答錯 153、官方答案有疑 32，一題可能多個原因）；105–109 年（4,800 題）通過 4,308（90%）、不通過 492（推理有錯 292、盲解答錯 230、官方答案有疑 54、格式 3）。113–115 年用 API 版（Opus 5.5）通過率約 91%。第一輪十年合計 10,560 題、通過 9,505。

**改寫輪**（`--export-retry DIR`，之後一樣 `--export-check`、`--import`）：第一輪不通過的題裡，只有「格式」或「推理有錯」（盲解答對、答案沒疑慮）與 `pending` 的題再做一次（`explain.retryable`）。寫手批次檔多附上一版詳解、審稿意見與格式問題，要求針對意見改寫、沒把握的數字與清單直接刪掉；盲解與比對重跑，不沿用舊結果；通過條件不變。批次跨試卷、名叫 `retry_<序號>`；又沒通過的題 `review.previous` 留上一版的審稿意見。
2026-11-04 跑了 511 題（寫手改用 Opus）：通過 459（90%）、不通過 52（推理有錯 22、盲解答錯 23、官方答案有疑 11）；加上題組附圖補給後重做的 19 題，十年合計通過 9,967（94%）。剩下的不通過大多是盲解答錯（詳解本身審過）與官方答案有疑，前者可考慮多次盲解取多數（規則要先定好、不是跑到對為止），後者留人工。
2026-12-25 重寫原本完全不顯示的 116 題（含「推理有錯＋盲解答錯」）中的 92 題：法規題對過原文，**盲解沿用第一次的結果、不重跑**（為什麼：重跑等於試到答對為止），比對由獨立子代理重審；通過 13、改帶標示 79。其餘 24 題找不到官方答案的依據，留人工。

### 資料

- `data/explanations/{年}-{次}/{科目}.json`，進 git（build 要能重現）；`parse` 不碰這個目錄。檔案是 `{"exam_id": "114-2-NEURO", "explanations": [...]}`，依 id 排序、一題一筆：

```json
{"id": "114-2-NEURO-027", "status": "pass", "source": "llm", "model": "…", "generated_at": "…",
 "answers_hash": "…",
 "why_correct": "…", "why_others": {"A": "…", "B": "…", "D": "…"}, "takeaway": "…",
 "review": {"blind_answer": ["C"], "blind_confidence": 0.9, "verdict": "pass", "reason": "…"}}
```

  不通過的 `review` 另有 `fails`（原因代碼）與 `problems`（格式問題、批次錯誤）。

- `status`：`pass`／`rejected`／`pending`（寫了還沒審完）。人工改寫：直接改三段、`source` 設 `human`、`status` 設 `pass`（答案被更正後要人工改內容並更新 `answers_hash`）；`source = human` 的題 AI 不會重寫。
- 人工改寫另有兩個選填欄位：
  - `label`：`human`＝App 標「人工詳解」；`ai`＝人工只改了錯字，App 照舊標 AI 產生。沒有這欄的 `source = human` 視為人工詳解。
  - `show_references`：`true` 才把 `references` 放進題庫給 App 顯示，沒有這欄視為 `false`。一般詳解（不只【爭議】）也可以附參考資料；開了顯示就要至少一筆，而且名稱、網址、章節都有。`note`（說明）選填，沒寫時 `refs` 裡是空字串；【爭議】題每筆仍必填。
- `build` 只把 `status = pass` 且 `answers_hash` 與現況一致（答案沒被更正過）的題寫進 SQLite `explanations(question_id, why_correct, why_others, takeaway, model, generated_at)`；`why_others` 存 JSON 字串。`schema_version` 維持 1（舊 App 不讀這張表照常可用）。manifest 加 `explanation_count`。
- 不通過、但 `review.fails` 只有 `blind_mismatch`／`answer_disputed` 的（人工結論不是 `exclude`、`rewrite`）寫進另一張 `explanations_flagged`，多一欄 `flags`（逗號分隔），App 顯示時加標示；`reasoning_error`、`format` 照舊不收錄（`explain.display_flags`）。答案被更正的一樣不收錄。數量記在 `meta.flagged_explanation_count`，manifest 不加欄位。Release 說明的詳解題數與增減算兩張表的合計。「本版更新」拿上一版的 SQLite 逐題比，寫出改了幾題題目、詳解、主題；人工詳解的題數分開寫。
- 人工詳解或開了參考資料的題，另寫進 `explanation_extras(question_id, is_human, refs)`；`refs` 是 JSON 陣列 `[{title,url,locator,note}]`，沒開顯示就是 NULL。只放 App 看得到詳解的題；舊 App 不讀這張表，`schema_version` 不變。
- `validate` 檢查：會顯示的詳解（含帶標示）的 `label`、`show_references` 與開了顯示的參考資料；status 合法、題目存在；`status = pass` 的欄位齊、字數上限（人工詳解不檢查）、`why_others` 的 key 都是該題存在且非正解的選項、非送分題每個非正解選項都有（以上錯了算結構錯誤，`--strict` 會失敗）；`pass` 的 `answers_hash` 與現況不一致 → 審核清單（原因 `explanation_stale`）。

## 考選部網站與 PDF（2026-10 觀察）

- 結果頁 `wFrmExamQandASearch.aspx?y=<西元年>&e=<考試代碼>`；考試代碼每年不同（108030、113020、115090…），含「物理治療師」的考試每年兩個（第一次約 1–2 月、第二次約 7 月），從下拉選單解析。105 年考試名稱是「物理職能呼吸治療師」（`class.yaml` 的 `moex.exam_title_regex`）。
- 檔案 `wHandExamQandA_File.ashx?t=<Q|S|M>&code=&c=&s=&q=1`，`t=M` 是更正答案，只在有更正時出現；科目參數 `s` 不固定（11/22/…或 0701/0702/…），依科目名稱對應。
- **兩種卷面格式**：逐卷看 PDF 內容判斷（`paper_format.is_paper_format`），不看年份或類科。
  - 電腦格式：題號 `N.`、選項 `A.`～`D.`，各自起一行。
  - 紙筆格式：選項代號是私用區字元 `U+E18C`～`U+E18F`（A～D），一行可能有多個選項；題號沒有句點，印在內文左邊的獨立欄。各卷的內文位置不同，所以用相對位置：內文 x0＝以 A 代號開頭的行最常見的 x0，題號印在它左邊 16～27pt，程式以 12pt 為界；只偏左幾點的是歪掉的續行，不是題號。
  - 申論與選擇混合的試卷分兩段解析。申論題（`paper_format.split_essays`）：題號「一、」（紙筆）或「1.」（電腦）要和「甲、申論題部分」標題切齊而且連號；小題是私用區字元「㈠」（U+E129 起，轉成「（一）」）或「（一）」。配分寫成「（10 分）」或「（每小題 5 分，共 15 分）」，全部加總是 50（社工 115-1 起是 40）。
  - 選擇題從「乙、測驗題部分：」（紙筆）或「二、測驗題」（電腦）之後開始解析。申論也用 `1.`、`2.` 編號，不跳過會被當成選擇題。有申論卻找不到選擇題段標題 → 0 題並發 warning。每頁頁首的 4 或 5 碼代號（5 碼是申論卷）都濾掉。
  - 紙筆格式的共用題幹（「請依上文回答第 11 題至第 13 題」）印在兩題之間：選項折行會內縮、共用題幹從內文 x0 開始，依此切開，接到該組第一題的題幹前；沒寫範圍、範圍超出題數或和別組重疊（這兩種不分組）、起點不在內文或題號欄（可能混到選項 D 的續行）、題號重複，都發 warning。附圖範圍也從共用題幹算起。
  - 紙筆格式的英文單字間只留約 2pt、沒有空白字元：英數字之間空隙 > 1.5pt 就補空白（`parse.PAPER_WORD_GAP`），否則黏成「SAnode」。中英數之間的細縫、標點與上標前面不補。
  - 紙筆格式的表格是分段的細線（三線表沒有直線），由 `parse.ruled_tables` 從左右緣對齊的橫線找出範圍再裁圖；只有兩條橫線時還要有直的框線（可能只是兩行底線）。
- 試題 PDF 文字層完整；部分年份字型把常用字映射到康熙部首區段（⽤ → 用），`textnorm.fix_radicals` 處理。
- 答案 PDF 是 20 題一列的全形字母；更正檔用 ＃ 標記並在備註說明。
- 圈號字型壞掉（①–⑥ 被對到西里爾字母 U+045B–，pdfplumber 直接丟掉）→ 由 PyMuPDF 取回位置補回；疊印粗體 → 抽字前 `dedupe_chars()`。每頁比對兩個抽取器的圈號數，不一致就發 warning。
- **附圖**：以「題目範圍內有圖形/圖片物件」判定（不靠「如下圖」提示字），範圍從本題題號到下一題題號、可跨頁，多頁時上下拼成一張（`figure_kind = graphic_multipage`）。存 WebP 品質 85、2 倍解析度（全寬約 1100px），十年約 7 MB，進 SQLite `figures` 表。有提示字但找不到圖形 → 不裁圖、進審核清單。
  - 裁切框：圖形範圍外擴 8pt 留白，但碰到圖外的文字行（圖下方的選項 A、圖上方的題幹最後一行）就收回到那行之外（`parse.trim_clip`）；圖片框壓進文字行 ≤ 3pt 也算圖外。跟圖垂直重疊的字（圖旁標籤、選項照片的 A/B 代號）不動。
  - 選項代號（「A.」）框進附圖（`parse.include_option_labels`）時，上下放寬不越過本題範圍（本題題號到下一題題號）與圖上下別題的題號行（107-2-TECH-076 曾把第 77、78 題框進來）。
  - 題目範圍內只有墊在文字底下、沒有框線的白色方塊時不算有圖（`parse.is_invisible`）。
  - 附圖被切成上百條 1pt 圖片 → 先合併（`merge_strips`）。
- **抽字的其他坑**（對照表在 `class.yaml`，各類科一份；遇到沒見過的會發 warning）：
  - 行內圖片字：字被印成小圖片（多半是「𧿹」＝拇），依圖片 MD5 換回文字（`GLYPH_IMAGES`）。行內公式也可能是圖片（V̇/Q̇、PaCO₂…，寬 20–75pt、高 16–18pt）：已知 digest 不論大小都當字；一行字高度（< 19pt、寬 < 120pt）但沒見過的發 warning。
  - CJK 部首補充區（⻑ ⺠ ⻄）NFKC 不處理，`textnorm._RADICAL_SUPPLEMENT` 手動對照；validate 會把殘留的部首字列進審核清單。
  - 壞字形：105–107 年少數字用 Gulim 排、cmap 壞掉只剩 U+FFFD（例：105-1 INTRO 第 60 題「不是」的「不」消失、題意相反），依「字型:gid」換回（`BROKEN_GLYPHS`）。私用區 U+EEE7 → 拇；C1 控制碼刪除。
  - 圈號字碼表錯：106-1、107-1 有幾份把 ③④ 標成 ①②，兩個抽取器都讀到一樣的錯字、數量也對。MingLiU／PMingLiU 的 ①–⑩ 字形編號固定是 33627–33636，依編號換回（`fix_circled_by_glyph`）。選項相同或「①①」這種組合會發 warning。
  - 畫出來的根號、分數線不是文字，抽字後會消失（√20 → 20），沒有自動檢查；有公式的卷要看原卷。
  - 清理後還有私用區字元就發 warning；對過原卷才加進 `textnorm._PUA_FIXES`。
  - 上下標：字級較小且偏移的英數字換成 Unicode 上下標並拉回同一行（`normalize_scripts`，H₂O、FEV₁、Ca²⁺）；沒有對應 Unicode 的整段保持原字。
  - 選項代號與文字被拆成兩行 → 該頁放寬 y_tolerance 重抽；疊印字字級有浮點誤差 → dedupe 只比字型。
  - 英文旁的彎撇號一律換直撇號（中文字型會顯示成全形）。
  - **折行**：PDF 一行排不下就換行，題幹與選項裡留的 `\n` 由 `textnorm.join_wraps` 接回（App 照原樣顯示換行）。一次折行＝夾著換行的空白（半形、tab、全形空格、連續換行、CR 都算）。規則：兩側都是 ASCII 補一個空格；中文、全形標點、中英數相鄰直接接；詞內連字號與斜線後直接接，獨立連字號（`Toddlers -`）與行尾的 `×` 前面有空白就保留一格；下一行是 ①–⑩ 補一格，但接在 ①–⑩ 或頓號後直接接；結合符號（V̇ 的結合點）看它附著的字。原卷有意分行（清單、公式各占一行）的題列在 `parse.KEEP_BREAKS`（題號 → 欄位 → 下一行開頭的字串），那幾處換行保留；新增前先用 `--dump` 確認原卷。
- **題組**：`parse.assign_groups()`——題幹以「承上」開頭 → 與上一題同組（可連續）；題幹含「回答以下／下列 N 題」→ 本題起連續 N 題同組；題幹含「第 N 題至第 M 題」且 N 是本題 → 本題到第 M 題同組；兩種寫法都要末題存在、範圍內沒有另一組的開頭，否則不分組並發 warning。`group_id` 是組內第一題的 id，`group_pos` 從 1 起算；validate 檢查題組連續、編號正確。「承上題，此圖…」這種題幹直接提到圖的，共用前題的圖（`figure_kind = inherited`）。105–115 年共 67 組 139 題。
