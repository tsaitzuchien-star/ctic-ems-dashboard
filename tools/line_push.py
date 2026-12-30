"""LINE 推播（LINE 官方帳號 Messaging API broadcast：加官方帳號為好友的人都會收到）。

由 local_live.py 每 5 秒呼叫 Notifier.tick()；同資料夾沒有 line_token.txt 就完全不動作。
推播內容：
1. 需量警報：15 分鐘推估達契約 90% / 95% / 100%，同一個 15 分鐘時段每個等級只推一次。
2. 磁浮自動控制（mag_auto.ps1 -Live）實際寫入時：時間、調到幾 %、原因。
3. 系統異常與恢復：讀不到 InTouch、空調監控主機資料超過 10 分鐘沒更新、自動控制程式沒回應、「是否啟用」被取消。
4. 每日摘要：08:00（昨天）、19:10（今天）。
5. 製冰／磁浮防超約（2026-11-07）：製冰主機 BCU-1 在白天（07:30–22:00）運轉就立刻推播（磁浮同時開會寫出來），
   夏月平日 16:00–22:00 磁浮還在轉也推播；製冰／融冰／磁浮排程一被修改就推播新舊值與檢查結果；
   每天 21:30 檢查今晚製冰與明天融冰／磁浮排程，有問題才推播。全部只讀，不會去動任何設備。
6. 排程指令信箱（sched_cmd.ps1）的執行結果：已執行／被擋下／沒完成，每筆推一次。
7. 磁浮開機看門狗（2026-11-10）：排程開機 10 分鐘後還沒運轉 → 依現場外氣鎖定判斷是正常還是異常。
8-1. A136 室溫提醒（2026-12-30，Cliff）：A136 有自己的獨立（直膨式）空調，監控系統沒有它的開關點，
   平日 08:00–18:00 室溫連續 10 分鐘 ≥26°C → 每天推播一次，請同仁到現場開；不會去動磁浮或任何設備。
為了守住免費方案每月 200 則（則數 × 好友人數），每天最多推 MAX_PER_DAY 則（摘要不受限）。
8. 紀錄寫回 GitHub（2026-11-21，LINE 額度用完後 Cliff 選的做法）：同資料夾有 github_token.txt 時，
   所有通知與指令／程式更新的執行結果，每 2 分鐘最多一次批次送到 Smart-Energy-Dashboard 的 ems_feed 工作流程，
   存進 ems-feed 分支（feed.jsonl、results/*.json），Claude 自己讀來確認。
   這時下面幾類「只寫 GitHub、不推 LINE」：指令／程式更新成功與試跑、磁浮自動控制例行調整、磁浮依外氣鎖定不開機的說明。
   被擋下／失敗的結果、告警、恢復、每日摘要照樣推 LINE。GitHub 連續送不出去 6 分鐘，指令結果改回推 LINE。

測試：python line_push.py --test   （先印出方案上限／本月已用／好友數，再送一則測試訊息）
      python line_push.py --test --quota   （只看用量，不送）
"""
import datetime as dt
import json
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN_FILE = os.path.join(HERE, "line_token.txt")
STATE_FILE = os.path.join(HERE, "line_state.json")
LOG = os.path.join(HERE, "line_push.log")
URL = "https://api.line.me/v2/bot/message/broadcast"
MAX_PER_DAY = 12
LEVELS = (1.00, 0.95, 0.90)
SUMMARY_AM, SUMMARY_PM = "08:00", "19:10"
GH_TOKEN_FILE = os.path.join(HERE, "github_token.txt")   # 只開 Smart-Energy-Dashboard Actions 寫入權限（circuit_export.py 也用這個）
FEED_URL = ("https://api.github.com/repos/tsaitzuchien-star/Smart-Energy-Dashboard"
            "/actions/workflows/ems_feed.yml/dispatches")
FEED_EVERY_S = 120             # 最多每 2 分鐘送一批
A136_TAG, A136_WARM_C, A136_HOLD_S = "DDC687_002_A136_AI_T", 26.0, 600   # A136 室溫提醒（只讀）
FEED_MAX_CHARS = 60000         # workflow_dispatch 單一輸入上限 65535 字
FEED_QUEUE_MAX = 300
FEED_FALLBACK_TRIES = 3
# 已知資料異常的日子（上線前的事件）：不進節電基準、不進累計。
# 2026-11-30 08:45～12-08 12:00 大部分分路電表通訊中斷，磁浮電表讀值凍結（日報誤算成省 100%）。
DQ_KNOWN_BAD = {"2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04",
                "2026-12-05", "2026-12-06", "2026-12-07", "2026-12-08"}        # 指令結果連續 3 次（約 6 分鐘）送不上 GitHub → 改推 LINE


def _hist_baseline():
    """歷史人工基準（網站同一份）：C:\\BMS_Export\\site\\data\\savings_baseline.json，沒有就找本程式旁邊。"""
    for p in (os.path.join(HERE, "site", "data", "savings_baseline.json"), os.path.join(HERE, "savings_baseline.json")):
        try:
            with open(p, encoding="utf-8-sig") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return None


def _log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


def send(text, token):
    """先用 Python 送；公司網路攔 SSL 時改用 Windows PowerShell 送。回傳 True/False。"""
    import urllib.request
    body = json.dumps({"messages": [{"type": "text", "text": text[:4900]}]}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            _log(f"sent ({r.status}) {text[:40]!r}")
            return True
    except Exception as e:
        err = e
    if os.name != "nt":
        _log(f"send failed: {err}")
        return False
    import base64
    import subprocess
    import tempfile
    with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as f:
        f.write(body)
        path = f.name
    ps = ("[Net.ServicePointManager]::SecurityProtocol='Tls12';"
          "$b=[IO.File]::ReadAllBytes($env:LINE_BODY);"
          "$r=Invoke-WebRequest -UseBasicParsing -Method Post -Uri 'https://api.line.me/v2/bot/message/broadcast' "
          "-Headers @{Authorization='Bearer '+$env:LINE_TOKEN} -ContentType 'application/json; charset=utf-8' -Body $b;"
          "$r.StatusCode")
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                             env=dict(os.environ, LINE_TOKEN=token, LINE_BODY=path),
                             capture_output=True, text=True, timeout=60, creationflags=0x08000000)
        ok = out.stdout.strip().endswith("200")
        _log(f"sent via powershell ({out.stdout.strip()[-3:]}) {text[:40]!r}" if ok else
             f"send failed: python {err}; powershell {out.stdout.strip()[-200:]} {out.stderr.strip()[:200]}")
        return ok
    except Exception as e2:
        _log(f"send failed: python {err}; powershell {e2}")
        return False
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def gh_dispatch(items, token):
    """把一批紀錄送到 ems_feed 工作流程。成功（HTTP 204）回傳 True。公司網路攔 SSL 時改用 PowerShell。"""
    import urllib.request
    body = json.dumps({"ref": "main", "inputs": {"body": json.dumps(items, ensure_ascii=False)}},
                      ensure_ascii=False).encode("utf-8")
    hdr = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
           "User-Agent": "ctic-line-push", "Content-Type": "application/json; charset=utf-8"}
    try:
        with urllib.request.urlopen(urllib.request.Request(FEED_URL, data=body, method="POST", headers=hdr),
                                    timeout=30) as r:
            return r.status in (200, 204)
    except Exception as e:
        err = e
    if os.name != "nt":
        _log(f"feed failed: {err}")
        return False
    import base64
    import subprocess
    import tempfile
    with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as f:
        f.write(body)
        path = f.name
    ps = ("[Net.ServicePointManager]::SecurityProtocol='Tls12';"
          "$b=[IO.File]::ReadAllBytes($env:GH_BODY);"
          "$h=@{Authorization='Bearer '+$env:GH_TOKEN;Accept='application/vnd.github+json';'User-Agent'='ctic-line-push'};"
          "$r=Invoke-WebRequest -UseBasicParsing -Method Post -Uri $env:GH_URL -Headers $h "
          "-ContentType 'application/json; charset=utf-8' -Body $b;$r.StatusCode")
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                             env=dict(os.environ, GH_TOKEN=token, GH_BODY=path, GH_URL=FEED_URL),
                             capture_output=True, text=True, timeout=60, creationflags=0x08000000)
        ok = out.stdout.strip().endswith("204")
        if not ok:
            _log(f"feed failed: python {err}; powershell {out.stdout.strip()[-200:]} {out.stderr.strip()[:200]}")
        return ok
    except Exception as e2:
        _log(f"feed failed: python {err}; powershell {e2}")
        return False
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# ---- 製冰／磁浮防超約（只讀檢查） ----
ICE_ON_KW = 30.0               # BCU-1 超過這個值算製冰中（製冰約 240 kW，待機只有零點幾 kW）
MAG_ON_KW = 10.0               # 磁浮兩台壓縮機合計超過這個值算運轉中
ICE_OK_FROM, ICE_OK_TO = "22:00", "07:30"   # 允許製冰的時段（跨午夜）；以外就是白天，會和上班空調疊在一起
ICE_REPEAT_MIN, ICE_REPEAT_MAX = 10, 3      # 白天製冰沒停：每 10 分鐘再推一次，最多 3 次
SCHED_CHECK_AT = "21:30"       # 每天檢查今晚製冰與明天融冰／磁浮排程（製冰通常 23:55 開始）
WD = "一二三四五六日"
SCHED_NAMES = {"ice": "製冰", "melt": "融冰", "chu2": "磁浮"}
START_LATE_MIN = 10             # 磁浮排程開機時間過了幾分鐘還沒運轉就檢查（2026-11-10）
START_WARM_MIN = 15             # 鎖定後外氣回升到門檻以上、持續幾分鐘仍沒開才警報
CMD_RESULT = r"\\10.10.2.4\AC_Export\sched_cmd_result.json"
# 送風機巡檢 fcu_guard.ps1 的狀態（2026-12-22）：fan_stuck = 下班關機後風扇狀態仍在轉、重送 2 次也沒停的送風機
FCU_GUARD_STATUS = r"\\10.10.2.4\AC_Export\fcu_guard_status.json"
FAN_CHECK_S = 60   # 空調監控主機 sched_cmd.ps1（指令信箱）的執行結果
# 程式更新信箱 update_cmd.ps1 的結果（2026-11-08）：本機（監控電腦）與空調監控主機各一份。state 鍵 → 檔案
RESULT_FILES = {"cmd_seen": CMD_RESULT,
                "upd_seen_bms": r"C:\BMS_Export\update_cmd_result.json",
                "upd_seen_ac": r"\\10.10.2.4\AC_Export\update_cmd_result.json"}


def is_summer(d):
    return (5, 16) <= (d.month, d.day) <= (10, 15)


def ice_running(ac):
    kw = ac.get("bcu_kw")
    if kw is not None:
        return kw >= ICE_ON_KW, kw
    return ac.get("bcu_st") == 1, None


def mag_kw(ac):
    a, b = ac.get("mag_c1_kw"), ac.get("mag_c2_kw")
    if a is None and b is None:
        return None
    return (a or 0) + (b or 0)


def in_ice_window(hm):
    return hm >= ICE_OK_FROM or hm < ICE_OK_TO


def _hm_ok(x):
    try:
        h, m = x.split(":")
        return 0 <= int(h) <= 23 and 0 <= int(m) <= 59
    except (AttributeError, ValueError):
        return False


def _entry(sched, kind, wd):
    """wd = Python weekday（0 = 星期一）。回傳 InTouch 該天排程 {on, off, en} 或 None。"""
    return ((sched or {}).get(kind) or {}).get(str(wd + 1))


def _fmt(e):
    if not e:
        return "讀不到"
    return f"{e.get('on')}–{e.get('off')}{'（有勾）' if e.get('en') == 1 else '（沒勾）'}"


def ice_entry_problem(e):
    """製冰排程有勾、但開始或結束時間跑進 07:30–22:00 → 回傳說明。"""
    if not e or e.get("en") != 1:
        return None
    on, off = e.get("on"), e.get("off")
    if not (_hm_ok(on) and _hm_ok(off)):
        return f"時間數值異常（{on}–{off}）"
    if off <= on:                                   # 跨午夜，例如 23:55–07:00
        bad = on < ICE_OK_FROM or off > ICE_OK_TO
    else:                                           # 同一天內，例如 00:30–06:00 或 13:00–15:00
        bad = not (on >= ICE_OK_FROM or off <= ICE_OK_TO)
    if bad:
        return f"{on}–{off} 跑進白天（{ICE_OK_TO}–{ICE_OK_FROM}），會和上班空調、磁浮同時開"
    return None


def sched_problems(sched, now, nightly=False):
    """檢查今晚製冰與明天融冰／磁浮排程，回傳問題清單（字串）。nightly=True 才報「該做沒做」類的提醒。"""
    out = []
    if not sched:
        return out
    for wd in range(7):                             # 任何一天的製冰排程跑進白天都要報
        p = ice_entry_problem(_entry(sched, "ice", wd))
        if p:
            out.append(f"🚨 星期{WD[wd]}製冰排程 {p}")
    for kind in ("melt", "chu2"):
        for wd in range(7):
            e = _entry(sched, kind, wd)
            if e and e.get("en") == 1 and not (_hm_ok(e.get("on")) and _hm_ok(e.get("off"))):
                out.append(f"⚠️ 星期{WD[wd]}{SCHED_NAMES[kind]}排程時間數值異常（{e.get('on')}–{e.get('off')}）")
    tmr = (now + dt.timedelta(days=1)).date()
    tonight = now.weekday()
    if nightly and tmr.weekday() < 5:
        ice = _entry(sched, "ice", tonight)
        melt, chu2 = _entry(sched, "melt", tmr.weekday()), _entry(sched, "chu2", tmr.weekday())
        if is_summer(tmr):
            if ice and ice.get("en") != 1:
                out.append(f"⚠️ 今晚（星期{WD[tonight]}）沒有勾製冰，明天下午尖峰只能靠磁浮硬撐（像 10/2 那次）。明天若放假可忽略")
            if melt and melt.get("en") != 1:
                out.append(f"⚠️ 明天（星期{WD[tmr.weekday()]}）融冰排程沒勾，16:00 磁浮關掉後會沒有冷源")
            elif melt and _hm_ok(melt.get("on")) and _hm_ok(melt.get("off")) and (melt["on"] > "16:00" or melt["off"] < "19:00"):
                out.append(f"⚠️ 明天融冰排程 {melt['on']}–{melt['off']} 沒有涵蓋 16:00–19:00（程序是 10:50–19:00）")
            if chu2 and chu2.get("en") == 1 and _hm_ok(chu2.get("off")) and chu2["off"] > "16:00":
                out.append(f"⚠️ 明天磁浮排程到 {chu2['off']}，夏月 16:00 尖峰起磁浮必須關、改融冰供冷")
        elif ice and ice.get("en") == 1:
            out.append(f"ℹ️ 今晚（星期{WD[tonight]}）有勾製冰 {ice.get('on')}–{ice.get('off')}；非夏月通常不製冰，請確認是否需要")
    return out


def sched_diff(old, new):
    """兩份排程的差異（只列製冰／融冰／磁浮有變的天）。"""
    out = []
    for kind, name in SCHED_NAMES.items():
        for wd in range(7):
            a, b = _entry(old, kind, wd), _entry(new, kind, wd)
            if (a or {}) != (b or {}):
                out.append(f"星期{WD[wd]}{name}：{_fmt(a)} → {_fmt(b)}")
    return out


def _f(v, n=0):
    return "—" if v is None else f"{v:,.{n}f}"


class Notifier:
    def __init__(self):
        self.token = None
        if os.path.exists(TOKEN_FILE):
            with open(TOKEN_FILE, encoding="utf-8") as f:
                self.token = f.read().strip() or None
        self.state = {"day": None, "count": 0, "sent_levels": {}, "faults": {}, "last_mag_action": None,
                      "summary": {}, "days": {}, "ice": {}, "sched": None, "sched_check": None, "cmd_seen": None}
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                self.state.update(json.load(f))
        except (OSError, ValueError):
            pass
        self.fault_since = {}
        self.saved_at = dt.datetime.min
        self.gh_token = None
        if os.path.exists(GH_TOKEN_FILE):
            with open(GH_TOKEN_FILE, encoding="utf-8") as f:
                self.gh_token = f.read().strip() or None
        self.feed, self.feed_at, self.feed_busy, self.feed_done = [], dt.datetime.min, False, None
        self.fan_at = dt.datetime.min

    @property
    def enabled(self):
        return bool(self.token)

    def _save(self):
        try:
            with open(STATE_FILE + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.state, f, ensure_ascii=False)
            os.replace(STATE_FILE + ".tmp", STATE_FILE)
        except OSError:
            pass

    def _feed(self, kind, text, **extra):
        """記一筆到 GitHub 紀錄（沒有 github_token.txt 就不記）。"""
        if not self.gh_token:
            return
        self.feed.append(dict(time=dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), kind=kind, text=text, **extra))
        del self.feed[:-FEED_QUEUE_MAX]

    def _flush_feed(self, now):
        """每 2 分鐘最多送一批到 GitHub；在背景執行緒送，結果下一輪在主執行緒處理。"""
        if self.feed_done is not None:
            batch, ok = self.feed_done
            self.feed_done = None
            if not ok:
                for it in batch:
                    it["_tries"] = it.get("_tries", 0) + 1
                    if it.get("_line") and it["_tries"] >= FEED_FALLBACK_TRIES:
                        self._push(it.pop("_line"), force=True, feed=False)   # GitHub 送不上，指令結果改推 LINE
                self.feed[:0] = batch
                del self.feed[:-FEED_QUEUE_MAX]
        if self.feed_busy or not self.feed or (now - self.feed_at).total_seconds() < FEED_EVERY_S:
            return
        batch, size = [], 0
        while self.feed and size < FEED_MAX_CHARS - 6000:
            it = self.feed.pop(0)
            size += len(json.dumps(it, ensure_ascii=False))
            batch.append(it)
        self.feed_at, self.feed_busy = now, True

        def work():
            items = [{k: v for k, v in it.items() if not k.startswith("_")} for it in batch]
            try:
                ok = gh_dispatch(items, self.gh_token)
            except Exception as e:
                _log(f"feed error {e}")
                ok = False
            self.feed_done, self.feed_busy = (batch, ok), False
        threading.Thread(target=work, daemon=True).start()

    def _push(self, text, force=False, line=True, feed=True):
        """line=False：有 github_token.txt 時只寫 GitHub 紀錄、不推 LINE（沒有 token 就照舊推 LINE）。"""
        if feed:
            self._feed("line" if (line or not self.gh_token) else "info", text)
        if not line and self.gh_token:
            return
        today = dt.date.today().isoformat()
        if self.state["day"] != today:
            self.state["day"], self.state["count"] = today, 0
        if not force and self.state["count"] >= MAX_PER_DAY:
            _log(f"daily cap reached, skipped {text[:40]!r}")
            return
        self.state["count"] += 1
        self._save()
        threading.Thread(target=send, args=("【中創能管】" + text, self.token), daemon=True).start()

    # ---- 各類事件 ----
    def _demand(self, snap):
        if not snap or not snap.get("limit"):
            return
        r = snap["projected"] / snap["limit"]
        if snap.get("elapsed_s", 0) < 120 and r < 1.0:
            return                                    # 時段剛開始，推估還不穩
        win = snap["window"]
        sent = self.state["sent_levels"]
        for lv in LEVELS:
            if r >= lv:
                key = f"{dt.date.today()} {win}"
                if sent.get(key, 0) >= lv:
                    return
                sent.clear()
                sent[key] = lv
                head = "⚠️ 推估會超約" if lv >= 1.0 else f"需量已達契約 {int(lv * 100)}%"
                self._push(f"{head}\n時段 {win}（{snap['period']}，契約 {snap['limit']} kW）\n"
                           f"推估 {_f(snap['projected'], 1)} kW，目前 {_f(snap['now_kw'], 1)} kW\n"
                           f"距契約 {_f(snap['margin'], 1)} kW", force=lv >= 1.0)
                return

    def _mag(self, mag):
        if not mag or mag.get("mode") != "LIVE":
            return
        act, at = mag.get("last_action"), mag.get("last_action_at")
        if act and at and at != self.state["last_mag_action"]:
            self.state["last_mag_action"] = at
            self._push(f"磁浮自動控制 {at[11:16]}\n{act}\n出水 {_f(mag.get('chws_c'), 1)}°C（目標 {_f(mag.get('chws_target'), 1)}）",
                       line=False)

    def _fault(self, key, bad, msg_bad, msg_ok, now, hold_s):
        faults = self.state["faults"]
        if bad:
            since = self.fault_since.setdefault(key, now)
            # 兩台電腦每天約 07:00 自動重開機：06:45–07:25 之間先不報，07:25 後仍異常才推播
            reboot = (6, 45) <= (now.hour, now.minute) < (7, 25)
            if not faults.get(key) and not reboot and (now - since).total_seconds() >= hold_s:
                faults[key] = now.strftime("%H:%M")
                self._push("❗ " + msg_bad, force=True)
        else:
            self.fault_since.pop(key, None)
            if faults.get(key):
                self._push(f"✅ {msg_ok}（{faults[key]} 起異常，已恢復）", force=True)
                faults[key] = None

    def _summary(self, now, snap, ems, mag):
        day = now.date().isoformat()
        days = self.state["days"]
        if ems and ems.get("updated", "")[:10] == day:
            live = bool(mag and mag.get("mode") == "LIVE" and not mag.get("off"))
            prev = days.get(day) or {}
            prev_live = prev.get("live", False)
            pv = ems.get("pv") or {}
            pv_kwh = pv.get("today_kwh") if (pv.get("updated") or "")[:10] == day else prev.get("pv_kwh")
            days[day] = {"peak": ems.get("today_peak_kw"), "peak_at": ems.get("today_peak_at"),
                         "kwh": ems.get("today_kwh"), "mag": ems.get("mag_today"), "live": live or prev_live,
                         "wd": now.weekday() < 5, "pv_kwh": pv_kwh, "dq": ems.get("quality") or prev.get("dq")}
        for k in sorted(days)[:-60]:              # 保留 60 天，給「節電成效」比較人工時期
            days.pop(k)
        hm = now.strftime("%H:%M")
        done = self.state["summary"]
        if hm >= SUMMARY_AM and done.get("am") != day:
            done["am"] = day
            y = (now.date() - dt.timedelta(days=1)).isoformat()
            d = days.get(y)
            if d:
                m = d.get("mag") or {}
                bad = self._dq_text(y, d)
                if bad:                       # 資料品質不過：不算節電，改推異常說明
                    self._push(f"昨日摘要 {y[5:]}\n" + bad, force=True)
                else:
                    self._push(f"昨日摘要 {y[5:]}\n最高 15 分鐘需量 {_f(d['peak'], 1)} kW（{d['peak_at'] or '—'}）\n"
                               + self._kwh_lines(d) + "\n" + f"磁浮運轉 {_f(m.get('run_hours'), 1)} h・{_f(m.get('kwh'))} 度\n"
                               + self._savings(y, d), force=True)
            else:
                self._save()
        if hm >= SUMMARY_PM and done.get("pm") != day:
            done["pm"] = day
            d = days.get(day)
            if d:
                m = d.get("mag") or {}
                lines = [f"今日摘要 {day[5:]}", f"最高 15 分鐘需量 {_f(d['peak'], 1)} kW（{d['peak_at'] or '—'}）",
                         f"用電至今 {_f(d['kwh'])} 度", f"磁浮運轉 {_f(m.get('run_hours'), 1)} h・{_f(m.get('kwh'))} 度"]
                dq = d.get("dq") or {}
                if dq and not dq.get("ok"):
                    lines = [f"今日摘要 {day[5:]}", self._dq_text(day, d, today=True)]
                if mag:
                    lines.append(f"磁浮控制：{'自動' if mag.get('mode') == 'LIVE' else '試跑'}，上限 {_f(mag.get('limit_read'))}%")
                self._push("\n".join(lines), force=True)
            else:
                self._save()

    @staticmethod
    def _kwh_lines(d):
        """用電：台電電表（買電）＋太陽能（全部自發自用、在總表後面）＝ 總用電。"""
        pv = d.get("pv_kwh")
        if d.get("kwh") is None:
            return "用電 — 度"
        if pv is None:
            return f"台電電表 {_f(d['kwh'])} 度\n總用電 —（太陽能資料缺）"
        return f"台電電表 {_f(d['kwh'])} 度＋太陽能 {_f(pv)} 度\n總用電 {_f(d['kwh'] + pv)} 度"

    def _dq_ref(self, day, wd):
        """同類日（平日／假日）資料正常時「有在跳的電表數」，最近 5 天。"""
        return [(v.get("dq") or {}).get("changed") for k, v in sorted(self.state["days"].items())
                if k < day and v.get("wd") == wd and (v.get("dq") or {}).get("ok")][-5:]

    def _dq_text(self, day, d, today=False):
        """資料品質不過 → 回傳異常說明（不含節電數字）；正常回傳空字串。
        昨天的判斷要整天資料，加上「有在跳的電表數 vs 同類日」比較。"""
        dq = d.get("dq")
        if not dq:
            return ""
        issues = list(dq.get("issues") or [])
        if not today:
            ref = sorted(x for x in self._dq_ref(day, d.get("wd")) if x)
            ch = dq.get("changed")
            if ch and len(ref) >= 3:
                med = ref[len(ref) // 2]
                if ch < med * 0.5 or ch > med * 2:
                    issues.append(f"有在跳的電表 {ch} 個，平常約 {med} 個")
                    dq["ok"] = False
        if not issues:
            return ""
        dq["ok"] = False
        panels = dq.get("panels") or []
        ptxt = ""
        if panels:
            ptxt = "\n影響範圍：" + "、".join(panels[:8]) + (f" 等 {len(panels)} 區" if len(panels) > 8 else "")
        head = "⚠ 資料異常，今日不發報" if not today else "⚠ 資料異常，磁浮度數與節電暫不計算"
        return head + "\n" + "\n".join("・" + x for x in issues[:4]) + ptxt + "\n（請查監控電腦 InTouch 電表通訊）"

    def _savings(self, day, d):
        """節電成效：自動控制當天的磁浮度數 vs 人工時期同類日（平日／假日）平均。
        line_state 裡人工日不足 3 天時，改用歷史基準 site\\data\\savings_baseline.json
        （InTouch 歷史 2026-10-16～11-05 人工控制日，和網站「節電成效」同一份）。"""
        if not d.get("live"):
            return "節電成效：尚未由自動控制接手（試跑／人工）"
        days = self.state["days"]
        def ok(k, v):                     # 資料異常的日子不進基準、不進累計
            return k not in DQ_KNOWN_BAD and (v.get("dq") or {}).get("ok", True)
        ref = [v["mag"]["kwh"] for k, v in sorted(days.items()) if k < day and not v.get("live") and ok(k, v)
               and v.get("wd") == d.get("wd") and (v.get("mag") or {}).get("kwh")][-10:]
        live_days = [(k, v) for k, v in sorted(days.items())
                     if k <= day and v.get("live") and ok(k, v) and (v.get("mag") or {}).get("kwh")]
        mk = (d.get("mag") or {}).get("kwh")
        if mk is None:
            return "節電成效：磁浮度數缺，暫不計算"
        if len(ref) >= 3:
            base, label = sum(ref) / len(ref), f"人工時期 {len(ref)} 天平均"
        else:
            hb = (_hist_baseline() or {}).get("weekday" if d.get("wd") else "weekend") or {}
            if not hb.get("mag_day") or len(hb.get("days", [])) < 3:
                return "節電成效：人工時期基準資料不足（需至少 3 天），暫不計算"
            base = hb["mag_day"]
            label = f"歷史人工日 {len(hb['days'])} 天平均，{hb['days'][0][5:]}～{hb['days'][-1][5:]}"
        save = base - mk
        cum = sum(base - v["mag"]["kwh"] for k, v in live_days if v.get("wd") == d.get("wd"))
        kind = "平日" if d.get("wd") else "假日"
        return (f"節電成效（磁浮，{kind}，對比{label} {_f(base)} 度）\n"
                f"昨日{'省' if save >= 0 else '多用'} {_f(abs(save))} 度（{_f(abs(save) / base * 100, 1)}%）\n"
                f"接手以來{kind}累計{'省' if cum >= 0 else '多用'} {_f(abs(cum))} 度・約 {_f(abs(cum) * 4)} 元\n"
                "※ 未做天氣校正；基準日較熱，天涼時省電量會偏高，假日有活動時不能比較，僅供參考")

    def _ice_guard(self, now, ac, snap):
        """製冰主機白天運轉（尤其和磁浮同時開）立刻推播；夏月平日尖峰磁浮還在轉也推播。"""
        try:
            age = (now - dt.datetime.strptime(ac.get("time", ""), "%Y-%m-%d %H:%M:%S")).total_seconds()
        except ValueError:
            return
        if not ac.get("viewer_ok") or age > 180:
            return                                   # 資料太舊時不判斷（另有「資料沒更新」警報）
        st = self.state["ice"]
        hm = now.strftime("%H:%M")
        on, bkw = ice_running(ac)
        mkw = mag_kw(ac)
        mag_on = (mkw is not None and mkw >= MAG_ON_KW) or ac.get("chu2_st") == 1
        dem = ""
        if snap and snap.get("limit"):
            dem = (f"\n15 分鐘推估 {_f(snap['projected'], 1)} kW／契約 {snap['limit']} kW（{snap['period']}），"
                   f"目前 {_f(snap['now_kw'], 1)} kW")
        if on and not in_ice_window(hm):
            last = st.get("day_at")
            n = st.get("day_n", 0)
            due = last is None or (n < ICE_REPEAT_MAX and
                                   (now - dt.datetime.fromisoformat(last)).total_seconds() >= ICE_REPEAT_MIN * 60)
            if due:
                st["day_at"], st["day_n"] = now.isoformat(timespec="seconds"), n + 1
                st.setdefault("day_since", hm)
                head = "🚨 製冰主機和磁浮同時運轉" if mag_on else "🚨 製冰主機在白天運轉"
                self._push(f"{head}（{st['day_since']} 起{'，第 ' + str(n + 1) + ' 次通知' if n else ''}）\n"
                           f"製冰 BCU-1 {_f(bkw)} kW" + (f"、磁浮 {_f(mkw)} kW" if mag_on else "") + dem +
                           "\n製冰主機約 240 kW，和上班空調疊在一起很容易超約。\n"
                           "請立即到【空調監控主機】把 BCU 製冰停掉，並檢查製冰排程有沒有被勾到白天。", force=True)
        elif st.get("day_at"):
            self._push(f"✅ 製冰主機已停止（{st.get('day_since', '—')} 起白天運轉）", force=True)
            st.pop("day_at", None), st.pop("day_n", None), st.pop("day_since", None)
        peak = is_summer(now) and now.weekday() < 5 and "16:00" <= hm < "22:00"
        if peak and mag_on:
            since = st.setdefault("peak_since", now.isoformat(timespec="seconds"))
            if st.get("peak_day") != now.date().isoformat() and \
                    (now - dt.datetime.fromisoformat(since)).total_seconds() >= 300:
                st["peak_day"] = now.date().isoformat()
                self._push(f"⚠️ 夏月尖峰（16:00–22:00）磁浮還在運轉：{_f(mkw)} kW{dem}\n"
                           "程序規定尖峰時段磁浮要關、由融冰供冷，請確認。", force=True)
        else:
            st.pop("peak_since", None)

    def _start_guard(self, now, ac):
        """磁浮開機看門狗（2026-11-10）：排程有勾、開機時間過 10 分鐘還沒運轉 → 看現場外氣鎖定
        （外氣 SGB1DC51_CHU1_OAH 低於設定值 CHU1_OAH_SP 冰機不開機）。
        外氣低於門檻 → 只通知一則「依規則不開機」；外氣高於門檻還沒開 → 🚨 警報。
        鎖定後若外氣回升超過門檻 15 分鐘仍沒開 → 警報；之後自己開了 → 通知一則（藉此知道 PLC 是不是全天判斷）。"""
        try:
            age = (now - dt.datetime.strptime(ac.get("time", ""), "%Y-%m-%d %H:%M:%S")).total_seconds()
        except ValueError:
            return
        if not ac.get("viewer_ok") or age > 180:
            return
        e = _entry(ac.get("sched"), "chu2", now.weekday())
        hm = now.strftime("%H:%M")
        if not e or e.get("en") != 1 or not _hm_ok(e.get("on")) or not _hm_ok(e.get("off")) or not (e["on"] <= hm < e["off"]):
            return
        due = (dt.datetime.combine(now.date(), dt.datetime.strptime(e["on"], "%H:%M").time())
               + dt.timedelta(minutes=START_LATE_MIN))
        if now < due:
            return
        day = now.date().isoformat()
        st = self.state.setdefault("start", {})
        if st.get("day") != day:
            st.clear()
            st["day"] = day
        mkw = mag_kw(ac)
        running = (mkw is not None and mkw >= MAG_ON_KW) or ac.get("chu2_st") == 1
        oat, sp = ac.get("oat_c"), ac.get("oat_sp_c")
        oa = f"外氣 {_f(oat, 1)}°C／開機門檻 {_f(sp, 1)}°C"
        locked = oat is not None and sp is not None and oat < sp
        if running:
            if st.get("state") in ("lock", "alarm"):
                self._push(f"✅ 磁浮已啟動（{hm}，排程 {e['on']}）\n{oa}", force=st["state"] == "alarm")
            st["state"] = "ok"
            st.pop("warm_since", None)
            self._save()
            return
        if st.get("state") == "ok":
            return                                   # 今天已經開過（之後停機另有別的檢查）
        if st.get("state") is None:
            if locked:
                st["state"] = "lock"
                self._push(f"ℹ️ 磁浮 {e['on']} 排程沒有開機：{oa}\n"
                           "現場規則「外氣低於門檻冰機不開機」，屬正常。外氣回升後若還沒開會再通知。", line=False)
            else:
                st["state"] = "alarm"
                self._push(f"🚨 磁浮排程 {e['on']} 開機，已過 {START_LATE_MIN} 分鐘仍未運轉\n{oa}\n"
                           "外氣沒有低於門檻，請同仁到【空調監控主機】確認冰機、泵浦狀態並手動開機。", force=True)
            self._save()
            return
        if st.get("state") == "lock" and not locked and oat is not None:
            since = st.setdefault("warm_since", now.isoformat(timespec="seconds"))
            if (now - dt.datetime.fromisoformat(since)).total_seconds() >= START_WARM_MIN * 60:
                st["state"] = "alarm"
                self._push(f"⚠️ 外氣已回升到門檻以上 {START_WARM_MIN} 分鐘，磁浮仍未開機（{hm}）\n{oa}\n"
                           "看起來外氣鎖定只在開機時間判斷一次，需要請同仁手動開機。", force=True)
                self._save()
        elif locked:
            st.pop("warm_since", None)

    def _fan_guard(self, now):
        """下班關機後送風機風扇還在轉（2026-12-22）：fcu_guard 已重送關機 2 次仍沒停 → 每晚每台推播一次，請現場確認。"""
        if (now - self.fan_at).total_seconds() < FAN_CHECK_S:
            return
        self.fan_at = now
        try:
            with open(FCU_GUARD_STATUS, encoding="utf-8-sig") as f:
                g = json.load(f)
        except (OSError, ValueError):
            return
        if g.get("mode") != "LIVE":
            return
        stuck = [x for x in (g.get("fan_stuck") or []) if x]
        night = g.get("fan_night") or ""
        st = self.state.setdefault("fan", {})
        if st.get("night") != night:
            st.clear()
            st["night"] = night
        sent = st.setdefault("sent", [])
        new = [x for x in stuck if x not in sent]
        if not new:
            return
        sent.extend(new)
        self._save()
        self._push("⚠️ 下班關機後送風機風扇還在轉\n" + "\n".join(new) +
                   "\n已送關機 3 次，主機回報已關，但風扇高／中／低狀態仍是運轉。"
                   "請同仁到現場確認是真的沒停，還是溫控器狀態點卡住。")

    def _a136_guard(self, now, ac):
        """A136 室溫連續 10 分鐘 ≥26°C（平日 08:00–18:00）→ 每天推播一次，請同仁到現場開獨立空調。"""
        st = self.state.setdefault("a136", {})
        try:
            age = (now - dt.datetime.strptime(ac.get("time", ""), "%Y-%m-%d %H:%M:%S")).total_seconds()
            t = float((ac.get("plant") or {}).get(A136_TAG))
        except (TypeError, ValueError):
            st.pop("since", None)
            return
        ok = (ac.get("viewer_ok") and age <= 180 and now.weekday() < 5
              and "08:00" <= now.strftime("%H:%M") < "18:00" and A136_WARM_C <= t < 45)
        if not ok:
            st.pop("since", None)
            return
        since = st.setdefault("since", now.isoformat(timespec="seconds"))
        if (now - dt.datetime.fromisoformat(since)).total_seconds() < A136_HOLD_S:
            return
        day = now.date().isoformat()
        if st.get("sent") == day:
            return
        st["sent"] = day
        self._save()
        self._push(f"🌡️ A136（環電）室溫 {t:.1f}°C，已連續 {A136_HOLD_S // 60} 分鐘達 {A136_WARM_C:.0f}°C 以上\n"
                   "這間是獨立空調，無法遠端開，請同仁到現場開啟。", force=True)

    def _sched_guard(self, now, ac):
        """排程被修改 → 推播新舊值與檢查結果；每天 21:30 檢查今晚／明天的排程，有問題才推播。"""
        sched = ac.get("sched")
        if not sched or not ac.get("viewer_ok"):
            return
        view = {k: sched.get(k) for k in SCHED_NAMES}
        old = self.state.get("sched")
        if old is None:
            self.state["sched"] = view
            self._save()
        elif view != old:
            diff = sched_diff(old, view)
            self.state["sched"] = view
            if diff:
                probs = sched_problems(view, now)
                self._push("📝 空調主機排程被修改（" + now.strftime("%H:%M") + " 前後）\n" + "\n".join(diff[:10]) +
                           ("\n" + "\n".join(probs[:8]) if probs else "\n檢查結果：沒有跑進白天的製冰排程"), force=True)
        day = now.date().isoformat()
        if now.strftime("%H:%M") >= SCHED_CHECK_AT and self.state.get("sched_check") != day:
            self.state["sched_check"] = day
            probs = sched_problems(view, now, nightly=True)
            if probs:
                self._push(f"排程檢查 {now:%m-%d %H:%M}\n" + "\n".join(probs[:8]), force=True)
            else:
                self._save()

    def _cmd_result(self, now):
        """指令信箱／程式更新的執行結果：每個檔案的指令 id＋狀態只推一次。每 30 秒看一次。"""
        if (now - getattr(self, "_cmd_at", dt.datetime.min)).total_seconds() < 30:
            return
        self._cmd_at = now
        for seen, path in RESULT_FILES.items():
            try:
                with open(path, encoding="utf-8-sig") as f:
                    r = json.load(f)
            except (OSError, ValueError):
                continue
            key = f"{r.get('id')}|{r.get('status')}"
            if not r.get("id") or key == self.state.get(seen):
                continue
            first = self.state.get(seen) is None
            self.state[seen] = key
            if first and r.get("time", "")[:10] != now.date().isoformat():
                self._save()
                continue                                 # 第一次啟動時不重推以前的舊結果
            if r.get("kind") == "update":
                head = {"done": "🔧 程式已更新", "rejected": "⛔ 程式更新被擋下（沒有更動）",
                        "failed": "❌ 程式更新沒有完成（沒有更動）"}.get(r.get("status"), "程式更新")
            else:
                head = {"done": "✅ 排程指令已執行", "rejected": "⛔ 排程指令被擋下（沒有寫入）",
                        "failed": "❌ 排程指令沒有完成", "dry_run": "🧪 排程指令試跑（只檢查，沒有寫入）"}.get(r.get("status"), "排程指令")
            lines = r.get("lines") or []
            if isinstance(lines, str):
                lines = [lines]
            text = (f"{head}（{r.get('time', '')[11:16]}，編號 {r.get('id')}）\n" + "\n".join(lines[:12]) +
                    (f"\n說明：{r['note']}" if r.get("note") else ""))
            src = {"cmd_seen": "sched", "upd_seen_bms": "upd_bms", "upd_seen_ac": "upd_ac"}[seen]
            quiet = bool(self.gh_token) and r.get("status") in ("done", "dry_run")   # 成功／試跑只寫 GitHub
            if quiet:
                self._feed("result", text, src=src, result=r, _line=text)
            else:
                self._feed("result", text, src=src, result=r)
                self._push(text, force=True, feed=False)

    def tick(self, now, live_ok, snap, ac, mag, ems):
        if not self.enabled:
            return
        try:
            if live_ok:
                self._demand(snap)
            self._fault("intouch", not live_ok, "監控電腦讀不到 InTouch 總電表（WindowViewer 有開嗎？）",
                        "監控電腦 InTouch 讀取恢復", now, 120)
            ac_age = None
            if ac and ac.get("time"):
                try:
                    ac_age = (now - dt.datetime.strptime(ac["time"], "%Y-%m-%d %H:%M:%S")).total_seconds()
                except ValueError:
                    pass
            ac_bad = ac is None or not ac.get("viewer_ok") or (ac_age is not None and ac_age > 600)
            self._fault("ac", ac_bad, "空調監控主機資料超過 10 分鐘沒更新（WindowViewer 或記錄程式停了？）",
                        "空調監控主機資料恢復", now, 600)
            if mag is not None:
                mag_age = None
                try:
                    mag_age = (now - dt.datetime.strptime(mag.get("time", ""), "%Y-%m-%d %H:%M:%S")).total_seconds()
                except ValueError:
                    pass
                self._fault("mag", mag_age is not None and mag_age > 300, "磁浮自動控制程式超過 5 分鐘沒回應",
                            "磁浮自動控制程式恢復", now, 0)
                self._fault("mag_enabled", mag.get("enabled") is False and mag.get("mode") == "LIVE",
                            "中控「是否啟用」未打勾，負載限制不會作用", "中控「是否啟用」已打勾", now, 60)
                self._mag(mag)
            if ac:
                self._ice_guard(now, ac, snap if live_ok else None)
                self._sched_guard(now, ac)
                self._start_guard(now, ac)
                self._a136_guard(now, ac)
            self._cmd_result(now)
            self._fan_guard(now)
            self._summary(now, snap, ems, mag)
            self._flush_feed(now)
            if (now - self.saved_at).total_seconds() >= 300:
                self.saved_at = now
                self._save()
        except Exception as e:                      # 推播出錯不能影響網站
            _log(f"tick error {type(e).__name__}: {e}")


if __name__ == "__main__":
    if "--test" in sys.argv:
        n = Notifier()
        if not n.enabled:
            raise SystemExit(f"找不到 {TOKEN_FILE}")
        import subprocess
        ps = ("[Net.ServicePointManager]::SecurityProtocol='Tls12';$h=@{Authorization='Bearer '+$env:LINE_TOKEN};"
              "$q=Invoke-RestMethod -Uri 'https://api.line.me/v2/bot/message/quota' -Headers $h;"
              "$c=Invoke-RestMethod -Uri 'https://api.line.me/v2/bot/message/quota/consumption' -Headers $h;"
              "$f=Invoke-RestMethod -Uri 'https://api.line.me/v2/bot/insight/followers?date='+(Get-Date).AddDays(-1).ToString('yyyyMMdd') -Headers $h;"
              "'方案上限 '+$q.value+' 則／月（'+$q.type+'），本月已用 '+$c.totalUsage+' 則，好友 '+$f.followers+' 人'")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=dict(os.environ, LINE_TOKEN=n.token),
                                 capture_output=True, text=True, timeout=60)
            print(out.stdout.strip() or out.stderr.strip()[:300])
        except Exception as e:
            print(f"查不到用量：{e}")
        if "--quota" in sys.argv:
            raise SystemExit
        ok = send("【中創能管】測試訊息：LINE 推播設定成功 👍", n.token)
        print("送出成功" if ok else f"送出失敗，請看 {LOG}")
