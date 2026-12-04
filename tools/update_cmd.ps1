# 中創園區 程式更新信箱 (update_cmd.ps1)  2026-11-08
# Cliff 2026-11-08 授權（決策卡）：讓 Claude 透過指令信箱遠端更新機房電腦上的程式，但每次都要 Cliff 回「執行」。
# 兩台電腦都裝：空調監控主機 -PC ac、監控電腦 -PC bms。排程 CTIC_Update_Cmd 每 5 分鐘跑一次。
# 讀 GitHub tsaitzuchien-star/ctic-ems-dashboard 的 ems-commands 分支 commands/update_cmd.json：
#   {"id":"...","requested_by":"Cliff Tsai","approved_at":"...+08:00","expires":"...","note":"...",
#    "sha":"<主線上的 40 碼 commit>","files":[{"pc":"bms","file":"tools/line_push.py"}, ...]}
# 寫死的安全規則：
#   1) sha 必須是 main 分支上已合併的 commit（用 GitHub API 比對），否則整筆不做。
#   2) 只能覆蓋下面 $ALLOW 列出的既有程式檔，其他路徑一律擋下。
#   3) 要有 id（只做一次）、過期時間（核准後 24 小時內）。
#   4) 下載後先檢查語法（.ps1 用 PowerShell 解析、.py 用 python 編譯），不過就不換。
#   5) 舊檔先備份到 C:\BMS_Export\backup\，換完需要時重啟對應排程（schtasks /End 再 /Run）。
# 2026-12-04 加看門狗：監控電腦 8088 連續約 10 分鐘沒回應就自動重啟 CTIC_Local_Live（見 Invoke-Watchdog）。
# 停用：在 C:\BMS_Export 放 update_cmd_off.txt。結果：update_cmd_result.json（監控電腦 line_push 讀到後推 LINE）。
param([Parameter(Mandatory = $true)][ValidateSet('ac', 'bms')][string]$PC, [string]$File)
$ErrorActionPreference = 'Stop'
$Out = $(if ($env:CTIC_OUT) { $env:CTIC_OUT } else { 'C:\BMS_Export' })   # CTIC_OUT 只給測試用
$Repo = 'tsaitzuchien-star/ctic-ems-dashboard'
$Api = "https://api.github.com/repos/$Repo"
$CmdUrl = "$Api/contents/commands/update_cmd.json?ref=ems-commands"
$DoneFile = Join-Path $Out 'update_cmd_done.txt'
$ResultFile = Join-Path $Out 'update_cmd_result.json'
$Log = Join-Path $Out 'update_cmd.log'
$inv = [Globalization.CultureInfo]::InvariantCulture

# 可更新的檔案：repo 路徑 → 本機路徑、換完要重啟的排程（空字串 = 下次排程自然會用新版）
$ALLOW = @{
  ac  = @{
    'tools/ac_logger.ps1'  = @{ to = 'ac_logger.ps1';  task = 'CTIC_AC_Logger' }
    'tools/sched_cmd.ps1'  = @{ to = 'sched_cmd.ps1';  task = '' }
    'tools/mag_auto.ps1'   = @{ to = 'mag_auto.ps1';   task = 'CTIC_Mag_Auto' }
    'tools/fcu_guard.ps1'  = @{ to = 'fcu_guard.ps1';  task = '' }
    'tools/hist_export.ps1' = @{ to = 'hist_export.ps1'; task = '' }
    'tools/update_cmd.ps1' = @{ to = 'update_cmd.ps1'; task = '' }
  }
  bms = @{
    'tools/local_live.py'     = @{ to = 'local_live.py';     task = 'CTIC_Local_Live' }
    'tools/line_push.py'      = @{ to = 'line_push.py';      task = 'CTIC_Local_Live' }
    'tools/ems_calc.py'       = @{ to = 'ems_calc.py';       task = 'CTIC_Local_Live' }
    'tools/circuit_export.py' = @{ to = 'circuit_export.py'; task = '' }
    'index.html'              = @{ to = 'site\index.html';   task = '' }
    'circuit_test.html'       = @{ to = 'site\circuit_test.html'; task = '' }
    'hub.html'                = @{ to = 'site\hub.html';     task = '' }   # 2026-11-24 儀表板總覽
    'water.html'              = @{ to = 'site\water.html';   task = '' }
    'tools/hist_export.ps1'   = @{ to = 'hist_export.ps1';   task = '' }   # 2026-11-21 監控電腦匯出歷史（circuit_export 讀 bms_hist.json 叫用）
    'tools/update_cmd.ps1'    = @{ to = 'update_cmd.ps1';    task = '' }
  }
}

# 排程 → 主程式檔名（重啟時用來找殘留行程）
$TASK_MAIN = @{ CTIC_Local_Live = 'local_live.py'; CTIC_Mag_Auto = 'mag_auto.ps1'; CTIC_AC_Logger = 'ac_logger.ps1' }

function Log($m) { "$(Get-Date -f 'yyyy-MM-dd HH:mm:ss') $m" | Out-File $Log -Append -Encoding utf8 }
function Save-Result($r) {
  ($r | ConvertTo-Json -Depth 5) | Out-File $ResultFile -Encoding utf8
  Log ("$($r.id) $($r.status) " + (($r.lines) -join ' / '))
  "$($r.id)" | Out-File $DoneFile -Append -Encoding ascii
}
function Gh($url) { Invoke-RestMethod -Uri $url -Headers @{ 'User-Agent' = 'ctic-update-cmd'; Accept = 'application/vnd.github+json' } -TimeoutSec 30 }
function Syntax-Ok($path) {
  if ($path -like '*.ps1') {
    # Windows PowerShell 5.1 沒有 BOM 會把 UTF-8 中文當成 Big5 讀，整支程式壞掉（2026-11-08 第一次就是這樣）
    $b = [IO.File]::ReadAllBytes($path)
    if (-not ($b.Length -ge 3 -and $b[0] -eq 0xEF -and $b[1] -eq 0xBB -and $b[2] -eq 0xBF) -and ($b | Where-Object { $_ -ge 0x80 } | Select-Object -First 1)) { return $false }
    $e = $null; [void][Management.Automation.Language.Parser]::ParseFile($path, [ref]$null, [ref]$e)
    return (-not $e -or $e.Count -eq 0)
  }
  if ($path -like '*.py') {
    $py = (Get-Command python -ErrorAction SilentlyContinue)
    if (-not $py) { return $true }                       # 沒有 python 的電腦不會有 .py 檔
    & $py.Source -c "import sys,py_compile; py_compile.compile(sys.argv[1], doraise=True)" $path 2>$null
    return ($LASTEXITCODE -eq 0)
  }
  if ($path -like '*.html') { return ((Get-Content $path -Raw -Encoding utf8) -match '</html>') }
  return $false
}

# 重啟一個排程：/End → 關掉殘留舊程式 → /Run →（CTIC_Local_Live）實際連本機網站確認。回傳 @{ ok; lines }
function Restart-Task($t) {
  $lines = @(); $ok = $true
  schtasks /End /TN $t 2>&1 | Out-Null; Start-Sleep -Seconds 3
  # 2026-11-13：schtasks /End 有時沒把舊程式關乾淨（舊 pythonw 還佔著 8088），新程式看似啟動、網站卻連不上。
  # 所以 /End 之後，再把命令列含這支主程式的殘留行程確實關掉，才 /Run。
  $main = $TASK_MAIN[$t]
  if ($main) {
    $left = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessId -ne $PID -and "$($_.CommandLine)" -like "*$main*" })
    foreach ($p in $left) { try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop } catch { } }
    if ($left.Count) { $lines += "$t：關掉殘留的舊程式 $($left.Count) 個"; Start-Sleep -Seconds 2 }
  }
  $o = schtasks /Run /TN $t 2>&1
  if ($LASTEXITCODE -eq 0) { $lines += "已重啟排程 $t" } else { $lines += "重啟 $t 失敗：$o ⚠️"; $ok = $false }
  if ($t -eq 'CTIC_Local_Live') {
    # 重啟後實際連一次本機網站，確認真的有回應
    $up = $false
    for ($i = 0; $i -lt 12 -and -not $up; $i++) { Start-Sleep -Seconds 5; $up = (Site-Up) }
    $lines += $(if ($up) { "網站 localhost:8088 有回應 ✅" } else { "網站 localhost:8088 重啟後 60 秒仍沒回應 ⚠️ 請手動 schtasks /End、/Run CTIC_Local_Live" })
    if (-not $up) { $ok = $false }
  }
  return @{ ok = $ok; lines = $lines }
}
# 網站有回應，而且主迴圈還在跑才算正常。
# 2026-12-04 補：11/27 14:41 InTouch DDE 斷線時 local_live 主迴圈卡住，/api/live 可能還開著但數字停在舊時間，
# 磁浮契約保護因此 3.7 天沒有需量可用。所以 ok=true 時再看 time（HH:mm:ss）：超過 3 分鐘沒更新 = 卡住。
# ok=false（讀不到 InTouch）時主迴圈仍在跑、只是 WindowViewer 沒開，重啟也沒用，所以不算故障。
function Site-Up {
  try { $r = Invoke-WebRequest -Uri 'http://localhost:8088/api/live' -UseBasicParsing -TimeoutSec 10 } catch { return $false }
  try {
    $j = $r.Content | ConvertFrom-Json
    if ($j.ok -and "$($j.time)" -match '^\d{2}:\d{2}:\d{2}$') {
      $age = ((Get-Date) - [datetime]::ParseExact("$((Get-Date).ToString('yyyy-MM-dd')) $($j.time)", 'yyyy-MM-dd HH:mm:ss', $inv)).TotalMinutes
      if ($age -lt -720) { $age += 1440 }                  # 跨午夜
      if ($age -gt 3) { return $false }
    }
  } catch { }
  return $true
}

# 2026-12-04 根因：CTIC_Local_Live 用排程器預設「執行超過 72 小時就停止」，每 3 天被無聲關掉一次
# （12/1 07:21 啟動 → 12/4 07:21 停；11/25 16:01 → 11/28 16:01；log 沒有任何錯誤）。
# 看門狗第一次跑時把這個上限改成不限（PT0S），只做一次，結果回報 LINE / ems-feed。
function Fix-TimeLimit {
  $mark = Join-Path $Out 'watchdog_limit_fixed.txt'
  if (Test-Path $mark) { return }
  $res = [ordered]@{ id = "watchdog-limit-$((Get-Date).ToString('yyyyMMdd-HHmmss'))"; kind = 'update'; pc = 'bms';
                     time = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'); requested_by = '看門狗（自動）';
                     note = 'CTIC_Local_Live 取消 72 小時執行上限'; status = ''; lines = @() }
  try {
    $t = Get-ScheduledTask -TaskName 'CTIC_Local_Live' -ErrorAction Stop
    $old = "$($t.Settings.ExecutionTimeLimit)"
    if ($old -ne 'PT0S') {
      $t.Settings.ExecutionTimeLimit = 'PT0S'
      $null = Set-ScheduledTask -InputObject $t -ErrorAction Stop
      $now = "$((Get-ScheduledTask -TaskName 'CTIC_Local_Live').Settings.ExecutionTimeLimit)"
      $res.lines = @("監控電腦：CTIC_Local_Live 執行時間上限 $old → $now（不限），之後不會每 3 天被關掉")
    } else { $res.lines = @("監控電腦：CTIC_Local_Live 執行時間上限本來就是不限（PT0S）") }
    $res.status = 'done'
    "$(Get-Date -f 'yyyy-MM-dd HH:mm:ss') $old" | Out-File $mark -Encoding utf8
  } catch {
    $res.status = 'failed'
    $res.lines = @("監控電腦：改不了 CTIC_Local_Live 的 72 小時上限：$($_.Exception.Message) ⚠️ 看門狗仍會在停掉後約 10 分鐘自動重啟")
    "$(Get-Date -f 'yyyy-MM-dd HH:mm:ss') failed: $($_.Exception.Message)" | Out-File $mark -Encoding utf8   # 只試一次，不要每 5 分鐘報錯
  }
  Save-Result $res
}

# ---- 8088 看門狗（2026-12-04 Cliff：「我需要他會自動重啟」）----
# 只在監控電腦。每次排程（5 分鐘）連一次 localhost:8088/api/live；連續 2 次沒回應（約 10 分鐘）就自動重啟 CTIC_Local_Live。
# 保護：重啟後 20 分鐘內不再重啟；同一天最多自動重啟 4 次（超過就只回報、等人處理）。
# 停用看門狗（不影響更新信箱）：在 C:\BMS_Export 放 watchdog_off.txt。狀態檔 watchdog_state.json。
function Invoke-Watchdog {
  if (Test-Path (Join-Path $Out 'watchdog_off.txt')) { return }
  try { Fix-TimeLimit } catch { Log "watchdog limit fix error: $($_.Exception.Message)" }
  $sf = Join-Path $Out 'watchdog_state.json'
  $st = $null; try { if (Test-Path $sf) { $st = Get-Content $sf -Raw -Encoding utf8 | ConvertFrom-Json } } catch { }
  $today = (Get-Date).ToString('yyyy-MM-dd')
  $fails = 0; $last = ''; $day = $today; $count = 0; $warned = ''
  if ($st) { $fails = [int]$st.fails; $last = "$($st.last_restart)"; $day = "$($st.day)"; $count = [int]$st.count; $warned = "$($st.warned)" }
  if ($day -ne $today) { $day = $today; $count = 0 }
  if (Site-Up) { $fails = 0 }
  else {
    $fails++
    Log "watchdog: localhost:8088 沒回應（連續 $fails 次）"
    $recent = $false
    if ($last) { try { $recent = (((Get-Date) - [datetime]::Parse($last, $inv)).TotalMinutes -lt 20) } catch { } }
    if ($fails -ge 2 -and -not $recent) {
      $res = [ordered]@{ id = "watchdog-$((Get-Date).ToString('yyyyMMdd-HHmmss'))"; kind = 'update'; pc = 'bms';
                         time = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'); requested_by = '看門狗（自動）';
                         note = '本機能管網頁 8088 約 10 分鐘沒回應或數字沒更新'; status = ''; lines = @() }
      if ($count -ge 4) {
        if ($warned -ne $today) {
          $res.status = 'failed'; $res.lines = @("監控電腦：8088 今天已自動重啟 $count 次仍一直停，不再自動重啟 ⚠️ 請人工檢查")
          Save-Result $res; $warned = $today
        }
      } else {
        $r = Restart-Task 'CTIC_Local_Live'
        $count++; $last = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss', $inv); $fails = 0
        $res.status = $(if ($r.ok) { 'done' } else { 'failed' })
        $res.lines = @("監控電腦：8088 沒回應或需量停止更新，看門狗自動重啟（今天第 $count 次）") + $r.lines
        Save-Result $res
      }
    }
  }
  ([ordered]@{ fails = $fails; last_restart = $last; day = $day; count = $count; warned = $warned } | ConvertTo-Json) |
    Out-File $sf -Encoding utf8
}

# ---- 讀指令 ----
if (Test-Path (Join-Path $Out 'update_cmd_off.txt')) { exit 0 }
$mtx = New-Object System.Threading.Mutex($false, 'Global\CTIC_Update_Cmd')
if (-not $mtx.WaitOne(0)) { exit 0 }
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
if ($PC -eq 'bms' -and -not $File) { try { Invoke-Watchdog } catch { Log "watchdog error: $($_.Exception.Message)" } }
if ($File) { $cmd = Get-Content $File -Raw -Encoding utf8 | ConvertFrom-Json }
else {
  try { $r = Gh $CmdUrl; $cmd = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String(($r.content -replace '\s', ''))) | ConvertFrom-Json }
  catch {
    if ("$($_.Exception.Message)" -match '404') { exit 0 }
    # API 次數用完（公司共用對外 IP，沒登入每小時 60 次）→ 改讀 raw（可能有幾分鐘快取）
    try { $cmd = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 -Headers @{ 'User-Agent' = 'ctic-update-cmd' } `
                   -Uri ("https://raw.githubusercontent.com/$Repo/ems-commands/commands/update_cmd.json?t=" + [DateTime]::UtcNow.Ticks)).Content | ConvertFrom-Json }
    catch { if ("$($_.Exception.Message)" -notmatch '404') { Log "fetch failed: $($_.Exception.Message)" }; exit 0 }
  }
}
if (-not $cmd.id) { exit 0 }
$mine = @($cmd.files | Where-Object { "$($_.pc)" -eq $PC })
if ($mine.Count -eq 0) { exit 0 }                         # 這筆沒有要更新這台
$done = @(); if (Test-Path $DoneFile) { $done = @(Get-Content $DoneFile | ForEach-Object { $_.Trim() }) }
if ($done -contains "$($cmd.id)") { exit 0 }

$res = [ordered]@{ id = "$($cmd.id)"; kind = 'update'; pc = $PC; time = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss');
                   requested_by = "$($cmd.requested_by)"; note = "$($cmd.note)"; status = ''; lines = @() }
$pcName = $(if ($PC -eq 'ac') { '空調監控主機' } else { '監控電腦' })
try {
  $exp = [datetimeoffset]::Parse("$($cmd.expires)", $inv); $apv = [datetimeoffset]::Parse("$($cmd.approved_at)", $inv)
} catch { $res.status = 'rejected'; $res.lines = @("$pcName：指令沒有正確的核准時間或過期時間"); Save-Result $res; exit 0 }
if ([datetimeoffset]::Now -gt $exp) { $res.status = 'rejected'; $res.lines = @("$pcName：指令已過期"); Save-Result $res; exit 0 }
if (($exp - $apv).TotalHours -gt 24) { $res.status = 'rejected'; $res.lines = @("$pcName：過期時間超過核准後 24 小時"); Save-Result $res; exit 0 }
$sha = "$($cmd.sha)"
if ($sha -notmatch '^[0-9a-f]{40}$') { $res.status = 'rejected'; $res.lines = @("$pcName：sha 格式不對（要 40 碼）"); Save-Result $res; exit 0 }
$bad = @($mine | Where-Object { -not $ALLOW[$PC].ContainsKey("$($_.file)") } | ForEach-Object { "$($_.file)" })
if ($bad.Count) { $res.status = 'rejected'; $res.lines = @("$pcName：不在可更新清單：$($bad -join ', ')"); Save-Result $res; exit 0 }

# sha 一定要在 main 上（compare sha...main：identical 或 ahead 代表 main 已包含它）
if (-not $File) {
  $onMain = $null; $how = ''
  try { $cmp = Gh "$Api/compare/$sha...main"; $onMain = (@('identical', 'ahead') -contains "$($cmp.status)"); $how = "$($cmp.status)" }
  catch {
    # API 被擋時改看主線的 commit 清單（github.com 的 Atom feed，最近約 20 筆，不算 API 次數）
    try {
      $feed = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 -Headers @{ 'User-Agent' = 'ctic-update-cmd' } -Uri "https://github.com/$Repo/commits/main.atom").Content
      $onMain = ($feed -match "Commit/$sha"); $how = 'atom'
    } catch { Log "main check failed: $($_.Exception.Message)"; exit 0 }   # 網路問題，下次再試
  }
  if (-not $onMain) { $res.status = 'rejected'; $res.lines = @("$pcName：$($sha.Substring(0,7)) 不在主線上（$how），不更新"); Save-Result $res; exit 0 }
}

# ---- 下載、檢查、備份、替換 ----
$tmpDir = Join-Path $Out 'update_tmp'; New-Item -ItemType Directory -Force $tmpDir | Out-Null
$bakDir = Join-Path $Out 'backup'; New-Item -ItemType Directory -Force $bakDir | Out-Null
$staged = @()
foreach ($f in $mine) {
  $a = $ALLOW[$PC]["$($f.file)"]; $tmp = Join-Path $tmpDir ((($a.to -split "[\\/]")[-1]))
  try {
    if ($File) { Copy-Item (Join-Path (Split-Path $File) ((($a.to -split "[\\/]")[-1]))) $tmp -Force }   # 測試用
    else { Invoke-WebRequest -UseBasicParsing -TimeoutSec 60 -Uri "https://raw.githubusercontent.com/$Repo/$sha/$($f.file)" -OutFile $tmp }
  } catch { $res.status = 'failed'; $res.lines = @("$pcName：下載 $($f.file) 失敗，全部沒換：$($_.Exception.Message)"); Save-Result $res; exit 0 }
  if ((Get-Item $tmp).Length -lt 200 -or -not (Syntax-Ok $tmp)) { $res.status = 'failed'; $res.lines = @("$pcName：$($f.file) 語法檢查沒過，全部沒換"); Save-Result $res; exit 0 }
  $staged += [pscustomobject]@{ file = "$($f.file)"; tmp = $tmp; dest = (Join-Path $Out $a.to); task = $a.task }
}
$stamp = Get-Date -f 'yyyyMMdd_HHmmss'; $tasks = @()
foreach ($s in $staged) {
  if (Test-Path $s.dest) { Copy-Item $s.dest (Join-Path $bakDir ("{0}.{1}" -f ((($s.dest -split "[\\/]")[-1])), $stamp)) -Force }
  Copy-Item $s.tmp $s.dest -Force
  $res.lines += "$pcName：$($s.file) 已更新（$($sha.Substring(0,7))，舊檔備份 backup\$((($s.dest -split "[\\/]")[-1])).$stamp）"
  if ($s.task -and $tasks -notcontains $s.task) { $tasks += $s.task }
}
$res.status = 'done'
foreach ($t in $tasks) {
  if ($File) { $res.lines += "（測試：不重啟 $t）"; continue }
  $r2 = Restart-Task $t
  $res.lines += $r2.lines
  if (-not $r2.ok) { $res.status = 'failed' }
}
Save-Result $res
