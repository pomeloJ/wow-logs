# WoW Adventure Hub

《魔獸世界：永恆》（World of Warcraft: Forever）的個人冒險紀錄。全部跑在你自己的機器上，沒有中央服務。

```
遊戲插件 → 同步程式（玩遊戲的電腦） → 伺服器（你自己的主機） → 網頁
```

| 組件 | 做什麼 | 位置 |
| --- | --- | --- |
| 插件 AdventureCollector | 在遊戲裡記錄角色狀態、位置、任務、擊殺、拾取、組隊、銀行 | `addon/` |
| 同步程式 AdventureSync | 讀遊戲的存檔、截圖、戰鬥紀錄檔，上傳到伺服器 | `agent/` |
| 伺服器 | 存資料，提供網頁、分享頁面、API | `server/` |

## 功能

- **總覽網頁**：角色、裝備、背包、銀行、任務、地圖路線、截圖相簿。
- **組隊頁面**：每一場組隊一個可分享的連結，含傷害與治療統計、首領戰、技能分析、怪物防禦研究、路線動畫。
- **單人練功**：不在隊伍裡的戰鬥自動切成一段一段（超過 20 分鐘沒打就算下一段），每段有同樣的分析頁面。
- **交易紀錄**：和其他玩家交易成功時，記下對方、雙方放了什麼物品與金錢（取消的不記）；API `/characters/{id}/trades`，總覽的最近動態也看得到。
- **Buff／Debuff 時間軸**：從戰鬥紀錄檔整理出每個 buff、debuff 從幾點幾分到幾點幾分、誰上的、疊幾層（自己、隊友，以及隊伍上在怪身上的）；API `/characters/{id}/combat/auras`，分析裡也有隊員身上的 debuff 統計。
- **AI 截圖（F12）**：左下角一個小面板（不超過畫面寬 30%、高 50%）寫著地圖、座標、面向、生命與能量、小地圖縮放與範圍、目標；同樣的座標以一排黑白小方塊寫進截圖，同步程式讀出來一起上傳，所以 API 回傳的截圖位置就是拍下那一刻的位置。
- **仇恨紀錄**：戰鬥中讀遊戲本身的仇恨數值（`UnitDetailedThreatSituation`），自己、寵物和隊友對目標的仇恨都記下來；API `/characters/{id}/threat` 算出每秒仇恨（TPS）、仇恨排名和誰在什麼時候拉走怪。
- **回放旁白**：3D 回放可以配上旁白（字幕加語音，回放會等旁白講完）。旁白稿由 AI 寫一次、存在伺服器：`/shared/party/{token}/narration/brief` 給 AI 讀這場發生了什麼和怎麼寫，寫好用 `PUT /shared/party/{token}/narration` 存回來（要有能寫入該角色的權杖）。伺服器自己不呼叫 AI。同一場可以有三種風格（`style=cast` 播報、`story` 旁白、`hype` 熱血），回放裡可以切換，預設是播報。稿子裡標成 `aside` 的是閒聊句（背景、數字、這個版本的知識），回放會把它們平均排進前後兩句之間的空檔，放不下的略過，所以旁白幾乎不會空著。
- **旁白後台（BETA）**：`/admin/narration`，和 `/admin` 一樣只有內網打得開。看得到全站每一場，選哪一場、哪種風格來產生旁白稿（預設用 Poe，任何相容 OpenAI chat completions 的服務都可以），改每一句，管理各風格的提詞和共用的寫稿規則；語音可以選瀏覽器內建（免費）、Microsoft Edge 線上語音（免費，靠 `edge-tts`，不是正式服務）或 ElevenLabs（付費）。金鑰存在伺服器的資料庫裡，頁面只看得到有沒有設定。
- **背景知識（全站共用）**：`/lore/pages/fetch` 把 Warcraft Wiki 的頁面抓來存在伺服器（記下網址、修訂編號、授權 CC BY-SA 4.0，之後都從這裡讀）；`/lore/notes` 是 AI 或人照這些頁面寫的中文筆記，先是草稿，伺服器管理者確認後才當成事實。旁白的資料摘要會帶上這場的地點、首領、隊伍職業的背景，以及關於「魔獸世界：永恆」這個版本本身的筆記（每一場都帶，適合放它和經典版、正式服不一樣的地方）。旁白後台的「背景知識」分頁可以抓頁面、寫筆記和確認。
- **冒險動態（BETA）**：`/feed`，總覽右上的「動態」按鈕。角色自己的動態牆，沒有人要按任何東西：一段遊戲時間結束（45 分鐘沒有紀錄）而且裡面有事可說（升級、首領戰、成就、兩個任務或十隻怪），伺服器就寫一則「日記」；超過兩小時的一段另外把每個副本寫成「副本戰報」、把升級寫成「里程碑」（只講升級前後那一下）。每一則是 AI 用角色口吻寫的幾句話、AI 畫的一張圖，加上那一段的大概（等級、首領戰、任務、陣亡、頒獎稱號、到手的東西、足跡、同行的人）。它是社群貼文不是戰報：不寫幾點幾分，數字只講個大概（「快兩百隻」「兩金多」），傷害表換成稱號（火力擔當、人肉沙包、今晚的苦主…）。文字用旁白後台設定的語言模型，圖用同一個服務的出圖模型（預設 `nano-banana-2`）。送出去的是角色的名字、種族、職業、隊友的名字和做了什麼，不含聊天。只有角色的主人看得到（自己的同步權杖、登入的瀏覽器、伺服器的權杖），分享連結和好友看不到。**補一句**：每則貼文下面可以打一句當時真正的狀況（資料看不到的，例如「那次是我自己拉錯怪」），伺服器照這句把那一則重寫、重畫；新的好之前舊的照樣掛著（伺服器的唯讀權杖不能補）。**連續劇**：寫每一則時會帶上之前的日記：同一個副本第幾次進、連續幾段跟誰同隊或泡在同一區、上次躺過的地方又躺、上次輸的首領這次打倒，還有前幾則的文字（接梗、不重複用同一個梗）和上一則結尾留給下次的一句話；接得上的線索會列在貼文裡。**動態後台** `/admin/feed`（只有內網打得開）：選要寫哪些角色、文字語氣（幽默自嘲、誇張吹牛、日常碎念）、圖片風格（搞笑漫畫、Q 版貼圖、自拍照、奇幻插畫，或自己寫畫風）、出圖模型；每一則可以重寫或拿掉，也可以把最近三天全部重寫。開啟一個角色時只會寫最近三天。
- **溺水、摔落等環境傷害**：同步程式 0.2.16 起從戰鬥紀錄檔收進來（算在承受傷害裡），所以沒有怪物造成的死亡也看得出原因。
- **語音助理查詢**：一個網址回傳純文字，給 ChatGPT 語音這類只能開網址的工具用。
- **REST API**：互動文件在伺服器的 `/docs`。

## 安裝

需要遊戲本體（Forever 1.60.x）、Python 3.11 以上、一台能用 SSH 金鑰登入的 Linux 主機。

### 1. 伺服器

```bash
git clone https://github.com/pomeloJ/wow-logs.git && cd wow-logs
python3 -m venv .venv
.venv/bin/pip install -r agent/requirements.txt -r server/requirements.txt

cp agent/config.example.toml agent/config.toml   # 填伺服器網址，api_token 改成一段夠長的隨機文字
./scripts/deploy-server.sh user@你的主機
```

`api_token` 是**主權杖**，能讀寫所有資料。部署腳本會把它交給伺服器，另外產生一個**唯讀權杖**，
並把第一次開網頁用的連結寫到 `dashboard-link.txt`。伺服器以 systemd 服務執行，連接埠 8080。

只想在本機試：

```bash
cd server && AH_API_TOKEN=<主權杖> AH_READ_TOKEN=<唯讀權杖> ../.venv/bin/uvicorn --factory app.main:create_app
```

### 2. 同步程式

在玩遊戲的電腦上開啟（Windows 與 macOS 是同一份程式）：

```bash
cd agent && ../.venv/bin/python AdventureSync.pyw      # Windows：..\.venv\Scripts\python AdventureSync.pyw
```

在視窗裡依序：填伺服器網址與權杖 → 儲存設定 → 測試連線 → 安裝插件到遊戲 → 開始自動同步。
「戰鬥紀錄」打綠勾代表你的戰鬥有記到；沒有的話視窗上方會出現警告條。
「角色」分頁會從伺服器拿回每個角色最新的狀態：另一台電腦玩過、雲端比較新時，預設顯示雲端的，卡片右下角可以切回「看本機」。
設定存在使用者資料夾的 `.adventuresync/config.toml`。找不到遊戲時用「選擇…」指定裡面有 `_forever_` 的資料夾。

不開視窗的用法：`python -m adventuresync run`（另有 `sync-once`、`validate`、`test-connection`、`status`）。

### 3. 遊戲內

畫面上方有可拖動的「存檔 (N)」按鈕。遊戲只在登出或重新載入介面時才把資料寫到磁碟，所以**按了存檔，同步程式才讀得到新資料**。

要有傷害統計與副本內的擊殺，先輸入 `/combatlog` 開啟遊戲的戰鬥紀錄。進遊戲時插件會跳出視窗請你確認，按視窗上的「確認開啟」就會開著。

| 指令 | 作用 |
| --- | --- |
| `/adventure` | 顯示狀態 |
| `/adventure save` | 存檔（同按鈕） |
| `/adventure button` | 顯示或隱藏存檔按鈕 |
| `/adventure on` / `off` | 啟用或暫停記錄 |
| `/adventure chat <頻道\|all> on\|off` | 聊天紀錄，預設全部關閉 |
| `/adventure threat` | 仇恨讀取狀態：讀了幾次、有幾次被遊戲隱藏，以及目前目標的仇恨 |
| `/adventure combatlog` | 戰鬥紀錄有沒有開；加 `auto` 每次登入自動開，加 `quiet` 不再提醒 |
| `/adventure mapshot` | 把目前的世界地圖截下來當網頁底圖 |

## 遊戲內即時仇恨面板（插件 0.4.1）

將 `addon/AdventureCollector` 整個資料夾複製到遊戲的 `Interface/AddOns/`，
取代舊版同名插件，然後重新登入或 `/reload`。請一併更新 `.toc`、`Core.lua` 與新增的 `ThreatPanel.lua`。

面板預設在戰鬥中顯示，每 0.2 秒直接讀取目前目標的仇恨，不需要同步程式、網路或 `/combatlog`。
頂端以大字顯示狀態和自己的拉怪門檻比例，搭配同色長條：灰色代表無資料、綠色代表低於警示門檻、橘色代表接近拉怪門檻、紅色代表自己正在坦怪。寵物坦怪時會直接標示，但自己的警示優先。
目前坦怪者和目標放在下方；仇恨排行預設收合，可點「展開仇恨排行」查看自己、寵物與隊友。排行長條相對最高原始仇恨值，與上方的拉怪門檻比例分開呈現。
沒選敵對目標時縮成提示列；展開排行使用固定高度，避免人數變動時面板跳動。
達到 85% 時顯示橘色警示；正在坦怪時顯示紅色狀態（坦克本來就應該坦怪，這不表示操作錯誤）。
數值是遊戲 API 的讀數；讀取失敗或無自身仇恨時顯示無資料。排行最多顯示 8 列，團隊中會保留自己的排名列。

| 指令 | 用途 |
| --- | --- |
| `/athreat` / `/athreat config` | 開啟設定視窗，滑桿即時預覽與保存大小、整體／背景不透明度 |
| `/athreat show` | 常駐顯示，方便查看及移動面板 |
| `/athreat expand` / `/athreat collapse` | 展開／收合排行，選擇會保存 |
| `/athreat auto` | 只在戰鬥中顯示（預設） |
| `/athreat off` / `/athreat on` | 關閉／啟用面板 |
| `/athreat lock` / `/athreat unlock` | 鎖定／允許左鍵拖曳 |
| `/athreat scale 0.8` | 調整大小，範圍 0.5–2（50%–200%） |
| `/athreat warn 85` | 調整自己的比例警示門檻，範圍 1–100 |
| `/athreat alpha 0.7` | 整體不透明度 0.2–1，越低越透明 |
| `/athreat bg 0.5` | 背景不透明度 0–1，0 為完全透明背景 |
| `/athreat reset` | 重設位置、大小及透明度 |

點面板右上角「設定」也可開啟滑桿。設定期間暫時顯示面板，關閉後恢復原本的顯示模式；設定視窗本身不受透明度與大小影響。

位置與設定會隨遊戲存檔保留。這是目前目標的即時監控，不提供整群怪物的仇恨或即時 TPS 推算。

## 給其他人用

**發權杖**：在區域網路內開 `http://<伺服器區網位址>:8080/admin`，替每個人產生一個**個人權杖**。

- 一個權杖代表一個人，他的每個角色都用同一個。
- 角色第一次由哪個權杖上傳就歸誰；別人的權杖再上傳同一個角色會被拒絕，資料留在對方電腦上等著，不會遺失。
- 同一個權杖也能在瀏覽器看自己的角色：`<伺服器網址>/#token=<權杖>`。
- 分享用（唯讀）權杖的連結是 `<伺服器網址>/share/<權杖>`：網址可以直接轉傳，不會存進對方瀏覽器、也不會蓋掉對方自己的登入。舊的 `/#token=` 連結照常可用。
- 管理介面可以把角色改給別人，或刪除權杖。

**讓對方下載同步程式**：請他開 `<伺服器網址>/setup`。頁面上有原始碼版（需要 Python），以及你上傳的免安裝版。

**製作免安裝版**：在要給人用的那種系統上執行，編好的單一檔案會自動上傳到 `/setup`：

```bash
python -m pip install pyinstaller
python scripts/build-client.py --upload
```

Windows 要在 Windows 上編，macOS 要在 macOS 上編。檔案沒有簽署，第一次開啟系統會警告：
Windows 選「其他資訊 → 仍要執行」，macOS 在檔案上按右鍵選「打開」。

## 更新

同步程式會定期問伺服器有沒有新版，有的話視窗上方出現提示。

| 更新什麼 | 使用者怎麼做 | 你怎麼發布 |
| --- | --- | --- |
| 同步程式 | 按提示的按鈕下載新版 | 調高 `agent/adventuresync/__init__.py` 的 `__version__`，部署伺服器，重新製作免安裝版 |
| 只有插件 | 按「更新插件」，然後在遊戲裡 `/reload` | 調高 `addon/AdventureCollector/AdventureCollector.toc` 與 `Core.lua` 的版本，部署伺服器 |

只改插件時不需要重新製作免安裝版。

## 分享

- **組隊頁面**：每一場組隊自動得到 `<伺服器網址>/party/<代碼>`，拿到連結的人不用登入就能看那一場。場次列表在總覽網頁。
- **單一角色的唯讀連結與語音查詢**：執行下面的指令，會替每個角色產生一組 12 碼的**角色代碼**，
  並把分享連結寫到 `share-link.txt`、把可以貼給 ChatGPT 的說明寫到 `voice-chatgpt.md`。

```bash
.venv/bin/python scripts/voice-link.py --base https://你的公開網域   # 加 --rotate 換新代碼，舊的立即失效
```

分享連結與角色代碼都是唯讀，而且不會顯示聊天內容。

## 選用資料

這兩樣沒有附在程式庫裡，沒有它們其餘功能照常運作。

**世界資料庫**（任務、NPC、掉落、物品）：來源是 [NorgannonDB](https://github.com/zmarotrix/NorgannonDB) v1.7.0（GPL-3.0）。
匯入後才有任務進度、物品來源、怪物等級這些資訊。下載的資料與產生的 `world.db` 只供個人使用，不要公開散布。

```bash
mkdir -p worlddata/norgannondb-v1.7.0
curl -L https://github.com/zmarotrix/NorgannonDB/archive/refs/tags/v1.7.0.tar.gz | tar -xz -C worlddata/norgannondb-v1.7.0 --strip-components=1
.venv/bin/python -m world_importer import --source norgannondb --path worlddata/norgannondb-v1.7.0
./scripts/deploy-server.sh user@你的主機        # 會一併上傳 world.db
```

**地圖底圖**：`scripts/fetch-wiki-maps.py` 從 Warcraft Wiki 下載區域地圖並上傳到你的伺服器。
圖片版權屬於 Blizzard Entertainment，僅限個人、非商業使用。Wiki 沒有的地圖用遊戲內的 `/adventure mapshot` 補。

## 安全與隱私

- **不要提交這些檔案**（已在 `.gitignore`）：`agent/config.toml`、`.deploy-host`、`server/.dashboard-token`、
  `dashboard-link.txt`、`share-link.txt`、`voice-chatgpt.md`、`handoff/`。它們含有權杖或你的伺服器位址。
- **對外請用 HTTPS**。權杖放在請求標頭與連結裡，走 HTTP 會以明文經過網路；同步程式的自動更新也會下載並執行檔案。
  在伺服器前面放一層有 HTTPS 的反向代理。
- **管理介面沒有密碼**，只回應區域網路內的電腦。經過反向代理進來的請求，要靠代理附上的來源標頭
  （例如 `X-Forwarded-For`）才分得出是不是外面來的，所以代理一定要帶這個標頭。允許的網段可用環境變數 `AH_ADMIN_NETS` 調整。
- **前面有 Cloudflare 之類的防護時**，同步程式可能被當成機器人擋下。放行 User-Agent `AdventureSync/0.1` 或 `/api/` 開頭的路徑。
- **聊天紀錄**預設關閉；開啟後會包含其他玩家的訊息。
- **截圖會拍到聊天視窗**，而截圖會出現在組隊頁面與分享連結上。
- **組隊頁面**含隊友的角色名稱與戰鬥數據，連結任何人拿到都能看。

## 已知限制

- 銀行只有在遊戲裡打開銀行視窗時才讀得到，網頁顯示的是上次打開時的內容。
- 資料不是即時的：要按存檔（或登出）遊戲才會寫出，同步程式才讀得到。
- 戰鬥紀錄只記得到你附近發生的事，沒開 `/combatlog` 的場次沒有傷害統計。
- 仇恨只讀得到目前的目標，沒選過的怪沒有仇恨資料；只有遊戲說仇恨有變化時才讀，兩次之間的仇恨當作平均增加。
- 副本內沒有地圖座標，路線動畫在副本那一段是空的。
- 截圖歸給最近玩的那個角色，連續換角色截圖可能歸錯。
- 世界資料庫以經典版資料為底，Forever 新增的任務與物品不完整。
- 天賦尚未蒐集。

## 開發

```bash
.venv/bin/pip install pytest lupa
.venv/bin/python -m pytest tests -q      # 自動測試，用模擬的遊戲環境
luacheck addon                           # 插件的靜態檢查
```

| 路徑 | 內容 |
| --- | --- |
| `addon/AdventureCollector/` | 遊戲插件（Lua） |
| `agent/adventuresync/` | 同步程式（Python） |
| `server/app/` | 伺服器（FastAPI + SQLite）與網頁 |
| `world_importer/` | 世界資料庫匯入工具 |
| `scripts/` | 部署、製作免安裝版、產生分享連結、下載地圖 |
| `tests/` | 自動測試 |

`scripts/deploy-server.sh` 的主機位址也可以寫在程式庫根目錄的 `.deploy-host`（一行 `user@主機`），之後不用每次輸入。

## 授權

[MIT](LICENSE)。本專案與 Blizzard Entertainment 無關。
