# AppImage for Omarchy — Code Review

日期：2026-12-16
範圍：整個 repository（`backend/omarchy_appimage/**`、root QML、`lib/*.js`、`backend/CONTRACT.md`、測試、CI、release workflow、README）
性質：static review；review 期間冇改動 source code，亦冇跑 build／test。

## 整體判斷

架構本身有紀律：單一 Python stdlib CLI、JSON contract、清楚嘅 security model、JS harness 同大量 backend 測試。但係 review 發現問題主要集中喺五類：

1. **直接壞功能或資料錯誤**：Settings 間隔改唔到、desktop 路徑含空格會寫錯位、`--remove` 假成功、整合時丟失 desktop `Exec` 環境變數。
2. **QML 狀態生命週期唔穩**：error banner 10 秒內被清走、關閉 picker 後 preview 會「復活」、任何 store 變更都重建全部 row。
3. **並發寫檔冇鎖**：`apps.ini`、`updates-state.json` 多個 process 同時 read-modify-write。
4. **安全驗證有繞過位**：GitHub host 大小寫繞過強制 digest、icon gate 驗錯目錄、FUSE mount 靠 basename 認 process。
5. **效能熱路徑偏重**：10 秒 list poll、3 秒 job poll 都做大量同步／重複工作。

## 嚴重度定義

- **高**：直接壞功能、資料錯誤／資料損失、或文件承諾嘅安全保證被繞過。
- **中**：邊界情況正確性、並發／狀態 race、效能問題、明顯 UX 摩擦、實質安全 hardening。
- **低**：維護性、dead code、CI hygiene、文件漂移。

---

## 高嚴重度 — 直接壞功能 / 資料錯誤

| 嚴重度 | 問題 | 證據 | 建議 |
|---|---|---|---|
| **高** | **Settings 嘅 interval / delay 完全改唔到**：`SettingsCard` 冇宣告 `editInterval` / `editDelay`，Panel 又冇傳入。欄位讀到 `undefined`，`onModified` 寫入一個唔存在嘅 property，永遠唔會更新 Panel 嘅 working copy；Save 見冇變就乜都唔送。 | `SettingsCard.qml:141-163`, `Panel.qml:1254-1265`, `Panel.qml:743-746` | 在 `SettingsCard` 宣告兩個 property，改用 signal（`intervalModified(int)`）通知 Panel，跟 `editEnabled` / `enableToggled` 模式。 |
| **高** | **Home / XDG 路徑含空格時 desktop entry 寫入錯目錄**：`dest_desktop_file_path.replace(' ', '_')` 對「已 join 嘅完整路徑」做替換，`/home/John Doe/...` 會變成 `/home/John_Doe/...`，entry 寫去另一個 tree，之後 list 唔到。 | `provider_install.py:149-151` | 只 sanitize filename stem（本身已由 `remove_special_chars` 清走空格），唔好改路徑 component。 |
| **高** | **任意第三方 desktop entry 會被當成 plugin 安裝**：`_integrated_appimage_paths()` 將 `~/.local/share/applications` 入面所有 `.desktop` 嘅 `TryExec` 都當成已整合。手動裝嘅 AppImage 會出現在列表、`--integrate` 會回 `already-integrated` 但唔寫 apps.ini／source。 | `provider_listing.py:291-331`, `provider_listing.py:346-369` | 只承認 plugin 擁有嘅 entry：有 apps.ini record，或者 Exec 可以經 `launch.parse_entry_point_exec()` 解析。 |
| **高** | **`--remove` 假成功，甚至刪錯第三方 launcher**：unbound AppImage（例如上面嘅外部安裝）會跳過唔刪，但 `.desktop` 在 applications dir 內就照刪，最後仍然輸出 `result: removed`、exit 0；AppImage 檔案仲留喺度，使用者失去 menu entry。 | `provider_uninstall.py:66-96`, `commands/listing.py:140-147` | `uninstall` 回傳實際刪咗乜；AppImage 被拒刪時要報 error／partial，並列出剩餘路徑。 |
| **高** | **新整合會丟失 AppImage desktop entry 內嘅 `env VAR=...`**：只使用 `term_arguments['arguments']`，忽略 `env_vars`；desktop actions 亦直接傳 `env_variables=[]`。AppImage 原本指定嘅執行環境（例如 GTK_THEME）被靜靜移除。 | `provider_install.py:155-166, 188-195, 220-226` | 用 `term_arguments['env_vars']` 初始化 `el.env_variables`／plan；actions 用各自嘅 `a_exec_args['env_vars']`。 |
| **高** | **Error banner 幾秒內自動消失**：`refresh()` 每次成功 `--list-installed` 都 `Model.clearError()`；而 `runningPollTimer` 每 10 秒 refresh，remove／integrate／source 失敗後又即刻 refresh，訊息閃一下就冇，違反 README「errors stay until dismissed」。 | `Panel.qml:487`, `Panel.qml:932-938`, `Panel.qml:566-575,625-627` | `refresh()` 唔好清 error；只清由 list call 自己產生嘅 error，或者按 error subject 有針對性咁清。 |
| **高** | **Picker 關閉後 preview 可以「復活」，再按 Enter 會安裝未見過嘅 preview**：`clearPreview()` 將 `busyPreview` 清成 false；in-flight preview callback 返嚟時 path 冇變就照 `previewOpen = true`，即使 picker 已關；key catcher 之後收到 Enter 會直接 `confirmPreview()`。 | `PanelIntegrate.qml:23-35, 59-77`, `Panel.qml:1062-1065` | 加 request generation token；picker 關閉即令舊 request 失效；request 未完唔好重置 `busyPreview`。 |
| **高** | **任何 store 變更都重建全部 `AppRow` delegate**：`syncFromModel()` 每次 `items = Model.state.items.slice()`，Repeater model 一換就 destroy + recreate 全部 row。10 秒 poll、每個 status／busy／job tick 都發生；inline source editor 嘅焦點欄位被 destroy 時唔會發 `activeFocusChanged(false)`，`textFieldFocusCount` 卡住，`formEditing` 長期 true，快捷鍵／Esc 失效。 | `Panel.qml:298-315`, `Panel.qml:1339-1347`, `PanelSourceEditor.qml:70-76` | Array reference 未變就唔好 slice；row 內部 mutation 用 revision 或 `ListModel.setProperty`；焦點 owner 被 destroy 時重置 focus count／dropdown state。 |
| **高** | **aarch64 主機揀唔到多資產 release**：`_pick_asset_by_arch()` 只在 `len(possible)==1` 或 `system_arch=='x86_64'` 時揀 asset；aarch64 上如果 release 同時有 x86_64 同 aarch64 asset，會回 `None` → 永遠話冇 update。 | `updaters.py:361-372` | 加對稱嘅 `is_arm` 分支；冇命中時有明確 fallback 或回報 ambiguous。 |

---

## 中嚴重度 — 後端正確性、狀態一致性、效能

| 嚴重度 | 問題 | 證據 | 建議 |
|---|---|---|---|
| **中** | **`apps.ini` / `updates-state.json` 冇跨 process 鎖**：`Config` 每次 `refresh()` 重讀全檔再 `write()` 全檔；`--update --async` 多個 grandchild（Update all）同 listing repair、check sweep 可以互相覆蓋，丟失 app record 或令已退役嘅 pending verdict 復活。 | `ini_config.py:82-93`, `commands/update.py:26-36`, `commands/checks.py:144-171` | 用 `flock` 包住 read-modify-write，或做 `Config.transaction()`／per-app generation CAS。 |
| **中** | **`--list-installed` 有寫入副作用**：listing 會 `_repair_clobbered_desktop` / `_repair_entry_point_dir`，重寫 desktop entry 同 apps.ini；而佢係 10 秒 poll 嘅 read verb，會同其他操作搶檔。 | `provider_listing.py:236-289` | 將修復變成明確 command／background migration，或者至少加鎖同 throttle；read verb 保持純讀。 |
| **中** | **Keep-both 更新後新 copy 冇 update source**：新 path 係另一個 md5 section，舊 path 嘅 `update_manager` section 冇複製；新版本下次 `--update` 會話 `No update method was found`。另外成功後 `_retire_update_verdict(el)` 退咗舊 app 嘅 verdict，但舊 app 仍然裝住，下一輪 sweep 會再報 pending／再通知。 | `provider_install.py:242-245`, `provider_update.py:80-99`, `commands/update.py:326-340` | keep-both 時複製 manager config 去新 path；只退真正被替換咗嘅 element 嘅 verdict。（keep-both verdict 問題係 Low，見下） |
| **中** | **`commit_install` 非 transaction**：先 replace AppImage，再寫 icon、desktop entry、apps.ini。中間任何一步失敗都會留低一個冇 desktop entry／record 嘅 orphan AppImage；下次再整合會被改名再裝一份。 | `provider_install.py:279-345` | 任何 post-install 失敗 rollback 新 AppImage 同 icon；或者先 staging 再 atomic commit + journal。 |
| **中** | **並發 integrate 可以揀同一個 destination**：`_resolve_install_names()` 靠一次 `os.listdir` 揀名，跟住 `os.replace` 冇 O_EXCL／lock；兩個整合同時跑（drop + confirm）會互相覆蓋，apps.ini 亦只留一份。 | `install_writes.py:20-60`, `provider_install.py:45-64` | Plugin-wide install `flock`，或者用 exclusive create／link 搶名並重試 suffix。 |
| **中** | **GitHub URL 百分比編碼檔名對唔到 asset**：tag 有 `unquote`，但 filename 冇；`My%20App-1.0.AppImage` 會同 API 嘅 `My App-1.0.AppImage` 唔 match，integrate 失敗／auto-source glob 永遠唔中。 | `commands/urls.py:43-50` | `filename = unquote(paths[6])`；raw filename 只留畀下載 URL。 |
| **中** | **每次 extraction 都 hash 成個 AppImage 嘅 md5，但結果冇人讀**：大型 AppImage integrate／update 要額外完整讀一次檔，純粹浪費 I/O。 | `extractor.py:535-544`, `provider_types.py:82` | 刪除 `ExtractedAppImage.md5` 同 `get_file_hash(...,'md5')`，或者真係用嚟做 content identity。 |
| **中** | **10 秒 poll 熱路徑太重**：`--list-installed` 對每個 app 重讀 apps.ini（`Config.refresh()` 每次重建 parser）同打開 AppImage ELF 兩次；`is_installed` 用 `filecmp.cmp(..., shallow=False)` 完整比較所有已整合大檔；`cmd_update` 對同一 target resolve 兩次 full listing；`_make_app_json` 冇 probe 時每個 running row 再 spawn 兩次 `ps`；每次 listing 亦重跑 `ldconfig -p` fuse2 probe。 | `ini_config.py:22-28`, `updaters.py:974-990`, `provider_listing.py:353-377`, `commands/update.py:167,233`, `commands/envelope.py:84-113` | 每次 CLI invocation 只讀一次 apps.ini；ELF 用單一 fd；resolve 一次傳 `el`；`_make_app_json` 共用 cached probe；`is_installed` 先用 dev/ino/size 快篩；fuse2 probe 按 process cache 或放到 settings。 |
| **中** | **Update check 前置探測依賴硬編碼第三方 host**：`check_internet()` 打 `api.github.com` 同 `fedoraproject.org`；兩者任何一邊／兩邊 unreachable 就當離線，即使你嘅 GitLab／自架 Forgejo 明明通；亦洩漏每次 check 嘅時間／IP 去第三方。 | `net.py:67-76, 438-449`, `commands/checks.py:178-190` | 唔好做通用 connectivity preflight；直接打各自 update source，按 NetworkError 分類，或用戶可設定 probe。 |
| **中** | **Static URL source 係 UX 死路**：UI 可以設定普通 Static URL；check 用 size 比較報有 update，但 `download()` 因冇 digest 永遠拒絕，row 永遠 `cannot verify`／update 唔到，又冇喺設定時清楚警告。 | `updaters.py:378-407`, `updaters.py:263-273` | 設定 Static 時只接受 `.zsync`（或明確標示 check-only）；UI 顯示為何不可安裝。 |
| **中** | **短／截斷 ELF header 會 unexpected crash**：`get_elf_arch()` 未檢查 header 長度就 unpack `e_machine`；通過 AppImage magic 但 ELF 截短嘅檔會拋 `struct.error`，變成 generic unexpected error。 | `elf.py:80-95`, `provider_listing.py:417-420` | 長度不足回 `UNKNOWN`，並包住 `struct.error`。 |
| **中** | **Clobbered desktop repair 會永遠丟失版本**：repair 還原 TryExec／Exec／Icon，但 `apps.ini` 冇記 `version`，`X-AppImage-Version` 被 app 覆寫後就搵唔返。 | `provider_listing.py:203-240` | `plan.app_config` 記 `version`；repair 時補回 `X-AppImage-Version`。 |
| **中** | **`extract_terminal_arguments()` 誤將 executable 後面含 `=` 嘅 token 當 env assignment**：`app.AppImage mode=fast` 嘅 `mode=fast` 會被移出 argv、放入 `env_vars`；literal `env` token 亦會被無條件吞掉。後果：位置參數丟失；desktop entry rewrite／repair 時 `foo=bar` 會變成 `env foo=bar` 前綴，喺 launcher click 時套落 `python3 main.py` 後端 process 而唔係 app；panel launch 直接唔見咗呢個 argument。 | `utils.py:40-61`, `provider_install.py:194-200`, `provider_listing.py:93-101,270-274` | 只喺 executable 之前辨認 `env` prefix 同 `NAME=value`（`^[A-Za-z_][A-Za-z0-9_]*=`）；executable 之後全部當 arguments，唔好吞 literal `env`；加 `foo=bar`、literal `env`、`--opt=value` 回歸測試。 |
| **低** | `uninstall(remove_configuration=False)` 仍然刪晒所有 config；`update_desktop_file` 係死 code；`_get_file_from_args` 會靜靜忽略多餘／無效 positional；`_resolve_target` 錯誤訊息重複一行。 | `provider_uninstall.py:112-120`, `provider_install.py:368-400`, `commands/integrate.py:36-44`, `commands/envelope.py`（重複 `AppImage not integrated` 字串） | 刪除或修正；positional 超出一個就報 UsageError。 |

---

## 中嚴重度 — 安全性 / 健壯性

> 說明：部分項目（state dir 權限、same-user 改自己 desktop entry、job document 篡改）喺 `CONTRACT.md` 係 accepted same-user residual，下面保留係因為仍屬可收緊嘅 hygiene／robustness，唔係 privilege escalation。

| 嚴重度 | 問題 | 證據 | 建議 |
|---|---|---|---|
| **中** | **GitHub hostname 大小寫／port 令分類跌落 reduced assurance**：分類用 `parts.netloc == 'github.com'`，唔係 normalized `hostname`。`https://GitHub.com/...` 或 `https://github.com:443/...` 會跳過 github 分支，跌落 Forgejo 分支，lookup 失敗後 fallback 去 `POLICY_REDUCED` 只驗 magic + size，失去咗真 GitHub asset 嘅強制 sha256。同一 exact-netloc 比較亦會令 `gitlab.com`／`codeberg.org` 嘅大小寫／port 變體分類錯誤。呢個唔係 attacker-host bypass（`github.com.evil.com` 本身設計上行 reduced static path），而係 authentic GitHub URL 失去保證。 | `commands/urls.py:21-104`, `commands/integrate.py:98-137` | 用 `parts.hostname.lower().rstrip('.')`，處理 default port／拒非預設 port；已知 host 絕不可 downgrade 去 reduced assurance。 |
| **中** | **`Exec=` 序列化唔安全／唔 round-trip**：env assignments 同 args 用 raw space join；quoted token 讀入 `shlex.split` 後再 raw 寫返，空格／引號會改 argv；unbalanced quote 會令之後 listing skip 成個 app。Clobbered desktop entry 嘅 quoted env token（例如 `'A=1 sh -c "id"'`）會被 `_ENV_ASSIGNMENT` 接受，repair 後可變成 shell 執行——但呢個需要 app 本身已喺同一 user 下改自己 desktop entry，唔算 privilege escalation；主要缺陷係 quoting 正確性同 parser robustness。 | `launch.py:75-81, 105-124, 140-142`, `provider_listing.py:93-101, 176, 270-274` | 逐 token 做 desktop-entry quoting；env token 必須嚴格 `^[A-Za-z_][A-Za-z0-9_]*=[^\s\x00-\x1f]*$`；parser 拒絕 round-trip 唔到嘅 token，且 `ValueError` 要處理成 typed skip／error。 |
| **中** | **Icon display gate 可能驗錯檔案**：backend 用 `settings.appimages_folder()/.icons/<basename>` 驗證，QML 用 `dirname(app.path)/.icons/<base>` 載入。對於 external／搬過 folder 嘅 app，verdict 係 managed folder 嘅，但 QML 開另一個目錄嘅 icon，繞過 per-candidate gate。 | `commands/listing.py:50,165-179`, `lib/Model.js:737-748`, `AppRow.qml:110-128` | backend 直接回傳已驗證嘅 exact icon path candidates；QML 只載入 backend 回傳嗰幾個。 |
| **中** | **FUSE 子 process 只靠 basename 配對，可能殺錯 app**：`_mount_points()` 只比較 `/proc/mounts` source basename；兩個同名 AppImage（例如 `~/Downloads/foo.AppImage` 同 `~/AppImages/foo.AppImage`）同時運行時，update `quit_app()` 會把另一個 mount 嘅 children 當成自己，送 SIGTERM／SIGKILL。 | `procs.py:200-208, 220-240, 274-335` | 用 mount ID／`/proc/<pid>/mountinfo`／parent ancestry 綁定；basename 有多個候選時拒絕 signal children。 |
| **中** | **Desktop-id 撞名會覆蓋／shadow 其他 launcher**：命名衝突只檢查 managed AppImage folder，唔檢查 `~/.local/share/applications` 或者系統 desktop dirs。AppImage 名叫 `firefox` 可以寫出 user-level `firefox.desktop` 蓋過現有檔案／shadow 系統 entry。 | `install_writes.py:16-46`, `provider_install.py:45-63, 149-151` | 檢查所有 XDG applications dirs 同 plugin records 嘅 desktop id；撞到非 plugin 擁有嘅 `.desktop` 要拒絕或另起 suffix。 |
| **中** | **Root `.desktop` 搜尋可造成解壓 DoS**：`_find_desktop_file` 會逐個 root `*.desktop` 讀最多 256 KiB；quota 只限 inode 數同 stored bytes，唔限 decompressed metadata 總量。20,000 個高度可壓縮、冇 `Name=` 嘅 desktop 檔可令一次 preview／integrate 處理幾 GiB。 | `extractor.py:39-40, 253-285, 397-407` | 加 aggregate metadata read budget 同 root desktop candidate 上限，超額即 fail closed。 |
| **中** | **Untrusted app name／版本／path 當 rich text 渲染**：`AppRow` 主名稱、`PreviewCard`、`ForceQuitCard`、notice banner 等 `Text` 冇 `Text.PlainText`，desktop entry `Name` 含 HTML／`<img>` 可以被 AutoText 解讀，造成 UI spoofing／資源載入。 | `AppRow.qml:157-163`, `PreviewCard.qml:57-83`, `ForceQuitCard.qml:55-63`, `Panel.qml:1132-1139` | 所有顯示 backend／filename 來源字串嘅 `Text` 明確設 `textFormat: Text.PlainText`；保留 `metaText()` 嘅 escaped `StyledText`。 |
| **低** | **Config / state / job log 權限過寬**：`mkstemp` 後 `atomic_write` 一律 chmod 0644、parent dir 用預設 mode；job log `0644`，`_truncate_log_over_cap` 用 path reopen／truncate。寬鬆家目錄／共享 XDG_STATE_HOME 下其他 local user 可讀 URL／路徑／錯誤，甚至 symlink 攻擊 log 路徑。 | `utils.py:138-151`, `jobs.py:162-183, 215-222` | Plugin config/state dir 用 `0700`，settings／state／jobs 用 `0600`（desktop entry 保持 0644）；log 用 `O_NOFOLLOW` 或已開 fd truncate。 |
| **低** | **Source 檔案 plan 同 copy 之間有 TOCTOU**：`plan_install()` 讀 metadata 後，`_atomic_install()` 再 `realpath` 開過；如果來源喺共享可寫目錄，另一個 local user 可以換成另一個 regular file 再被 copy 入 managed folder。 | `install_writes.py:115-142`, `extractor.py:540-555` | 由頭到尾用同一個已開 fd（`O_NOFOLLOW` + `fstat`），或者 copy 前後核對 `(dev, ino, size, mtime, hash)`。 |
| **低** | **Squashfs symlink 解析冇 depth／cycle guard**：`_resolve()` 遞迴跟 symlink，冇 visited set；自指 symlink 會 `RecursionError`，變成 unexpected exception。 | `squashfs.py:587-613` | 加 hop 上限同 visited set，超過即 `SquashfsError`。 |
| **低** | **Desktop value sanitizer 只刪 `\n`**：`\r` 同其他 C0 control 仍會寫入 desktop file；來自 URL tag／自架 Forgejo／GitLab tag 嘅版本字串理論上可注入新 key／section。 | `desktop_entry.py:42-44`, `provider_update.py:14-37`, `commands/urls.py:43-50` | 拒絕所有 C0 controls（尤其 `\r`、`\0`），release tag 也先 validate。 |
| **低** | **External extractor 係 extract 完先檢查 quota**：`unsquashfs`／`bsdtar` 會先解壓成個 tree，之後 `_sanitize_extracted()` 才計 uncompressed size；壓縮炸彈可以喺檢查前撐爆 disk。另外 unsupported compression 喺 preflight 已經失敗，令 fallback 實際上唔可達。 | `extractor.py:253-285, 349-389` | 外部解壓前先用 `unsquashfs -ll`／metadata 計 uncompressed total，或限制 child rlimit／輸出大小；修正 preflight 同 fallback 次序。 |
| **低** | **Trash／download 臨時檔安全邊界**：`.trashinfo.tmp` 係固定路徑、`O_CREAT\|O_TRUNC` 冇 `O_EXCL/O_NOFOLLOW`；`download_to_file()` 亦用 `O_TRUNC` 冇 `O_NOFOLLOW/O_EXCL`。正常流程用 private mkdtemp，但 helper 本身唔安全。 | `trash.py:51-67`, `net.py:385-401` | 用 `mkstemp` 或 `O_EXCL\|O_NOFOLLOW`，經 fd 寫入再 rename。 |

---

## 中嚴重度 — 前端 UX、狀態、效能、無障礙

| 嚴重度 | 問題 | 證據 | 建議 |
|---|---|---|---|
| **中** | **背景更新完成後 bar badge 仍然顯示 phantom update**：Service adopt job 只通知，唔會 retire pending update；`Model.applyUpdates` 故意唔清冇報告嘅 app，所以 panel 關住時 job 完成，badge 會留到下次開 panel／sweep。 | `Service.qml:267-302`, `lib/Model.js` `applyUpdates` | `surfaceJobDecision` 喺 `done` + `updated`／`up-to-date` 時呼叫 `retirePendingUpdate`，必要時 refresh listing。 |
| **中** | **Settings 欄位就算修好 wiring 都極難用**：兩個 `NumberField` 被強制 non-editable，shell default `stepSize: 1`；360 → 15 要按 345 次，delay 5 → 1440 要按 1,435 次。 | `SettingsCard.qml:139-163`, `/usr/share/omarchy/shell/Ui/NumberField.qml:13` | 用 SafeTextField 整數輸入，或者較大 step（15/60）＋ preset 按鈕。 |
| **中** | **開 source editor 永遠 scroll 到最底**：`contentY = contentHeight - height` 唔理你撳邊一行；長 list 開第一行 gear 會跳去最後一行，editor 睇唔到，好似冇開。 | `PanelSourceEditor.qml:33-39` | 由 row 傳 index／y，只 scroll 到該 row + editor 可見。 |
| **中** | **Source prefill 靜靜失敗／覆蓋編輯**：`--get-update-source` 撞到 shared Process busy 時直接 return，表單留空白但睇落似已載入；Save 會用預設 bool `"false"` 覆蓋 `allow_prereleases`。慢返嚟嘅答案亦會覆蓋用戶已輸入嘅欄位／manager。 | `PanelSourceEditor.qml:43-65, 106-136` | 加 loading／dirty state；busy 要 retry；user 改過任何 field／manager 就丟棄或合併 prefill。 |
| **中** | **Job poll 每 3 秒喺 GUI thread 同步讀所有 app 文件**：`refreshJobStates()` queue 晒全部 installed apps，`jobFileView.waitForJob()` 係 blocking；N 個 app = N 次同步 file read，每個 adopt 再 `panel.syncFromModel()`，造成 N 次 full row rebuild。 | `PanelJobs.qml:25-61, 75-89` | 只 poll non-idle／just-started ids；一次 pass adopt 全部後只 `changed()` 一次；移除多餘 `syncFromModel()`。 |
| **中** | **Picker 焦點兩個方向都錯**：`openPicker()` 唔 focus 路徑欄，所以按 `i` 後打字仍然被 key catcher 當 shortcut（`r/u` 會直接觸發）；`dismissPreview()` 反而 focus 欄位，但 `SafeTextField` 唔處理 Escape，文件講嘅「再按 Esc 關 panel」永遠唔會發生。 | `PanelIntegrate.qml:14-21, 103-110`, `SafeTextField.qml:66-82` | open 時 focus 欄位；SafeTextField 發 cancel signal，panel 按順序 dismiss preview → picker → close。 |
| **中** | **冇鍵盤 traversal，亦冇 accessible name**：key catcher 吞咗 Tab 但 Panel 冇 implement `onTabRequested`；所有 row action 都係 icon-only `PanelActionButton`，只有 tooltip，冇 `Accessible.name`；launch 係裸 MouseArea。 | `Panel.qml:1032-1044`, `AppRow.qml:219/242/338` | 做 focus chain／row cursor；每個 icon button 同 launch 加 `Accessible.name`／role。 |
| **中** | **Python probe 結果用可變 state 分類，timeout 當 missing**：probe 啟動時嘅 `installingPython` 同結果返嚟時重新讀嘅值可以唔同；watchdog exit `-1` 被 `pythonProbeOutcome()` 當 "missing"，令 `pythonMissing` 永久 true、refresh 停用、install verify gate 又拒絕啟動。 | `PanelPython.qml:24-62`, `lib/Model.js:652-660`, `lib/Backend.js:165-172` | 將 `installing` 綁入 run context；exit `-1`／spawn failure 分類做 "unknown" 並顯示 probe error + retry。 |
| **中** | **Update all consent card 長 list 會爆版**：所有 pending app 名 join 成一個 wrapping Text，card 高度封頂但冇 scroll；app 多時 process 說明同 Confirm／Cancel 會被推落畫面外。 | `UpdateAllCard.qml:52-71`, `Panel.qml:1014-1018` | 名單截斷（「A, B and N more」）或放高度受限 Flickable，按鈕固定可見。 |
| **中** | **Enter 可以確認 disabled consent card 並靜靜 dismiss**：keyboard path 冇檢查 button enablement；job 已 active 時 `confirmForceQuit()` 先 dismiss card，再 `updateItem()` early return，使用者見到 card 消失但乜都冇發生。 | `Panel.qml:1062-1065`, `PanelUpdates.qml:47-55` | Enter handler 用同一 predicate 攔截；拒絕時保留 card 並顯示短 status。 |
| **中** | **Update all queue 喺 panel 關閉後消失**：`updateAllQueue` 住喺 panel object，panel unload 就冇；只係已經 spawn 咗嗰啲會跑，剩低嘅永遠唔會開始亦冇提示。 | `PanelUpdates.qml:85-110` | Queue 放去 Model／service 驅動；或者 queue 未空時阻止／警告關 panel。 |
| **中** | **Backend 10 秒 poll 成本高**：每次開 process 跑完整 listing（見上面 backend 熱路徑），再加 panel 對每個 Model mutation 重複 call `syncFromModel()`（49 處），一次 Browse click 已經做 3+ 次 full snapshot。 | `Panel.qml:837`, `PanelIntegrate.qml:142-145`, `PanelUpdates.qml:142-144`, `PanelJobs.qml:86-89` | 移除 mutator 後嘅重複 sync；用 `Qt.callLater` coalesce dirty sync；poll interval／背景更新可考慮按 panel 可見性調整。 |
| **低** | **Status timer 會卡死**：error 顯示中收到新 status，`onStatusTextChanged` 唔會 arm timer；error 之後被清走時 statusText 冇變，timer 永遠唔會再 arm，banner 留到按 Dismiss。 | `Panel.qml:1453-1459` | 喺 `onLastErrorChanged` 重新評估並啟動／停止 status timer。 |
| **低** | **SafeTextField AltGr 打唔到字**：任何 Control/Meta/Alt modifier 都 return，X11／Wayland 上 AltGr 以 Ctrl+Alt 送出，`@ € { }` 等字元入唔到，路徑／URL 難以輸入。 | `SafeTextField.qml:80` | 容許 `Qt.GroupSwitchModifier`，只 suppress 真正 shortcut（cut／copy／paste／select-all 等）。 |
| **低** | **ThemeIcon 每個 instance 同步讀 SVG 再重新 encode data URL**：每行 4+ 個 icon，開長 list = 4N 次 blocking read + regex + encodeURIComponent，每次 hover 變色再 encode。 | `ThemeIcon.qml:33-59` | Engine-wide cache SVG 文本，再 memoize `(name, color, strokeWidth)` → data URL。 |
| **低** | **Row 顯示 raw manager class name、通知文案 hardcode 英文、developer 診斷直接顯示**：row 印 `GithubUpdater` 而唔係 label；`Service.qml` 通知文案唔在 `Model.strings`；parse error 字串如 "Backend response had no installed list" 直接入 banner。 | `AppRow.qml:200-207`, `Service.qml:282-295`, `Panel.qml:486-503` | 用 `managersByName()/labelKey`；通知文案入 strings table；parse error 轉 user-facing copy。 |

---

## 低嚴重度 — 工程品質、CI、測試、文件、架構

| 嚴重度 | 問題 | 證據 | 建議 |
|---|---|---|---|
| **中** | **QML 驗證有盲區，已實際放行上面 Settings bug**：CI 只跑 static `qml-property-gate.sh`；真正 compile 所有 QML 嘅 `qml-compile-check.sh` 唔在 CI／release，而且冇 quickshell 就 exit 0 SKIP。Property gate 只檢查 instantiation 直接 assignment，睇唔到 `settingsCard.editInterval` 呢類 member read／write。 | `.github/workflows/ci.yml:158-168`, `scripts/ci/qml-compile-check.sh:24-31`, `scripts/ci/qml-property-gate.sh` | CI 加 headless Quickshell／Qt compile job；property gate 擴展到 component 內 `id.member` 讀寫；skipped 要至少變成 job warning。 |
| **中** | **Security coverage 測試係「對名字／對 script 文本」，唔係行為測試**：`REQUIRED_SCENARIOS` 靠 substring match `def test_...` 名，空殼 test 改名就過；`GateScriptLaunchPathTests` 只 assert regex 字串存在於 gate script，唔證明 gate 真係會 fail。Rule 5 只望 `subprocess.run` 後 6 行，好易繞過。 | `backend/tests/test_security_coverage.py:105-125, 176-200`, `scripts/ci/security-gates.sh:103-126` | 用 adversarial fixture 行為測試實際 gate script exit code；長遠用 ruff／bandit／semgrep 取代 regex grep。 |
| **中** | **CI 只測 Python 3.14，fallback 路徑冇測試**：`zstd` CLI fallback（<3.14）、舊版行為全部未跑；Arch／Omarchy 用戶唔一定 3.14。 | `.github/workflows/ci.yml:30-32`, `.github/workflows/release.yml:45-47`, `squashfs.py:69-97` | 加 Python 3.11–3.14 matrix，至少 3.12／3.13／3.14；README 寫明最低支援版本。 |
| **中** | **測試唔完全 hermetic**：squashfs 測試經 `urllib.request.urlretrieve` 由 GitHub 下載 ~10 MB Neovim AppImage，CI 受 GitHub 可用性／bytes 影響；`test_zz_real_state_canary.py` 靠檔名排序、讀環境 XDG_STATE_HOME，live panel 一齊跑會 flake。 | `backend/tests/helpers.py:22-39`, `test_squashfs.py:30-75`, `test_zz_real_state_canary.py:1-52` | 用細嘅 generated squashfs fixture；suite 入口統一 sandbox XDG；canary 改非致命 warning 或刪除。 |
| **中** | **Release workflow 權限過大、不可重現、漏 manifest checks**：workflow-wide `contents: write`；封包用 `cp -a` + `zip -r` 無 timestamp normalization／checksum；tag push 唔跑 CI 嘅 manifest／hygiene／GPL-header／raw size budget 檢查；`workflow_dispatch` 冇 tag parity guard。 | `.github/workflows/release.yml:14, 24-45, 70-110` | 將 write 權限收窄到 publish step；正常化 zip（`SOURCE_DATE_EPOCH`／sorted／`zip -X`）＋出 SHA256；抽 shared manifest gate 喺 release 都跑。 |
| **中** | **版本號三個來源唔一致**：manifest 0.12.1，但 `BACKEND_VERSION='0.4.2'` 仍用於 User-Agent，README／CONTRACT 又當 0.4.2 係 security posture 版本。 | `manifest.json:5`, `constants.py:31`, `net.py:36`, `README.md:68`, `backend/CONTRACT.md:436` | 單一版本來源（讀 manifest 或 CI 檢查同步）；0.4.2 改成明確嘅 `SECURITY_REVIEW_TAG` 或 bump。 |
| **中** | **CONTRACT 同 code 有漂移**：`runtime` block 文件話「every successful JSON envelope」但實際只有 `--list-installed`；preview `verification.policy` prose 只列 reduced／null 但 code 出 `strict`，JSON example 又冇 `policy`；app "real example" 漏咗 8+ additive keys。 | `backend/CONTRACT.md:120, 278-279, 348, 1128`, `commands/listing.py:70`, `commands/integrate.py:297-337`, `commands/envelope.py:96-146` | 用 code 重生 examples；統一 schema table 同 prose；加 CI check 至少驗關鍵 JSON keys。 |
| **低** | **README 44 KB、816 行，changelog 佔一半**：20 個版本 changelog 直接塞入 README，release notes 又由 git log 自動生成，重複維護。 | `README.md:360-816` | 搬去 `CHANGELOG.md` 或只用 GitHub Releases。 |
| **低** | **冇 formatter／linter／editorconfig**：~18k 行 Python／QML／JS，CI 只有 hand-rolled regex gates + unittest + JS vm harness。 | repo root 冇 `pyproject.toml`／`ruff.toml`／`.editorconfig` | 加 dev-only ruff／black config、`node --check`、`python -m compileall` CI step。 |
| **低** | **Panel 仍然係巨型 object**：`Panel.qml` 1,461 行、86 個 declared properties、67 個 function（~一半係 one-line delegating wrapper，11 個完全冇 caller）；controller 用 untyped `property var panel` 互相 mutate，仲並存 mirrored properties 同直接 `Model.state` 兩條讀路徑。 | `Panel.qml:244-257, 458-461, 674-684, 687-780, 795-804` | 刪 dead wrappers；將 settings 工作 copy／save chain 搬入 controller；統一讀 store 路徑；加 CI check 每個 Panel function 有外部 caller。 |
| **低** | **JS parser 重複兩份**：`Backend.parseJson` 同 `Model.parseDocument` 幾乎逐行一樣（last-valid line／outer recovery／event skip），改一邊唔會自動到另一邊。 | `lib/Backend.js:186-226`, `lib/Model.js:1052-1133` | 抽一個 shared parser library，其中一個 delegate 去另一個。 |
| **低** | **`cli.py` 變測試 monkeypatch facade**：re-export 大量 private names，production modules 再喺 call time `from .. import cli` 返去呼叫；依賴圖睇唔到，public surface 膨脹。 | `backend/omarchy_appimage/cli.py:1-70`, `commands/update.py:375,384`, `commands/jobs.py:91,176`, `commands/checks.py:265`, `commands/envelope.py:331` | verbs 直接 import 定義 module；tests patch 定義位置；`cli.py` 只留 USAGE + dispatch + main。 |
| **低** | **依賴 `qs.Ui` private members**：`PanelActionButton._hot`、`Button._reservedBorderLeft/Right` 係 underscore-prefixed shell 實作細節；Omarchy update 改名就靜靜壞 hover／寬度。 | `AppRow.qml:232,263,351,393`, `CardHeader.qml:85-86…258-259` | 包一層本地 wrapper，將 private lookup 集中一處；或用公開 property 重算。 |
| **低** | **Backend command 解析重複三份且 fallback 唔一致**：Panel、Service、BarWidget 各自算 `backendCommand`；BarWidget 硬編碼 canonical path，唔理 configured command／manifest。 | `Panel.qml:273-280`, `Service.qml:33-39`, `BarWidget.qml:53-54,106` | 統一 `Model.backendCommandFor(...)`，三個 surface 共用。 |
| **低** | **死 code／死 fields**：`Model.js` `execArguments`／`verification`／`downloadSize`／`lastUpdatesCheckMs`／`snapshot()` 大半欄位冇 consumer；Panel／Service `omarchyPath` 未用；backend `update_desktop_file`、`gnu_naturalsize`、`is_updatable_from_url`、`local_file`、`external_folder`、`InstallPlan.default_exec_arguments` 等冇人讀；`icon.py` 重複一行 `raise`。 | `lib/Model.js:451-466,803,843-845,1363`, `Panel.qml:33`, `Service.qml:25`, `provider_types.py:52-62`, `utils.py:260-270`, `icon.py:191-192` | 刪走或真正接入 UI／行為；減少誤導。 |
| **低** | **GPL 來源 provenance 冇 pin**：所有 backend file 寫「Derived from GearLever (c) mijorus」，但冇記錄上游 commit／tag／日期；Tabler icons 亦冇版本。 | `README.md:15-17`, `backend/omarchy_appimage/*.py:1-4`, `icons/LICENSE-TABLER.md` | 喺 `NOTICE`／`LICENSE` 記低 upstream commit／tag 同 Tabler 版本、實際 icon 清單。 |

---

## 建議修復次序

1. **先修會直接壞功能／資料錯嘅**：Settings property wiring、desktop path 空格、foreign desktop entry ownership + `--remove` 回報、Exec env 丟失、`extract_terminal_arguments()` 誤分類、error banner 被清、preview 復活、Repeater delegate 重建、aarch64 asset 選擇。
2. **再修並發同安全邊界**：`apps.ini`／`updates-state.json` flock、GitHub host 正規化、Exec quoting、icon gate path、procs basename 比對、job poll 只讀 active id。
3. **最後處理工程品質**：補 QML compile CI、property gate 擴展到 `id.member`、修 CONTRACT／version drift、拆走 dead code 同 Panel 巨型結構。

## 備註

- 以上所有 finding 基於 static code review；冇改動 repository code，亦冇執行 build／test。
- 部分項目（state dir 權限、same-user desktop entry/job document、publisher digest 冇獨立簽名）喺 `backend/CONTRACT.md` 屬 accepted residual；本 review 仍列出可收緊嘅 hygiene 部分，但唔應視為 privilege escalation。
- 跨模型 review 補充嘅 `extract_terminal_arguments()` 誤分類 `NAME=value` 問題已經核對 source 並整合到「中嚴重度 — 後端正確性」表。
