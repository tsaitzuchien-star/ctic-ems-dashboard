"""（本檔由 Smart-Energy-Dashboard/build_ems_live.py 複製計算部分，給監控電腦本機網站 local_live.py 用；
改計算邏輯時兩邊要一起改。）

把監控電腦每 15 分鐘匯出的全園區度數（BMS自動匯出/Circuit_YYYY-MM-DD.csv）整理成
ctic-ems-dashboard 網站用的公開總覽 live.json。

live.json 是園區層級的彙總（總需量、各樓層、各用途、空調主機房設備）；
rooms.json 是各分路的 [最近15分kW, 今日kWh, 本月kWh, 夜間基載kW, 上班平均kW]，給網站的房間卡片用（依園區決定公開，不加密）。

來源檔：circuit_export.py 每列一個時間點、每欄一個 InTouch 累積度數標籤（kWh）。
兩列相減 ÷ 分鐘數 × 60 ＝ 該時段平均 kW。
"""
import csv
import io
import json
import os
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta



# ---- 台電高壓三段式（同 forecast.py；契約：尖峰 452／半尖峰 516／週六半尖峰與離峰 616） ----
def _is_summer(d):
    return (5, 16) <= (d.month, d.day) <= (10, 15)


def tou_period(d, hour):
    wd = d.weekday()
    if wd == 6:
        return "離峰"
    if _is_summer(d):
        if wd == 5:
            return "週六半尖峰" if hour >= 9 else "離峰"
        if 16 <= hour < 22:
            return "尖峰"
        return "半尖峰" if hour >= 9 else "離峰"
    in_day = 6 <= hour < 11 or hour >= 14
    if wd == 5:
        return "週六半尖峰" if in_day else "離峰"
    return "半尖峰" if in_day else "離峰"


_PERIOD_LIMIT = {"尖峰": 452, "半尖峰": 516, "週六半尖峰": 616, "離峰": 616}

SHEET_ID = "1NZ0OPky-I-oWXfFTeVR8qpFT1pFBwQvRoSerJYJJMwY"
COMPARE_TAB = "預測與實測比對"
MAIN_KW = "F0_B2P2_MCB_KW_PV"        # 總表即時 kW（BMS 畫面那顆）
MAIN_KWH = "F0_B2P2_MCB_KWH"         # 總表累積度數（＝DataLogger KmTagx020，比 BMS 即時值高約 10 kW）
PLANT_FEEDER = "F0_B2P2_ACB2_1_KWH"  # 低壓總盤到空調主機房的饋線（＝EACMP_1＋ACMP_2＋ACMP_G1）
METER_OFFSET_KW = 10.0               # 預測模型以 BMS 為準，顯示時加回，與總表、台電同基準

# 空調主機房（B1 B1P2 盤）設備：只列實際設備，不列上層彙總（ACMP_1、ACMP_B…），避免重複
PLANT = {
    "ACMP_A_CHU1": "冰水主機 CHU-1",
    "EACMP_1_CHU2": "冰水主機 CHU-2",
    "ACMP_B_BCU1": "滷水主機 BCU-1（儲冰）",
    "ACMP_1_CHP1": "冰水泵 CHP-1", "ACMP_1_CHP2": "冰水泵 CHP-2",
    "EACMP_1_CHP3": "冰水泵 CHP-3", "EACMP_1_CHP4": "冰水泵 CHP-4",
    "ACMP_1_CWP1": "冷卻水泵 CWP-1", "ACMP_1_CWP2": "冷卻水泵 CWP-2",
    "EACMP_1_CWP3": "冷卻水泵 CWP-3", "EACMP_1_CWP4": "冷卻水泵 CWP-4",
    "ACMP_B_CWP5": "冷卻水泵 CWP-5", "ACMP_B_CWP6": "冷卻水泵 CWP-6",
    "ACMP_B_BP1": "滷水泵 BP-1", "ACMP_B_BP2": "滷水泵 BP-2",
    "ACMP_1_BP5": "滷水泵 BP-5", "ACMP_1_BP6": "滷水泵 BP-6",
}
FLOOR_NAME = {"F0": "B1", "F1": "1F", "F2": "2F", "F3": "3F", "F4": "4F"}
CIRCUIT_RE = re.compile(r"^(F\d)_([A-Z0-9]+)_(.+?)_B\d+_KWH_\d+$")
PANEL_IN_RE = re.compile(r"^(F[1-4])_([A-Z]\dP1|G_P1)_(.+?)_I1_KWH$")   # 1–4F 各盤進線電表


def category(panel):
    """盤名 → 用途。E 開頭是緊急電源盤，用途同去掉 E 的盤。"""
    p = panel[1:] if panel.startswith("E") and not panel.startswith("EACMP") else panel
    if p.startswith("LPV") or p.startswith("MLPV"):
        return "其他"
    if p.startswith("L"):
        return "照明"
    if p.startswith("R"):
        return "插座"
    if p.startswith("SP"):
        return "空調箱"
    if p.startswith("P"):
        return "動力"
    return "其他"


# ---------------- 讀檔與計算 ----------------
def parse_wide(text):
    """Circuit CSV → [(datetime, {tag: kWh})]，空值略過。"""
    rows = []
    reader = csv.reader(io.StringIO(text.lstrip("﻿")))
    head = next(reader, None)
    if not head:
        return rows
    for r in reader:
        try:
            ts = datetime.strptime(r[0][:19], "%Y/%m/%d %H:%M:%S")
        except (ValueError, IndexError):
            continue
        vals = {}
        for tag, v in zip(head[1:], r[1:]):
            if v:
                try:
                    vals[tag] = float(v)
                except ValueError:
                    pass
        rows.append((ts, vals))
    rows.sort(key=lambda x: x[0])
    return rows


def kw_between(a, b, mins, max_kw=2000):
    """兩個累積讀值 → 平均 kW；倒退、跳表或超過上限回傳 None。"""
    if a is None or b is None:
        return None
    kw = (b - a) / mins * 60
    if kw < -0.05 or kw > max_kw:
        return None
    return max(kw, 0.0)


def intervals(rows):
    """相鄰兩列 → [(區間起點, {tag: kW})]，只收 10–20 分鐘間隔。"""
    out = []
    for (t0, v0), (t1, v1) in zip(rows, rows[1:]):
        mins = (t1 - t0).total_seconds() / 60
        if not 10 <= mins <= 20:
            continue
        out.append((t0, {k: kw for k in v1 if (kw := kw_between(v0.get(k), v1[k], mins)) is not None}))
    return out


def aggregate(kw):
    """單一時段各標籤 kW → 彙總。"""
    floors, cats, plant = defaultdict(float), defaultdict(float), {}
    for tag, v in kw.items():
        m = PANEL_IN_RE.match(tag)
        if m:
            floors[FLOOR_NAME[m.group(1)]] += v
            cats[category(m.group(3))] += v
            continue
        m = CIRCUIT_RE.match(tag)
        if m and m.group(1) == "F0":           # B1 沒有進線電表，用各分路加總
            floors["B1"] += v
            cats[category(m.group(3))] += v
    for key, name in PLANT.items():
        tag = f"F0_B1P2_{key}_KWH"
        if tag in kw:
            plant[name] = kw[tag]
    total = kw.get(MAIN_KWH)
    feeders = {}
    if total is not None and PLANT_FEEDER in kw:
        feeders = {"空調主機房": kw[PLANT_FEEDER], "其他用電": max(total - kw[PLANT_FEEDER], 0.0)}
    return {"total": total, "floors": dict(floors), "cats": dict(cats), "plant": plant, "feeders": feeders}


# ---------------- 儲冰與磁浮運轉（由迴路功率判斷） ----------------
BCU_TAG = "F0_B1P2_ACMP_B_BCU1_KWH"    # 滷水主機 BCU-1：製冰約 240 kW，待機只有零點幾 kW
MAG_TAG = "F0_B1P2_EACMP_1_CHU2_KWH"   # 磁浮冰水主機 CHU-2（240 RT）
ICE_ON_KW = 30.0                       # BCU-1 超過這個值算「製冰中」
MAG_ON_KW = 5.0                        # CHU-2 超過這個值算「運轉中」


def ice_runs(iv, tag=BCU_TAG, on_kw=ICE_ON_KW):
    """連續超過 on_kw 的 15 分鐘區間合併成一次製冰 → [{start, end, hours, kwh, avg_kw}]。
    跨午夜的整晚製冰算同一次；中間斷超過 20 分鐘就分開。"""
    runs, cur = [], None
    for t, kw in iv:
        v = kw.get(tag)
        if v is not None and v > on_kw:
            end = t + timedelta(minutes=15)
            if cur and t - cur["end"] <= timedelta(minutes=20):
                cur["end"], cur["kwh"] = end, cur["kwh"] + v / 4
            else:
                cur = {"start": t, "end": end, "kwh": v / 4}
                runs.append(cur)
    out = []
    for r in runs:
        h = (r["end"] - r["start"]).total_seconds() / 3600
        out.append({"start": r["start"].strftime("%m/%d %H:%M"), "end": r["end"].strftime("%m/%d %H:%M"),
                    "hours": round(h, 2), "kwh": round(r["kwh"], 1), "avg_kw": round(r["kwh"] / h, 1)})
    return out


def mag_today(iv, tag=MAG_TAG, on_kw=MAG_ON_KW):
    """今天磁浮 {kwh, max_kw, run_hours}；沒有讀值回傳 None。"""
    vals = [kw[tag] for _, kw in iv if tag in kw]
    if not vals:
        return None
    return {"kwh": round(sum(vals) / 4, 1), "max_kw": round(max(vals), 1),
            "run_hours": round(sum(1 for v in vals if v > on_kw) / 4, 2)}


def build(rows, forecast=None, now=None):
    now = now or datetime.utcnow() + timedelta(hours=8)
    today = now.date()
    raw_iv = intervals(rows)
    today_raw = [(t, kw) for t, kw in raw_iv if t.date() == today]
    iv = [(t, aggregate(kw)) for t, kw in today_raw]
    last_t, last_v = rows[-1] if rows else (None, {})
    hour = (last_t or now).hour
    period = tou_period(today, hour)
    limit = _PERIOD_LIMIT[period]
    latest = iv[-1][1] if iv else {"total": None, "floors": {}, "cats": {}, "plant": {}, "feeders": {}}
    totals = [a["total"] for _, a in iv if a["total"] is not None]
    peak = max(((a["total"], t) for t, a in iv if a["total"] is not None), default=(None, None))

    def series(key):
        names = sorted({n for _, a in iv for n in a[key]})
        return {n: [round(a[key].get(n, 0.0), 1) for _, a in iv] for n in names}

    return {
        "updated": (last_t or now).strftime("%Y-%m-%d %H:%M"),
        "generated": now.strftime("%Y-%m-%d %H:%M"),
        "now_kw": round(last_v[MAIN_KW], 1) if MAIN_KW in last_v else None,
        "last15_kw": round(latest["total"], 1) if latest["total"] is not None else None,
        "period": period,
        "limit_kw": limit,
        "today_peak_kw": round(peak[0], 1) if peak[0] is not None else None,
        "today_peak_at": peak[1].strftime("%H:%M") if peak[1] else None,
        "today_kwh": round(sum(totals) / 4, 0) if totals else None,
        "times": [t.strftime("%H:%M") for t, _ in iv],
        "total": [round(a["total"], 1) if a["total"] is not None else None for _, a in iv],
        "floors": series("floors"),
        "cats": series("cats"),
        "feeders": series("feeders"),
        "plant_now": {k: round(v, 1) for k, v in sorted(latest["plant"].items(), key=lambda x: -x[1])},
        "plant": series("plant"),
        "ice_runs": ice_runs(raw_iv),
        "mag_today": mag_today(today_raw),
        "quality": data_quality(rows, today, now) if rows else None,
        "forecast": forecast or {},
        "limits": {p: v for p, v in _PERIOD_LIMIT.items()},
    }


# ---------------- 各迴路（給房間卡片） ----------------
CIRCUIT_KEY_RE = re.compile(r"^F\d_(?:G_P1|[A-Z]\dP\d)_(.+?)_B\d+_KWH_(\d+)$")
P2_CIRCUIT_RE = re.compile(r"^F\d_[A-Z]\dP2_(.+?)_KWH_(\d+)$")       # 少數 P2 盤沒有 _B1_，例如 F0_B2P2_PB1B_KWH_1
P2_TOTAL_RE = re.compile(r"^F\d_[A-Z]\dP2_(.+?)_KWH$")                  # P2 的盤總表／設備表，例如 F0_B2P2_ATS_1_3_KWH


def circuit_key(tag):
    """F1_A1P1_EL1B_B1_KWH_10 → "EL1B_10"（網站用 盤名_迴路，盤名的 - 換成 _）。

    沒有分路電表的盤（ATS1-3、PB1A、ER2A-1、EACMP-1）只有盤總表，用 "#盤名" 給網站當共用參考：
    F0_B2P2_ATS_1_3_KWH → "#ATS_1_3"。
    """
    m = CIRCUIT_KEY_RE.match(tag) or P2_CIRCUIT_RE.match(tag)
    if m:
        return f"{m.group(1)}_{int(m.group(2))}"
    m = P2_TOTAL_RE.match(tag)
    return f"#{m.group(1)}" if m else None


def window_kw(rows, h0, h1, min_hours, weekday_only=False):
    """最近一天 h0–h1 時之間的平均 kW（用累積讀值頭尾相減）→ (日期, {tag: kW})；不足 min_hours 小時的日子略過。"""
    by_day = defaultdict(list)
    for t, v in rows:
        if h0 <= t.hour + t.minute / 60 <= h1:
            by_day[t.date()].append((t, v))
    for day in sorted(by_day, reverse=True):
        if weekday_only and day.weekday() >= 5:
            continue
        (t0, v0), (t1, v1) = by_day[day][0], by_day[day][-1]
        hours = (t1 - t0).total_seconds() / 3600
        if hours < min_hours:
            continue
        out = {k: kw for k in v1 if (kw := kw_between(v0.get(k), v1[k], hours * 60)) is not None}
        return day, out
    return None, {}


def circuit_stats(rows, month_first=None):
    """各迴路 {key: [最近15分kW, 今日kWh, 本月kWh, 夜間基載kW, 上班平均kW]}；讀不到或倒退的給 None。

    今日＝最後讀值－今天第一筆；本月＝最後讀值－本月第一筆（month_first 是本月第一列的讀值）。
    夜間基載＝最近一晚 00:00–06:00 平均 kW；上班平均＝最近一個平日 09:00–17:00 平均 kW。
    """
    if not rows:
        return {}
    last_t, last = rows[-1]
    day0 = next((v for t, v in rows if t.date() == last_t.date()), {})
    month0 = month_first or next((v for t, v in rows if t.month == last_t.month and t.year == last_t.year), {})
    iv = intervals(rows)
    kw_last = iv[-1][1] if iv and iv[-1][0] + timedelta(minutes=20) >= last_t else {}

    def diff(a, b):
        if a is None or b is None or b < a - 0.05:
            return None
        return round(max(b - a, 0.0), 1)

    _, night = window_kw(rows, 0, 6, 4)
    _, work = window_kw(rows, 9, 17, 6, weekday_only=True)

    def r2(x):
        return round(x, 2) if x is not None else None

    out = {}
    for tag, v in last.items():
        key = circuit_key(tag)
        if not key:
            continue
        out[key] = [r2(kw_last.get(tag)), diff(day0.get(tag), v), diff(month0.get(tag), v),
                    r2(night.get(tag)), r2(work.get(tag))]
    return out


def diagnostics(rows):
    """只印彙總檢查（公開 log 不印個別迴路）。"""
    iv = intervals(rows)
    print(f"讀值 {len(rows)} 列，可算區間 {len(iv)} 個")
    if not iv:
        return
    t, kw = iv[-1]
    a = aggregate(kw)
    print(f"最後區間 {t:%H:%M}：總表 {a['total']}；樓層合計 {sum(a['floors'].values()):.1f}；"
          f"用途合計 {sum(a['cats'].values()):.1f}；主機房設備合計 {sum(a['plant'].values()):.1f}")
    print("樓層", {k: round(v, 1) for k, v in a["floors"].items()})
    print("用途", {k: round(v, 1) for k, v in a["cats"].items()})
    acb = {k: round(v, 1) for k, v in kw.items() if k.startswith("F0_B2P2_") and k.endswith("_KWH")}
    print("B2P2 低壓總盤各饋線", acb)
    parents = {k: round(v, 1) for k, v in kw.items()
               if re.match(r"F0_B1P2_E?ACMP_[A-Z0-9]+_KWH$", k) or k == "F0_B1P2_ACMP_G1_KWH"}
    print("主機房上層彙總", parents)


# ---------------- 空調監控主機（ac_logger.ps1 每分鐘一列） ----------------
AC_KEYS = ["ice01_pct", "ice02_pct", "mag_c1_pct", "mag_c2_pct", "mag_c1_kw", "mag_c2_kw",
           "mag_limit_pct", "mag_chws_c", "mag_chwr_c", "flow_m3h", "tank_out_c", "tank_in_c",
           "ice_low_sp", "bcu_chws_c", "cop", "kw_per_rt"]


def parse_ac(texts):
    """AC_*.csv → [(datetime, {欄位: float})]，只收 viewer_ok=1 的列。"""
    out = {}
    for text in texts:
        lines = [l for l in text.splitlines() if l.strip()]
        if not lines:
            continue
        head = lines[0].split(",")
        for line in lines[1:]:
            cells = line.split(",")
            if len(cells) != len(head):
                continue
            rec = dict(zip(head, cells))
            if rec.get("viewer_ok") != "1":
                continue
            try:
                t = datetime.strptime(rec["time"], "%Y-%m-%d %H:%M:%S")
            except (KeyError, ValueError):
                continue
            vals = {}
            for k in AC_KEYS:
                try:
                    vals[k] = float(rec[k])
                except (KeyError, ValueError):
                    pass
            out[t] = vals
    return sorted(out.items())


def ac_summary(rows, now):
    """最新讀值 + 今天每 15 分鐘一點的冰桶液位、磁浮負載 %、磁浮 kW；沒資料回傳 None。"""
    if not rows:
        return None
    t_last, last = rows[-1]

    def r1(x):
        return None if x is None else round(x, 1)

    def mag_pct(v):
        a = [v[k] for k in ("mag_c1_pct", "mag_c2_pct") if k in v]
        return sum(a) / len(a) if a else None

    def mag_kw(v):
        a = [v[k] for k in ("mag_c1_kw", "mag_c2_kw") if k in v]
        return sum(a) if a else None

    # 故障中的液位計不列入平均（2026-11-16 液位計 01 故障讀 0）；修好後從這裡拿掉
    ICE_BROKEN = set()  # 2026-11-25 冰桶15 換新表頭驗收通過；兩桶都列入

    def ice(v):
        a = [v[k] for k in ("ice01_pct", "ice02_pct") if k in v and k not in ICE_BROKEN]
        return sum(a) / len(a) if a else None

    buckets = {}
    for t, v in rows:
        if t.date() != now.date():
            continue
        key = t.replace(minute=t.minute - t.minute % 15, second=0)
        buckets.setdefault(key, []).append(v)
    times, ice_s, pct_s, kw_s = [], [], [], []
    for key in sorted(buckets):
        vs = buckets[key]

        def avg(f):
            a = [x for x in (f(v) for v in vs) if x is not None]
            return r1(sum(a) / len(a)) if a else None
        times.append(key.strftime("%H:%M"))
        ice_s.append(avg(ice))
        pct_s.append(avg(mag_pct))
        kw_s.append(avg(mag_kw))
    return {
        "time": t_last.strftime("%m/%d %H:%M"),
        "age_min": round((now - t_last).total_seconds() / 60),
        "latest": {k: r1(v) for k, v in last.items()},
        "ice_pct": r1(ice(last)),
        "mag_pct": r1(mag_pct(last)),
        "mag_kw": r1(mag_kw(last)),
        "series": {"times": times, "ice_pct": ice_s, "mag_pct": pct_s, "mag_kw": kw_s},
    }




# ---------------- 外氣溫溼度與小型送風機（ac_logger.ps1 每 5 分鐘一列 FCU_*.csv） ----------------
def load_fcu_map(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def parse_fcu(texts):
    """FCU_*.csv → [(datetime, {標籤: float})]，只收 viewer_ok=1 的列。"""
    out = {}
    for text in texts:
        reader = csv.reader(io.StringIO(text.lstrip("﻿")))
        head = next(reader, None)
        if not head:
            continue
        for r in reader:
            if len(r) != len(head) or r[1] != "1":
                continue
            try:
                t = datetime.strptime(r[0], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            vals = {}
            for tag, v in zip(head[2:], r[2:]):
                if v:
                    try:
                        vals[tag] = float(v)
                    except ValueError:
                        pass
            out[t] = vals
    return sorted(out.items())


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return None
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def outdoor(v, fmap):
    """外氣溫度、溼度取各 AHU／PAH 感測器的中位數（排除 0 與不合理值）。"""
    ts = [v[k] for k in fmap["oat"] if k in v and -10 < v[k] < 45 and v[k] != 0]
    hs = [v[k] for k in fmap["oah"] if k in v and 0 < v[k] <= 100]
    return _median(ts), _median(hs), len(ts)


def fcu_states(v, fmap):
    """每台 FCU → (fcu, 運轉?, 室溫, 設定溫度, 冷水閥)；室溫只收 5–40 °C。"""
    out = []
    for f in fmap["fcu"]:
        k = f["k"]
        if k + "_Run" not in v:
            continue
        t = v.get(k + "_T")
        st = v.get(k + "_setT")
        fans = [v.get(k + "_Fan_" + x) for x in ("High", "Middle", "Low")]
        fans = [x for x in fans if x is not None]
        # _Run 在溫控器關機時仍可能是 1；有讀到風速點位就以風速為準（任一段 = 1 才算開）
        on = any(x > 0.5 for x in fans) if fans else v[k + "_Run"] > 0.5
        out.append((f, on, t if t is not None and 5 <= t <= 40 else None,
                    st if st is not None and 10 <= st <= 35 else None, v.get(k + "_CV_State")))
    return out


def fcu_summary(rows, fmap, now):
    """最新一筆 → 外氣、FCU 開機台數、各棟各樓、各房間；今天每 15 分鐘的外氣溫度與開機台數。"""
    if not rows:
        return None, {}
    t_last, last = rows[-1]

    def r1(x):
        return None if x is None else round(x, 1)

    def avg(xs):
        xs = [x for x in xs if x is not None]
        return sum(xs) / len(xs) if xs else None

    st = fcu_states(last, fmap)
    oat, oah, n_oat = outdoor(last, fmap)
    groups, rooms = defaultdict(list), defaultdict(list)
    for s in st:
        groups[f"{s[0]['bldg']}棟 {s[0]['floor']}"].append(s)
        if s[0]["room"]:
            rooms[s[0]["room"]].append(s)

    def pack(ss):
        on = [s for s in ss if s[1]]
        return [len(on), len(ss), r1(avg([s[2] for s in ss])), r1(avg([s[3] for s in on]))]

    buckets = defaultdict(list)
    for t, v in rows:
        if t.date() == now.date():
            buckets[t.replace(minute=t.minute - t.minute % 15, second=0)].append(v)
    times, oat_s, on_s, tin_s = [], [], [], []
    for key in sorted(buckets):
        vs = buckets[key]
        times.append(key.strftime("%H:%M"))
        oat_s.append(r1(avg([outdoor(v, fmap)[0] for v in vs])))
        on_s.append(r1(avg([sum(1 for s in fcu_states(v, fmap) if s[1]) for v in vs])))
        tin_s.append(r1(avg([avg([s[2] for s in fcu_states(v, fmap)]) for v in vs])))
    summary = {
        "time": t_last.strftime("%m/%d %H:%M"),
        "age_min": round((now - t_last).total_seconds() / 60),
        "oat_c": r1(oat), "oah_pct": r1(oah), "oat_sensors": n_oat,
        "on": sum(1 for s in st if s[1]), "n": len(st),
        "room_t_c": r1(avg([s[2] for s in st])),
        "room_t_on_c": r1(avg([s[2] for s in st if s[1]])),
        "set_t_on_c": r1(avg([s[3] for s in st if s[1]])),
        "groups": {g: pack(ss) for g, ss in sorted(groups.items())},
        "series": {"times": times, "oat_c": oat_s, "fcu_on": on_s, "room_t_c": tin_s},
    }
    return summary, {r: pack(ss) for r, ss in rooms.items()}


# ---------------- 資料品質檢查（2026-12-08，Cliff 核准） ----------------
# 2026-11-30 08:45～12-08 12:00 大部分分路電表通訊中斷、讀值凍結 8 天，日報照算出「省 100%」。
# 算節電數字之前先檢查：1) 讀值超過 2 小時不動  2) 有在跳的標籤數突然掉或暴增  3) 分路加總和總表差太多。
DQ_STALE_H = 2.0             # 超過 2 小時不動算凍結
DQ_RATIO_MIN = 0.5           # 分路加總／總表 低於 50% 算異常（正常平日約 0.9、假日約 0.8；凍結時 0.14）
DQ_RATIO_DAY_MIN = 0.6       # 整天比例下限
DQ_MAIN_MIN_KW = 50.0        # 總表低於這個值不判斷比例（避免分母太小）
DQ_CHANGED_LOW, DQ_CHANGED_HIGH = 0.5, 2.0   # 有在跳的標籤數 vs 同類日中位數
DQ_JUMP_KW = {MAIN_KWH: 1500.0, MAG_TAG: 400.0, BCU_TAG: 500.0, PLANT_FEEDER: 1000.0}   # 15 分鐘換算 kW 超過＝跳表
DQ_JUMP_NAME = {MAIN_KWH: "台電總表", MAG_TAG: "磁浮 CHU-2", BCU_TAG: "儲冰主機 BCU-1", PLANT_FEEDER: "空調主機房饋線"}
DQ_GROUP_NAME = {"F0_B1P2": "B1 空調機房", "F0_B1P1": "B1 B016", "F0_B2P1": "B1 B027", "F0_A2P1": "B1 B034",
                 "F0_B2P2": "B1 主配電", "F1_B2P1": "1F B126", "F1_G": "1F C棟"}


def _group(tag):
    p = tag.split("_")
    return "_".join(p[:2]) if tag.startswith("F") and len(p) > 2 else None


def _group_label(g):
    if g in DQ_GROUP_NAME:
        return DQ_GROUP_NAME[g]
    f, rest = g.split("_", 1)
    return f"{FLOOR_NAME.get(f, f)} {rest}"


def changed_tags(day_rows):
    """這天讀值有變動的標籤數（整天都不動的不算）。"""
    first, seen = {}, set()
    for _, v in day_rows:
        for k, x in v.items():
            if k not in first:
                first[k] = x
            elif x != first[k]:
                seen.add(k)
    return len(seen)


def data_quality(rows, day, now=None, ref_changed=None):
    """某一天（date）的迴路資料品質 → {"ok", "issues": [文字], "panels": [凍結的盤區], "ratio", "changed"}。

    rows：parse_wide 的結果（可含前後天，只看 day 當天＋隔天第一列）。
    ref_changed：同類日（平日／假日）資料正常時的「有在跳的標籤數」清單；少於 3 天就不檢查第 2 項。
    今天（day == now.date()）只看到目前為止，第 2 項不檢查（要整天才準）。"""
    now = now or datetime.utcnow() + timedelta(hours=8)
    day_rows = [(t, v) for t, v in rows if t.date() == day]
    nxt = [(t, v) for t, v in rows if t.date() == day + timedelta(days=1)][:1]
    issues, panels = [], []
    if len(day_rows) < 2:
        return {"ok": False, "issues": ["當天迴路資料不足"], "panels": [], "ratio": None, "changed": None,
                "day": day.isoformat()}
    is_today = day == now.date()
    last_t = day_rows[-1][0]
    if is_today and (now - last_t).total_seconds() > DQ_STALE_H * 3600:
        issues.append(f"迴路匯出 {(now - last_t).total_seconds() / 3600:.1f} 小時沒更新（最後 {last_t:%H:%M}）")

    # 1) 總表累積度數超過 2 小時不動（總表一定有負載）
    run_start, prev = None, None
    for t, v in day_rows:
        x = v.get(MAIN_KWH)
        if x is None:
            continue
        if prev is not None and x == prev[1]:
            if (t - prev[0]).total_seconds() >= DQ_STALE_H * 3600:
                issues.append(f"台電總表讀值 {prev[0]:%H:%M} 起超過 2 小時不動")
                break
        else:
            prev = (t, x)

    # 3) 分路加總 vs 總表（逐小時；連續 2 小時以上偏低＝分路電表凍結或通訊中斷）
    seq = day_rows + nxt
    hourly = defaultdict(lambda: [0.0, 0.0])
    for t, kw in intervals(seq):
        if t.date() != day:
            continue
        a = aggregate(kw)
        if a["total"] is None:
            continue
        hourly[t.hour][0] += sum(a["floors"].values()) / 4
        hourly[t.hour][1] += a["total"] / 4
    fl = sum(h[0] for h in hourly.values())
    mn = sum(h[1] for h in hourly.values())
    ratio = fl / mn if mn > 0 else None
    bad = [h for h in sorted(hourly) if hourly[h][1] >= DQ_MAIN_MIN_KW and hourly[h][0] / hourly[h][1] < DQ_RATIO_MIN]
    streak, best = [], []
    for h in bad:
        streak = streak + [h] if streak and h == streak[-1] + 1 else [h]
        if len(streak) > len(best):
            best = streak
    if len(best) >= DQ_STALE_H or (ratio is not None and mn > DQ_MAIN_MIN_KW * 4 and ratio < DQ_RATIO_DAY_MIN):
        h0 = best[0] if best else 0
        issues.append(f"分路電表加總只有總表的 {ratio * 100:.0f}%（{h0:02d}:00 起），疑似電表通訊中斷、讀值凍結")
        # 找凍結的盤區：該時段內一個標籤都沒動、但標籤數 ≥5 的群組
        w0 = datetime.combine(day, datetime.min.time()) + timedelta(hours=h0)
        win = [(t, v) for t, v in day_rows if t >= w0]
        cnt, moved = defaultdict(int), set()
        first = {}
        for _, v in win:
            for k, x in v.items():
                if k not in first:
                    first[k] = x
                    g = _group(k)
                    if g:
                        cnt[g] += 1
                elif x != first[k]:
                    g = _group(k)
                    if g:
                        moved.add(g)
        panels = [_group_label(g) for g in sorted(cnt) if cnt[g] >= 5 and g not in moved]

    # 跳表：關鍵電表 15 分鐘換算 kW 超過上限（例如通訊恢復時一次補上好幾天的度數）
    for (t0, v0), (t1, v1) in zip(seq, seq[1:]):
        if t0.date() != day:
            continue
        mins = (t1 - t0).total_seconds() / 60
        if mins <= 0:
            continue
        for tag, lim in DQ_JUMP_KW.items():
            if tag in v0 and tag in v1:
                kw = (v1[tag] - v0[tag]) / mins * 60
                if kw > lim:
                    issues.append(f"{DQ_JUMP_NAME[tag]} 電表跳表 +{v1[tag] - v0[tag]:.0f} 度（{t0:%H:%M}→{t1:%H:%M}）")

    # 2) 有在跳的標籤數 vs 同類日
    changed = changed_tags(seq)
    ref = sorted(x for x in (ref_changed or []) if x)
    if not is_today and len(ref) >= 3:
        med = ref[len(ref) // 2]
        if changed < med * DQ_CHANGED_LOW or changed > med * DQ_CHANGED_HIGH:
            issues.append(f"有在跳的電表 {changed} 個，平常約 {med} 個")
    return {"ok": not issues, "issues": issues, "panels": panels,
            "ratio": round(ratio, 2) if ratio is not None else None, "changed": changed, "day": day.isoformat()}


# ---------------- 節電成效與年度目標（2026-11-06） ----------------
def savings(today_raw, now, base, holiday=False):
    """今天到目前為止的磁浮與總表 kWh，對比手動控制日同時段的平均（base = data/savings_baseline.json）。"""
    if not base:
        return None
    kind = "weekend" if holiday or now.weekday() >= 5 else "weekday"
    b = base.get(kind)
    if not b:
        return None
    out = {"day_type": kind, "base_days": len(b.get("days", []))}
    for key, tag in (("mag", MAG_TAG), ("main", MAIN_KWH)):
        got = base_sum = 0.0
        n = 0
        last = None
        for t, kw in today_raw:
            if tag not in kw:
                continue
            slot = t.hour * 4 + t.minute // 15
            got += kw[tag] / 4
            base_sum += b[key][slot]
            n += 1
            last = t
        if n == 0:
            out[key] = None
            continue
        saved = base_sum - got
        out[key] = {"kwh": round(got, 1), "base": round(base_sum, 1), "saved": round(saved, 1),
                    "pct": round(saved / base_sum * 100, 1) if base_sum > 0 else None,
                    "slots": n, "upto": (last + timedelta(minutes=15)).strftime("%H:%M"),
                    "base_day": b[f"{key}_day"]}
    return out


def savings_weather(fcu, base):
    """今天 08:00 起現場外氣平均 vs 基準日（base["weather"]）：差幾度、是否超出基準日的範圍（超出 → 節電量僅供參考）。"""
    w = (base or {}).get("weather")
    ser = (fcu or {}).get("series") or {}
    if not w:
        return None
    vals = [v for t, v in zip(ser.get("times", []), ser.get("oat_c", [])) if v is not None and "08:00" <= t <= "18:45"]
    if len(vals) < 4:                          # 至少 1 小時資料才判斷
        return None
    oat = sum(vals) / len(vals)
    return {"oat_c": round(oat, 1), "base_c": w["oat_mean_c"], "diff_c": round(oat - w["oat_mean_c"], 1),
            "outside": oat < w["oat_min_c"] or oat > w["oat_max_c"],
            "base_min_c": w["oat_min_c"], "base_max_c": w["oat_max_c"]}


def target_status(daily, now, cfg):
    """帳單月節電目標（target_pct）：daily = {"YYYY-MM-DD": 總表 kWh}（本月，今天可為部分），cfg = data/target.json。"""
    if not cfg or not daily:
        return None
    import calendar
    y, m = map(int, cfg["month"].split("-"))
    if (now.year, now.month) != (y, m):
        return None
    ndays = calendar.monthrange(y, m)[1]
    cap_bill = cfg["fy_prev_total"] * (1 + cfg["target_pct"] / 100) - cfg["bill_ytd"]
    cap_meter = cap_bill / cfg["bill_per_meter"]
    today = now.date().isoformat()
    done = {d: v for d, v in daily.items() if d < today}
    mtd = sum(daily.values())
    wd = [v for d, v in done.items() if datetime.strptime(d, "%Y-%m-%d").weekday() < 5]
    we = [v for d, v in done.items() if datetime.strptime(d, "%Y-%m-%d").weekday() >= 5]
    rem = [datetime(y, m, d) for d in range(now.day + 1, ndays + 1)]
    rem_wd = sum(1 for d in rem if d.weekday() < 5)
    rem_we = len(rem) - rem_wd
    avg_wd = sum(wd) / len(wd) if wd else None
    avg_we = sum(we) / len(we) if we else None
    today_full = (avg_we if now.weekday() >= 5 else avg_wd) or 0
    today_left = max(today_full - daily.get(today, 0), 0)
    proj = mtd + today_left + rem_wd * (avg_wd or 0) + rem_we * (avg_we or 0)
    left_days = len(rem) + 1 - (daily.get(today, 0) / today_full if today_full else 0)
    need = (cap_meter - mtd) / left_days if left_days > 0 else None
    proj_bill = proj * cfg["bill_per_meter"]
    year = cfg["bill_ytd"] + proj_bill
    pm = cfg.get("people_monthly")
    ppl = sum(pm) / len(pm) if pm else None
    pprev = cfg.get("people_prev")
    pc = {}
    if ppl and pprev:
        prev_pc = cfg["fy_prev_total"] / pprev
        proj_pc = year / ppl
        pc = {"people_prev": pprev, "people_avg": round(ppl, 1), "people_now": pm[-1],
              "per_cap_prev": round(prev_pc), "per_cap_proj": round(proj_pc),
              "per_cap_target": round(cfg["fy_prev_total"] * (1 + cfg["target_pct"] / 100) / ppl),
              "per_cap_pct": round((proj_pc / prev_pc - 1) * 100, 1)}
    return {"month": cfg["month"], "mtd_kwh": round(mtd), "days_done": len(done),
            "avg_weekday": round(avg_wd) if avg_wd else None, "avg_weekend": round(avg_we) if avg_we else None,
            "cap_meter": round(cap_meter), "cap_bill": round(cap_bill), "proj_meter": round(proj), "proj_bill": round(proj_bill),
            "need_per_day": round(need) if need else None, "rem_weekdays": rem_wd, "rem_weekends": rem_we,
            "proj_year_pct": round((year / cfg["fy_prev_total"] - 1) * 100, 2), "target_pct": cfg["target_pct"],
            "bill_last_year": cfg["bill_last_year_same"], "last_year_month_meter": cfg.get("last_year_month_meter"),
            "fy_prev_total": cfg["fy_prev_total"], "bill_ytd": cfg["bill_ytd"], "year_proj": round(year), **pc}


# ---------------- 今年 vs 去年同期（Cliff 2027-01-02） ----------------
# 空調＝冰水主機房三盤 ACMP-A＋ACMP-B＋EACMP-1（與 ISO 空調基線、3% 目標同範圍；EACMP-1 含機房 24 小時用電）。
# prev_*：2026 年從 1/1 00:00 起算、到第 n 天 00:00 的累計度數（InTouch 歷史＋Circuit 檔；prev[365]＝全年）。
#   4/11、8/17、9/15、9/16 的午夜缺讀值，用前後讀值內插；空調 11/30–12/8 電表凍結，中間各天用直線補，全年總數不受影響。
YOY_AC_TAGS = ("F0_B1P2_ACMP_A_CHU1_KWH", "F0_B1P2_ACMP_B_KWH", "F0_B1P2_EACMP_1_KWH")
YOY = {
    "year": 2027, "target_pct": -3.0,
    "start": {"F0_B1P2_ACMP_A_CHU1_KWH": 612.7, "F0_B1P2_ACMP_B_KWH": 667699.19, "F0_B1P2_EACMP_1_KWH": 4454208.0,
              MAIN_KWH: 4137061.75},        # 2027-01-01 00:00 讀值（Circuit_2027-01-01.csv 第一列）
    "holidays": ["2026-01-01", "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19", "2026-02-20", "2026-02-27",
                 "2026-04-03", "2026-04-06", "2026-05-01", "2026-06-19", "2026-09-25", "2026-09-28", "2026-10-09",
                 "2026-10-26", "2026-12-25",
                 "2027-01-01", "2027-02-04", "2027-02-05", "2027-02-08", "2027-02-09", "2027-02-10", "2027-03-01",
                 "2027-04-05", "2027-04-06", "2027-04-30", "2027-06-09", "2027-09-15", "2027-09-28", "2027-10-11",
                 "2027-10-25", "2027-12-24", "2027-12-31"],     # 平日放假日（上班日天數用）
    "prev_ac": [
        0, 335, 685, 992, 1304, 1866, 2193, 2518, 3088, 3672, 3968, 4264, 4824, 5408, 5982, 6570, 7206, 7524, 7849,
        8437, 8986, 9333, 9654, 10031, 10353, 10673, 11237, 11810, 12362, 12892, 13480, 13812, 14136, 14483, 14984,
        15518, 16094, 16678, 16998, 17292, 17975, 18790, 19303, 19829, 20359, 20672, 20992, 21313, 21932, 22250,
        22570, 22892, 23218, 23536, 24191, 25178, 25958, 26749, 27104, 27461, 27817, 28736, 30334, 30901, 31587,
        32270, 32605, 32942, 33613, 35258, 35761, 36284, 36817, 37135, 37469, 38054, 39616, 40266, 40999, 41718,
        42305, 42655, 43373, 44435, 45326, 46271, 47341, 47727, 48125, 49335, 50600, 51822, 53130, 53532, 53918,
        54319, 54707, 56235, 57582, 59168, 60606, 61133, 61566, 63259, 64957, 66734, 68387, 70285, 70842, 71421,
        73103, 74803, 76534, 78264, 79768, 80004, 80382, 82006, 83622, 85302, 86602, 87320, 88039, 88809, 90499,
        92139, 93736, 95421, 97054, 97488, 97929, 99800, 101645, 103395, 105044, 106636, 107235, 108000, 109797,
        112030, 113751, 115443, 117640, 118278, 118909, 121481, 123975, 126327, 129071, 131453, 132122, 133327,
        136646, 138638, 141074, 143272, 144973, 146115, 147453, 149703, 152872, 155066, 157204, 159385, 160354,
        160819, 163312, 165100, 167330, 169396, 170076, 170769, 171747, 174599, 177074, 179329, 181610, 183320,
        184006, 185192, 187697, 190424, 193497, 196054, 198190, 199303, 200626, 203278, 205698, 208223, 211003,
        213513, 213977, 214767, 218345, 220505, 223367, 226033, 228540, 229563, 230287, 233209, 235712, 238621,
        241037, 243643, 244408, 245165, 247870, 250172, 253027, 255346, 258102, 259106, 260108, 263162, 265536,
        268404, 270934, 273579, 274307, 275015, 277866, 280316, 283109, 285595, 288062, 288819, 289569, 292498,
        295125, 297776, 299924, 302700, 303705, 304413, 307266, 309622, 312019, 314663, 317273, 317959, 318640,
        321198, 323465, 325602, 328287, 330807, 331518, 332203, 334567, 336581, 338746, 340619, 343497, 344439,
        345484, 348048, 350904, 352992, 355218, 357688, 358384, 359102, 362033, 364602, 367238, 369676, 370541,
        371240, 371969, 372936, 375753, 378440, 380756, 382337, 382786, 383510, 386373, 388723, 391311, 393496,
        394161, 394850, 395512, 398154, 400623, 402855, 404815, 406831, 407526, 408210, 409893, 411625, 413354,
        415057, 416086, 416499, 417167, 417923, 419706, 421270, 422657, 424113, 425008, 425839, 427506, 429148,
        430678, 432187, 433838, 434258, 434679, 436147, 437100, 438189, 439338, 440456, 441227, 442034, 445445,
        446937, 448395, 449530, 450525, 450888, 451243, 452270, 453260, 454187, 455138, 456155, 456514, 456862,
        457773, 458683, 459594, 460504, 461415, 462325, 463235, 464146, 465056, 466262, 467368, 468425, 468800,
        469184, 470283, 471237, 472170, 473140, 474136, 474835, 475202, 475894, 476620, 477002, 477901, 478198,
        478360, 478508, 478774, 479095, 479426, 479905],
    "prev_main": [
        0, 2935, 6973, 9913, 12881, 17126, 21236, 25302, 29633, 33882, 36721, 39514, 43988, 48308, 52460, 56790,
        61324, 64232, 67207, 71533, 76002, 80265, 84601, 88723, 91359, 94053, 98408, 102817, 107041, 111084, 115314,
        118271, 121333, 125293, 129428, 133509, 137721, 141914, 144610, 147535, 151694, 155951, 159767, 163606,
        166998, 168859, 170759, 172781, 175294, 177311, 179391, 181534, 183458, 185481, 189419, 194244, 198768,
        203338, 206485, 209307, 212119, 216847, 222760, 227324, 231916, 236171, 238608, 241025, 245315, 250967,
        254797, 258771, 262619, 264950, 267502, 271615, 276688, 280909, 285518, 290026, 292973, 295567, 300294,
        305562, 310202, 315256, 320440, 323585, 326581, 332166, 337926, 343876, 349250, 352421, 355755, 358681,
        362036, 368126, 373921, 379877, 385266, 388266, 391150, 397149, 403217, 409403, 415698, 421940, 425258,
        428350, 434294, 440245, 446194, 452403, 458303, 460103, 462105, 467377, 473131, 479159, 484798, 488054,
        491191, 494453, 500476, 506710, 512331, 518348, 524291, 527363, 530589, 536961, 543303, 549734, 556153,
        561997, 565247, 568726, 574943, 581854, 587974, 594200, 600861, 604164, 607453, 614485, 621751, 628741,
        636082, 643253, 646808, 650911, 659010, 665716, 672839, 680066, 686765, 691009, 695201, 702265, 710646,
        717755, 724694, 731727, 735856, 739625, 747104, 753620, 760373, 767135, 770648, 774144, 777860, 785526,
        793048, 800153, 807569, 814028, 817839, 821805, 828916, 836303, 843992, 851267, 858084, 861946, 866098,
        873541, 880879, 888273, 895807, 903178, 906762, 910174, 918516, 925710, 933337, 940726, 947906, 951947,
        955666, 963300, 970571, 978139, 985359, 992635, 996363, 999929, 1007400, 1014255, 1021752, 1028909, 1036592,
        1040662, 1044693, 1052711, 1060069, 1067529, 1074820, 1082015, 1085409, 1089183, 1096752, 1103810, 1111415,
        1118611, 1125665, 1129220, 1132888, 1140334, 1147796, 1155169, 1162019, 1169283, 1173243, 1176772, 1184303,
        1191605, 1198651, 1206196, 1213617, 1216680, 1220207, 1227502, 1234401, 1241074, 1248643, 1255980, 1259586,
        1262954, 1269986, 1276392, 1283032, 1289310, 1296681, 1300502, 1304502, 1311871, 1319276, 1325852, 1332351,
        1339279, 1342528, 1345930, 1353562, 1360976, 1368281, 1375172, 1378427, 1381412, 1384386, 1387697, 1394788,
        1401800, 1408423, 1414331, 1417313, 1420628, 1427912, 1434450, 1441337, 1447953, 1451047, 1454066, 1457140,
        1464161, 1471051, 1478226, 1484852, 1491393, 1494677, 1497890, 1503785, 1509862, 1515879, 1521653, 1525711,
        1528789, 1532061, 1535264, 1541104, 1546790, 1552182, 1557582, 1561045, 1564286, 1570048, 1575888, 1581525,
        1587103, 1592879, 1595740, 1598597, 1604335, 1609390, 1614218, 1619109, 1623912, 1627565, 1631001, 1638644,
        1644226, 1649854, 1655394, 1660567, 1663350, 1665938, 1670890, 1676096, 1681253, 1686346, 1691302, 1694047,
        1696769, 1701562, 1706220, 1710934, 1715866, 1720731, 1723412, 1726286, 1731424, 1736555, 1741735, 1746903,
        1751908, 1754674, 1757529, 1762568, 1767525, 1772365, 1777375, 1782208, 1785781, 1788904, 1793234, 1797639,
        1801905, 1806602, 1809651, 1812538, 1815356, 1819279, 1823562, 1827728, 1831735],
}


def yoy(rows, now, month_first=None, cfg=YOY):
    """今年到昨天為止（完整日）vs 去年同日期：空調三盤與園區總表的度數差。原始度數，不做天氣校正。

    rows：昨天＋今天的讀值；month_first：本月第一列讀值。1/1 當天、不是 cfg 年度或找不到今天午夜讀值 → None。"""
    if now.year != cfg["year"]:
        return None
    today = now.date()
    jan1 = date(cfg["year"], 1, 1)
    n = (today - jan1).days                     # 已完成天數
    mid = datetime(today.year, today.month, today.day)
    near = [(abs((t - mid).total_seconds()), v) for t, v in rows if abs((t - mid).total_seconds()) <= 1200]
    if n < 1 or not near:
        return None
    cur = min(near, key=lambda x: x[0])[1]
    hol = set(cfg["holidays"])

    def workdays(a, days):
        return sum(1 for i in range(days) if (d := a + timedelta(days=i)).weekday() < 5 and d.isoformat() not in hol)

    def part(tags, prev, first, i0):
        if not first or any(k not in cur or k not in first for k in tags):
            return None
        kwh = sum(cur[k] - first[k] for k in tags)
        if any(cur[k] < first[k] - 0.05 for k in tags):      # 換表或歸零，不能相減
            return None
        last = prev[n] - prev[i0]
        return {"kwh": round(kwh), "prev": last, "diff": round(kwh - last),
                "pct": round((kwh / last - 1) * 100, 1) if last > 0 else None}

    def span(first, start):
        i0 = (start - jan1).days
        if n - i0 < 1:
            return None
        p0 = date(start.year - 1, start.month, start.day)
        return {"from": start.isoformat(), "days": n - i0, "work": workdays(start, n - i0), "work_prev": workdays(p0, n - i0),
                "ac": part(YOY_AC_TAGS, cfg["prev_ac"], first, i0), "main": part((MAIN_KWH,), cfg["prev_main"], first, i0)}

    yday = [v for t, v in rows if t.date() == today - timedelta(days=1)][:1]
    ac0 = "F0_B1P2_EACMP_1_KWH"                  # 24 小時都有負載，整天不動就是電表凍結
    total = cfg["prev_ac"][-1]
    return {"year": cfg["year"], "to": (today - timedelta(days=1)).isoformat(), "target_pct": cfg["target_pct"],
            "ytd": span(cfg["start"], jan1), "month": span(month_first, date(today.year, today.month, 1)) if today.month > 1 else None,
            "ac_prev_year": total, "ac_cap": round(total * (1 + cfg["target_pct"] / 100)), "main_prev_year": cfg["prev_main"][-1],
            "frozen": bool(yday and ac0 in yday[0] and ac0 in cur and cur[ac0] == yday[0][ac0])}
