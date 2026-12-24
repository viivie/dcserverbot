# Python Discord bot

## 啟動

```bash
cd /home/container
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 編輯 .env 填入 Discord Bot Token
python bot.py gateway
```

資料會存在 `data/database.db`。程式不再讀取舊的 JSON 資料檔。

若要使用 Google Drive OAuth 備份，請在 `.env` 設定
`GOOGLE_DRIVE_FOLDER_ID`，並把 OAuth Desktop Client JSON 放在
`credentials/google_drives.json`。接著執行 `python google_drive_auth.py` 完成授權，
產生 `credentials/google_drive_token.json`。機器人會定期建立 SQLite snapshot，
更新指定 Drive 資料夾內的 `database.db`。OAuth refresh 失敗或 Drive API 報錯時，
會私訊 `BACKUP_ADMIN_USER_ID` 指定的 Discord 管理員。也可以由該管理員私訊機器人，
附加檔名完全為 `google_drive_token.json` 的新 token；機器人會驗證後自動替換，
不需要重新啟動。

## 管理員 & 指令

原管理員 ID 1246096914634510417 預設可以使用全部管理員指令。其他使用者必須先由原管理員授權；一般使用者可直接使用 `/兌換`：

- &grant 使用者ID say button snipe：授權一個或多個指令
- &revoke 使用者ID say：撤銷指定權限
- &revoke 使用者ID all：撤銷該使用者全部權限
- &perms 使用者ID：查看權限
- &help：以私人訊息顯示自己可用的指令
- &button 訊息ID 按鈕編號：代替直接點擊目前有效確認卡片的按鈕；第 1 顆通常是確認，第 2 顆通常是取消或拒絕
- &snipe [數量 1-10]：查看目前頻道最近被刪除的訊息，預設列出 10 則，顯示訊息與原本傳送時間
- &react 訊息ID 表情 [表情...]：讓機器人對指定訊息加上一個或多個反應
- &delete 數量：彈出確認卡片後，刪除目前頻道最近的指定數量訊息，最多 100 則
- &give_Role 身分組ID[,身分組ID...] 人ID [備註]：一次要求給予一個或多個身分組，標記對象並彈出確認卡片，由對方接受後給予
- &give_Role force 身分組ID[,身分組ID...] 人ID [備註]：由原始管理員直接強制給予一個或多個身分組，不需要對方同意
- &nickname 使用者ID 新暱稱：設定並持續維持伺服器暱稱；使用 `&nickname 使用者ID off` 解除強制暱稱
- &mute @使用者,@使用者 開始時間-結束時間：在指定時間範圍暫時禁言最多 20 位成員，例如 `&mute @A,@B 20:00-21:00`；也支援 `20:00:21:00` 與完整日期時間
- &worship-reset 使用者ID（或 @使用者）：清除指定使用者今天的膜拜紀錄，讓他可以再次使用 `/worship`
- &give 使用者ID 貨幣種類 數量：直接增加或扣除芙帽幣、水晶或神恩；正數為增加、負數為扣除。使用 `&give all 貨幣種類 數量` 可套用到所有已建立經濟帳戶的使用者
- `/兌換 code`：使用兌換碼領取貨幣；依 Code 設定限制每位使用者可兌換次數
- &code create CODE 幣別 數量 ```條件（可含 times=每人次數）```：新增兌換碼。`times=` 放在條件區塊內即可，省略時為 1，填 `times=-1` 代表每人不限次數；例如 `&code create WELCOME coin 1000 ```coin<100000 times=5````
- &code delete CODE：刪除兌換碼與使用紀錄
- &code list：以私人訊息查看兌換碼列表、條件、總兌換次數與總人數
- &code log CODE：以私人訊息查看使用過該兌換碼的使用者與每人使用次數
- 兌換碼條件支援 `coin`、`crystal`、`grace`、`level`、`users`（總兌換人數）、`uses`（總兌換次數）與 `date`（UTC+8 日期），例如 `users<100 times=3`、`times=1 uses<500`、`date<=2026-12-31 times=-1`
- &create-bet [模板編號] [需要之後 start-bet 的任意文字]：在目前頻道發送建立賭盤表單按鈕；可用模板 `1`（自訂賭盤，預設 5 分鐘）、`2`（勝負預測）、`3`（二選一賭盤），按鈕後以私人表單填寫時間、標題、內容、狀況與倍率。內容可留空，時間支援 `10s`、`1m30s`、`2h`、`1d`，狀況格式為 `aaa:2,bbb:2`
- 省略第二參數代表建立後立即開放下注；第二參數只要有任何文字，就代表先建立但不開放下注，之後使用 `&start-bet 訊息ID` 才會開放
- &start-bet [訊息ID]：開放尚未開始下注的賭盤，並編輯原賭盤卡片加入下注按鈕；省略訊息 ID 時會使用目前頻道最新建立的賭盤
- 賭盤只能使用芙帽幣下注；按下狀況按鈕後以私人表單輸入下注金額，表單會顯示按下按鈕者的目前芙帽幣餘額；截止時會自動編輯賭盤並停用按鈕
- &ban-bet [賭盤訊息ID] @使用者... 選項[,選項...]：禁止指定使用者下注指定賭盤選項；省略賭盤 ID 時使用目前頻道最新賭盤，`&prohibit` 仍是相容別名
- &stop [訊息ID]：強制停止賭盤下注並停用原卡片按鈕；省略訊息 ID 時使用目前頻道最新賭盤，`&stop-bet` 也支援相同用法
- &resolve-bet 訊息ID 狀況[,狀況...]：結算賭盤；可同時結算多個結果，使用 `return` 退還所有押注
- &log 使用者ID：在目前頻道查看該使用者最近 3 天的貨幣變動紀錄
- &!say 內容：執行後刪除這則指令訊息；其他 & 指令也適用
- & 文字：等同於 &say 文字
- &! 文字：等同於 &!say 文字，執行後刪除指令訊息

強制暱稱需要機器人擁有「管理暱稱」權限，且機器人的最高身分組必須高於目標成員。由於功能使用成員更新事件，還要在 Discord Developer Portal 開啟 `Server Members Intent`。
暫時禁言需要「管理成員」權限（Discord 的 `Moderate Members`），時間以 UTC+8 解讀，最長 28 天；禁言會在結束時間自動解除。

`/經濟 每日簽到`、`/經濟 每小時簽到` 會依等級獲得芙帽幣；
`/經濟 轉帳` 可轉移芙帽幣，手續費為轉帳金額內的 5%，例如轉帳 100 對方收到 95；`/經濟 餘額` 可查看芙帽幣、水晶、神恩與目前等級。簽到卡片在資源足夠時會顯示升級按鈕，
按下後還需要再次確認才會扣除費用並升級。
在伺服器 `1512762043504267284` 的頻道 `1554087496898453514` 發送任何訊息，
也會自動執行每日與每小時簽到，並在每則訊息後顯示快速簽到卡片。

`/娛樂 報名` 建立永久有效的報名卡片，使用 `&stop-bet` 結束並隨機分配對局；每次結束都會保存參加者限制與抽籤結果，`/娛樂 抽籤紀錄 [limit]` 可查看最近紀錄。

`/check_master` 會以卡片顯示主奴關係，`public` 參數預設為是；關閉後只會自己看見。可使用 `/release_master` 向對方申請解除主奴契約。

`/神秘儀式 target:名字或稱號 mode:模式` 會進行一次神秘儀式，預測該對象下一場的結果；模式預設為正常，也可選公正、屠夫變強或人類變強。完成後會顯示結果卡片。

`/worship [tribute_percent]` 的獻祭比例可填 0–10，省略時為 0%。0% 不扣除芙帽幣，也不會獲得水晶；高於 0% 時會依目前芙帽幣餘額扣除該百分比，最低扣除 100 芙帽幣。獲取水晶機率從 1% 獻祭的 9.5% 線性增加到 10% 獻祭的 95%；Lv.1–10 維持獲得 1–5 水晶，高等級則依下一級需求，以 10% 每日獻祭估算平均約 10 天達到下一級所需水晶。每日膜拜以 UTC+8 每日 00:00 重置。

刪除訊息紀錄會保存最近 500 則，並依頻道查詢。Discord 只有在刪除事件發生時仍快取該訊息時，才能提供完整原文；超出訊息快取範圍的舊訊息可能無法被 &snipe 還原。

## 結構

```text
main.py                 ACLClouds 預設入口
bot.py                  Gateway 啟動入口
config.py               環境變數與共用設定
storage.py              SQLite 儲存
discord_api.py          Discord REST 與頭像查詢
gateway.py              Gateway 啟動與指令同步
google_drive_backup.py  Google Drive OAuth SQLite 備份
google_drive_auth.py    Google Drive OAuth 授權工具
commands/__init__.py    指令註冊表
commands/XXXXXXXXXXX.py 各種指令的文件，可能有複數指令會在同個文件
```
