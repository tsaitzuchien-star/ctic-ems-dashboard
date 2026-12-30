# 中創園區 空調監控主機 唯讀記錄程式 (ac_logger.ps1)
# 每 60 秒用 DDE 向本機 InTouch WindowViewer 讀取冰桶/磁浮/BCU 點位，只讀不寫。
# 輸出：C:\BMS_Export\AC_yyyy-MM-dd.csv (每分鐘一列) 與 C:\BMS_Export\ac_latest.json
# 另每分鐘讀製冰／融冰／磁浮排程 → ac_latest.json 的 sched（2026-11-07）
# 另每分鐘讀冰水機房泵浦/水塔/溫度/差壓與空調箱狀態 → ac_latest.json 的 plant 與 PLANT_yyyy-MM-dd.csv（2026-11-06）
# 另外每 5 分鐘讀 fcu_tags.txt 列出的外氣溫溼度與全部小型送風機（運轉、室溫、設定溫度、冷水閥），
# 輸出 C:\BMS_Export\FCU_yyyy-MM-dd.csv（每 5 分鐘一列）。
param([switch]$Once, [switch]$Fcu)
$ErrorActionPreference = 'Stop'
$Out = 'C:\BMS_Export'
New-Item -ItemType Directory -Force $Out | Out-Null
$mtx = New-Object System.Threading.Mutex($false, 'Global\CTIC_AC_Logger')
if (-not $Once -and -not $Fcu -and -not $mtx.WaitOne(0)) { exit 0 }   # 已有一份在跑

$src = @"
using System; using System.Runtime.InteropServices; using System.Text;
public static class CticDde {
 public delegate IntPtr Cb(uint t,uint f,IntPtr hc,IntPtr h1,IntPtr h2,IntPtr hd,IntPtr d1,IntPtr d2);
 [DllImport("user32.dll")] static extern uint DdeInitializeW(ref uint id,Cb cb,uint cmd,uint res);
 [DllImport("user32.dll",CharSet=CharSet.Unicode)] static extern IntPtr DdeCreateStringHandleW(uint id,string s,int cp);
 [DllImport("user32.dll")] static extern IntPtr DdeConnect(uint id,IntPtr svc,IntPtr top,IntPtr cc);
 [DllImport("user32.dll")] static extern IntPtr DdeClientTransaction(IntPtr d,uint cb,IntPtr c,IntPtr it,uint fmt,uint typ,uint ms,out uint r);
 [DllImport("user32.dll")] static extern uint DdeGetData(IntPtr h,byte[] b,uint max,uint off);
 [DllImport("user32.dll")] static extern bool DdeFreeDataHandle(IntPtr h);
 [DllImport("user32.dll")] static extern bool DdeFreeStringHandle(uint id,IntPtr h);
 [DllImport("user32.dll")] static extern bool DdeDisconnect(IntPtr c);
 [DllImport("user32.dll")] static extern bool DdeUninitialize(uint id);
 [DllImport("user32.dll")] static extern uint DdeGetLastError(uint id);
 static Cb keep = (t,f,hc,h1,h2,hd,d1,d2) => IntPtr.Zero;
 public static string[] Read(string[] tags){ return Read(tags,5000,0); }
 // ms = 每點逾時；budget = 整批最多幾毫秒（0 = 不限）；連續 5 點逾時就放棄，避免 WindowViewer 卡住時整個程式停住
 public static string[] Read(string[] tags,uint ms,int budget){
  var sw=System.Diagnostics.Stopwatch.StartNew(); int fails=0;
  uint id=0; if(DdeInitializeW(ref id,keep,0x10,0)!=0) return null;
  IntPtr s=DdeCreateStringHandleW(id,"VIEW",1200), tp=DdeCreateStringHandleW(id,"TAGNAME",1200);
  IntPtr c=DdeConnect(id,s,tp,IntPtr.Zero);
  if(c==IntPtr.Zero){DdeFreeStringHandle(id,s);DdeFreeStringHandle(id,tp);DdeUninitialize(id);return null;}
  var o=new string[tags.Length];
  for(int i=0;i<tags.Length;i++){
   IntPtr it=DdeCreateStringHandleW(id,tags[i],1200); uint res;
   long t0=sw.ElapsedMilliseconds;
   IntPtr h=DdeClientTransaction(IntPtr.Zero,0,c,it,1,0x20B0,ms,out res);
   bool slow=(sw.ElapsedMilliseconds-t0)>=(long)(ms*0.9);
   if(h==IntPtr.Zero){ o[i]=""; if(slow) fails++; else fails=0;
    if(fails>=5 || (budget>0 && sw.ElapsedMilliseconds>budget)){ DdeFreeStringHandle(id,it); DdeDisconnect(c);DdeFreeStringHandle(id,s);DdeFreeStringHandle(id,tp);DdeUninitialize(id); return null; } }
   else{ fails=0;uint n=DdeGetData(h,null,0,0);var b=new byte[n];DdeGetData(h,b,n,0);DdeFreeDataHandle(h);o[i]=Encoding.Default.GetString(b).TrimEnd('\0','\r','\n',' ');}
   DdeFreeStringHandle(id,it);
  }
  DdeDisconnect(c);DdeFreeStringHandle(id,s);DdeFreeStringHandle(id,tp);DdeUninitialize(id); return o;
 }
}
"@
if (-not ('CticDde' -as [type])) { Add-Type -TypeDefinition $src }

# 欄位名 = InTouch 標籤名
$cols = [ordered]@{
  ice01_pct      = 'SGB1DC51_Sys_IB_Limit01'   # 冰桶01 液位 %
  ice02_pct      = 'SGB1DC51_Sys_IB_Limit02'   # 冰桶02 液位 %
  tank_out_c     = 'SGB1DC51_Sys_T17'          # 儲冰槽出水
  tank_in_c      = 'SGB1DC51_Sys_T18'          # 儲冰槽入水
  ice_low_sp     = 'SGB1DC51_Sys_IceSetPoint'  # 冰桶低限啟動 %
  mag_c1_pct     = 'SG_CHU2_Item30049'         # 磁浮壓縮機1 負載 %
  mag_c2_pct     = 'SG_CHU2_Item30051'
  mag_c1_kw      = 'SG_CHU2_Item30041'         # 磁浮壓縮機1 實際功率
  mag_c2_kw      = 'SG_CHU2_Item30043'
  mag_limit_pct  = 'SG_CHU2_Item40035'         # 負載限制 %
  mag_chws_c     = 'SG_CHU2_Item30001'         # 冰水出水
  mag_chwr_c     = 'SG_CHU2_Item30003'         # 冰水回水
  mag_cws_c      = 'SG_CHU2_Item30005'         # 冷卻水出水
  mag_cwr_c      = 'SG_CHU2_Item30007'         # 冷卻水回水
  chu2_st        = 'SGB1DC51_CHU2_ST'
  bcu_st         = 'SGB1DC51_BCU_ST'
  bcu_chwr_c     = 'SGB1DC51_Sys_T01'          # BCU 冰水回水
  bcu_chws_c     = 'SGB1DC51_Sys_T02'          # BCU 冰水出水
  bcu_kw         = 'CH2_SH_ACMP_B_BCU1_KW'
  flow_m3h       = 'CHSYS_FLOW_NOW'
  flow_tot_m3    = 'CHSYS_FLOW_TOT'
  cop            = 'COP'
  cop_rt         = 'COP_RT'
  kw_per_rt      = 'KW_RT'
}
$names = @($cols.Keys); $tags = [string[]]@($cols.Values)
$inv = [Globalization.CultureInfo]::InvariantCulture

# 冰水機房與空調箱狀態（給本機網站「空調系統圖」用，只讀不寫）：每分鐘讀一次，放進 ac_latest.json 的 plant，
# 另存 C:\BMS_Export\PLANT_yyyy-MM-dd.csv。標籤名都來自 InTouch DBDump（2026-11-05）。
$plantTags = [Collections.Generic.List[string]]::new()
$d = 'SGB1DC51_'
foreach ($e in @('CHU1','CHU2') + (1..6 | % { "CHP$_" }) + (1..8 | % { "CWP$_" }) + (1..5 | % { "SCHP$_" }) + (1..6 | % { "BP$_" }) + (1..3 | % { "CT$_" })) {
  $plantTags.Add("$d$($e)_ST"); $plantTags.Add("$d$($e)_TR")
}
foreach ($t in 'BCU_TR11','CHP5_VFD_FB','CHP6_VFD_FB','CT1_VFD_FB','CT2_VFD_FB','CT3_VFD_FB','BP3_VFD_FB','BP4_VFD_FB',
               'SCHP1_VFD_AOP','SCHP2_VFD_AOP','SCHP3_VFD_AOP','SCHP4_VFD_AOP','SCHP5_VFD_AOP',
               'Sys_DP_01','Sys_DP_02','SCHP_123_Valve01_FB','SCHP_45_Valve01_FB','Hex01_Valve01_FB','Hex02_Valve01_FB','ET2_Limit',
               'Hex01_T01','Hex01_T02','Hex01_T03','Hex01_T04','Hex02_T01','Hex02_T02','Hex02_T03','Hex02_T04') { $plantTags.Add("$d$t") }
foreach ($n in 1..19) { if ($n -ne 16) { $plantTags.Add(('{0}Sys_T{1:00}' -f $d, $n)) } }
# 外氣鎖定（2026-11-10）：現場 PLC 規則「外氣溫度低於設定值，冰機不開機」。畫面「冰水主機系統」左上角，只讀。
$plantTags.Add("$($d)CHU1_OAH"); $plantTags.Add("$($d)CHU1_OAH_SP")
# 外氣溫溼度候選點位（2026-11-19，Cliff：找濕度算濕球／露點／焓值）：CHU1_OAH 只有溫度。以下全部只讀，記一週後挑出正常的感測器。
foreach ($t in 'AHU_111_MAU_OATEMP','AHU_111_MAU_OARH','AHU_111_MAU_OAH') { $plantTags.Add($t) }   # 廚房外氣風機：外氣溫度／濕度／焓值 kJ/kg
foreach ($t in 'SG2F12BTU_02_TH01','SG2F12BTU_02_TH02','SG2F21BTU_01_TH01','SG2F21BTU_01_TH02','SG2F21BTU_01_TH03','SG2F21BTU_01_TH04',
               'SG2F22BTU_02_TH05','SG2F22BTU_02_TH06','SG2F22BTU_02_TH07') { $plantTags.Add("$($t)_T"); $plantTags.Add("$($t)_H") }   # A／B 棟 2F 溫溼度計
foreach ($u in 'AHU_111','AHU_112','AHU_121','AHU_122','AHU_1B1','AHU_1B2','AHU_G11','AHU_G21','AHU_G31','AHU_GB1','AHU_GB2',
               'PAH_111','PAH_112','PAH_121','PAH_122','PAH_131','PAH_132','PAH_211','PAH_212','PAH_213','PAH_221','PAH_222','PAH_231','PAH_232','PAH_241','PAH_242') {
  $plantTags.Add("$($u)_OAT"); $plantTags.Add("$($u)_OAH")   # 各空調箱外氣溫度／溼度
}
# 冷卻水塔設定溫度與手自動（2026-11-16，水塔待測項目）：只讀。
foreach ($n in 1..3) { foreach ($t in 'PID_SP','AM','SCADA_AM','VFD_AOP','VFD_AM') { $plantTags.Add("$($d)CT$($n)_$t") } }
# 儲冰／融冰搭配查核（2026-11-15，明年夏月規劃）：冰桶低限自動啟動、卸載點、融冰板熱與滷水泵 PID 設定、BCU 圖控手自動。全部只讀。
foreach ($t in 'CHU1_Sys_IcePoint_Load','CHU2_Sys_IcePoint_Load','Sys_IceSetPoint','BCU_Demanding','CHU2_Demanding',
               'BCU_SCADA_AM','BCU_Sys_Run','CHU2_SCADA_AM','CHU2_Sys_Run','Hex02_Valve01_PID_SP','Hex02_Valve01_AM','Hex02_Valve01_AOP',
               'Hex01_Valve01_PID_SP','BP3_PID_SP','BP4_PID_SP','BP3_VFD_AOP','BP4_VFD_AOP','BCU_Valve01_FB','BCU_Valve01_SCADA_AM',
               'Sys_IB_Limit01_offset','Sys_IB_Limit02_offset') { $plantTags.Add("$d$t") }
foreach ($u in 'AHU_111','AHU_112','AHU_121','AHU_122','AHU_1B1','AHU_1B2','AHU_G11','AHU_G21','AHU_G31','AHU_GB1','AHU_GB2',
               'PAH_111','PAH_112','PAH_121','PAH_122','PAH_131','PAH_132','PAH_211','PAH_212','PAH_213','PAH_221','PAH_222','PAH_231','PAH_232','PAH_241','PAH_242') {
  $plantTags.Add("$($u)_Fan_ST"); $plantTags.Add("$($u)_RA_T"); $plantTags.Add("$($u)_CV01_FB")
}
# COP 查核（2026-11-06）：各區 BTU 熱量計的瞬時流量（m³/h）與熱流量（GJ/h），加總可和冰水主機側流量計 CHSYS_FLOW_NOW 互相比對；
# 另讀主機冰水／冷卻水壓差（可用廠商壓損曲線推算蒸發器流量）與系統累積流量、累積熱量。全部只讀。
foreach ($b in 'PAH_131_BTU01','AHU121_122_BTU01','PAH121_122_BTU01','PAH_111_BTU01','AHU111_112_BTU01','FCU_B1_BTU01','AHU1B2_BTU01','AHU1B1_BTU01',
               'FCU_3F_BTU01','FCU_3FG_BTU01','FCU_2FG_BTU01','PAH_212_BTU01','PAH_211_BTU01','FCU_1FG_BTU01','FCU_1FB_BTU01','PAH_213_BTU01','FCU_1FB_BTU02',
               'PAH_221_BTU01','FCU_2FB_BTU01','PAH_222_BTU01','FCU_2FB_BTU02','PAH_231_BTU01','FCU_3FB_BTU01','PAH_232_BTU01','FCU_3FB_BTU02',
               'PAH_241_BTU01','FCU_4FB_BTU01','PAH_242_BTU01','FCU_4FB_BTU02') {
  $plantTags.Add("$($b)_Flow"); $plantTags.Add("$($b)_HeatFlow")
  $plantTags.Add("$($b)_T_Out"); $plantTags.Add("$($b)_T_In")   # 供水／回水溫度（2026-11-16，查 4 樓冷氣不冷）
}
# 各樓層分區冰水 BTU（2026-11-16，Cliff：4 樓去年反映出風溫度 25–26 °C）：進水溫度、回水溫度、即時流量，只讀。
# SG2F11BTU_01_01–09 = A 棟 1–3F；SG2F21BTU_01_01–07 = B 棟 1–2F；SG2F22BTU_02_01–04 = B 棟 4F、_05–06 = B 棟 3F
foreach ($z in @(1..9 | ForEach-Object { 'SG2F11BTU_01_{0:00}' -f $_ }) + @(1..7 | ForEach-Object { 'SG2F21BTU_01_{0:00}' -f $_ }) + @(1..6 | ForEach-Object { 'SG2F22BTU_02_{0:00}' -f $_ })) {
  $plantTags.Add("$($z)_Out_Temp"); $plantTags.Add("$($z)_Return_Temp"); $plantTags.Add("$($z)_Flow")
}
foreach ($t in 'SG_CHU2_Item30017','SG_CHU2_Item30019','SG_CHU2_Item30007','CHSYS_FLOW_TOT','CHSYS_B1F_BTU11_Heat_Acc','CHSYS_B1F_BTU12_Heat_Acc') { $plantTags.Add($t) }
# A136／A140 室內溫濕度（2026-12-30，進駐廠商反映 A136 冷氣未開；這兩間不在送風機清單，原本看不到）與 PAH-111 溫度設定。只讀。
foreach ($t in 'A136_RoomT','A136_RoomRH','A140_RoomT','A140_RoomRH','DDC687_002_A136_AI_T','DDC687_002_A136_AI_H','PAH_111_Set_T') { $plantTags.Add($t) }
$plantTags = [string[]]$plantTags.ToArray()

# 製冰／融冰／磁浮排程（2026-11-07，防止製冰主機和磁浮同時開造成超約）：只讀。
# InTouch 排程標籤：BCU_SCHI = BCU 製冰、BCU_SCHW = BCU 融冰、CHU2_SCH = 磁浮；_01 = 星期一 … _07 = 星期日。
# 另讀 BCU 啟動/停止命令。結果放進 ac_latest.json 的 sched，排程有變動時記到 sched_changes.log（誰改的看不到，但看得到幾點改的）。
$schedTags = [Collections.Generic.List[string]]::new()
foreach ($p in 'BCU_SCHI','BCU_SCHW','CHU2_SCH') {
  foreach ($n in 1..7) {
    $dd = '{0:00}' -f $n
    foreach ($f in 'StartHH','StartMM','StopHH','StopMM') { $schedTags.Add("$($p)_$($dd)_$f") }
    $schedTags.Add("$($p)_$($dd)SCHEn")
  }
}
$schedTags.Add('SGB1DC51_BCU_Run')
$schedTags = [string[]]$schedTags.ToArray()
$script:lastSched = $null

# B330 照明（2026-11-07，Cliff 要在即時監控看）：只讀。A/B 區總開關＋18 迴路的 _LIGHT_DO（指令值；DI 指向同一點，不是現場回授）。
$LightCircuits = @('EL3C_13','EL3C_14','EL3C_15','EL3C_16','EL3C_17','EL3C_18','EL3C_19',
                   'EL3C1_11','EL3C1_12','EL3C1_13','EL3C1_14','EL3C1_15','EL3C1_16','EL3C1_17','EL3C1_18','EL3C1_19','EL3C1_20','EL3C1_21')
$lightTags = [string[]](@('Light_B330_A_ALL_ONOFF','Light_B330_B_ALL_ONOFF') + @($LightCircuits | ForEach-Object { "Light_B330_$($_)_LIGHT_DO" }))
function Read-Light {
  $lv = [CticDde]::Read($lightTags, [uint32]1500, 10000)
  if ($null -eq $lv) { return $null }
  $n = @($lv | ForEach-Object { $x = 0.0; if ([double]::TryParse("$_", [Globalization.NumberStyles]::Float, $inv, [ref]$x)) { [int]$x } else { $null } })
  $c = [ordered]@{}; for ($i = 0; $i -lt $LightCircuits.Count; $i++) { $c[$LightCircuits[$i]] = $n[2 + $i] }
  return [ordered]@{ room = 'B330'; a_all = $n[0]; b_all = $n[1]; circuits = $c }
}

function Read-Sched {
  $sv = [CticDde]::Read($schedTags, [uint32]1500, 15000)
  if ($null -eq $sv) { return $null }
  $num = @{}
  for ($i=0; $i -lt $schedTags.Count; $i++) {
    $x = 0.0
    if ([double]::TryParse($sv[$i], [Globalization.NumberStyles]::Float, $inv, [ref]$x)) { $num[$schedTags[$i]] = $x }
  }
  $o = [ordered]@{}
  foreach ($k in @(@('ice','BCU_SCHI'), @('melt','BCU_SCHW'), @('chu2','CHU2_SCH'))) {
    $days = [ordered]@{}
    foreach ($n in 1..7) {
      $dd = '{0:00}' -f $n; $p = $k[1]
      $h1 = $num["$($p)_$($dd)_StartHH"]; $m1 = $num["$($p)_$($dd)_StartMM"]
      $h2 = $num["$($p)_$($dd)_StopHH"];  $m2 = $num["$($p)_$($dd)_StopMM"]; $en = $num["$($p)_$($dd)SCHEn"]
      $days["$n"] = [ordered]@{
        on  = $(if ($null -ne $h1 -and $null -ne $m1) { '{0:00}:{1:00}' -f [int]$h1, [int]$m1 } else { $null })
        off = $(if ($null -ne $h2 -and $null -ne $m2) { '{0:00}:{1:00}' -f [int]$h2, [int]$m2 } else { $null })
        en  = $(if ($null -ne $en) { [int]$en } else { $null })
      }
    }
    $o[$k[0]] = $days
  }
  $o['bcu_run'] = $num['SGB1DC51_BCU_Run']
  $txt = ($o | ConvertTo-Json -Compress -Depth 5)
  if ($null -ne $script:lastSched -and $txt -ne $script:lastSched) {
    "$(Get-Date -f 'yyyy-MM-dd HH:mm:ss') $txt" | Out-File (Join-Path $Out 'sched_changes.log') -Append -Encoding utf8
  }
  $script:lastSched = $txt
  return $o
}

function Read-Once {
  $now = Get-Date
  $v = [CticDde]::Read($tags)
  $ok = [int]($null -ne $v)
  $vals = foreach ($i in 0..($tags.Count-1)) {
    if (-not $ok) { '' } else {
      $d = 0.0
      if ([double]::TryParse($v[$i], [Globalization.NumberStyles]::Float, $inv, [ref]$d)) { [math]::Round($d,3).ToString($inv) } else { '' }
    }
  }
  $ts = $now.ToString('yyyy-MM-dd HH:mm:ss')
  $f = Join-Path $Out ('AC_' + $now.ToString('yyyy-MM-dd') + '.csv')
  if (-not (Test-Path $f)) { (@('time','viewer_ok') + $names) -join ',' | Out-File $f -Encoding ascii }
  ((@($ts,$ok) + $vals) -join ',') | Out-File $f -Append -Encoding ascii
  $j = [ordered]@{ time = $ts; viewer_ok = $ok }
  for ($i=0; $i -lt $names.Count; $i++) { $j[$names[$i]] = $(if ($vals[$i] -ne '') { [double]$vals[$i] } else { $null }) }
  if ($ok) {
    try {
      $pv = [CticDde]::Read($plantTags, [uint32]1500, 20000)
      if ($null -ne $pv) {
        $pl = [ordered]@{}; $row = @()
        for ($i=0; $i -lt $plantTags.Count; $i++) {
          $x = 0.0
          if ([double]::TryParse($pv[$i], [Globalization.NumberStyles]::Float, $inv, [ref]$x)) { $x = [math]::Round($x,2); $pl[$plantTags[$i]] = $x; $row += $x.ToString($inv) } else { $row += '' }
        }
        $j['plant'] = $pl
        # 注意：不能用 $d 組標籤名，上面解析數值的迴圈把 $d 蓋成 0.0（2026-11-16 修正：oat_c 之前一直是 null）
        $j['oat_c'] = $pl['SGB1DC51_CHU1_OAH']; $j['oat_sp_c'] = $pl['SGB1DC51_CHU1_OAH_SP']   # 外氣溫度／開機門檻
        $j['oat_locked'] = $(if ($null -ne $j['oat_c'] -and $null -ne $j['oat_sp_c']) { [int]($j['oat_c'] -lt $j['oat_sp_c']) } else { $null })   # 1 = 外氣低於門檻，冰機依規則不開機
        $pf = Join-Path $Out ('PLANT_' + $now.ToString('yyyy-MM-dd') + '.csv')
        $ph = (@('time') + $plantTags) -join ','
        if ((Test-Path $pf) -and ((Get-Content $pf -TotalCount 1) -ne $ph)) { Move-Item $pf ($pf -replace '\.csv$', ('_' + $now.ToString('HHmm') + '.csv')) -Force }
        if (-not (Test-Path $pf)) { $ph | Out-File $pf -Encoding ascii }
        ((@($ts) + $row) -join ',') | Out-File $pf -Append -Encoding ascii
      }
    } catch { "$(Get-Date -f s) PLANT $($_.Exception.Message)" | Out-File (Join-Path $Out 'ac_logger.log') -Append -Encoding utf8 }
    try { $sc = Read-Sched; if ($null -ne $sc) { $j['sched'] = $sc } }
    catch { "$(Get-Date -f s) SCHED $($_.Exception.Message)" | Out-File (Join-Path $Out 'ac_logger.log') -Append -Encoding utf8 }
    try { $lt = Read-Light; if ($null -ne $lt) { $j['light'] = $lt } }
    catch { "$(Get-Date -f s) LIGHT $($_.Exception.Message)" | Out-File (Join-Path $Out 'ac_logger.log') -Append -Encoding utf8 }
  }
  $tmp = Join-Path $Out 'ac_latest.tmp'
  ($j | ConvertTo-Json -Compress -Depth 6) | Out-File $tmp -Encoding ascii
  Move-Item -Force $tmp (Join-Path $Out 'ac_latest.json')
  return "$ts viewer_ok=$ok"
}

$FcuList = Join-Path $Out 'fcu_tags.txt'
function Read-Fcu {
  if (-not (Test-Path $FcuList)) { return 'no fcu_tags.txt' }
  $ft = [string[]]@(Get-Content $FcuList | Where-Object { $_.Trim() } | ForEach-Object { $_.Trim() })
  $now = Get-Date
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $v = [CticDde]::Read($ft)
  $ok = [int]($null -ne $v)
  $vals = foreach ($i in 0..($ft.Count-1)) {
    if (-not $ok) { '' } else {
      $d = 0.0
      if ([double]::TryParse($v[$i], [Globalization.NumberStyles]::Float, $inv, [ref]$d)) { [math]::Round($d,2).ToString($inv) } else { '' }
    }
  }
  $ts = $now.ToString('yyyy-MM-dd HH:mm:ss')
  $f = Join-Path $Out ('FCU_' + $now.ToString('yyyy-MM-dd') + '.csv')
  $head = (@('time','viewer_ok') + $ft) -join ','
  if ((Test-Path $f) -and ((Get-Content $f -TotalCount 1) -ne $head)) {
    # 點位清單改過：舊檔改名保留，另開新檔，避免欄位對不上
    Move-Item $f ($f -replace '\.csv$', ('_' + $now.ToString('HHmm') + '.csv')) -Force
  }
  if (-not (Test-Path $f)) { $head | Out-File $f -Encoding ascii }
  ((@($ts,$ok) + $vals) -join ',') | Out-File $f -Append -Encoding ascii
  $n = @($vals | Where-Object { $_ -ne '' }).Count
  return "$ts viewer_ok=$ok read $n/$($ft.Count) in $([math]::Round($sw.Elapsed.TotalSeconds,1)) s"
}

if ($Once) { Read-Once; exit 0 }
if ($Fcu) { Read-Fcu; exit 0 }
while ($true) {
  try { Read-Once | Out-Null } catch { "$(Get-Date -f s) $($_.Exception.Message)" | Out-File (Join-Path $Out 'ac_logger.log') -Append -Encoding utf8 }
  if ((Get-Date).Minute % 5 -eq 0) {
    try { Read-Fcu | Out-Null } catch { "$(Get-Date -f s) FCU $($_.Exception.Message)" | Out-File (Join-Path $Out 'ac_logger.log') -Append -Encoding utf8 }
  }
  $s = 60 - (Get-Date).Second; if ($s -le 0) { $s = 60 }
  Start-Sleep -Seconds $s
}
