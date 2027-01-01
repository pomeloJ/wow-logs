# 伺服器資料庫從 SQLite 換到 PostgreSQL：實作規劃（2026-12-29）

這份文件寫給**另一個對話來實作**。站長已經決定做法，照這裡做就好；有寫「問站長」的地方才停下來問。

## 一、站長決定的做法

1. 站長會在區網現有的 PostgreSQL 開好帳號和資料庫。
2. **伺服器照舊用 SQLite**，同時讓**全部測試也能對 PostgreSQL 跑一遍**。
3. 兩邊的測試都沒問題了，才把正式資料轉過去。
4. **保險**：轉換時，先把資料完整存成檔案，確認檔案沒問題才開始塞進 PostgreSQL。塞入失敗時，原本的資料還在，可以重來。轉換期間伺服器收到的新資料，也另存一份成檔案。

## 二、範圍

- **要轉**：伺服器的主資料庫 `data/adventure.db`（約 615MB，2026-12-29）。
- **不轉**：遊戲資料 `data/world.db`。它是匯入工具產生的唯讀檔案，每次重匯入都會整份重建，留在 SQLite 最簡單。程式裡 `world.py` 那一套不用動。
- 同步程式（`agent/`）和插件（`addon/`）都不用動。同步程式本地有待送佇列，伺服器暫停時會自己重試，事件有 event_id，重送不會重複。

## 三、現況盤點（2026-12-29，`server/app/`）

| 項目 | 數量 | 處理方式 |
| --- | --- | --- |
| 開主資料庫連線的地方 | 1 處：`main.py` 的 `db()` | 從這裡換成可以選 SQLite 或 PostgreSQL 的連線 |
| `conn.execute` 類呼叫 | 約 917 處，參數都是 `?` | 在連線包裝層把 `?` 轉成 `%s`，不用逐一改 |
| `INSERT OR REPLACE` | 35 處，13 個檔 | 改成 `INSERT ... ON CONFLICT (...) DO UPDATE SET ...` |
| `INSERT OR IGNORE` | 11 處，8 個檔 | 改成 `INSERT ... ON CONFLICT DO NOTHING` |
| `ON CONFLICT` | 16 處 | 兩邊都通，檢查衝突欄位有寫清楚就好 |
| `PRAGMA` | 24 處，13 個檔 | 多數是「檢查欄位在不在再 ALTER」，改成共用的 `columns(conn, table)` 小函式，兩邊各自實作 |
| `executescript`（建表） | 16 處，14 個檔 | 建表語法調成兩邊都通（見下） |
| `rowid` | 14 處，6 個檔 | 改用明確的主鍵，或加一個自己的排序欄位 |
| `INTEGER PRIMARY KEY` | 8 處 | PostgreSQL 要用自動編號（`GENERATED ... AS IDENTITY` 或 `BIGSERIAL`）；`lastrowid` 有 2 處（`lore.py`、`studio.py`），改用 `RETURNING id` |
| `COLLATE NOCASE` | 1 處 | 改成比較時兩邊都 `lower()` |
| `sqlite3.Row`（用欄位名取值） | `main.py` 設定 | PostgreSQL 用 `psycopg` 的 dict_row，包裝成同樣「用名字和位置都能取」的列 |
| SQL 裡的 `strftime(` | 先查清楚：大多數是 Python 的 `datetime.strftime`，不是 SQL | SQL 裡真的有用的，改在 Python 算好再傳進去 |

SQLite 版本：伺服器 3.37.2（支援 `ON CONFLICT ... DO UPDATE`），本機 3.45.1。

**看不到的風險**：SQLite 對型別很寬鬆，例如數字塞進文字欄位也會收，PostgreSQL 不會。測試對 PostgreSQL 跑的時候才會冒出來，冒出來就照實修，不要用轉型硬蓋掉。

## 四、步驟

### 步驟 0：連線資訊（站長提供）

- 連線字串放在伺服器的 `/etc/adventure-hub/pg.env`（`AH_PG_URL=...`），測試用的放在開發機的環境變數 `AH_TEST_PG_URL`。
- **不放進 git、不寫進程式、不印在畫面或對話裡**，跟現有的 API token、Mira key 一樣處理。
- 測試用另一個資料庫（或另一組 schema），不要跟正式的混在一起。
- 新增相依套件 `psycopg[binary]`（psycopg 3）到 `server/requirements.txt`。

### 步驟 1：連線包裝層

- 新增 `server/app/dbconn.py`：
  - `connect(url)` 依網址選 SQLite 或 PostgreSQL，回傳介面一樣的連線。
  - 提供 `execute`、`executemany`、`executescript`、`fetchone`、`fetchall`、交易（`with conn:`）。
  - 參數 `?` 轉 `%s`，要避開字串裡的問號。
  - 列可以用名字和位置取值。
  - `columns(conn, table)`：回傳欄位名清單，取代 `PRAGMA table_info`。
- `main.py` 的 `db()` 改用它。預設還是 SQLite，正式環境**這一步不切換**。
- `PRAGMA journal_mode=WAL`、`foreign_keys=ON` 只在 SQLite 時做。

### 步驟 2：把 SQL 改成兩邊都通

- 逐檔改第三節表裡的項目。一個檔改完就跑一次那個檔的測試，再往下。
- 建表語法統一：
  - 型別只用 `TEXT`、`INTEGER`、`BIGINT`、`REAL`。
  - 自動編號欄位依資料庫給不同寫法（在 `dbconn` 提供一個常數或小函式）。
  - 不依賴 SQLite 的隱含 rowid。
- 時間照舊存 ISO 文字（`2026-12-29T02:12:36Z`），不改成時間型別，免得兩邊行為不同。
- JSON 照舊存文字。

### 步驟 3：測試兩邊都跑

- `tests/conftest.py` 加一個選項，例如 `--db=postgres` 或環境變數 `AH_TEST_DB=postgres`：
  - 每個測試開一組新的 schema（`CREATE SCHEMA t_<隨機>`，設定 `search_path`），測完刪掉，彼此不干擾。
  - 測試裡直接用 `sqlite3` 或讀 `.db` 檔的地方，改走同一個連線包裝。
- 預設跑法不變（SQLite），平常的 `.venv/Scripts/python -m pytest -q` 照舊。
- **完成標準**：同一份測試，SQLite 和 PostgreSQL 都全部通過。2026-12-29 時有 483 個。

### 步驟 4：守門測試

- 加一個測試掃 `server/app/*.py`，找 SQLite 專用語法：`INSERT OR`、`PRAGMA`（`dbconn.py` 裡的例外）、`rowid`、`COLLATE NOCASE`、`lastrowid`。
- 找到就失敗。這樣步驟 2 改完之後，新程式不會再寫回去。

### 步驟 5：轉換工具（先存檔，再塞入）

新增 `scripts/sqlite_to_pg.py`，在伺服器上跑，分成三個指令。

1. **`export`：只讀 SQLite，把每張表存成檔案**
   - 用 SQLite 的備份 API 先複製一份快照，從快照讀，不碰正在用的檔案。
   - 每張表一個 `<表>.jsonl.gz`，一列一行 JSON。
   - 另外一個 `manifest.json`：每張表的列數、欄位、每個檔案的 SHA-256、匯出時間。
   - 存到 `/root/pg-migrate/<時間>/`。**先 `df -h /` 確認空間**：資料庫約 615MB，壓縮後應該小很多，但要留足空間。
2. **`load`：從檔案塞進 PostgreSQL**
   - 只讀第 1 步的檔案，不讀 SQLite。先核對 SHA-256，不對就停。
   - 一張表一個交易，失敗就那張表整個回滾，其他表不受影響。
   - 可以只重跑失敗的表（`--table`）。
   - 大表（戰鬥紀錄 combat_hits 約 465MB、events 約 85MB）分批送，用 `COPY` 或 `executemany`。
   - 自動編號欄位塞完後，把序號調到最大值之後。
3. **`verify`：核對**
   - 每張表的列數要跟 manifest 一樣。
   - 每張表抽樣比對內容：隨機 100 列，加上主鍵最小和最大的列。
   - 全部對上才算成功。

- 每個指令都有 `--dry-run`：只說會做什麼，不寫入。
- 轉換失敗時，**SQLite 原檔和匯出的檔案都還在**，修好再從 `load` 重來。

### 步驟 6：轉換期間收到的資料也存一份

- 伺服器加一個開關（環境變數，例如 `AH_SPOOL_DIR`）。開著的時候，`/api/v1/events/batch` 和其他會寫入的上傳端點，收到的內容**先追加寫進一個 JSONL 檔**，再照常寫資料庫。
- 再寫一個 `replay` 指令，把這些檔案依序重送進資料庫。事件有 event_id，重送不會重複；其他端點要確認也一樣能安全重送，不能的就列出來問站長。
- 轉換前先打開這個開關，轉換完、確認穩定一週後再關掉，檔案保留到站長說可以刪。

### 步驟 7：正式切換（先問站長時間）

照現有的 Windows 部署規則做，不用 `scripts/deploy-server.sh`：

1. 先確認沒有冒險動態正在寫：`feed_posts` 裡 `(state='writing' and caption is null) or redo=1` 要是 0。
2. 確認協作平台同步沒在跑。
3. 打開 spool 開關，停止伺服器。這段時間同步程式會排隊重試。
4. `export` → `load` → `verify`。
5. 伺服器設定改成連 PostgreSQL（`AH_DB_URL` 或同等設定），啟動，`curl /api/v1/health`。
6. 看日誌和協作平台同步跑一兩輪，確認沒有錯誤。抽看網站幾頁：冒險動態、居民卡、背景知識。

**退回**：SQLite 原檔一直不動。切回只要把設定改回 SQLite、重啟。

退回後，切換之後收到的資料在 spool 檔裡，用 `replay` 補進 SQLite。

## 五、規矩

- 連線字串、密碼、token 不進 git、不寫進程式碼、不在對話裡印出來。
- 不動 `.env` 和 `data/`，只透過 API 和備份讀它們。轉換工具只讀 SQLite 快照。
- 硬碟：先看 `df -h /`。2026-12-28 硬碟被堆積的備份塞滿過。匯出檔和自己做的備份，確認不需要後只留最新兩三份，其他 `/root` 的東西不要碰。
- 改完的程式照專案慣例：fetch 之後直接 commit、push 到 main，commit 訊息最後加 Co-Authored-By 那一行。部署照上面步驟 7 的規則。
- 中途發現這份規劃有做不到或不對的地方，先問站長，不要自己改做法。

## 六、完成的樣子

- [x] 測試在 SQLite 和 PostgreSQL 都全部通過。
- [x] 守門測試會擋下新的 SQLite 專用語法。
- [x] `export`、`load`、`verify`、`replay` 都可以用，在測試資料上演練過一次完整轉換和一次退回。（2026-12-30 用正式資料演練過轉換，見實作紀錄；退回只在測試資料上演練過）
- [x] 站長同意時間後正式切換，`verify` 全部對上，網站和同步正常。（2026-12-30 切換；切換後還沒看到同步程式上傳，見實作紀錄）
- [ ] 切換後一週穩定，再跟站長確認要不要關 spool、刪掉舊的匯出檔。

## 七、實作紀錄

### 步驟 1、2 做完了（2026-12-29）

- `server/app/dbconn.py` 是唯一知道兩種資料庫差別的地方。其他檔案的 SQL 兩邊都通，照舊用 `?`。
- 切換開關是 `AH_DB=postgres`（網址在 `AH_PG_URL`）。只設網址不會切換。
- 伺服器已經可以在 PostgreSQL 上啟動、收事件（`tests/test_postgres_server.py`）。其他功能在 PostgreSQL 上還沒測，是步驟 3 的事。

跟第二、四節寫的不一樣的地方：

- **型別**：SQL 裡照舊寫 `INTEGER`、`REAL`，連 PostgreSQL 時 `dbconn` 會換成 `BIGINT`、`DOUBLE PRECISION`。原因：SQLite 的 `INTEGER` 是 64 位元、`REAL` 是雙精度；PostgreSQL 的 `INTEGER` 放不下毫秒時間（戰鬥紀錄的 `ts`），`REAL` 只有一半精度（座標、傷害數字會變）。有測試守著：PostgreSQL 上所有欄位只能是 `text`、`bigint`、`double precision` 三種。
- **`LIKE`**：連 PostgreSQL 時換成 `ILIKE`。SQLite 的 `LIKE` 不分英文大小寫，PostgreSQL 的會分。
- **自動編號**：建表時寫 `id AUTO_ID`，`dbconn` 依資料庫換成各自的寫法。要拿新編號用 `INSERT ... RETURNING id`。
- **`rowid`**：需要「放進來的順序」的表（`events`、`feed_comments`、`feed_rolls`、`knowledge`、`knowledge_images`）多一個 `seq` 欄位，用 `dbconn.add_seq(conn, 表)` 加。資料庫自己填，寫入的 SQL 不用管。現有的 SQLite 資料第一次啟動時會補上（等於原本的 rowid）。
- **`INSERT OR REPLACE`**：改用 `dbconn.upsert(表, 欄位, 主鍵)`。沒列到的欄位會保留舊值；原本靠 REPLACE 清空的欄位用 `clear=` 寫明。
- **表在不在**：原本「查了出錯就接住」的寫法，在 PostgreSQL 會讓整筆交易失效，改成先問 `dbconn.has_table(conn, 表)`。
- **保留字**：`player_names` 的欄位 `full` 在 PostgreSQL 是保留字，SQL 裡加了雙引號。
- 測試用的 PostgreSQL 資料庫排序規則是 `C.UTF-8`，文字排序跟 SQLite 一樣。**正式的資料庫也要是這個設定**，不然排序結果會不同。

### 步驟 3 做完了（2026-12-29）

怎麼跑：

- SQLite（平常）：`.venv/Scripts/python -m pytest -q`
- PostgreSQL：`.venv/Scripts/python -m pytest -q --db=postgres`（或設 `AH_TEST_DB=postgres`）。連線從 `pg.env` 的 `AH_TEST_PG_URL` 讀。
- 加 `-n 8` 可以八個一起跑（要裝 `pytest-xdist`，開發機已裝）。PostgreSQL 全部跑完約 6 分鐘，SQLite 約 1 分半。

做法：

- PostgreSQL 模式下，測試原本會建的每個 SQLite 檔（`tmp_path / "x.db"`）都對應到 PostgreSQL 裡一個自己的 schema（`t_` 開頭），測完刪掉。伺服器程式和測試都不用知道。
- 測試裡直接開主資料庫的地方改用 `conftest.open_db(路徑)`：SQLite 時就是 `sqlite3.connect`，PostgreSQL 時連到對應的 schema。**遊戲資料 world.db 不要用它**，照舊 `sqlite3.connect`。
- 測試中斷（被停掉、當機）時，`t_` 開頭的 schema 可能留在資料庫裡，可以直接刪。

對 PostgreSQL 跑才冒出來、已經修掉的：

- 三句 `GROUP BY` 少列欄位（`feed.py` 兩句、`groups.py` 一句）。
- `lore_notes.year_sure` 存的是文字（確定、大約），卻宣告成整數。改成文字。**正式的 SQLite 裡這個欄位還是宣告成整數**（SQLite 不能改欄位型別，也不影響它運作），步驟 5 搬資料時 PostgreSQL 這邊的表要用程式建的（文字），不要照 SQLite 的宣告建。
- 隊伍頁「只看某幾段」用的暫存 view（`main.`、`temp.` 是 SQLite 的寫法），改成 `dbconn.show_only`、`dbconn.show_all`。**之後如果加連線池，用過 `show_only` 的連線不能還回池子給別人用**，要關掉或先 `show_all`。
- `threat.py` 一處「查了出錯就接住」，改成先問表在不在。
- 白板清單：兩塊白板同一秒更新時，順序沒寫明。SQLite 剛好照建立順序，PostgreSQL 不一定。`boards` 也加了 `seq`，排序多比一欄。**其他只照時間排序的清單可能也有同樣情形**（時間只記到秒），測試沒測到的不會冒出來；切換後如果看到清單順序偶爾跳動，就是這個。
- `events.seq` 的漏讀問題已經處理：上傳事件時先 `dbconn.one_at_a_time(conn, "events")`，在 PostgreSQL 上一次只讓一批寫入，跟 SQLite 一直以來的行為一樣。之後如果有別的地方也寫 `events`，要照做。

還沒處理、切換前要決定的：

- 每個請求都重新連線，PostgreSQL 連線比開 SQLite 檔慢，切換前量一下要不要加連線池。

### 步驟 4 做完了（2026-12-30）

- `tests/test_sql_portable.py` 會讀 `server/app/` 的每個檔案，看到只有 SQLite 懂的寫法就失敗，訊息會寫是哪個檔案哪一行、該改用 `dbconn` 的哪個函式。
- 擋的比規劃列的多：除了 `INSERT OR`、`PRAGMA`、`rowid`、`lastrowid`、`COLLATE NOCASE`，還有 `REPLACE INTO`、`sqlite_master`、`id INTEGER PRIMARY KEY`／`AUTOINCREMENT`、`julianday`、`IFNULL`、`GROUP_CONCAT`、`LIMIT -1`、`IS ?`、`sqlite3.connect`、`main.`／`temp.`、用「no such table」判斷表在不在。這些都是步驟 2、3 實際改掉過的。
- 例外只有兩處：`dbconn.py`（這些寫法本來就該在這裡）和讀遊戲資料 `world.db` 的程式（`world.py` 整個檔案、`names.py` 裡用 `w.execute` 的那幾行）。之後如果別的檔案也要直接讀 `world.db`，在測試的 `WORLD_LINES` 加一筆。
- 它只擋「寫法」。`GROUP BY` 少列欄位、型別不合這類問題掃不出來，要靠 `pytest --db=postgres`。

### 步驟 5 做完了（2026-12-30）

`scripts/sqlite_to_pg.py`，三個指令，每個都有 `--dry-run`：

```
cd /opt/adventure-hub
.venv/bin/python sqlite_to_pg.py export --db data/adventure.db          # 存到 /root/pg-migrate/<時間>/
.venv/bin/python sqlite_to_pg.py load   --dir /root/pg-migrate/<時間>
.venv/bin/python sqlite_to_pg.py verify --dir /root/pg-migrate/<時間>
```

- 這支工具不在平常部署的範圍裡（部署只送 `server/`），切換那天要另外把它複製到伺服器的 `/opt/adventure-hub/`。它會在自己旁邊找 `app/`，找不到再用 `--server-dir` 指定。
- PostgreSQL 的網址讀環境變數 `AH_PG_URL`，沒有就讀 `/etc/adventure-hub/pg.env`（`--env-file` 可以換），畫面上只印主機和資料庫名稱。
- `--schema <名字>`：放到另一個 schema，不碰正式的位置。**用正式資料演練時用這個**，演練完 `DROP SCHEMA <名字> CASCADE` 就乾淨了。

跟規劃寫的不一樣、或規劃沒寫到的：

- **`export` 開始前自己檢查硬碟**：要有「資料庫大小的兩倍 + 1GB」的空間，不夠就停，什麼都不寫。快照（`snapshot.db`）放在同一個資料夾，匯出完就刪。`manifest.json` 最後才寫，資料夾裡沒有它就代表沒匯出完。
- **`manifest.json` 多記了每個欄位實際存了哪些種類的值**（整數、小數、文字、空值各幾筆）。`load` 在塞之前先拿它跟 PostgreSQL 的欄位型別比，對不上的表不塞，並說是哪個欄位、幾筆。這就是 `lore_notes.year_sure` 那種情形：照實報出來，不硬轉。文字裡有零位元組（PostgreSQL 存不了）也在這裡擋。
- **PostgreSQL 的表由伺服器自己的程式建**，不是照 SQLite 的宣告建：`load` 一開始先讓伺服器程式建表（跟第一次啟動一樣），連「設定了協作平台才會建」的那幾張也建。這時不讀伺服器的任何設定，不會觸發同步。測試會擋：之後程式新增的表如果這裡沒建到，測試就失敗。
- **伺服器第一次啟動自己放的資料會被換掉**（`entities`、`entity_log`、`narration_styles`、`section_upgrades`），以 SQLite 匯出的為準。
- **不會蓋掉已經有資料的表**：目標是空的（還沒有任何表）才直接塞。目標已經有表時，有資料的表要加 `--replace` 才會清掉重塞。這是防止切換後不小心再跑一次 `load`，把新收到的資料洗掉。重跑失敗的表：`load --dir ... --table <表> --replace`。
- SQLite 有、PostgreSQL 沒有的表或欄位（程式已經不建的舊東西）：那張表不塞、報出來，由站長決定要不要留。
- 分批：用 `COPY` 一路串流送，一張表一個交易。
- `verify` 比的是 PostgreSQL 和**匯出檔**（不是 SQLite，SQLite 之後可能又變了）。除了列數和抽樣，還檢查自動編號的下一號有沒有超過現有最大值。

量過的時間（開發機 → 區網 PostgreSQL，假資料 1.1GB：戰鬥紀錄 300 萬列、事件 40 萬列）：`export` 130 秒、`load` 100 秒、`verify` 39 秒，匯出檔 249MB。正式資料約 615MB，三步加起來抓五分鐘以內；伺服器的機器比較慢的話會久一點。

還沒做的：**用正式資料演練一次**（在伺服器上 `export`，`load --schema rehearsal`，`verify`）。假資料測不出正式資料裡有沒有型別不合的值、有沒有舊欄位，這要實際跑才知道，而且應該在切換那天之前先知道。

### 步驟 6 做完了（2026-12-30）

- 開關：環境變數 `AH_SPOOL_DIR=<資料夾>`。設了之後，伺服器收到會寫入的請求，**先整筆追加到那個資料夾當天的檔案**（`uploads-YYYYMMDD.jsonl`，一行一筆，寫進硬碟才往下），再照常處理。沒設就完全不動。程式在 `server/app/spool.py`。
- 切換那天把它加在 `/etc/adventure-hub/pg.env`（服務本來就會讀這個檔），資料夾建議用 `/root/pg-migrate/spool`。
- **存哪些**：`/api/v1/` 底下所有 POST、PUT、PATCH、DELETE。**不存**後台和個人 token 管理（`/api/v1/admin/`、`/api/v1/me/`），那些帶的是金鑰和設定，不是資料。
- 每一行存了請求帶的 token（資料庫裡本來也有），所以資料夾只開給伺服器自己的帳號讀。
- **存不進去就拒收**（回 503）：例如硬碟滿了。同步程式遇到會留著之後重送，不會有「進了資料庫卻沒有備份」的情形。代價是硬碟滿的時候上傳會全部卡住，所以開著的期間要看硬碟。
- 截圖是整張圖存進去的，檔案會長得比較快。開著的那一週每天看一下 `du -sh` 和 `df -h /`。

重送：`sqlite_to_pg.py replay --spool <資料夾> --to http://127.0.0.1:8080`，有 `--dry-run` 和 `--since <時間>`。

- 照收到的順序送。**只送可以安全重送的**，就是同步程式上傳的這幾種，每一種都帶著自己的編號，重送只會蓋掉同一筆：

  | 請求 | 為什麼可以重送 |
  | --- | --- |
  | `POST /api/v1/events/batch` | 事件有 event_id，重複的不收 |
  | `POST /api/v1/combat/hits` | 以紀錄檔裡的位置為準，重送蓋掉同一列 |
  | `PUT /api/v1/characters/{id}/snapshot` | 比存檔時間，新的才蓋舊的 |
  | `PUT /api/v1/maps/{id}/image` | 同一張地圖蓋掉 |
  | `PUT /api/v1/screenshots/{id}`、`.../thumb`、`DELETE /api/v1/screenshots/{id}` | 以截圖編號為準 |
  | `PUT /api/v1/sync-settings`、`PUT /api/v1/client/addons` | 整份設定蓋掉 |

- **其他的只存不送**，`replay` 結束時會列出各有幾筆：白板、冒險動態的留言和編輯、知識庫、背景知識、居民卡這些。它們多半每送一次就多建一筆，重送會重複。**退回時這些要不要補、怎麼補，要問站長**；內容都在檔案裡，可以照著手動補。
- 伺服器回 5xx 或連不上就停，並說停在哪一筆、之後用 `--since` 從那裡接著送。伺服器拒收的（4xx）會列出來，繼續送下一筆。
- `replay` 送出的請求不會再被存一次。
- 退回的演練在 `tests/test_spool.py`：切換後收到事件、角色存檔、截圖（含一張後來刪掉的）和一塊白板，再把這些重送到切換前的資料庫，事件、存檔、截圖兩邊一樣，白板沒送並列在報告裡；重送第二次結果不變。

還沒查清楚的一件事：步驟 6 做完後 PostgreSQL 整套跑了一次，536 個裡 `tests/test_auth.py::test_a_voice_token_reads_the_characters_chosen_on_the_voice_page_and_the_api` 失敗一次，之後單獨跑 3 次、連同整個檔案跑 4 次都通過，沒抓到是哪一行。這次改動沒開 spool 時不影響任何請求，所以推測是步驟 3 記的那種「同一秒的兩筆順序不固定」，但**沒有證實**。之後跑 PostgreSQL 測試如果再看到它失敗，把錯誤訊息留下來。

### 用正式資料演練轉換（2026-12-30）

站長同意後做的。伺服器沒有停、沒有重啟，正在跑的程式和 `data/` 沒動；演練用的東西都放在伺服器的 `/root/pg-migrate`，做完整個刪掉，PostgreSQL 裡演練用的 schema `rehearsal` 也刪了（現在只有 `public`，0 張表）。

| | 結果 |
| --- | --- |
| 正式資料 | `adventure.db` 654MB，75 張表，1,722,991 筆（`combat_hits` 143 萬、`events` 18.7 萬） |
| `export`（在伺服器上，伺服器照常服務） | 1 分 59 秒，匯出檔 45MB |
| `load`（從伺服器連 PostgreSQL） | 46 秒，75 張表全部載入，沒有一張因為型別不合被擋 |
| `verify` | 39 秒，75 張表筆數相同、抽樣內容相同 |
| 載入後在 PostgreSQL 佔的空間 | 約 1000MB |

- 載入後用新程式接這份資料、把 180 個讀取頁面讀一遍（不帶參數的 GET，加上每個角色的頁面），沒有一個出錯。同一批頁面在伺服器上用同一份資料的 SQLite 複本讀是 26.7 秒，PostgreSQL 是 36.7 秒。
- 最慢的幾頁兩邊都慢，不是換資料庫造成的：`/api/v1/stats/activity`（SQLite 6.0 秒、PostgreSQL 6.3 秒）、角色的 `groups` 和 `solo`（兩邊都是 2 到 4 秒）、`combat/analysis`（1.5 到 2.2 秒）。
- 演練時發現、正式切換前要處理的：
  - 伺服器的 `/etc/adventure-hub/pg.env` 裡密碼還是 `PASSWORD_HERE`，要站長去貼。演練時位址是從開發機經 SSH 只傳給那一個指令，沒有存到伺服器上。
  - 伺服器的 `.venv` 還沒裝 `psycopg`（演練時裝在 `/root/pg-migrate` 裡，已刪）。正式部署時 `pip install -r requirements.txt` 會裝。
  - 伺服器上現在的程式是步驟 6 之前的版本（沒有 `app/spool.py`）。
  - `/api/v1/boards/events` 是不會結束的串流，檢查頁面時要跳過它。
- 這次沒演練的：用正式資料退回（`replay`），以及寫入的頁面。

### 步驟 7 做完了：正式切換（2026-12-30）

站長說現在做。伺服器現在的主資料庫是 PostgreSQL。

做的順序：

1. 備份：程式 `/root/adventure-hub-code-before-609d816.tgz`、SQLite `/root/adventure-before-pg-switch.db`、原本的 systemd 設定 `/root/adventure-hub.service.before-pg-switch`。
2. 部署 609d816 的 `server/`，`pip install -r requirements.txt`（裝了 psycopg），`scripts/sqlite_to_pg.py` 放在 `/opt/adventure-hub/sqlite_to_pg.py`，systemd 設定換成 repo 裡的（多讀 `/etc/adventure-hub/pg.env`）。
3. `/etc/adventure-hub/pg.env` 加 `AH_SPOOL_DIR=/opt/adventure-hub/data/spool`，用新程式在 SQLite 上重啟一次（這次啟動把 `seq` 欄位加進 SQLite）。spool 放在 `data/` 底下，是因為服務的帳號只能寫那個資料夾（`ReadWritePaths`），`/root` 它進不去。
4. 確認沒有冒險動態正在寫（0 筆），停伺服器，`export` → `load` → `verify`：75 張表、1,723,024 筆，全部對上。匯出檔在 `/root/pg-migrate/switch-1230`（44MB）。
5. `pg.env` 加 `AH_DB=postgres`，啟動。停機 3 分 38 秒。

切換後看到的：

- 健康檢查正常，日誌沒有錯誤，首頁、冒險動態、白板頁面都開得起來。
- 伺服器程序不再開著 `data/adventure.db`。
- 協作平台和 Notion 的同步在 PostgreSQL 上跑了第一輪，有寫入（`notion_state`、`notion_sync`、`mira_sync`、`entities`），沒有錯誤。
- **還沒看到的**：切換後幾分鐘內沒有人上傳，所以同步程式的上傳和 spool 檔還沒實際出現過一筆。下次有人玩的時候要看 `data/spool/` 有沒有長出 `uploads-日期.jsonl`、日誌有沒有 5xx。

現在要記得的：

- **`data/adventure.db` 停在切換那一刻，不會再更新。** 直接用 `sqlite3` 讀它的東西（查資料、部署前的備份）讀到的都是舊的。部署前的備份要改成備份 PostgreSQL，這件事還沒做。
- **退回**：把 `/etc/adventure-hub/pg.env` 的 `AH_DB=postgres` 那行前面加 `#`，`systemctl restart adventure-hub`，再 `python sqlite_to_pg.py replay --spool /opt/adventure-hub/data/spool` 把切換後的上傳補回 SQLite。不重送的那幾種（白板、留言、知識庫、背景知識、居民卡）要問站長。協作平台同步在 PostgreSQL 上記下的進度不會回到 SQLite。
- spool 開著，`data/spool/` 會一直長（截圖是整張存的），要看硬碟。一週後跟站長確認要不要關、匯出檔和備份要不要刪。
- 還沒決定的：連線池、資料庫密碼要不要換、PostgreSQL 的定期備份。

### 切換後兩天的檢查（2027-01-01）

- 伺服器在 PostgreSQL 上跑了一天半：約 13,000 個請求沒有 5xx，日誌沒有資料庫錯誤，服務沒有當過。同步程式的上傳（事件、戰鬥紀錄、截圖、地圖、角色存檔）都成功，`data/spool/` 每天有檔（三天共 196MB）。
- SQLite 原本有名字的 28 個索引，PostgreSQL 都有；每張表的自動編號下一號都在現有最大值之後；沒有堆積的死資料列；連線上限 100，平常只用幾條。
- 線上的程式和 main 一致（4cb4b5e）。這版在 PostgreSQL 上整套測試 562 個過 561 個，沒過的是之前記的那個語音代碼測試。
- **那個測試的原因找到了**：帳號的角色清單（`auth.py` 的 `owned_by`）只照 `updated_at` 排，測試裡三個角色的時間一樣，SQLite 會照寫入順序給，PostgreSQL 同分的順序不固定。已經加上用角色 id 當第二順位。只影響清單的先後，不影響資料。其他只照 `updated_at` 排的清單（後台、白板記憶、背景知識等）也可能在時間完全相同時順序不固定，沒有改。
- 站長說 PostgreSQL 的備份不用在這邊做。
- 截圖影格（`PUT /api/v1/screenshots/{id}/frame`）是切換後才加的上傳，有存進 spool，但不在 `replay` 的重送清單裡；退回時要手動補。
