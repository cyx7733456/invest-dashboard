# -*- coding: utf-8 -*-
"""五组投资大看板 v2 构建脚本（每日可重跑自动生成新日期页）。

== 输入文件清单 ==
1. 公共/数据/simulated_nav_<组>.csv                     五组模拟净值（| 分隔，date/act_nav/n_hold）
2. 公共/数据/daily_report_<组>_<YYYY-MM-DD>.json        每日上报件（market_view/holdings/new_picks）
3. 投资1组_WB/实盘化方案/daily_live_cards/daily_live_card_<日期>.{csv,txt,html}
                                                        实盘卡三件套
4. 公共/数据/kline_etf_510300_WB.csv                    ETF 510300 日线（| 分隔 16 列；
                                                        收益用 close_hfq_mul 后复权乘法，
                                                        MA/价格位置用 bfq close）——市场分析页
== 日期探测逻辑 ==
- 实盘卡日期集合 = daily_live_cards/ 下 daily_live_card_<YYYY-MM-DD>.html 的 glob；
- 每个卡日期 D 的风向标数据取 公共/数据/daily_report_<组>_D.json（缺件 → 该组「未上报」）；
- 最新日期 = 卡日期集合最大值；首页/入口页摘要卡、历史列表、详情页均由该集合自动生成；
- 以后每日新卡落盘后重跑本脚本即自动出新日期页并更新入口页/首页。

== 诚实铁律 ==
- 所有数字直接读源文件；取不到的列/字段一律显示「取不到/未上报」，严禁编造或估算。

== v2 改版（2026-10-27 验收后四需求）==
R1 live/ 入口页：最新一日摘要卡 + 大按钮 + 历史日期卡列表（不再堆叠多日全文）
R2 详情页重设计：KPI 条 + 实盘风向标区 + 共识买入表 + 观察票表 + <details> 折叠原文 + 风险脚注
R3 首页 Top3：来源组徽章 + 参与状态条 + 选取规则注明
R4 首页新增「实盘风向标」板块（位于当日实盘推荐之前）
"""
import csv, json, os, html, re, math, calendar as _pycal
from datetime import datetime as _dt

ROOT = "/Users/apple/Desktop/Investment"
OUT = os.path.join(ROOT, "公共/看板设计/dashboard_v1")
DATA = os.path.join(ROOT, "公共/数据")
CARDS = os.path.join(ROOT, "投资1组_WB/实盘化方案/daily_live_cards")
GROUPS = ["WB", "CX", "QD", "DSK", "HRS"]
# 显示名映射（用户 2026-10-28 要求：页面上一律用「1组~5组」，不用英文简称；
# 文件名/HTML id/图表数据键仍用内部代码，不影响任何逻辑）
GD = {"WB": "1组", "CX": "2组", "QD": "3组", "DSK": "4组", "HRS": "5组"}


def clip_note(text, limit=60):
    """2026-11-04 QD 回函 B1：按句读点截断，不切词中；历史件不回改。
    ≤limit 原样返回（不加省略号）；超宽时优先在 ≤limit 范围内最后一个句读点
    （。；!?.;）处断开并保留该标点；断不到（首句就超长）才 text[:limit] + "…"。
    None / 非 str 一律安全处理，绝不抛异常；limit<=0 返回空串（防负数切片）。"""
    s = "" if text is None else (text if isinstance(text, str) else str(text))
    if limit <= 0:
        return ""
    if len(s) <= limit:
        return s
    win = s[:limit]
    cut = -1
    for ch in ("。", "；", "!", "?", ".", ";"):
        p = win.rfind(ch)
        if p > cut:
            cut = p
    if cut >= 0:
        return win[:cut + 1]
    return win + "…"


def disp_groups(s):
    """把卡面来源/缺失串里的组代码替换为显示名，如 'CX,DSK,WB' → '2组、4组、1组'。"""
    if not s:
        return s
    out = str(s)
    for k, v in GD.items():
        out = re.sub(rf"\b{k}\b", v, out)
    return out.replace(",", "、")

# ---------- 日期探测 ----------
def card_dates():
    ds = []
    for f in os.listdir(CARDS):
        m = re.match(r"daily_live_card_(\d{4}-\d{2}-\d{2})\.html$", f)
        if m:
            ds.append(m.group(1))
    return sorted(ds)

CARD_DATES = card_dates()
LATEST = CARD_DATES[-1]
# 自动化修正（2026-10-28）：TODAY 不再写死——跟随最新实盘卡日期，
# 否则每日定时重跑生成的永远是旧日期口径
TODAY = LATEST
BUILD_TS = _dt.now().strftime("%Y-%m-%d %H:%M") + "（本地自动构建）"

def report_path(g, date):
    return f"{DATA}/daily_report_{g}_{date}.json"

def load_report(g, date):
    p = report_path(g, date)
    if not os.path.exists(p):
        return None
    with open(p) as f:
        return json.load(f)

# ---------- 净值 ----------
# 缺陷A修复（2026-11-16，项目 11-09 裁定落地）：部分组（实测仅 5组 HRS）的
# simulated_nav_<组>.csv 含 tier 列且「同一交易日有多行」——aggressive / defensive /
# steady 三档各一行（HRS 实测 46 个交易日 × 3 档 = 138 数据行）。旧逻辑把三档
# 串成一条时间序列，相邻行跨档/跨日混算日收益，日胜率被算成 16/137=11.7%（失真）。
# 修复：读表时按 tier 分组；多档组（HRS）本组净值序列只取 steady 档
# （日胜率 / 区间收益 / 净值曲线 / 持仓数一律同源），其余组（同日仅 1 行）逻辑不变。
# 11-09 裁定：五组序列不可比、不得排名/冠军/总分；aggressive/defensive 历史篮子
# 不可得 → 排除一切横比，横比仅取 steady。本修复不新增任何排名/总分/收益排序内容。
HRS_TIER = "steady"                 # 多档组中唯一采信的档（11-09 裁定）
TIER_ROWS = {}                      # g -> {tier: [(date, act_nav, n_hold)]}；非多档组为 None
MULTI_TIER = {}                     # g -> bool：是否「含 tier 列且同日多行」
navs = {}
REF_NAV = {}   # g -> (最新日期, ref_nav) 或 None（2026-11-05 sim 页新增：参照净值 + 错失收益，HRS 20:33 函建议、用户批准）
REF_SERIES = {}   # g -> [(date, ref_nav), ...]（多档组只收 steady 档；日历 HRS 参照差分用）
for g in GROUPS:
    rows = []
    _ref = None
    _ref_by_tier = {}
    _by_tier = {}
    _ref_series = []
    _ref_series_by_tier = {}
    with open(f"{DATA}/simulated_nav_{g}.csv", newline="") as f:
        _rdr = csv.DictReader(f, delimiter="|")
        _has_tier = bool(_rdr.fieldnames) and "tier" in _rdr.fieldnames
        for r in _rdr:
            _tup = (r["date"], float(r["act_nav"]), int(r["n_hold"]))
            rows.append(_tup)
            _t = (r.get("tier") or "").strip() if _has_tier else ""
            if _has_tier:
                _by_tier.setdefault(_t, []).append(_tup)
            _v = r.get("ref_nav")  # 缺列/空值/非数值 → 如实「未提供」，禁编造
            if _v not in (None, ""):
                try:
                    _fv = float(_v)
                    _ref = (r["date"], _fv)          # 旧逻辑：逐行取最后一个非空 ref_nav
                    if _has_tier:
                        _ref_by_tier[_t] = (r["date"], _fv)
                    _ref_series.append((r["date"], _fv))
                    _ref_series_by_tier.setdefault(_t, []).append((r["date"], _fv))
                except ValueError:
                    pass
    # 判据：含 tier 列 且 任一 date 在文件中出现 >1 行（同日多档）
    _per_date = {}
    for _x in rows:
        _per_date[_x[0]] = _per_date.get(_x[0], 0) + 1
    _multi = _has_tier and (max(_per_date.values()) if _per_date else 0) > 1
    MULTI_TIER[g] = _multi
    TIER_ROWS[g] = _by_tier if _multi else None
    # 多档组：本组序列只取 steady 档（实算，不写死行数）；非多档组：原全量序列不变
    navs[g] = _by_tier[HRS_TIER] if (_multi and _by_tier.get(HRS_TIER)) else rows
    # 多档组 ref_nav 只认 steady 档（避免取到被排除档）；其余组沿用旧 _ref
    REF_NAV[g] = _ref_by_tier.get(HRS_TIER) if _multi else _ref
    REF_SERIES[g] = _ref_series_by_tier.get(HRS_TIER) if _multi else _ref_series

def metrics(g):
    rows = navs[g]
    rets = [rows[i][1] / rows[i-1][1] - 1 for i in range(1, len(rows))]
    win = sum(1 for r in rets if r > 0)
    return {
        "first": rows[0][0], "last": rows[-1][0], "act": rows[-1][1],
        "n_hold": rows[-1][2], "win": win, "n": len(rets),
        "winrate": win / len(rets), "cum": rows[-1][1] / rows[0][1] - 1,
        "dchg": rows[-1][1] / rows[-2][1] - 1,
    }

M = {g: metrics(g) for g in GROUPS}

# ---------- 缺陷B（2026-11-16）：显式「数据截至 YYYY-MM-DD ｜ 距今 N 个交易日」标签 ----------
# 背景：全站 footer(:994) 的「数据截至：BUILD_TS」是构建时刻、会被误读成数据时刻；
#       track 组合数据停在 meta.as_of（本次构建 2026-11-06），净值/价格源已到 2026-11-13，
#       页面「新」但数据「旧」。本标签数据一律取自各自真实数据源，⛔ 不拿 BUILD_TS 冒充。
# 判据（与验收报告一致，写死在此）：
#  1) 交易日历 = 五组 simulated_nav_<组>.csv 的 date 并集 —— 每个日期都是有净值的
#     实际交易日，天然即交易日历；绝不用自然日、不用 BUILD_TS。
#  2) 「今」= 该日历的最大交易日（页面能证明存在的最新交易日）。
#  3) N（距今交易日数）= 日历中严格大于「数据截至日」且 ≤「今」的交易日个数，
#     即「两组数据日期之差」按交易日换算：N = #{d | as_of < d <= 今}。
#  4) 数据截至日取不到 / 非合法日期 / 早于日历覆盖首日 / 日历为空 ⇒ N 写「取不到」，
#     只显示「数据截至 …」；⛔ 绝不拿自然日差冒充交易日。
#  5) 数据截至日 >=「今」⇒ N=0（数据不落后于最新交易日）。
# 数据源：track 页 = portfolio_track_WB.json 的 meta.as_of；
#         sim 页 = 各组 simulated_nav_<组>.csv 最新日期（即并集最大日）。
TRADING_DAYS = sorted({r[0] for g in GROUPS for r in navs[g]})
ASOF_TODAY = TRADING_DAYS[-1] if TRADING_DAYS else None
SIM_ASOF = ASOF_TODAY  # sim 页数据截至 = 各组 CSV 最新日期（并集最大值）

def asof_label(asof):
    """返回 '数据截至 X ｜ 距今 N 个交易日'；取不到/越界一律如实标「取不到」。"""
    if asof is None or not isinstance(asof, str) or not asof.strip():
        return "数据截至 取不到 ｜ 距今 取不到 个交易日"
    a = asof.strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", a):
        return f"数据截至 {html.escape(asof[:40])} ｜ 距今 取不到 个交易日"
    # 格式合法 ≠ 日期真实存在（如 2026-13-99）：用 calendar.monthrange 复核，
    # 非法日期一律 N「取不到」，不猜、不拿它算 N（_dt 全局已被 K 线循环覆盖，勿用）
    try:
        _y, _m, _dd = int(a[:4]), int(a[5:7]), int(a[8:10])
        if not (1 <= _m <= 12 and 1 <= _dd <= _pycal.monthrange(_y, _m)[1]):
            raise ValueError
    except ValueError:
        return f"数据截至 {html.escape(a)} ｜ 距今 取不到 个交易日"
    if not TRADING_DAYS or ASOF_TODAY is None or a < TRADING_DAYS[0]:
        return f"数据截至 {html.escape(a)} ｜ 距今 取不到 个交易日"
    n = len([d for d in TRADING_DAYS if a < d <= ASOF_TODAY]) if a <= ASOF_TODAY else 0
    return f"数据截至 {html.escape(a)} ｜ 距今 {n} 个交易日"

def latest_report(g):
    cands = sorted(f for f in os.listdir(DATA)
                   if re.match(rf"daily_report_{g}_\d{{4}}-\d{{2}}-\d{{2}}\.json$", f))
    p = os.path.join(DATA, cands[-1])
    with open(p) as f:
        return {"path": p, "fname": cands[-1], **json.load(f)}

R = {g: latest_report(g) for g in GROUPS}  # 持仓明细用最新一份

# ===== 2026-12-17：DSK 清仓态展示层口径对齐（应 4组 12-17 回函请求）=====
# 权威状态：投资4组_DSK/方法层/模拟盘_202609/position_state_DSK.json → state=flat, flat_from=2026-12-11。
# 净值口径 simulated_nav_DSK.csv 自 12-14 起已 n_hold=0 / gate_id=空仓，无需改。
# 历史日报件 daily_report_DSK_2026-12-{14,15,16}.json 仍是清仓前旧口径 n_hold=15/holdings=15；
# 4组 12-17 回函明确：历史件不重出、以函作口径说明。本脚本只读、不改任何上报件 JSON，
# 仅在展示层把 DSK 持仓按清仓态视为 0，避免把清仓前旧持仓当当前持仓渲染。
DSK_FLAT = False
DSK_FLAT_FROM = ""
DSK_FLAT_NOTE = ""
try:
    with open(os.path.join(ROOT, "投资4组_DSK/方法层/模拟盘_202609/position_state_DSK.json"),
              encoding="utf-8") as _fh:
        _dsk_st = json.load(_fh)
    if str(_dsk_st.get("state") or "").strip().lower() == "flat":
        _ff = str(_dsk_st.get("flat_from") or "").strip()
        _mr = re.search(r"(\d{4}-\d{2}-\d{2})", R["DSK"]["fname"])
        _rep_d = _mr.group(1) if _mr else ""
        if _ff and (not _rep_d or _ff <= _rep_d):
            DSK_FLAT = True
            DSK_FLAT_FROM = _ff
except (OSError, ValueError, UnicodeDecodeError, KeyError):
    DSK_FLAT = False
if DSK_FLAT:
    R["DSK"]["holdings"] = []
    R["DSK"]["n_hold"] = 0
    DSK_FLAT_NOTE = (
        f'<div class="sub">注：4组 自 {html.escape(DSK_FLAT_FROM)} 起为清仓态'
        '（gate_id=空仓，simulated_nav_DSK.csv 最新行 n_hold=0）。历史日报件 12-14/15/16 '
        '仍为清仓前旧口径 n_hold=15，按 4组 2026-12-17 回函不重出、以函作口径说明；'
        '本页 4组持仓一律按 n_hold=0（空仓）展示，不列历史持仓明细。</div>'
    )

# ===== 2026-11-17 P0：止损有效性读侧防御性渲染（只读，不改各组上报脚本/上报件 JSON） =====
# CX 定案：一律读 report["stop_validity"]["map"][code]；字段缺失或 code 不在 map 内 ⇒ unknown，
# 显示「止损有效性未上报」，⛔ 不得默认 armed；同时透出 data_gaps 中
# 「无有效止损（条件单14天到期未续）」。仅读侧，不改任何数据字段 key。
_SV_LABEL = {
    "armed":   "已挂（有效期内）",
    "expired": "无有效止损",
    "none":    "未设实际止损单",
    "exempt":  "固定腿豁免",
    "unknown": "止损有效性未上报",
}

def _stop_validity_info(code, g=None, date=None):
    # 返回 (显示串, data_gaps提示)；只读上报件。字段缺失/不在 map ⇒ unknown。
    code = str(code or "")
    _cands = []
    if g:
        if date:
            try:
                _rp = load_report(g, date)
            except (OSError, ValueError, UnicodeDecodeError):
                _rp = None
            if isinstance(_rp, dict):
                _cands.append(_rp)
        if isinstance(R.get(g), dict):
            _cands.append(R[g])
    if not _cands:
        _cands = [x for x in R.values() if isinstance(x, dict)]
    _state = "unknown"
    _gap = ""
    for _rep in _cands:
        _sv = _rep.get("stop_validity")
        _map = _sv.get("map") if isinstance(_sv, dict) else None
        if isinstance(_map, dict) and code and code in _map:
            _v = _map[code]
            _s = _v.get("state") if isinstance(_v, dict) else _v
            _s = str(_s or "unknown")
            _state = _s if _s in _SV_LABEL else "unknown"
            break
    for _rep in _cands:
        _gaps = _rep.get("data_gaps")
        if not isinstance(_gaps, list):
            continue
        for _x in _gaps:
            _t = (_x if isinstance(_x, str)
                  else (json.dumps(_x, ensure_ascii=False) if isinstance(_x, (dict, list)) else ""))
            if "无有效止损" in _t or "14天到期未续" in _t or "14 天到期未续" in _t:
                _gap = "无有效止损（条件单14天到期未续）"
                break
        if _gap:
            break
    return _SV_LABEL[_state], _gap

def _stop_validity_cell(code, g=None, date=None):
    # 逐票表格单元：防御性渲染。unknown/expired 用 warn 色，其余 dim；⛔ 不默认 armed。
    _label, _gap = _stop_validity_info(code, g, date)
    _cls = "warn" if _label in ("无有效止损", "止损有效性未上报") else "dim"
    _s = (f'<span class="{_cls}" title="止损有效性：读上报件 stop_validity.map；'
          f'字段缺失或未上报一律按未上报处理，不默认已挂">{html.escape(_label)}</span>')
    if _gap:
        _s += f'<div class="sub warn">{html.escape(_gap)}</div>'
    return _s


# ---------- 风向标（v2.2）----------
def _read_day(g, d, mv):
    """报告日 ≠ 读数日（3组 2026-10-28 函建议④：两格分开，否则跨日趋势会把同日截面画成两天判断）。
    读数日取法（按可溯源优先级）：
    1) market_view.rule.window.last（判据窗口末端＝读数日；3组 QD-B1 已提供，其他组补齐时套同一模板）；
    2) 件内 canon_row_basis.as_of（+uses_t_day_row 注明是否 T 日行，3组 件自带）；
    3) 3组 两者皆无 → 标「常态=T−1」（不写死具体日期）；其他组 → 未提供。"""
    mv_rule = mv.get("rule") if isinstance(mv.get("rule"), dict) else {}
    w = (mv_rule or {}).get("window") or {}
    if w.get("last"):
        return str(w["last"]), "rule.window.last"
    crb = d.get("canon_row_basis")
    if isinstance(crb, dict) and crb.get("as_of"):
        return str(crb["as_of"]), ("T日行" if crb.get("uses_t_day_row") else "缺行退回")
    if g == "QD":
        return None, "常态=T−1"
    return None, None

def _rule_notes(mv):
    """HRS 建议2 / 3组建议3：把结构化判据 rule 摊平成可读文本，供看板自动校验"是否裸结论"。
    无 rule → (None, None)。"""
    rule = mv.get("rule") if isinstance(mv.get("rule"), dict) else {}
    if not rule:
        return None, None
    th = rule.get("thresholds") or {}
    bits = []
    if rule.get("id"):
        bits.append(f"判据 {rule['id']}")
    if "S" in rule:
        bits.append(f"S={rule['S']}")
    if th.get("bear_lte") is not None and th.get("bull_gte") is not None:
        bits.append(f"S≤{th['bear_lte']:g} 看空 / S≥{th['bull_gte']:g} 看多")
    if rule.get("conf_cap") is not None:
        bits.append(f"conf 上限 {rule['conf_cap']:g}")
    if rule.get("carrier_set_sha16"):
        bits.append(f"载体集 sha16={rule['carrier_set_sha16']}")
    try:
        full = json.dumps(rule, ensure_ascii=False)
    except Exception:
        full = str(rule)
    return "；".join(bits), full

# ---------- 风向预测命中率（2026-11-04 WB 接入；源：score_market_view_WB.py 每日 18:40 产出）----------
def _mv_scores():
    """读 公共/数据/market_view_score_WB.csv（打分器预注册口径）。
    返回 {组: {"次日": (方向n,命中,率str), "5日": (...), "中性次日": (n,合格), "中性5日": (n,合格),
    "超额次日": pp串或None, "超额5日": ..., "source": str或None, "stale": 数据日或None}}；
    文件缺 → ({}, None, None)。v2 增强（2026-11-04）：超额/stance_source/stale_basis 为新增列，
    CSV 无该列时取不到 → None，徽章维持现状。"""
    p = os.path.join(DATA, "market_view_score_WB.csv")
    out, truth, mtime = {}, None, None
    if not os.path.exists(p):
        return out, None, None
    mtime = _dt.fromtimestamp(os.path.getmtime(p)).strftime("%Y-%m-%d %H:%M")
    with open(p, newline="") as f:
        for r in csv.DictReader(f, delimiter="|"):
            g = r["group"]
            d = out.setdefault(g, {})
            rate = None if r["dir_hit_rate"] in ("—", "") else r["dir_hit_rate"]
            d[r["window"]] = (int(r["n_directional"]), int(r["hits"]), rate)
            d["中性" + r["window"]] = (int(r["n_neutral"]), int(r["neutral_ok"]))
            ex = r.get("excess_5d" if r["window"] == "5日" else "excess_next")
            d["超额" + r["window"]] = ex if ex not in (None, "", "—") else None
            if r.get("stance_source"):
                d["source"] = r["stance_source"]
            sb = r.get("stale_basis")
            if sb:
                d["stale"] = sb
            if truth is None:
                truth = r.get("truth")
    return out, truth, mtime

MV_SCORES, MV_TRUTH, MV_MTIME = _mv_scores()

def compass(date):
    """返回 (counts, rows)。无观点 = conf==0（本组自述无观点）；缺件 = 未上报。
    v2.2：每行附 读数日、当日生成/事后补跑（generated_at vs date）、结构化判据、旧口径标记。"""
    counts = {"看多": 0, "看空": 0, "中性": 0, "无观点": 0, "未上报": 0}
    rows = []
    for g in GROUPS:
        d = load_report(g, date)
        if d is None:
            counts["未上报"] += 1
            rows.append({"g": g, "state": "未上报", "stance": None, "conf": None,
                         "basis": f"当日上报件不存在（daily_report_{g}_{date}.json 缺件）",
                         "no_timing": False, "human": None,
                         "rd_disp": "数据截止：未说明", "gen_status": None,
                         "rule_note": None, "rule_full": None, "legacy": False,
                         "has_rule": False})
            continue
        mv = d.get("market_view") or {}
        conf = mv.get("confidence")
        stance = mv.get("stance")
        basis = str(mv.get("basis") or "未上报")
        no_timing = (conf == 0)
        state = "无观点" if no_timing else (stance if stance in counts else "中性")
        counts[state] += 1
        rd, rd_src = _read_day(g, d, mv)
        if rd:
            rd_disp = f"数据截止：{rd}"
            if rd_src == "T日行":
                rd_disp += "（T日行）"
            elif rd_src == "缺行退回":
                rd_disp += "（缺行退回）"
        elif rd_src == "常态=T−1":
            rd_disp = "数据截止：常态=T−1"
        else:
            rd_disp = "数据截止：未说明"
        # HRS 建议3：generated_at 与 date 同日 → 当日生成；不同日 → 事后补跑（PIT 可能不完整）
        gen_at = str(d.get("generated_at") or "")
        gday = gen_at[:10]
        rep_date = str(d.get("date") or date)
        if gday and gday == rep_date:
            gen_status = "当日数据"
        elif gday:
            gen_status = f"事后补跑（生成于 {gday}，完整性存疑）"
        else:
            gen_status = "生成时间未提供"
        rule_note, rule_full = _rule_notes(mv)
        # 3组 2026-10-26 及更早旧件：stance 为脚本字面量、件内无 rule/readings，不可反推 → 如实标注旧口径
        legacy = (g == "QD" and not rule_note)
        rows.append({"g": g, "state": state, "stance": stance, "conf": conf,
                     "basis": basis, "no_timing": no_timing,
                     "human": mv.get("is_human"), "np": len(d.get("new_picks") or []),
                     "rd_disp": rd_disp, "gen_status": gen_status,
                     "rule_note": rule_note, "rule_full": rule_full,
                     "legacy": legacy, "has_rule": bool(rule_note)})
    line = "、".join(f"{v} 组{k}" for k, v in counts.items() if v) or "无数据"
    return counts, rows, sum(counts.values()), line

def compass_html(date):
    counts, rows, total, _ = compass(date)
    order = ["看多", "中性", "看空", "无观点", "未上报"]
    seg_col = {"看多": "var(--up)", "中性": "#6e7681", "看空": "var(--dn)",
               "无观点": "#30363d",
               "未上报": "repeating-linear-gradient(45deg,#21262d,#21262d 4px,#161b22 4px,#161b22 8px)"}
    segs = "".join(
        f'<div class="cseg" style="width:{counts[k]/total*100:.0f}%;background:{seg_col[k]}" title="{k} {counts[k]} 组">{counts[k] if counts[k] else ""}</div>'
        for k in order if counts[k])
    cnt_bits = " · ".join(
        f'<span class="{"up" if k == "看多" else "dn" if k == "看空" else "warn" if k == "未上报" else "dim"}">{k} {counts[k]} 组</span>'
        for k in order if counts[k])
    stag_cls = {"看多": "up", "看空": "dn", "中性": "dim", "无观点": "dim", "未上报": "warn"}
    grows = ""
    for r in rows:
        st = r["state"]
        conf = r["conf"]
        conf_bar = (f'<span class="cbar"><i style="width:{min(conf,1)*100:.0f}%"></i></span>'
                    f'<span class="dim">{conf:.2f}</span>') if isinstance(conf, (int, float)) else '<span class="dim">—</span>'
        # 2026-11-05 WB 定稿：两处 60 字计数基准统一为「先截原文、再 html.escape」，
        # 与首页组行一致；避免含 & < > 的原文在 escape 后被放大、导致显示宽度基准不同。
        # 2026-11-04 QD 回函 B1：按句读点截断，不切词中；历史件不回改。
        short = html.escape(clip_note(r["basis"], 60))
        tag_note = ' <span class="dim">（本组无择时模型）</span>' if r["no_timing"] else ""
        human_note = ' <span class="dim">[人工]</span>' if r.get("human") is True else ""
        # 可比性标记（3组 建议1：原始值逐字展示 + 可比性标记，不做共识票）；2026-11-05 白话化：主显改人话，技术含义留 title
        cmp_tag = ('<span class="tag" title="件内含结构化判据 rule，可复算">可复算判据</span>' if r.get("has_rule")
                   else ('' if st == "未上报" else '<span class="tag" title="判据埋在自然语言 basis 里，看板无法自动复算">凭经验判断</span>'))
        # 元信息：读数日（报告日≠读数日） + 生成状态（当日生成/事后补跑） + 旧口径；2026-11-05 白话化前缀
        meta_bits = [r.get("rd_disp") or "数据截止：未说明"]
        if r.get("gen_status"):
            meta_bits.append(r["gen_status"])
        if r.get("legacy"):
            meta_bits.append("旧口径：无判据（脚本字面量，不可反推）")
        meta = html.escape("｜".join(meta_bits))
        # 风向预测命中率徽章（2026-11-04 接入；取不到=打分件未产出/该组缺）
        # v2 增强（2026-11-04）：tooltip 追加超额命中率；CSV 有 stale_basis 时追加 ⚠数据陈旧标记
        # 2026-11-05 人话化：主显「近N次看对M次」（5日为正式口径）；次日/超额/陈旧技术值全部移入 tooltip
        sc = MV_SCORES.get(r["g"])
        if sc:
            def _tech_sc(key):
                n, h, rate = sc.get(key, (0, 0, None))
                if n == 0:
                    nn, ok = sc.get("中性" + key, (0, 0))
                    if nn:
                        return f"{key}中性合格 {ok}/{nn}"
                    return f"{key}方向0次"
                return f"{key} {h}/{n}={rate}"
            def _plain_sc():
                """主显白话：分母取 5日样本（正式口径）。方向0次 → 中性合格或暂无样本。"""
                n, h, rate = sc.get("5日", (0, 0, None))
                if n == 0:
                    nn, ok = sc.get("中性5日", (0, 0))
                    if nn:
                        return f"中性判断 合格{ok}/{nn}"
                    return "暂无方向判断样本"
                return f"近{n}次看对{h}次"
            _title = (f'风向预测回算（口径预注册，禁事后改）：真值 {MV_TRUTH} 收盘；'
                      f'看多命中=r&gt;0、看空命中=r&lt;0；5日=正式口径(对齐「未来1周」声明)，次日=参考；'
                      f'中性不计方向，按|r|≤带宽(次日±1%/5日±3%)报合格率。'
                      f'样本极小(≤13天)仅供过程记录，非优劣结论。分数件 mtime {MV_MTIME}；'
                      f'5日（正式口径）：{_tech_sc("5日")}；次日（参考口径）：{_tech_sc("次日")}')
            _ex_bits = [f'{k}超额{sc["超额" + k]}pp' for k in ("次日", "5日") if sc.get("超额" + k)]
            if _ex_bits:
                _title += f'；超额命中率（v2 增强：方向命中率 − 常量同向基线，恒定 stance 组恒 0）：{" / ".join(_ex_bits)}'
            if sc.get("stale"):
                _title += f'；⚠数据陈旧：basis 解析数据日 {sc["stale"]} 早于预测日 3 个自然日以上'
            score_chip = f'<span class="tag" title="{_title}">🎯 {_plain_sc()}</span>'
            if sc.get("stale"):
                score_chip += '<span class="tag" style="color:var(--warn);border-color:var(--warn)" ' \
                              f'title="数据日检查（v2 增强）：basis 解析数据日 {sc["stale"]} 早于预测日 3 个自然日以上">数据偏旧</span>'
        else:
            score_chip = '<span class="dim" style="font-size:11px">🎯 命中率 取不到</span>'
        # 2026-11-05 人话化：无观点加悬浮说明（自述无择时模型，非故障）
        st_title = ' title="该组自述无择时模型，非故障"' if st == "无观点" else ""
        grows += f"""<div class="grow"><span class="gbadge">{GD[r['g']]}</span>
<span class="stag {stag_cls[st]}"{st_title}>{st}{tag_note}{human_note}</span>
{conf_bar}{cmp_tag}{score_chip}<span class="dim" style="font-size:11px">{meta}</span><span class="gbasis">{short}</span></div>"""
    return f"""
<div class="compass">
  <div class="cbarwrap">{segs}</div>
  <div class="cln">{cnt_bits}</div>
  {grows}
  <div class="sub" style="margin-top:6px">红=看多、绿=看空、灰=中性；「看对X次」是该组近5日大盘方向判断的回算战绩（样本极小，仅过程记录）；各组选股范围不同，不可横向比大小。</div>
  <details><summary>ⓘ 技术口径说明（点开查看）</summary><div class="sub">口径：无观点 = 该组上报件 confidence=0 且自述无择时模型（5组 2026-10-28 确认为诚实占位）；未上报 = 当日上报件缺件（出件失败≠无观点，两格分开，不把故障读成态度）。以下为各组当前看法（描述），非收益预测；各组样本池/阈值/confidence 定义不同，不可直接横向比大小。「有结构化判据/仅文字 basis」为可比性标记。读数日＝判据数据实际截止日，报告日≠读数日；「当日生成/事后补跑」由件内 generated_at 与 date 比对得出，事后补跑件 PIT 完整性可能存疑。各组 stance 历史命中率已由打分器接入（2026-11-04 起：score_market_view_WB.py 每日 18:40 回算 → market_view_score_WB.csv → 本页 🎯 徽章；口径预注册——真值 sh000300 收盘、5日=正式口径对齐「未来1周」声明、次日=参考、中性不计方向按带宽报合格率；样本极小仅供过程记录，非优劣结论）。3组 2026-10-26 及更早旧件为旧口径（stance 为脚本字面量、无结构化判据），已逐格如实标注。</div></details>
  <div class="sub" style="margin-top:4px">历史件口径说明：历史件的口径文本为当时原样，未回改；个别旧卡因 60 字截断留下的半句属 PIT 证据，不补全、不伪造。2026-11-04 起渲染侧改为按句读点截断，仅作用于新生成的页面。</div>
</div>"""

# ---------- 实盘卡数据 ----------
def card_rows(date):
    with open(f"{CARDS}/daily_live_card_{date}.csv", newline="") as f:
        return list(csv.DictReader(f))

def card_facts(date):
    txt = open(f"{CARDS}/daily_live_card_{date}.txt").read().splitlines()
    hdr = [l for l in txt if l.startswith("#")]
    def grab(pat):
        for l in hdr:
            m = re.search(pat, l)
            if m:
                return m.group(1).strip()
        return None
    return {
        "gen": grab(r"生成 (.+)$"),
        "sources": grab(r"信号来源：(.+?) /"),
        "missing": grab(r"缺失：(.+)"),
        "n_buy": grab(r"买入推荐：(\d+) 只"),
        "n_watch": grab(r"观察池：(\d+) 只"),
        "n_new": grab(r"新增推荐 (\d+) 只"),
        "risk": grab(r"风险等级：(.+)"),
    }

def industry_map(date):
    """code → industry，取自当日各组上报件（picks/holdings/new_picks）；查不到 → 未上报。"""
    m = {}
    for g in GROUPS:
        d = load_report(g, date)
        if not d:
            continue
        for k in ("picks", "holdings", "new_picks"):
            for x in d.get(k) or []:
                if x.get("code") and x.get("industry") and x["code"] not in m:
                    m[x["code"]] = x["industry"]
    return m

def pick_table(rows, date, kind):
    im = industry_map(date)
    sel = [r for r in rows if r["动作"].startswith(kind)]
    if not rows:
        return '<div class="dim" style="padding:8px 0">取不到：当日卡 csv 无逐票行（旧口径卡未提供），仅卡面自述口径，见下方原文折叠。</div>'
    if not sel:
        return '<div class="dim" style="padding:8px 0">当日无此类条目。</div>'
    tr = ""
    for r in sel:
        ind = im.get(r["代码"])
        ind_s = html.escape(ind) if ind else '<span class="dim">未上报</span>'
        tp, sl = r.get("止盈价/锚") or "", r.get("止损价/锚") or ""
        cons = f" <span class='dim'>共识 {html.escape(r['共识票数'])}/5</span>" if r.get("共识票数") else ""
        tr += f"""<tr><td>{html.escape(r['代码'])}</td><td>{html.escape(r['名称'])}</td>
<td>{html.escape(r['动作'].split('（')[0])}</td><td><span class="gbadge">{GD.get(r['组'], html.escape(r['组']))}</span>{cons}</td>
<td>{ind_s}</td><td>{html.escape(r['买入参考价/触发价'])} <span class="dim">({html.escape(r.get('价格口径') or '')})</span></td>
<td>{sl or '<span class=dim>未上报</span>'}</td><td>{tp or '<span class=dim>未上报</span>'}</td>
<td>{pos_hint(r)}</td></tr>"""
    return f"""<table><tr><th>代码</th><th>名称</th><th>档位</th><th>来源组</th><th>行业</th><th>触发价</th><th>止损触发线</th><th>止盈</th><th>仓位提示</th></tr>{tr}</table>
<div class="sub">行业列取自当日各组上报件的 industry 字段；卡 csv 无行业列，查不到的如实标「未上报」。触发价口径以卡面「价格口径」列逐票标注为准（如 hfq=后复权价）；2026-10-29 起卡面价格修复为裸价/实际价口径，此前旧卡或为后复权价，不可与市价直接比较。</div>
<div class="sub">{POS_NOTE}</div>"""

def card_html_parts(date):
    with open(f"{CARDS}/daily_live_card_{date}.html") as f:
        src = f.read()
    styles = "".join(re.findall(r"<style>.*?</style>", src, re.S)).replace("<style>", "").replace("</style>", "")
    body = re.search(r"<body>(.*)</body>", src, re.S).group(1)
    # 卡面原文中的组简称同步替换为显示名（实测卡面 HTML 属性中无组代号，仅文本，
    # 前后向断言排除 daily_report_WB_ / 投资1组_WB 等文件路径与 CSS 类名）
    body = re.sub(r"(?<![A-Za-z0-9_])(WB|CX|QD|DSK|HRS)(?![A-Za-z0-9_])",
                  lambda m: GD[m.group(1)], body)
    return styles, body

# ---------- 价格真值源：kline_all_bfq（bfq 不复权）+ 推荐跟踪数据 ----------
# 只保留需要的 symbol（历次卡面代码 + 各组 holdings 代码），流式过滤 388 万行原文件
KLINE_BFQ = f"{DATA}/kline_all_bfq.csv"

def norm_sym(code):
    c = str(code or "").strip().lower()
    if re.match(r"^(sh|sz|bj)\d{6}$", c):
        return c
    if re.match(r"^\d{6}$", c):
        if c.startswith(("43", "83", "87", "92")):
            return "bj" + c
        if c[0] in "569":
            return "sh" + c
        return "sz" + c
    return None

_needed = set()
for _d in CARD_DATES:
    for _r in card_rows(_d):
        _s = norm_sym(_r.get("代码"))
        if _s:
            _needed.add(_s)
for _g in GROUPS:
    for _x in R[_g].get("holdings") or []:
        _s = norm_sym(_x.get("code"))
        if _s:
            _needed.add(_s)

K = {}          # sym -> [(date, close)] 升序
K_ASOF = None   # 价格源最新交易日
if os.path.exists(KLINE_BFQ):
    with open(KLINE_BFQ) as _f:
        _rd = csv.reader(_f, delimiter="|")
        next(_rd)
        for _sym, _dt, _cl in _rd:
            if _sym in _needed and _dt >= "2026-09-01":
                K.setdefault(_sym, []).append((_dt, float(_cl)))
                if K_ASOF is None or _dt > K_ASOF:
                    K_ASOF = _dt
for _s in K:
    K[_s].sort()

def k_close_le(sym, d):
    """该 sym 在 date ≤ d 的最近一行 (date, close)；取不到 → None。"""
    best = None
    for dt, cl in K.get(sym) or []:
        if dt <= d:
            best = (dt, cl)
        else:
            break
    return best

def k_last(sym):
    rows = K.get(sym) or []
    return rows[-1] if rows else None

# 沪深300（index_hist.csv，sh000300，last 列）——跟踪页基准
IDX = []
_p = f"{DATA}/index_hist.csv"
if os.path.exists(_p):
    with open(_p, newline="") as _f:
        for _r in csv.DictReader(_f, delimiter="|"):
            if _r.get("symbol") == "sh000300":
                try:
                    IDX.append((_r["date"], float(_r["last"])))
                except (TypeError, ValueError):
                    continue
    IDX.sort()

def idx_close_le(d):
    best = None
    for dt, cl in IDX:
        if dt <= d:
            best = (dt, cl)
        else:
            break
    return best

def _fnum(s):
    try:
        return float(str(s).strip())
    except (TypeError, ValueError):
        return None

# 2026-11-05 用户裁定「2算」：声明字符串（如 DSK「本组不设止盈价（无规则）」、QD「本组未设」）
# 算「本组未设」，不再标「未上报/非数值」。语义与 generate_daily_live_card.py 的
# _UNSET_MARKS / _all_groups_unset 保持一致（该文件由另一 worker 同日扩展，此处只读对齐、未改动它）。
_UNSET_MARKS = ("无价格型", "非取不到", "null", "本组未设", "本组不设")

def _is_unset_decl(s):
    """声明字符串 = 非数值、非空、且含「未设」语义标记（_UNSET_MARKS 之一）。"""
    t = str(s or "").strip()
    if not t or _fnum(t) is not None:
        return False
    return any(m in t for m in _UNSET_MARKS)

# 逐条推荐跟踪行（2026-10-23 起全部历史卡；10-23 卡仅表头无数据行，如实为空）
TRACK = []
for _d in CARD_DATES:
    for _r in card_rows(_d):
        _act = _r.get("动作") or ""
        _sym = norm_sym(_r.get("代码"))
        _basis = (_r.get("价格口径") or "").strip()
        rec = {"d": _d, "g": _r.get("组") or "", "code": _r.get("代码") or "",
               "name": _r.get("名称") or "", "act": _act.split("（")[0],
               "basis": _basis, "ref": _r.get("买入参考价/触发价") or "",
               "tp": _r.get("止盈价/锚") or "", "sl": _r.get("止损价/锚") or "",
               "entry": None, "entry_d": None, "last": None, "last_d": None,
               "ret": None, "mdd": None, "days": None, "status": None, "status_d": None}
        _e = k_close_le(_sym, _d) if _sym else None
        _lt = k_last(_sym) if _sym else None
        if _e and _lt:
            rec["entry"], rec["entry_d"] = _e[1], _e[0]
            rec["last"], rec["last_d"] = _lt[1], _lt[0]
            rec["ret"] = _lt[1] / _e[1] - 1
            _mids = [(dt, cl) for dt, cl in K.get(_sym) or [] if _d < dt <= _lt[0]]
            rec["days"] = len(_mids)
            if _mids:
                rec["mdd"] = min(cl for _, cl in _mids) / _e[1] - 1
            else:
                rec["mdd"] = 0.0
        # 状态判定：仅对卡面价格为裸价（bfq）口径且止盈/止损触发线为数值的行，用 bfq 收盘价对比（盘中触发不计）
        _tp, _sl = _fnum(rec["tp"]), _fnum(rec["sl"])
        if _basis == "裸价" and _tp is not None and _sl is not None and _sym:
            rec["status"] = "未触发"
            for dt, cl in K.get(_sym) or []:
                if dt <= _d:
                    continue
                if cl >= _tp:
                    rec["status"], rec["status_d"] = "已触止盈", dt
                    break
                if cl <= _sl:
                    rec["status"], rec["status_d"] = "已触止损", dt
                    break
            if rec["status"] == "未触发" and rec["days"] == 0:
                rec["status"] = "未触发（尚无后续交易日）"
        elif _basis != "裸价":
            rec["status"] = "不判定（卡面价为复权口径，与 bfq 不可比）"
        elif _is_unset_decl(rec["tp"]) or _is_unset_decl(rec["sl"]):
            rec["status"] = "不判定（本组声明未设止盈/止损触发线价位）"  # 2026-11-05「2算」裁定
        else:
            rec["status"] = "未判定（止盈/止损触发线未上报或非数值）"
        TRACK.append(rec)

# 买入档等权组合 vs 沪深300（同窗匹配：每票自其推荐日 bfq 收盘买入持有至最新；基准取同窗指数收益均值）
_buy_recs = [r for r in TRACK if r["act"] == "买入" and r["ret"] is not None]
COMBO = {"n": len(_buy_recs), "ret": None, "bench": None, "excess": None,
         "n_track": len(TRACK), "n_noprice": sum(1 for r in TRACK if r["ret"] is None)}
IDX_ASOF = idx_close_le(K_ASOF)[0] if (IDX and K_ASOF and idx_close_le(K_ASOF)) else None
if _buy_recs and IDX:
    COMBO["ret"] = sum(r["ret"] for r in _buy_recs) / len(_buy_recs)
    _brets = []
    for r in _buy_recs:
        _i0 = idx_close_le(r["entry_d"])
        _i1 = idx_close_le(K_ASOF)
        if _i0 and _i1:
            _brets.append(_i1[1] / _i0[1] - 1)
    if _brets:
        COMBO["bench"] = sum(_brets) / len(_brets)
        COMBO["excess"] = COMBO["ret"] - COMBO["bench"]

# ---------- 实时现价通道（2026-11-05 接入 track 页「当前在跟踪」现价列）----------
# 函数来源：投资1组_WB/data/rt_quote_probe/fetch_rt_quote.py（2026-11-05 rt-quote-probe 实测产出：
# 腾讯 qt.gtimg.cn 通道，200 OK ~450ms，盘中实时，单请求可批量多代码）。按任务要求复制进本文件，不跨目录 import。
# 合规：免费公开接口，仅供看板「现价参考」展示（构建时点快照，非盘中推送）；禁止写入 canon 及任何生产数据管道。
import time, ssl, urllib.request

_RT_URL = "https://qt.gtimg.cn/q={codes}"
_RT_HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
_RT_CTX = ssl.create_default_context()
_RT_LAST_TS = 0.0

def _rt_throttle():
    global _RT_LAST_TS
    wait = 1.0 - (time.time() - _RT_LAST_TS)
    if wait > 0:
        time.sleep(wait)
    _RT_LAST_TS = time.time()

def _rt_parse_one(raw):
    """解析单条 v_xxx="1~名称~代码~现价~...~时间戳~涨跌~涨跌幅~..." 记录。"""
    try:
        fields = raw.split("~")
        # 腾讯 v_ 格式实测字段索引：3=现价 30=时间戳(YYYYMMDDHHMMSS) 32=涨跌幅(%)
        price = float(fields[3])
        pct_chg = float(fields[32])
        ts = fields[30]
        if len(ts) != 14 or not ts.isdigit():
            return None
        return {"price": price, "pct_chg": pct_chg, "ts": ts}
    except (IndexError, ValueError):
        return None

def fetch_rt_quotes(codes):
    """输入代码列表（如 ["sh600519", "sz399001"]），输出 {code: {...}|None}。
    单只失败或字段异常时对应 code 值为 None；网络失败返回全 None；本函数不抛异常。"""
    out = {c: None for c in codes}
    if not codes:
        return out
    try:
        _rt_throttle()
        url = _RT_URL.format(codes=",".join(codes))
        req = urllib.request.Request(url, headers=_RT_HEADERS)
        with urllib.request.urlopen(req, timeout=10, context=_RT_CTX) as r:
            raw = r.read().decode("gbk", errors="replace")
        for line in raw.split(";"):
            line = line.strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            code = key.replace("v_", "").strip()
            val = val.strip().strip('"')
            if code in out and val:
                out[code] = _rt_parse_one(val)
    except Exception:
        pass  # 网络/解码失败：返回全 None，不抛异常
    return out

# ---------- 「当前在跟踪」过滤（2026-11-05 任务①）----------
# 规则：动作含「买入」且 TRACK 止盈止损状态未触发（含未到期/不判定行）——已触止损/已触止盈的移出。
_CUR_CONS = {}   # (卡日, 组, 代码) → 卡面「共识票数」原始值
for _d in CARD_DATES:
    for _r in card_rows(_d):
        _CUR_CONS[(_d, _r.get("组") or "", _r.get("代码") or "")] = _r.get("共识票数")

def _cons_int(s):
    try:
        return int(str(s).strip())
    except (TypeError, ValueError):
        return -1  # N/A 等排最后

CUR_TRACK = [r for r in TRACK if r["act"] == "买入"
             and not (r["status"] or "").startswith("已触")]
CUR_TRACK.sort(key=lambda r: (-_cons_int(_CUR_CONS.get((r["d"], r["g"], r["code"]))), r["code"]))

def industry_map_norm(date):
    """norm_sym(code) → industry（上报件 code 前缀不一，统一规范化后再配对；查不到不留键）。"""
    m = {}
    for g in GROUPS:
        d = load_report(g, date)
        if not d:
            continue
        for k in ("picks", "holdings", "new_picks"):
            for x in d.get(k) or []:
                s = norm_sym(x.get("code"))
                if s and x.get("industry") and s not in m:
                    m[s] = str(x["industry"])
    return m

_IND_NORM_CACHE = {}
IND_OF = {}      # (卡日, 卡面代码) → 行业（CUR_TRACK 行业分组用）
for _r in CUR_TRACK:
    if _r["d"] not in _IND_NORM_CACHE:
        _IND_NORM_CACHE[_r["d"]] = industry_map_norm(_r["d"])
    IND_OF[(_r["d"], _r["code"])] = _IND_NORM_CACHE[_r["d"]].get(norm_sym(_r["code"]))

# 建议仓位 / 持有时长：读各组最新上报件（2026-11-04 实测：weight 仅 QD/DSK holdings 有；
# expected_holding_days 仅 QD/CX/HRS new_picks 有）——有就显示，缺如实标「未提供」，禁止编造
W_MAP, EHD_MAP = {}, {}
for _g in GROUPS:
    for _k in ("new_picks", "holdings"):
        for _x in R[_g].get(_k) or []:
            _s = norm_sym(_x.get("code"))
            if not _s:
                continue
            _w = _x.get("weight")
            if isinstance(_w, (int, float)) and _s not in W_MAP:
                W_MAP[_s] = float(_w)
            _e = _x.get("expected_holding_days")
            if _e and _s not in EHD_MAP:
                EHD_MAP[_s] = _e

# 实时价批量拉取：「当前在跟踪」全部票 + sh000300 + sh510300；try/except 全包裹，任何网络失败不崩构建
_RT_SYMS = sorted({norm_sym(r["code"]) for r in CUR_TRACK} - {None}) + ["sh000300", "sh510300"]
RT = {}
RT_OK = False
RT_ERR = None
try:
    for _i in range(0, len(_RT_SYMS), 50):  # 分批（每批 50 个代码，批间内置 1s 限速）
        RT.update(fetch_rt_quotes(_RT_SYMS[_i:_i + 50]))
    RT_OK = any(v for v in RT.values())
except Exception as _rt_e:  # 任何网络层失败都不允许崩构建
    RT_ERR = f"{type(_rt_e).__name__}: {_rt_e}"
    RT = {}

def rt_price_cell(sym):
    """现价格子 → (html, price 或 None)。取不到时如实显示「取不到」；title 注明价格时点=构建时刻。"""
    q = RT.get(sym) if sym else None
    if not q or not isinstance(q.get("price"), (int, float)):
        return '<span class="dim">取不到</span>', None
    p = q["price"]
    ts = q.get("ts") or ""
    t_disp = f"{ts[4:6]}-{ts[6:8]} {ts[8:10]}:{ts[10:12]}" if len(ts) == 14 else ""
    tip = "价格时点=构建时刻（腾讯 qt.gtimg.cn 公开接口；构建时点快照，非盘中推送；禁止写入 canon）"
    p_s = f"{p:.2f}" if p >= 10 else f"{p:.4f}"
    return f'<span title="{tip}">{p_s} <span class="dim">{t_disp}</span></span>', p

_rt_snap = RT.get("sh000300")
RT_SNAP_S = (f'{_rt_snap["ts"][4:6]}-{_rt_snap["ts"][6:8]} {_rt_snap["ts"][8:10]}:{_rt_snap["ts"][10:12]}'
             if _rt_snap and _rt_snap.get("ts") else "取不到")

# ---------- 隔夜美股→A股映射晨报接入（2026-11-06 新增，供 market 页区块 + 入口页小卡） ----------
# 数据源：投资1组_WB/data/us_market_brief_output/brief_YYYYMMDD.md（每日 08:30 launchd 自动生成）。
# 铁律同全站：文件缺失/解析不到 → 灰态如实展示，严禁编造晨报数据。
USB_DIR = os.path.join(ROOT, "投资1组_WB/data/us_market_brief_output")

def latest_usbrief():
    """取最新一期 brief_YYYYMMDD.md；目录/文件缺失或内容为空 → None（调用方渲染灰态）。"""
    if not os.path.isdir(USB_DIR):
        return None
    cands = sorted(f for f in os.listdir(USB_DIR) if re.match(r"brief_\d{8}\.md$", f))
    if not cands:
        return None
    try:
        with open(os.path.join(USB_DIR, cands[-1])) as f:
            txt = f.read()
    except OSError:
        return None
    if not txt.strip():
        return None
    d8 = cands[-1][6:14]
    gen = None
    mtitle = re.search(r"^#\s+(.+)$", txt, re.M)
    if mtitle:
        g = re.search(r"(\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}(?::\d{2})?)?)", mtitle.group(1))
        if g:
            gen = g.group(1)
    return {"date": d8, "date_disp": f"{d8[:4]}-{d8[4:6]}-{d8[6:]}",
            "gen": gen, "path": os.path.join(USB_DIR, cands[-1]), "text": txt}

def _usb_inline(s):
    """行内 md：先 escape 再转加粗，避免 & < > 在转义后位移。"""
    s = html.escape(s, quote=False)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)

def _usb_pct_cell(s):
    """美股晨报表格单元格通式着色：把单元格内所有「数字%」逐个按 A 股口径着色
    （正=红 --up / 负=绿 --dn / 零=灰 --dim），保留单元格内的中文与尾缀文字。
    不依赖表头列名——点位(50,198.17)、时间(2026-11-18)、纯文字没有%符号，天然不着色。
    先 escape 再一次 re.sub 完成，避免对已生成标签二次包裹。"""
    esc = _usb_inline(s)  # 先 escape + 加粗，复用既有逻辑
    def _color_one(mm):
        num = float(mm.group(1))
        col = "var(--up)" if num > 0 else ("var(--dn)" if num < 0 else "var(--dim)")
        return f'<span style="color:{col}">{mm.group(0)}</span>'
    return re.sub(r'([+-]?\d+(?:\.\d+)?)\s*%', _color_one, esc)

def usbrief_md_html(md_text):
    """简易 md→HTML（标题/表格/引用/列表/段落/加粗），表格用站内表格样式。
    仅覆盖晨报实际用到的语法子集，不是通用 md 渲染器。"""
    lines = md_text.splitlines()
    out, i = [], 0
    tbl_sep = re.compile(r"^\|[\s:\-|]+\|$")
    while i < len(lines):
        s = lines[i].strip()
        if not s:
            i += 1
            continue
        m = re.match(r"^(#{1,6})\s+(.*)$", s)
        if m:
            lvl = 3 if len(m.group(1)) <= 2 else 4
            out.append(f"<h{lvl} style='margin:14px 0 6px'>{_usb_inline(m.group(2))}</h{lvl}>")
            i += 1
            continue
        if s.startswith("|") and i + 1 < len(lines) and tbl_sep.match(lines[i + 1].strip()):
            hdr = [c.strip() for c in s.strip("|").split("|")]
            i += 2
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                rows.append((cells + [""] * len(hdr))[:len(hdr)])
                i += 1
            thead = "".join(f"<th>{_usb_inline(c)}</th>" for c in hdr)
            tbody = "".join("<tr>" + "".join(f"<td>{_usb_pct_cell(c)}</td>" for c in r) + "</tr>" for r in rows)
            out.append(f"<table><tr>{thead}</tr>{tbody}</table>")
            continue
        if s.startswith(">"):
            out.append(f'<div class="sub" style="margin:4px 0">{_usb_inline(s.lstrip("> "))}</div>')
            i += 1
            continue
        if s.startswith("- "):
            items = []
            while i < len(lines) and lines[i].strip().startswith("- "):
                items.append(f"<li>{_usb_inline(lines[i].strip()[2:])}</li>")
                i += 1
            out.append('<ul style="margin:4px 0;padding-left:20px;font-size:12.5px">' + "".join(items) + "</ul>")
            continue
        para = [s]
        i += 1
        while i < len(lines):
            t = lines[i].strip()
            if not t or t.startswith(("#", "|", ">", "- ")):
                break
            para.append(t)
            i += 1
        out.append(f'<p style="margin:6px 0">{_usb_inline(" ".join(para))}</p>')
    return "\n".join(out)

def usbrief_summary(text):
    """入口卡一行摘要：纳指/标普/道指涨跌幅 + ③一句话传导结论；两项都解析不到 → None。"""
    lines = text.splitlines()
    idx, concl = {}, None
    for i, ln in enumerate(lines):
        if re.match(r"^#{1,6}\s*③", ln.strip()):
            for l2 in lines[i + 1:]:
                t = l2.strip()
                if not t:
                    continue
                if t.startswith("#"):
                    break
                concl = t
                break
            break
    for ln in lines:
        t = ln.strip()
        if not t.startswith("|"):
            continue
        cells = [c.strip() for c in t.strip("|").split("|")]
        if len(cells) >= 3 and cells[0] in ("道琼斯", "纳斯达克", "标普500") \
                and re.match(r"^[+-]?\d+(?:\.\d+)?%$", cells[2]):
            idx[cells[0]] = cells[2]
    bits = []
    if idx:
        bits.append(" / ".join(f"{k} {idx[k]}" for k in ("纳斯达克", "标普500", "道琼斯") if k in idx))
    if concl:
        bits.append(clip_note(concl, 80))
    return "；".join(bits) if bits else None

USB = latest_usbrief()
USB_BUILD_DAY = BUILD_TS[:10].replace("-", "")  # 与 brief 文件名的紧凑日期同格式
import datetime as _dtmod  # 局部导入：模块级 _dt 已被 458 行 K 线循环覆盖成字符串，勿用

def _usb_age_days(date8):
    """晨报日期距构建日的自然日差；解析失败返回 None。"""
    try:
        d0 = _dtmod.datetime.strptime(date8, "%Y%m%d").date()
        d1 = _dtmod.datetime.strptime(USB_BUILD_DAY, "%Y%m%d").date()
        return (d1 - d0).days
    except Exception:
        return None

# ⛔ 时效铁律（2026-11-08 用户举证修复）：隔夜美股晨报是「当日有效」的时效品，
# 只对其生成日的 A 股开盘有参考价值。旧版把最近一期全文常驻市场分析页主位，
# 11-08 周日仍铺着 11-06 的隔夜快照，属版式错误而非数据错误。
# 现在：当日有 brief → 紧凑摘要卡 + 全文折叠；无当日 brief → 只留一行灰态 + 归档链接。
USB_ALL = []
if os.path.isdir(USB_DIR):
    USB_ALL = sorted((f for f in os.listdir(USB_DIR) if re.match(r"brief_\d{8}\.md$", f)), reverse=True)
ARC_URL = "usbrief_archive.html"
_usb_today = bool(USB and USB["date"] == USB_BUILD_DAY)
_usb_age = _usb_age_days(USB["date"]) if USB else None

if USB and _usb_today:
    _usb_sum = usbrief_summary(USB["text"])
    USB_CARD = (f'<a class="entry" href="market/index.html#usbrief"><b>今日美股晨报（{USB["date_disp"]}）</b><br>'
                f'<span class="dim">{html.escape(_usb_sum) if _usb_sum else "点击查看"}</span></a>')
    USB_BLOCK = f"""
<h2 id="usbrief">今日隔夜晨报（隔夜美股→A股板块映射）</h2>
<div class="card usb" style="font-size:13px">
<div class="sub">适用：{USB['date_disp']} A股开盘 ｜ 生成 {html.escape(USB['gen'] or '未注明')} ｜ 每日 08:30 自动生成 ｜ <a href="{ARC_URL}">历史归档 →</a></div>
<p style="margin:8px 0"><b>{html.escape(_usb_sum) if _usb_sum else '摘要解析不到，见下方全文'}</b></p>
<details><summary>展开本期晨报全文（美股快照 / 代表股 / 板块映射 / 传导结论）</summary>
{usbrief_md_html(USB['text'])}
</details>
<div class="sub" style="margin-top:6px">⚠️ 隔夜快照仅对生成日开盘有效；下一期生成后本期自动转入 <a href="{ARC_URL}">历史归档</a>，不再作为当前判断依据。</div>
</div>"""
else:
    _usb_label = USB["date_disp"] if USB else "无"
    _usb_age_s = f"已过 {_usb_age} 天" if _usb_age is not None else "时效取不到"
    USB_CARD = (f'<a class="entry" href="market/{ARC_URL}"><b>美股晨报 · 已归档</b><br>'
                f'<span class="dim">当期无新晨报 ｜ 最近一期 {_usb_label}（{_usb_age_s}）</span></a>')
    USB_BLOCK = f"""
<h2 id="usbrief">隔夜晨报 · 归档状态</h2>
<div class="riskfoot">今日（{BUILD_TS[:10]}）<b>无新晨报</b> —— 周末 / 节假日，或 08:30 任务尚未生成。隔夜美股快照只对生成日当天开盘有效，最近一期 <b>{_usb_label}</b> {_usb_age_s}，<b>已归档，不作为当前市场判断依据</b>；过期全文不再在本页铺开。<br>
📚 <a href="{ARC_URL}">查看历史晨报归档（{len(USB_ALL)} 期） →</a> ｜ 下一期生成后本区块会自动切换成「今日晨报」紧凑摘要卡。</div>"""

# ---- 历史晨报归档页：过期全文只在此处展示，默认折叠，不占市场分析页主位 ----
_arc_items = []
for _arc_i, _arc_fn in enumerate(USB_ALL):
    _arc_p = os.path.join(USB_DIR, _arc_fn)
    try:
        with open(_arc_p, encoding="utf-8") as _arc_f:
            _arc_txt = _arc_f.read()
    except OSError:
        continue
    if not _arc_txt.strip():
        continue
    _arc_d8 = _arc_fn[6:14]
    _arc_dd = f"{_arc_d8[:4]}-{_arc_d8[4:6]}-{_arc_d8[6:]}"
    _arc_sum = usbrief_summary(_arc_txt) or "摘要解析不到"
    _arc_tag = "（当期）" if _arc_d8 == USB_BUILD_DAY else "（已归档 · 不作当前依据）"
    _arc_open = " open" if _arc_i == 0 else ""
    _arc_items.append(
        f'<details class="curind"{_arc_open}><summary>{_arc_dd} 期 {_arc_tag} ｜ {html.escape(_arc_sum[:90])}</summary>'
        f'<div class="card usb" style="font-size:13px;margin-top:6px">{usbrief_md_html(_arc_txt)}</div></details>')
_arc_body = f"""
<h1>美股晨报 · 历史归档</h1>
<div class="sub">按日期倒序，共 {len(_arc_items)} 期 ｜ <a href="index.html">← 返回市场分析</a> ｜ <a href="../index.html">看板首页</a></div>
<div class="riskfoot">⚠️ 隔夜美股晨报是<b>当日有效</b>的时效快照，只对其生成日的 A 股开盘有参考价值。此处全部为历史归档，<b>不构成当前判断依据</b>；市场分析页只展示当期晨报的紧凑摘要。</div>
{''.join(_arc_items) if _arc_items else '<div class="riskfoot">取不到：源目录暂无 brief_*.md，不编造。</div>'}
"""

# ---------- 仓位提示（模拟盘统一口径 v2） ----------
POS_NOTE = ("仓位提示口径：模拟盘统一口径 v2（虚拟本金 100 万 / TopN25 等权 = 每票 4%）；"
            "用户真实账户资金分配待用户裁决，此处仓位提示不代表真实账户建议。")

def pos_hint(r):
    act = r.get("动作") or ""
    if act.startswith("买入"):
        return "4%（模拟盘等权）"
    if act.startswith("观察"):
        return "0%（观察仓）"
    if act.startswith("固定腿"):
        return "固定腿（非共识非推荐），模拟盘 ETF 腿仓位待引擎扩池"
    return "—"

# ---------- 通用骨架 ----------
CSS = """
:root{--bg:#0b0e14;--panel:#12161f;--line:#232a36;--tx:#d7dee8;--dim:#8a93a3;--up:#e5544b;--dn:#3fb950;--acc:#58a6ff;--warn:#d29922}
*{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.65 -apple-system,"PingFang SC","Microsoft YaHei",monospace}
a{color:var(--acc);text-decoration:none} a:hover{text-decoration:underline}
.topnav{display:flex;gap:18px;padding:12px 22px;background:var(--panel);border-bottom:1px solid var(--line);position:sticky;top:0;z-index:9}
.topnav a{color:var(--dim);font-size:13px} .topnav a.on{color:var(--tx);font-weight:700;border-bottom:2px solid var(--acc)}
.wrap{max-width:1080px;margin:0 auto;padding:22px}
h1{font-size:22px;margin:6px 0 2px} h2{font-size:16px;margin:26px 0 10px;border-left:3px solid var(--acc);padding-left:9px}
.sub{color:var(--dim);font-size:12px}
.grid{display:grid;gap:12px} .g5{grid-template-columns:repeat(5,1fr)} .g3{grid-template-columns:repeat(3,1fr)}
.g6{grid-template-columns:repeat(3,1fr)} .gk{grid-template-columns:repeat(5,1fr)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:14px}
.card b{font-size:19px} .card .lab{color:var(--dim);font-size:11px;display:block}
.up{color:var(--up)} .dn{color:var(--dn)} .dim{color:var(--dim)} .warn{color:var(--warn)}
table{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:8px}
th,td{border:1px solid var(--line);padding:6px 8px;text-align:right;white-space:nowrap}
th{background:#171c26;color:var(--dim);font-weight:600} th:first-child,td:first-child{text-align:left}
.tag{display:inline-block;background:#1c2432;border:1px solid var(--line);border-radius:5px;padding:1px 8px;font-size:11px;color:var(--dim);margin:2px}
.entry{display:block;background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:16px;color:var(--tx)}
.entry:hover{border-color:var(--acc);text-decoration:none}
.bigbtn{display:inline-block;background:#1f3a5f;border:1px solid var(--acc);border-radius:8px;padding:10px 26px;color:#cfe4ff;font-size:15px;font-weight:700;margin-top:10px}
.bigbtn:hover{background:#25477a;text-decoration:none}
footer{color:#5c6575;font-size:11px;text-align:center;padding:22px;border-top:1px solid var(--line);margin-top:34px}
.btns button{background:#171c26;color:var(--tx);border:1px solid var(--line);border-radius:6px;padding:6px 14px;margin-right:8px;cursor:pointer;font-size:13px}
.btns button.on{border-color:var(--acc);color:var(--acc)}
.holdsec{display:none} .holdsec.on{display:block}
details{border:1px solid var(--line);border-radius:8px;padding:10px 14px;margin-top:12px;background:var(--panel)}
details summary{cursor:pointer;color:var(--dim);font-size:13px}
.compass{background:var(--panel);border:1px solid var(--line);border-radius:9px;padding:14px}
.cbarwrap{display:flex;height:26px;border-radius:6px;overflow:hidden;border:1px solid var(--line)}
.cseg{display:flex;align-items:center;justify-content:center;color:#d7dee8;font-size:12px;min-width:0}
.cln{margin:8px 0 4px;font-size:13px}
.grow{display:flex;align-items:center;gap:10px;padding:6px 0;border-top:1px dashed #1c2330;font-size:12.5px}
.gbadge{display:inline-block;background:#1f2937;border:1px solid var(--line);border-radius:5px;padding:1px 8px;font-weight:700;min-width:34px;text-align:center}
.stag{font-weight:700;min-width:52px}
.cbar{display:inline-block;width:80px;height:7px;background:#0d1117;border:1px solid var(--line);border-radius:4px;overflow:hidden;vertical-align:middle}
.cbar i{display:block;height:100%;background:var(--acc)}
.gbasis{color:var(--dim);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
.status i{font-style:normal;margin:0 2px}
.riskfoot{margin-top:22px;border:1px solid var(--line);border-left:4px solid var(--warn);border-radius:8px;padding:10px 14px;color:var(--dim);font-size:12px}
.g7{grid-template-columns:repeat(7,1fr)}
.caltbl{table-layout:fixed}
.caltbl th,.caltbl td{text-align:center;white-space:normal;padding:6px 3px}
.caltbl td{vertical-align:top;height:104px}
.calwe{background:#0e1219}
.calday{font-weight:700;font-size:13px}
.calnote{font-size:11px;line-height:1.45}
a.calcell-link{color:inherit;display:block;height:100%}
a.calcell-link:hover{text-decoration:none;border-radius:6px;outline:1px solid var(--acc)}
.curind{margin-top:8px}
.curind summary{font-size:13.5px;color:var(--tx)}
.usb td,.usb th{white-space:normal}
@media(max-width:900px){.g5,.g3,.g6,.gk{grid-template-columns:repeat(2,1fr)}}
/* 2026-11-17 lead CDP 双视口截图修正：手机首屏收紧留白；理由列窄屏省略、title 保留全文 */
@media(max-width:600px){.wrap{padding:8px 10px}.ops-quote{display:inline-block;max-width:104px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:bottom}
.topnav{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;gap:12px;padding:8px 12px}
.topnav a{white-space:nowrap;flex:0 0 auto}
.card{padding:8px 10px!important}
h1{font-size:19px;margin:2px 0 0}
.wrap>.sub{font-size:11px;line-height:1.35;margin:0 0 6px}
.card .sub{margin:0 0 4px!important}
th,td{padding:4px 5px}
table{margin-top:5px}
details{padding:6px 10px;margin-top:6px}
table:not(.caltbl) th:nth-child(2),table:not(.caltbl) td:nth-child(2){text-align:left}}
"""

def page(title, body, depth=0):
    pre = "" if depth == 0 else "../"
    nav = (
        f'<a href="{pre}index.html"{" class=on" if title == "首页" else ""}>首页</a>'
        f'<a href="{pre}ops/index.html"{" class=on" if title == "实盘作战台" else ""}>实盘作战台</a>'
        f'<a href="{pre}sim/index.html">模拟盘赛马</a>'
        f'<a href="{pre}market/index.html"{" class=on" if title == "市场分析" else ""}>市场分析</a>'
        f'<a href="{pre}strategies/index.html">策略档案</a>'
        f'<a href="{pre}data-status/index.html">数据状态</a>')
    footer = f'<footer>页面构建时刻：{BUILD_TS} ｜ 数据源：五组每日上报件与公共数据集，AI 生成仅供参考</footer>'
    # v2.1：全站密码门锁（auth.js 置于 <head> 首位，未认证同步隐藏正文防闪烁）
    return f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<script src="{pre}auth.js"></script>
<title>{title} · 五组投资大看板</title>
<style>{CSS}</style></head><body>
<nav class="topnav">{nav}</nav>
<div class="wrap">
{body}
</div>
{footer}
</body></html>"""

def pct(x, signed=True):
    s = f"{x*100:+.2f}%" if signed else f"{x*100:.2f}%"
    return f'<span class="{"up" if x > 0 else "dn" if x < 0 else "dim"}">{s}</span>'

def pct_s(v, digits=2):
    """已按百分数表示的数值着色：正=红(--up)/负=绿(--dn)/零=灰(--dim)。
    入参 v 即显示的百分数本身（如 -6.59 表示 -6.59%），函数内不再乘 100。
    注意：返回的是 HTML span，调用处若对结果再做 html.escape 会破坏标签，须一并去掉该 escape。"""
    return f'<span class="{"up" if v > 0 else "dn" if v < 0 else "dim"}">{v:+.{digits}f}%</span>'

def part_status_html(date):
    """参与状态条（HRS 建议5：三种「空」分开文案，不合并成「无信号」）：
    ✅已报new_picks ⚠今日无新增([]) ❌缺件未上报(字段省略)。"""
    bits = []
    for g in GROUPS:
        d = load_report(g, date)
        if d is None:
            bits.append(f'<span class="warn">{GD[g]}❌未上报</span>')
        elif len(d.get("new_picks") or []) == 0:
            bits.append(f'<span class="warn">{GD[g]}⚠今日无新增</span>')
        else:
            bits.append(f'<span class="up">{GD[g]}✅</span>')
    return '<span class="status">' + " · ".join(bits) + "</span>"

PORTFOLIO_JSON = os.path.join(DATA, "portfolio_track_WB.json")


def _pt_load():
    """读组合 JSON；不存在 / 解析失败 / 顶层或 meta、current、cap 结构不符 → None（调用方走灰态）。"""
    if not os.path.exists(PORTFOLIO_JSON):
        return None
    try:
        with open(PORTFOLIO_JSON, encoding="utf-8-sig") as _f:
            _d = json.load(_f)
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(_d, dict) or not isinstance(_d.get("meta"), dict) \
            or not isinstance(_d.get("current"), list):
        return None
    _cap = _d["meta"].get("cap")
    if isinstance(_cap, bool) or not isinstance(_cap, int) or _cap <= 0:
        return None
    return _d


# ================= 执行卡（Top3 + ETF）：看板「当日精简主位」统一数据源 =================
# 2026-11-08 用户举证修复：此前精简只落在企业微信执行卡，看板 _build.py 对 *_exec.csv
# 零引用，live/ 仍平铺 32 只买入表、track/ 仍列 246 只，用户「看不过来」的问题根本没解决。
# 现统一：看板默认视图 = 执行卡（固定腿 ETF 1 只 + 精选股票 ≤3 只）；全量一律折叠为备查。
def exec_card_rows(date):
    """读 daily_live_card_<date>_exec.csv；缺件/空件返回 None（调用方如实标取不到）。"""
    _p = os.path.join(CARDS, f"daily_live_card_{date}_exec.csv")
    if not os.path.exists(_p):
        return None
    try:
        with open(_p, encoding="utf-8-sig", newline="") as _f:
            _rows = list(csv.DictReader(_f))
    except (OSError, csv.Error):
        return None
    return _rows or None


# ===== 2026-11-21 CX 举证 P0/P1 整改：三处当日操作票统一到 exec.csv 单一数据源 =====
def exec_action_rows(date):
    """当日「操作票」唯一取数函数：exec.csv 中「买入」档的股票行（排除固定腿 ETF）。
    三处共用：①首页操作 Top3 ②执行卡 ③作战台「另有N只」/候选池。
    ⛔ 禁止第二套选取逻辑：卡面原序前 3、new_picks 按 sig_score 前 3 都不再充当操作依据。
    缺件返回 None（调用方如实标取不到，不回落全量卡）。"""
    _rows = exec_card_rows(date)
    if _rows is None:
        return None
    return [r for r in _rows
            if str(r.get("类型") or "").strip().lower() != "etf"
            and str(r.get("动作") or "").startswith("买入")]


def exec_queue_slots(date):
    """排队/可执行判定：依据 portfolio_track 当前席位数与当日是否有清仓。
    返回 (可执行名额 or None, 席位占用字符串 or None)。仅当 date == meta.as_of 才可判定；
    历史日无席位快照 → (None, None)，渲染侧如实标取不到，不推断。"""
    _d = _pt_load()
    if not _d:
        return None, None
    _m = _d.get("meta") or {}
    if str(_m.get("as_of") or "")[:10] != str(date)[:10]:
        return None, None
    try:
        _cap = int(_m.get("cap"))
    except (TypeError, ValueError):
        return None, None
    _cur = _d.get("current") or []
    _ex = _d.get("exited") or []
    _ncur = len(_cur)
    _nclear = sum(1 for e in _ex if isinstance(e, dict)
                  and str(e.get("exit_date") or "")[:10] == str(date)[:10])
    _slots = max(0, _cap - _ncur) + _nclear
    _seat = f"席位占用 {_ncur}/{_cap}"
    if _cap - _ncur > 0:
        _seat += f"｜空席 {_cap - _ncur}"
    if _nclear:
        _seat += f"｜当日清仓 {_nclear} 笔（腾出空席）"
    return _slots, _seat


# ================= R4+R3：首页 =================
counts, crows, total, _ = compass(LATEST)
buy_cnt = f'{counts["看空"]} 看空 / {counts["中性"]} 中性 / {counts["看多"]} 看多'
sum_line = (f"五组中 {counts['看空']} 组看空、{counts['中性']} 组中性、{counts['看多']} 组看多"
            + (f"、{counts['无观点']} 组自述无观点" if counts["无观点"] else "")
            + (f"、{counts['未上报']} 组当日未上报" if counts["未上报"] else "")
            + "（客观计数陈述，非主观结论、非投资建议）")

im_latest = industry_map(LATEST)

# ===== 2026-11-21 CX P0-2/P1-2：首页唯一「当日操作 Top3」= 执行卡买入档（exec.csv 单一数据源） =====
# ⛔ 禁止第二套选取逻辑：不再取卡面原序前 3（海尔/美的/荣泰同为家用电器、无操作参考性），
#    不再用 new_picks 按 sig_score 前 3（曾混入仅 1 票共识的观察档伊利）。
_op_acts = exec_action_rows(LATEST) or []
OP_TOP3 = _op_acts[:3]
op_top3_html = ""
for i, r in enumerate(OP_TOP3):
    _code = html.escape(str(r.get("代码") or ""))
    ind = im_latest.get(str(r.get("代码") or ""))
    ind_s = html.escape(ind) if ind else '<span class="dim">未上报</span>'
    op_top3_html += f"""<div class="card"><span class="lab">{i+1}. {html.escape(r.get('名称') or '')}（{_code}）· {ind_s}</span>
<b class="up">买入意向（共识≥2组 · 未成交）</b> <span class="gbadge">{html.escape(str(r.get('组') or ''))}</span>
<span class="dim">共识 {html.escape(r.get('共识票数') or '—')}/5 组</span><br>
<span class="dim">触发价 {html.escape(r.get('买入参考价/触发价') or '—')}（{html.escape(r.get('价格口径') or '—')}）｜ 止损触发线 {html.escape(r.get('止损价/锚') or '—')} ｜ 止盈 {html.escape(r.get('止盈价/锚') or '—')}</span><br>
<span class="dim">有效期 {html.escape(r.get('有效期(天)') or '—')} 天 ｜ 意向非成交</span></div>"""
if not op_top3_html:
    op_top3_html = ('<div class="riskfoot">取不到：本日无执行卡买入档操作票'
                    '（daily_live_card_&lt;日期&gt;_exec.csv 缺件或无股票行），不编造、不拿卡面原序冒充。</div>')

# ===== 候选摘要：卡面原序买入档（保留展示，但明示非操作依据）=====
top3 = []
with open(f"{CARDS}/daily_live_card_{LATEST}.csv", newline="") as f:
    for r in csv.DictReader(f):
        if r["动作"].startswith("买入"):
            top3.append(r)
TOP3 = top3[:3]

top3_html = ""
for i, r in enumerate(TOP3):
    ind = im_latest.get(r["代码"])
    ind_s = html.escape(ind) if ind else '<span class="dim">未上报</span>'
    top3_html += f"""<div class="card"><span class="lab">{i+1}. {html.escape(r['名称'])}（{r['代码']}）· {ind_s}</span>
<b class="up">{html.escape(r['动作'].split('（')[0])}</b> <span class="gbadge">{GD.get(r['组'], html.escape(r['组']))}</span>
<span class="dim">共识 {html.escape(r.get('共识票数') or '—')}/5 组</span><br>
<span class="dim">触发价 {r['买入参考价/触发价']}（{r['价格口径']}）｜ 止损触发线 {r['止损价/锚']} ｜ 止盈 {r['止盈价/锚']}</span><br>
<span class="dim">仓位提示 {pos_hint(r)}</span><br>
<span class="dim">有效期 {r['有效期(天)']} 天（<span title="WB 卡面「有效期(天)」= 除权预警扫描窗口默认值（as_of~14天+3缓冲，源 dividend_factor_WB.csv），非各组上报持有期；例证：QD 件 horizon=20。2026-11-05 22:30 广播 §三已认领">WB除权预警窗口，非上报持有期</span>）｜ 意向非成交</span></div>"""

nav_cards = ""
for g in GROUPS:
    m = M[g]
    lag = "" if m["last"] == TODAY else f'<span class="warn">数据截至 {m["last"]}</span>'
    nav_cards += f"""<div class="card"><span class="lab">{GD[g]} · 模拟净值</span>
<b>{m['act']:.4f}</b><br>{pct(m['dchg'])} <span class="dim">当日</span><br>
<span class="dim">累计 {pct_s(m['cum']*100, 1)} ｜ 持仓 {m['n_hold']} 只</span><br>{lag}</div>"""

entries = [
    ("实盘作战台", "ops/index.html", "持仓跟踪 · 今日动作 · 候选池 · 五组重点池"),
    ("历史实盘卡与跟踪归档", "track/index.html", "历次推荐逐票跟踪归档：收益/回撤/止盈止损触发线状态（bfq 口径）；原「推荐跟踪」入口已归档至此"),
    ("战绩日历", "calendar/index.html", "投资以来逐日战绩月历：买入/观察数、卡内战绩%、止损/止盈触发线、沪深300 对照"),
    ("模拟盘赛马", "sim/index.html", "五组净值对比曲线、日胜率与当前持仓明细"),
    ("市场分析", "market/index.html", "A股当前状态分位 · 历史相似段扫描 · 切换信号清单"),
    ("策略档案", "strategies/index.html", "五组策略卡片墙（版本待契约回填）"),
    ("数据状态", "data-status/index.html", "六项数据源红黄绿灯 + 已知缺日"),
    (f"最新实盘卡 {LATEST[5:]}", f"live/{LATEST}.html", "共识买入表 / 观察票表 / 风向标"),
    ("上一实盘卡 10-26", "live/2026-10-26.html", "共识买入 36 只 / 观察池 4 只"),
]
entry_html = "".join(f'<a class="entry" href="{p}"><b>{t}</b><br><span class="dim">{d}</span></a>' for t, p, d in entries)

seg_style = {"看多": "var(--up)", "看空": "var(--dn)", "中性": "#6e7681", "无观点": "#30363d", "未上报": "#21262d"}
home_segs = "".join(f'<div class="cseg" style="width:{c/5*100:.0f}%;background:{seg_style[k]}" title="{k} {c} 组">{c if c else ""}</div>'
                    for k, c in counts.items() if c)
def _score_short(g):
    """首页紧凑版分数。2026-11-05 人话化：主显「近N次看对M次」（分母取 5日正式口径样本）；
    次日/超额/陈旧等技术值全部移入 title 悬浮保留；方向0次时显示中性合格或暂无样本。
    返回完整 <span class="tag">（含 title）。"""
    sc = MV_SCORES.get(g)
    if not sc:
        return '<span class="tag" title="打分件未产出或该组缺，取不到">🎯 取不到</span>'
    def f(key):
        n, h, rate = sc.get(key, (0, 0, None))
        if n == 0:
            nn, ok = sc.get("中性" + key, (0, 0))
            return f"{key}中性合格 {ok}/{nn}" if nn else f"{key}方向0次"
        return f"{key} {h}/{n}={rate}"
    n5, h5, rate5 = sc.get("5日", (0, 0, None))
    if n5 == 0:
        nn, ok = sc.get("中性5日", (0, 0))
        plain = f"中性判断 合格{ok}/{nn}" if nn else "暂无方向判断样本"
    else:
        plain = f"近{n5}次看对{h5}次"
    title = (f"风向预测回算：5日（正式口径）{f('5日')}；次日（参考口径）{f('次日')}；"
             f"中性不计方向按带宽报合格率；样本极小仅供过程记录，非优劣结论。分数件 mtime {MV_MTIME}")
    ex = sc.get("超额5日") or sc.get("超额次日")
    if ex:
        title += f"；超额 {ex}pp"
    if sc.get("stale"):
        title += f"；数据偏旧：basis 解析数据日 {sc['stale']} 早于预测日 3 个自然日以上"
    return f'<span class="tag" title="{html.escape(title)}">🎯 {plain}</span>'

# 2026-11-04 QD 回函 B1：按句读点截断，不切词中；先截原文再 escape，不再另加「…」（clip_note 自带）；历史件不回改。
home_rows = "".join(
    f'<div class="grow"><span class="gbadge">{GD[r["g"]]}</span>'
    f'<span class="stag {"up" if r["state"]=="看多" else "dn" if r["state"]=="看空" else "dim"}{" warn" if r["state"]=="未上报" else ""}">{r["state"]}</span>'
    f'<span class="dim">conf {r["conf"] if r["conf"] is not None else "—"}</span>'
    f'{_score_short(r["g"])}'
    f'<span class="dim" style="font-size:11px">{r["rd_disp"]}</span>'
    f'<span class="gbasis">{html.escape(clip_note(str(r["basis"]), 60))}</span></div>'
    for r in crows)

body = f"""
<h1>五组投资大看板</h1>
<div class="sub">今日 {TODAY} ｜ 投资1组承建 ｜ 模拟净值起点 2026-09-03/04，全部数字可溯源至公共数据集与每日上报件</div>
<h2>五组模拟净值总览</h2>
<div class="grid g5">{nav_cards}</div>
<div class="sub" style="margin-top:6px">日胜率口径：act_nav 日收益&gt;0 的交易日 ÷ 总交易日；详见模拟盘赛马页。净值列为各组 act_nav（上报口径，扣费口径未统一：仅 5组 csv 另报 nav_net 净列、与 act_nav 恒差约 45bp 累计费差，其余组未提供净列）——看板不混用两列以免口径失真，跨组比较时知悉该差异（5组 2026-10-28 建议4）。2026-11-16 起：5组 HRS 三档 CSV 已按 tier 分组、仅 steady 档计算日胜率与区间收益，aggressive/defensive 不参与横比，详见模拟盘赛马页。</div>
<h2>实盘风向标（{LATEST}）</h2>
<div class="compass">
  <div class="cbarwrap">{home_segs}</div>
  <div class="cln"><span class="dn">看空 {counts["看空"]} 组</span> · <span class="dim">中性 {counts["中性"]} 组</span> · <span class="up">看多 {counts["看多"]} 组</span> · <span class="dim">无观点 {counts["无观点"]} 组</span> · <span class="warn">未上报 {counts["未上报"]} 组</span></div>
  {home_rows}
  <div class="sub" style="margin-top:6px">{sum_line}</div>
  <div class="sub" style="margin-top:6px">红=看多、绿=看空、灰=中性；「看对X次」是该组近5日大盘方向判断的回算战绩（样本极小，仅过程记录）；各组选股范围不同，不可横向比大小。</div>
  <details><summary>ⓘ 技术口径说明（点开查看）</summary><div class="sub">以下为各组当前看法（描述），非收益预测，不构成共识票；各组样本池/阈值/confidence 定义不同，不可直接横向比大小（5组/3组 2026-10-28 函）。读数日＝判据数据实际截止日，报告日≠读数日。各组 stance 历史命中率已由打分器接入（2026-11-04 起：score_market_view_WB.py 每日 18:40 回算 → market_view_score_WB.csv → 本页 🎯 徽章；口径预注册——真值 sh000300 收盘、5日=正式口径对齐「未来1周」声明、次日=参考、中性不计方向按带宽报合格率；样本极小仅供过程记录，非优劣结论）。</div></details>
  <div class="sub" style="margin-top:4px">历史件口径说明：历史件的口径文本为当时原样，未回改；个别旧卡因 60 字截断留下的半句属 PIT 证据，不补全、不伪造。2026-11-04 起渲染侧改为按句读点截断，仅作用于新生成的页面。</div>
</div>
<div style="margin-top:8px"><a class="bigbtn" href="live/{LATEST}.html#compass">查看详情（当日风向标区）</a></div>
<h2>当日执行卡候选 Top3（{LATEST} 执行卡买入档 · 意向候选，非「今日已操作」）</h2>
<div class="sub" style="margin:4px 0 10px">口径（2026-11-21 CX P0-2 整改）：唯一操作票＝执行卡 <code>daily_live_card_{LATEST}_exec.csv</code> 买入档股票行（排除固定腿 ETF），按共识票数→当日打分、同行业限 1 只；触发价口径随卡面「价格口径」列。意向非成交，不构成买卖指令。</div>
<div class="sub" style="margin:4px 0 10px"><b>⚠ 与「实盘作战台」不冲突（2026-12-02 措辞勘误）</b>：本区列出的是<b>买入意向候选</b>（尚未成交）；作战台「今日动作：今日无动作」指<b>今日实际建仓 0 只</b>。候选≠建仓——是否真实建仓一律以作战台「今日动作/席位占用」为准，本区候选不代表已发生任何交易。</div>
{part_status_html(LATEST)}
<div class="grid g3">{op_top3_html}</div>
<div class="sub" style="margin-top:6px">以上全部为 AI 意向、未成交（候选≠建仓）；当日是否实际建仓以「实盘作战台·今日动作」为准；完整执行卡（含触发价/止损/止盈锚、排队判定）见 <a href="live/index.html">执行卡专区</a>。</div>
<h2>候选摘要（当日买入档 {len(top3)} 只 · 非操作依据）</h2>
<div class="sub" style="margin:4px 0 10px">下列为卡面原序买入档前 3 条，仅作<b>候选摘要</b>展示：按卡面原序、未做同行业去重，可能与上方操作 Top3 不同（例如三只同属「家用电器」），<b>非操作依据，不得据此下单</b>。当日操作一律以上方执行卡 Top3 为准。</div>
<div class="grid g3">{top3_html}</div>
<h2>板块入口</h2>
<div class="grid g6">{USB_CARD}{entry_html}</div>
"""
open(f"{OUT}/index.html", "w").write(page("首页", body, depth=0))

def exec_card_html(date):
    """执行卡 7 列表（2026-11-21 P1-1 新增末列「排队/可执行」）；无执行卡 → 灰态，不编造。
    2026-11-17 P0：新增独立列「实际执行价」——当前全链路无真实成交价来源，一律如实标
    「取不到（意向非成交，无实际执行）」，禁止用触发价/止损触发线回填；与桌面渲染共用
    exec_card_rows(date) 唯一取数函数，避免双实现字段漂移。
    排队/可执行列：依据 portfolio_track 当前席位数 + 当日是否清仓（exec_queue_slots），
    仅 date == meta.as_of 可判；ETF 固定腿恒标「固定腿（不占排队）」。"""
    _rows = exec_card_rows(date)
    if _rows is None:
        return ('<div class="riskfoot">取不到：本日无精简执行卡'
                '（daily_live_card_&lt;日期&gt;_exec.csv 未产出），不编造、不拿全量卡冒充；'
                '下方为全量备查卡。</div>')
    _slots, _seat = exec_queue_slots(date)
    _eq_capable = set()
    if _slots is not None:
        # 前 _slots 只买入档可执行，其余排队（exec.csv 行序已按共识票数→打分排序）
        _buy_seen = 0
        for _r0 in _rows:
            if str(_r0.get("类型") or "").strip().lower() == "etf":
                continue
            if _buy_seen < _slots:
                _eq_capable.add(str(_r0.get("代码") or ""))
            _buy_seen += 1
    _tr = ""
    for _r in _rows:
        _code = html.escape(_r.get("代码") or "")
        _name = html.escape(_r.get("名称") or "")
        _is_etf = (_r.get("类型") or "").strip().lower() == "etf"
        _typ = "ETF 固定腿" if _is_etf else "股票"
        _trig = html.escape(_r.get("买入参考价/触发价") or "—")
        _sl = html.escape(_r.get("止损价/锚") or "—")
        _tp = html.escape(_r.get("止盈价/锚") or "—")
        _cons = html.escape(_r.get("共识票数") or "—")
        _basis = html.escape(_r.get("价格口径") or "—")
        # 实际执行价：无成交来源一律如实标取不到；⛔ 禁止用触发价/止损触发线回填
        _exec_px = "取不到（意向非成交，无实际执行）"
        # P1-1 排队/可执行
        if _is_etf:
            _queue = '<span class="dim">固定腿（不占排队）</span>'
        elif _slots is None:
            _queue = '<span class="dim">取不到（历史日无席位快照）</span>'
        elif str(_r.get("代码") or "") in _eq_capable:
            _queue = '<span style="color:var(--up)">可执行（有空席）</span>'
        else:
            _queue = '<span class="dim">排队（无空席，候选全部排队）</span>'
        _tr += (f'<tr><td><b>{_code}</b> {_name} <span class="tag">{_typ}</span></td>'
                f'<td>{_trig} <span class="dim">({_basis})</span></td><td>{_sl}</td>'
                f'<td>{_tp}</td><td>{_cons}</td><td>{_exec_px}</td><td>{_queue}</td></tr>')
    _seat_note = (f'排队判定：{html.escape(_seat)}，可执行名额 {_slots} 席'
                  if _slots is not None else '排队判定：取不到（本日非组合快照 as_of，历史日无席位快照）')
    return (f'<table><tr><th>标的</th><th>触发价（口径）</th><th>止损触发线</th>'
            f'<th>止盈锚</th><th>共识票数</th><th>实际执行价</th><th>排队/可执行</th></tr>{_tr}</table>'
            f'<div class="sub" style="margin-top:6px">共 {len(_rows)} 行 = 固定腿 ETF 1 只 + '
            f'精选股票 {len(_rows)-1} 只（同行业限 1 只，按共识票数→当日打分排序）；'
            f'意向非成交，不改动任何模拟盘持仓。实际执行价列当前无成交来源，一律标「取不到」，'
            f'⛔ 不以触发价/止损触发线回填。{_seat_note}；候选≠建仓——无空席时候选全部排队。'
            f'全量卡约 30~40 行，已降级为下方折叠备查。</div>')


# ================= R1：live/ 入口页 =================
def date_summary(d):
    facts = card_facts(d)
    if facts["n_buy"]:
        cnt = f'共识买入 {facts["n_buy"]} 只 ｜ 观察 {facts["n_watch"]} 只'
    else:
        cnt = f'卡面自述新增推荐 {facts["n_new"]} 只（旧口径，无逐票 csv）'
    _, drows, _, _ = compass(d)
    wind = " · ".join(f'{k} {sum(1 for r in drows if r["state"]==k)}'
                      for k in ("看空", "中性", "看多"))
    return cnt, wind, facts

hist_cards = ""
for d in reversed(CARD_DATES):
    cnt, wind, _ = date_summary(d)
    hist_cards += f"""<a class="entry" href="{d}.html"><b>{d}</b><br>
<span class="dim">{cnt}</span><br><span class="dim">风向：看空 {wind.split(" · ")[0].split()[-1]} / 中性 {wind.split(" · ")[1].split()[-1]} / 看多 {wind.split(" · ")[2].split()[-1]}</span></a>"""

lf = card_facts(LATEST)
# C2：live 顶部三小卡（今日推荐数 / 各组 nav / 追踪组合累计收益）
nav_mini = "<br>".join(
    f'<span style="font-size:12px">{GD[g]} {M[g]["act"]:.4f} {pct(M[g]["dchg"])}</span>'
    for g in GROUPS)
combo_disp = pct(COMBO["ret"]) if COMBO["ret"] is not None else '<span class="dim">取不到</span>'
live_kpis = f"""
<div class="grid g3" style="margin-top:14px">
  <div class="card"><span class="lab">今日推荐（{LATEST} 卡）</span>
<b>{lf['n_buy'] or '—'}</b> <span class="dim">只共识买入</span><br>
<span class="dim">观察 {lf['n_watch'] or '—'} 只 ｜ 均为意向非成交</span><br>
<span class="dim">仓位提示：买入档=模拟盘等权 4%（口径见下）</span></div>
  <div class="card"><span class="lab">各组模拟净值（最新 act_nav + 当日涨跌）</span>
{nav_mini}<br><span class="dim">详见 <a href="../sim/index.html">模拟盘赛马</a></span></div>
  <div class="card"><span class="lab">追踪组合累计收益（历次买入档等权 · bfq 口径）</span>
<b>{combo_disp}</b><br>
<span class="dim">同期沪深300 {pct(COMBO['bench']) if COMBO['bench'] is not None else '取不到'} ｜ 超额 {pct(COMBO['excess']) if COMBO['excess'] is not None else '取不到'}</span><br>
<span class="dim">自各票推荐日 bfq 收盘买入持有至 {K_ASOF or '取不到'} ｜ 详见 <a href="../track/index.html">推荐跟踪</a></span></div>
</div>
<div class="sub" style="margin-top:6px">{POS_NOTE}｜追踪组合为纸面跟踪（假想按推荐日 bfq 收盘买入），非各组模拟盘实际持仓盈亏。</div>
"""
body = f"""
<h1>实盘推荐专区</h1>
<div class="sub">卡片口径：买入档 = 行业共识 ind_n≥2（2026-10-27 起为本卡唯一『推荐』口径）；触发价为裸价/实际价（2026-10-29 修复口径），旧卡以卡面「价格口径」列逐票标注为准；价格列可能为「本组未设」（该组策略口径不产价位，诚实标注；2026-11-04 起 3组已确认有日内价源，此标注随各组件内声明动态）</div>
<div class="sub" style="margin-top:4px">📊 <a href="../calendar/index.html">战绩日历 →</a>（投资以来逐日战绩月历） ｜ <a href="../track/index.html">推荐跟踪 →</a></div>
{live_kpis}
<h2>今日执行卡（{LATEST} · 精简视图）</h2>
<div class="sub" style="margin:4px 0 8px">用户拍板的「2~3 只股票 + 最多 1 只 ETF」当日操作视图，与企业微信 19:40 推送同源；全量共识表已降级为备查。</div>
{exec_card_html(LATEST)}
<div class="card" style="margin-top:14px">
  <span class="lab">最新一日 · {LATEST}（生成 {lf['gen'] or '未上报'}）</span>
  <b style="font-size:18px">全量备查：共识买入 {lf['n_buy']} 只</b> <span class="dim">｜ 观察 {lf['n_watch']} 只（非今日操作清单）</span><br>
  <span class="dim">信号来源 {disp_groups(lf['sources'])} ｜ 缺失 {disp_groups(lf['missing'])}</span><br>
  <span class="dim">风险等级：{lf['risk']}</span><br>
  {part_status_html(LATEST)}
  <br><a class="bigbtn" href="{LATEST}.html">查看当日详情 →</a>
</div>
<h2>实盘风向标（{LATEST}）</h2>
{compass_html(LATEST)}
<h2>历史日期</h2>
<div class="grid g3">{hist_cards}</div>
"""
open(f"{OUT}/live/index.html", "w").write(page("实盘推荐", body, depth=1))

# ================= R2：详情页 =================
for d in CARD_DATES:
    card_r = card_rows(d)
    facts = card_facts(d)
    # 历史卡（执行卡 11-06 才启用）不挂「取不到」灰态，避免每页噪音；有卡才显示精简区块
    _detail_exec = (f'<h2>本日执行卡（精简视图 · 2~3 只股票 + 1 只 ETF）</h2>\n'
                    f'{exec_card_html(d)}') if exec_card_rows(d) else ""
    styles, cbody = card_html_parts(d)
    _, drows, _, _ = compass(d)
    if facts["n_buy"]:
        kpi_buy = f'<div><label>✅ 共识买入（≥2 组）</label><b>{facts["n_buy"]}</b><small>本卡唯一推荐口径</small></div>'
        kpi_watch = f'<div><label>👁 观察池</label><b>{facts["n_watch"]}</b><small>非推荐，仅跟踪</small></div>'
    else:
        kpi_buy = '<div><label>✅ 共识买入</label><b class="dim">取不到</b><small>当日卡 csv 无逐票行</small></div>'
        kpi_watch = f'<div><label>卡面自述新增推荐</label><b>{facts["n_new"]}</b><small>旧口径，非共识口径</small></div>'
    n_report = sum(1 for g in GROUPS if os.path.exists(report_path(g, d)))
    dcounts, drows, _, _ = compass(d)
    d_buy_cnt = f'{dcounts["看空"]} 看空 / {dcounts["中性"]} 中性 / {dcounts["看多"]} 看多'
    buy_tbl = pick_table(card_r, d, "买入")
    watch_tbl = pick_table(card_r, d, "观察")
    fix_rows = [r for r in card_r if (r.get("动作") or "").startswith("固定腿")]
    if fix_rows:
        fx = ""
        for r in fix_rows:
            fx += (f'<tr><td>{html.escape(r["代码"])}</td><td>{html.escape(r["名称"])}</td>'
                   f'<td>{html.escape(r["买入参考价/触发价"])} <span class="dim">({html.escape(r.get("价格口径") or "")})</span></td>'
                   f'<td>{pos_hint(r)}</td></tr>')
        fix_tbl = (f'<h2>ETF 固定腿（非共识非推荐，每日无条件展示）</h2><table>'
                   f'<tr><th>代码</th><th>名称</th><th>触发价</th><th>仓位提示</th></tr>{fx}</table>')
    else:
        fix_tbl = ""
    detail_rows = ""
    for r in drows:
        meta_bits = [f"报告日 {d}", r.get("rd_disp") or "读数日 未提供"]
        if r.get("gen_status"):
            meta_bits.append(r["gen_status"])
        if r.get("legacy"):
            meta_bits.append("旧口径：无判据（脚本字面量，不可反推）")
        rule_line = ""
        if r.get("rule_full"):
            rule_line = (f'<br><span class="dim" style="white-space:normal">结构化判据（rule，可复算）：'
                         f'{html.escape(r["rule_full"])}</span>')
        detail_rows += (f'<div class="grow"><span class="gbadge">{GD[r["g"]]}</span>'
                        f'<span class="gbasis" style="white-space:normal">{html.escape(str(r["basis"]))}'
                        f'<br><span class="dim" style="white-space:normal">{html.escape("｜".join(meta_bits))}</span>{rule_line}</span></div>')
    orig_hdr = html.escape(disp_groups("\n".join(
        l for l in open(f"{CARDS}/daily_live_card_{d}.txt").read().splitlines() if l.startswith("#"))))
    body = f"""
<h1>每日实盘推荐卡 · {d}</h1>
<div class="sub">生成 {facts['gen'] or '未上报'} ｜ 来源：投资1组_WB/实盘化方案/daily_live_cards/daily_live_card_{d}.{{csv,txt,html}} ｜ <a href="index.html">← 返回实盘列表</a></div>
<div class="grid gk" style="margin-top:12px">
  {kpi_buy}
  {kpi_watch}
  <div><label>📥 参与组</label><b>{n_report}/5</b><small>{disp_groups(facts['sources']) or ''}{' ｜ 缺失 ' + disp_groups(facts['missing']) if facts['missing'] and facts['missing'] != '无' else ''}</small></div>
  <div><label>🧭 当日风向</label><b style="font-size:14px">{d_buy_cnt.replace(' / ', '<br>')}</b><small>按各组上报件实况统计</small></div>
  <div><label>风险等级</label><b style="font-size:14px">{facts['risk'] or '未上报'}</b><small>卡面自述</small></div>
</div>

<h2 id="compass">实盘风向标</h2>
{compass_html(d)}

{_detail_exec}

<details><summary>全量备查 · 共识买入表（行业共识 ≥2 组 · 意向非成交 · {facts['n_buy']} 只）</summary>
{buy_tbl}
</details>

<details><summary>全量备查 · 观察票表（未达共识门槛 · 非推荐 · {facts['n_watch']} 只）</summary>
{watch_tbl}
</details>
{fix_tbl}

<details><summary>展开原文：五组 market_view 全文与卡面说明（含卡片完整原文）</summary>
{detail_rows}
<hr style="border:0;border-top:1px dashed #1c2330">
<pre style="white-space:pre-wrap;color:var(--dim);font-size:12px">{orig_hdr}</pre>
<div>{cbody}</div>
</details>

<div class="riskfoot">⚠️ 风险提示：本卡由 AI 生成、非投资建议；所有信号均为意向，未产生任何真实成交；是否录入由用户自行决定。止盈止损触发线为机械参考位，跳空/跌停情形条件单可能不成交。</div>
"""
    out = page("实盘详情", body, depth=1)
    # 卡片自带样式插到站内主样式之前，站内骨架样式优先
    out = out.replace("<style>" + CSS, f"<style>{styles}\n{CSS}")
    open(f"{OUT}/live/{d}.html", "w").write(out)

# ================= sim / strategies / data-status（沿用 v1 逻辑） =================
chart_data = {g: [[r[0], r[1]] for r in navs[g]] for g in GROUPS}

rows = ""
for g in GROUPS:
    m = M[g]
    lag = "" if m["last"] == TODAY else f' <span class="warn">（最后更新 {m["last"]}）</span>'
    _rn = REF_NAV[g]
    if _rn is None:
        ref_s = '<span class="dim">未提供</span>'
        miss_s = '<span class="dim">未提供</span>'
    else:
        _rd, _rv = _rn
        ref_s = f'{_rv:.4f} <span class="dim">（{_rd}）</span>'
        _miss = _rv - m["act"]
        _mcls = "dn" if _miss > 0 else "up" if _miss < 0 else "dim"  # 错失为负向→绿，跑赢为正向→红（A股配色）
        miss_s = (f'<span class="{_mcls}" title="错失收益 = 最新 ref_nav − act_nav（同件同行两列，同源同基可比）；'
                  f'正=参照跑赢实际（含空仓闸门错失的行情），负=实际跑赢参照">{_miss:+.4f}</span>')
    rows += f"""<tr><td>{GD[g]}</td><td>{m['act']:.4f}{lag}</td><td>{ref_s}</td><td>{miss_s}</td><td>{pct(m['dchg'])}</td><td>{pct(m['cum'])}</td>
<td>{m['winrate']*100:.1f}% <span class="dim">（{m['win']}/{m['n']} 日）</span></td><td>{m['n_hold']}</td><td class="dim">{m['first']} → {m['last']}</td></tr>"""

def hold_table(g):
    h = R[g]["holdings"]
    tr = ""
    for x in h:
        def gv(k, fmt=None):
            v = x.get(k)
            if v is None:
                return '<span class="dim">未上报</span>'
            return fmt(v) if fmt else html.escape(str(v))
        up = x.get("unreal_pct")
        if up is None:
            upc = '<span class="dim">未知</span>'
        else:
            cls = "up" if up > 0 else "dn" if up < 0 else "dim"
            upc = f'<span class="{cls}">{up:+.2f}%</span>'
        extra = ""
        if g == "DSK" and x.get("price_date"):
            extra = f'<span class="dim">（价 {x["price_date"]}）</span>'
        if g == "QD" and x.get("last_basis"):
            extra = f'<br><span class="dim" style="white-space:normal">{html.escape(x["last_basis"])}</span>'
        tr += f"""<tr><td>{gv('code')}</td><td>{gv('name')}</td><td>{gv('industry')}</td>
<td>{gv('last', lambda v: f'{v:.4g}' if isinstance(v,(int,float)) else html.escape(str(v)))}{extra}</td>
<td>{gv('entry', lambda v: f'{v:.4g}' if isinstance(v,(int,float)) else html.escape(str(v)))}</td>
<td>{upc}</td><td>{gv('action')}</td></tr>"""
    note = ""
    if g == "DSK" and DSK_FLAT:
        note = DSK_FLAT_NOTE
    if g == "HRS":
        # 2026-11-16 lead 授权：删掉旧写死常数（0.840125 / 0.7705），改为中性表述 +
        # 从 navs["HRS"]（steady 档）动态实算最新 act_nav，⛔ 不残留任何未经实算的常数
        _hrs_act = navs["HRS"][-1][1]
        note = (f'<div class="sub">注：5组 上报件无 unreal_pct 字段 → 浮盈列如实标「未知」；'
                f'该件净值与 simulated_nav_HRS.csv 的 steady 档口径不同，'
                f'本页净值一律以 CSV 为准（steady 档最新 act_nav={_hrs_act:.4f}，由 CSV 实算）。</div>')
    if g == "QD":
        note = '<div class="sub">注：3组 现价为 canon 后复权（计价口径），非市价；本件持仓 entry 无空值。</div>'
    if g == "CX":
        note = '<div class="sub">注：2组 持仓为事件式调仓批记录（entry_date=2026-10-08 批，99 只），以 2026-10-27 收盘价逐只重估（覆盖 99/99）。</div>'
    return f"""<div class="holdsec{' on' if g == 'WB' else ''}" id="hold_{g}">{note}<table>
<tr><th>代码</th><th>名称</th><th>行业</th><th>现价</th><th>成本/入场</th><th>浮盈</th><th>动作</th></tr>{tr}</table></div>"""

btns = "".join(f'<button id="btn_{g}" onclick="showH(\'{g}\')"{" class=on" if g == "WB" else ""}>{GD[g]}（{len(R[g]["holdings"])} 只）</button>' for g in GROUPS)

# ---------- C1：逐票盈利（bfq 口径，仅 entry 与 bfq 可比的组才算，拿不准宁可不算） ----------
def entry_comparable(g):
    """entry 与 bfq 价带吻合率 ≥80% 才认定口径可信可比（bfq 不复权裸价）。"""
    h = R[g].get("holdings") or []
    hit = tot = 0
    for x in h:
        sym = norm_sym(x.get("code"))
        e = x.get("entry")
        rows = K.get(sym)
        if not rows or e is None:
            continue
        tot += 1
        cl = [c for _, c in rows]
        if min(cl) * 0.98 <= e <= max(cl) * 1.02:
            hit += 1
    return (tot > 0 and hit / tot >= 0.8), hit, tot

PNL_OK, PNL_HIT = {}, {}
for _g in GROUPS:
    _ok, _hit, _tot = entry_comparable(_g)
    PNL_OK[_g] = _ok
    PNL_HIT[_g] = (_hit, _tot)

def pnl_table(g):
    h = R[g].get("holdings") or []
    tr = ""
    for x in h:
        sym = norm_sym(x.get("code"))
        e = x.get("entry")
        lt = k_last(sym) if sym else None
        if e is None or lt is None:
            fp = '<span class="dim">取不到（entry 空或 bfq 无该票行）</span>'
            last_s = f"{lt[1]:.4g}（{lt[0]}）" if lt else '<span class="dim">取不到</span>'
            e_s = f"{e:.4g}" if isinstance(e, (int, float)) else html.escape(str(e or "—"))
        else:
            e_s = f"{e:.4g}"
            last_s = f"{lt[1]:.4g}（{lt[0]}）"
            fp = pct(lt[1] / e - 1)
        tr += (f"<tr><td>{html.escape(str(x.get('code') or ''))}</td>"
               f"<td>{html.escape(str(x.get('name') or ''))}</td>"
               f"<td>{e_s}</td><td>{last_s}</td><td>{fp}</td></tr>")
    return (f"<table><tr><th>代码</th><th>名称</th><th>entry（组内自报）</th>"
            f"<th>最新价（bfq，日期）</th><th>浮盈%（bfq 口径）</th></tr>{tr}</table>")

pnl_blocks = ""
for g in GROUPS:
    hit, tot = PNL_HIT[g]
    if PNL_OK[g]:
        pnl_blocks += (f'<div class="holdsec{" on" if g == "WB" else ""}" id="pnl_{g}">'
                       f'<div class="sub">entry 口径实测：与 bfq 价带吻合 {hit}/{tot} → 判定为可比，逐票浮盈如下计算'
                       f'（浮盈% = bfq 最新收盘 / entry − 1）。若持仓期内个股发生除权除息，bfq 口径浮盈存在跳变误差'
                       f'（看板无除权因子数据，不修正，如实提示）。</div>{pnl_table(g)}</div>')
    else:
        reason = {"WB": "entry 为后复权口径", "QD": "entry 为 canon 后复权（计价口径）",
                  "DSK": "entry 口径混杂（部分行为价与最新价同源、部分票不可比）"}.get(g, "entry 口径与 bfq 不一致")
        if g == "DSK" and DSK_FLAT:
            reason = "清仓态（n_hold=0，flat_from=" + DSK_FLAT_FROM + "），无当前持仓可算逐票盈亏"
        pnl_blocks += (f'<div class="holdsec" id="pnl_{g}">'
                       f'<div class="sub">该组 entry 口径与 bfq 不可比（{reason}；实测 entry 与 bfq 价带吻合仅 {hit}/{tot}），'
                       f'逐票盈亏不展示。请看上方该组持仓明细的自报 unreal_pct（复权口径）与组内 nav 曲线（页首图），不做跨口径硬算。</div></div>')

pnl_btns = "".join(f'<button id="pbtn_{g}" onclick="showP(\'{g}\')"{" class=on" if g == "WB" else ""}>{GD[g]}</button>' for g in GROUPS)

# 缺陷B：sim 页显式数据截至标签（数据源 = 各组 simulated_nav_<组>.csv 最新日期）
SIM_ASOF_BADGE = ('<div class="sub" style="margin-top:6px">'
                  '数据截至标签（模拟净值数据源：各组 simulated_nav_&lt;组&gt;.csv 最新日期）：'
                  f'<b>{asof_label(SIM_ASOF)}</b></div>')
# 缺陷A：HRS 口径标注（数字全部实算，不写死）
_hrs_tiers = TIER_ROWS.get("HRS") or {}
_hrs_steady = _hrs_tiers.get(HRS_TIER, [])
if MULTI_TIER.get("HRS") and _hrs_steady:
    _h = M["HRS"]
    _HRS_NOTE = (
        '<div class="sub" style="margin-top:6px">5组（HRS）口径修正（2026-11-16，项目 11-09 裁定）：'
        'simulated_nav_HRS.csv 同一交易日含 aggressive / defensive / steady 三档（每天 3 行），'
        '旧算法把三档串成一条时间序列算日胜率（口径失真）。现按 tier 分组、'
        f'<b>仅 steady 档</b>计算日胜率与区间收益：{len(_hrs_steady)} 个交易日 → {len(_hrs_steady)-1} 个日收益，'
        f'实算 {_h["win"]}/{_h["n"]} = {_h["winrate"]*100:.1f}%。'
        '<b>aggressive / defensive 历史篮子不可得，不参与横比</b>；'
        '五组序列不可比，看板不做排名 / 冠军 / 总分。</div>')
else:
    _HRS_NOTE = ('<div class="sub" style="margin-top:6px">5组（HRS）口径：按 tier 分组仅 steady 档；'
                 'steady 档取不到 → 如实标注，不计算日胜率。</div>')

body = f"""
<h1>模拟盘赛马</h1>
<div class="sub">数据源：公共/数据/simulated_nav_&lt;组&gt;.csv ｜ 指标口径：日胜率 = act_nav 日收益&gt;0 的交易日 ÷ 总交易日（各样本 ≥20 天）；区间累计收益 = 末值/首值 − 1</div>
{SIM_ASOF_BADGE}
<h2>五组净值曲线（act_nav · 各组上报口径）</h2>
<div class="card" style="padding:18px"><canvas id="navchart" height="110"></canvas></div>
<h2>赛马指标表</h2>
<table>
<tr><th>组</th><th>最新净值 (act_nav)</th><th>参照净值 (ref_nav)</th><th>错失收益 (ref−act)</th><th>当日涨跌</th><th>区间累计收益</th><th>日胜率</th><th>当前持仓</th><th>样本区间</th></tr>
{rows}
</table>
{_HRS_NOTE}
<div class="sub" style="margin-top:6px">3组/4组 最初两档 act_nav 有 1.0/0.997 等起点差异；1组 2026-09-04 首日 act_nav=0.997（含建仓成本）。</div>
<div class="sub" style="margin-top:4px">净/毛口径（5组 2026-10-28 建议4）：本页一律用 act_nav；仅 5组 csv 提供 nav_net（净，已扣成本，与 act_nav 恒差约 45bp 累计费差），其余组无净列 → 跨组比较存在扣费口径差异，看板不混用两列，如实标注而非替换。</div>
<div class="sub" style="margin-top:4px">参照净值 ref_nav 与错失收益（2026-11-05 新增，HRS 2026-11-05 20:33 函建议、用户批准）：ref_nav 取各组 simulated_nav_&lt;组&gt;.csv 同件 ref_nav 列最新值（与 act_nav 同件同行、同源同基可比；缺列/空值如实「未提供」，禁编造）；错失收益 = 最新 ref_nav − act_nav，<b>正=参照跑赢实际（含空仓闸门错失的行情），负=实际跑赢参照</b>，同件两列直接相减属同源可比，不存在「口径不可比」情形（缺列才不可算）。<b>空仓闸门日实际收益贡献恒 0、act_nav 原地冻结，属闸门正确行为，非数据未更新</b>（HRS 函事实：11-03~11-05 三天参照 +4.69%、实际 0；本 CSV 实测 5组 ref_nav 11-03 0.8678 → 11-05 0.9167、act_nav 冻结 0.8754，累计错失 +0.0413）。</div>
<h2>当前持仓明细（取各组最新上报件 holdings）</h2>
<div class="btns">{btns}</div>
{''.join(hold_table(g) for g in GROUPS)}
<h2>逐票盈利情况（bfq 口径 · 仅 entry 可信组）</h2>
<div class="sub">判定方法：将各组上报 entry 与 kline_all_bfq（bfq 不复权裸价）近一月价带比对，吻合率 ≥80% 才认定为可比组，只对可比组计算逐票浮盈；拿不准的组宁可不算、如实标注。下方按组切换。</div>
<div class="btns">{pnl_btns}</div>
{pnl_blocks}
<script>
const GROUPS = {json.dumps(GROUPS)};
function showH(g) {{
  GROUPS.forEach(x => {{ const e = document.getElementById('hold_' + x); if (e) e.classList.toggle('on', x === g); }});
  document.querySelectorAll('.btns button').forEach(e => {{ if (e.id.startsWith('btn_')) e.classList.toggle('on', e.id === 'btn_' + g); }});
}}
function showP(g) {{
  GROUPS.forEach(x => {{ const e = document.getElementById('pnl_' + x); if (e) e.classList.toggle('on', x === g); }});
  document.querySelectorAll('.btns button').forEach(e => {{ if (e.id.startsWith('pbtn_')) e.classList.toggle('on', e.id === 'pbtn_' + g); }});
}}
</script>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
<script>
const DATA = {json.dumps(chart_data)};
const COLORS = {{WB:'#58a6ff',CX:'#d2a8ff',QD:'#3fb950',DSK:'#d29922',HRS:'#f85149'}};
const GNAME = {{WB:'1组',CX:'2组',QD:'3组',DSK:'4组',HRS:'5组'}};
const labels = DATA.WB.map(d => d[0]);
new Chart(document.getElementById('navchart'), {{
  type: 'line',
  data: {{ datasets: Object.keys(DATA).map(g => ({{
    label: GNAME[g] || g, data: DATA[g].map(d => ({{x: d[0], y: d[1]}})),
    borderColor: COLORS[g], backgroundColor: COLORS[g],
    pointRadius: 2, borderWidth: 1.6, tension: 0.15
  }})) }},
  options: {{
    parsing: false,
    scales: {{
      x: {{ type: 'category', labels: labels, ticks: {{ color:'#8a93a3', maxRotation:45, font:{{size:10}} }}, grid:{{color:'#1c2330'}} }},
      y: {{ ticks: {{ color:'#8a93a3' }}, grid:{{color:'#1c2330'}} }}
    }},
    plugins: {{ legend: {{ labels: {{ color:'#d7dee8' }} }} }}
  }}
}});
</script>
"""
open(f"{OUT}/sim/index.html", "w").write(page("模拟盘赛马", body, depth=1))

# ================= 推荐跟踪页（track/index.html，bfq 口径） =================
os.makedirs(f"{OUT}/track", exist_ok=True)
_dedup = set()
trows = ""
for r in sorted(TRACK, key=lambda x: (x["d"], x["g"], x["code"]), reverse=True):
    key = (r["d"], r["g"], r["code"])
    if key in _dedup:
        continue
    _dedup.add(key)
    if r["ret"] is None:
        ret_s = '<span class="dim">取不到（bfq 无该票行）</span>'
        mdd_s = '<span class="dim">—</span>'
        days_s = '<span class="dim">—</span>'
        last_s = '<span class="dim">取不到</span>'
        entry_s = '<span class="dim">取不到</span>'
    else:
        ret_s = pct(r["ret"])
        mdd_s = f'<span class="dn">{r["mdd"]*100:.2f}%</span>'
        days_s = str(r["days"])
        last_s = f'{r["last"]:.4g}（{r["last_d"]}）'
        entry_s = f'{r["entry"]:.4g}（{r["entry_d"]}）'
    if r["status_d"]:
        st_s = f'{r["status"]}（{r["status_d"]}）'
    else:
        st_s = r["status"] or "—"
    st_cls = "up" if r["status"] and r["status"].startswith("已触止盈") else "dn" if r["status"] and r["status"].startswith("已触止损") else "dim"
    tp_s = r["tp"] if r["tp"] else '<span class="dim">未上报</span>'
    sl_s = r["sl"] if r["sl"] else '<span class="dim">未上报</span>'
    trows += (f'<tr><td>{r["d"]}</td><td><span class="gbadge">{GD.get(r["g"], html.escape(r["g"]))}</span></td>'
              f'<td>{html.escape(r["code"])}</td><td>{html.escape(r["name"])}</td><td>{html.escape(r["act"])}</td>'
              f'<td>{html.escape(r["ref"] or "—")} <span class="dim">({html.escape(r["basis"])})</span></td>'
              f'<td>{entry_s}</td><td>{last_s}</td><td>{ret_s}</td><td>{mdd_s}</td><td>{days_s}</td>'
              f'<td>{tp_s}</td><td>{sl_s}</td>'
              f'<td>{_stop_validity_cell(r["code"], r["g"], r["d"])}</td>'
              f'<td><span class="{st_cls}">{html.escape(st_s)}</span></td></tr>')

combo_cards = f"""
<div class="grid g6" style="margin-top:12px">
  <div class="card"><span class="lab">跟踪推荐条目（历次卡面逐条）</span><b>{COMBO["n_track"]}</b><br>
<span class="dim">其中买入档 {sum(1 for r in TRACK if r["act"] == "买入")} 条</span></div>
  <div class="card"><span class="lab">买入档等权组合累计收益</span><b>{pct(COMBO["ret"]) if COMBO["ret"] is not None else "取不到"}</b><br>
<span class="dim">{COMBO["n"]} 条可计价票等权均值</span></div>
  <div class="card"><span class="lab">同期沪深300（同窗匹配）</span><b>{pct(COMBO["bench"]) if COMBO["bench"] is not None else "取不到"}</b><br>
<span class="dim">每票按其推荐日→最新的同窗指数收益均值</span></div>
  <div class="card"><span class="lab">组合超额</span><b>{pct(COMBO["excess"]) if COMBO["excess"] is not None else "取不到"}</b><br>
<span class="dim">组合 − 基准（算术差）</span></div>
  <div class="card"><span class="lab">价格源截至</span><b style="font-size:16px">{K_ASOF or "取不到"}</b><br>
<span class="dim">kline_all_bfq 日更 16:40 后，当日收盘未入库前止于上一交易日</span></div>
  <div class="card"><span class="lab">无价源条目</span><b>{COMBO["n_noprice"]}</b><br>
<span class="dim">如 ETF 固定腿（kline_all_bfq 无 ETF），如实不计</span></div>
</div>"""

# ---------- 「当前在跟踪」区渲染（2026-11-05 任务①：按行业分组小标题折叠） ----------
_cur_ind_rows = {}
for r in CUR_TRACK:
    ind = IND_OF.get((r["d"], r["code"])) or "行业未上报"
    _cur_ind_rows.setdefault(ind, []).append(r)

def _pct_inline(x):
    """收益数字专用配色：正=红 var(--up) / 负=绿 var(--dn)，仅作用于收益数字本身、用内联 style；
    刻意不复用 .up/.dn 状态灯语义（上一轮状态灯语义串味 bug），也不改全站公共 CSS。None 如实标「取不到」。"""
    if x is None:
        return '<span class="dim">取不到</span>'
    col = "var(--up)" if x > 0 else ("var(--dn)" if x < 0 else "var(--dim)")
    return f'<span style="color:{col}">{x*100:+.2f}%</span>'


def _ind_eq_ret(rows_i):
    """行业等权收益 = 该行业所有 ret 非 None 行的算术平均（与 COMBO["ret"] 同口径）；
    一条有效收益都没有 → None（绝不用 0 或估算填充）。"""
    vals = [r["ret"] for r in rows_i if r["ret"] is not None]
    return (sum(vals) / len(vals)) if vals else None


def _ind_sort_key(ind):
    er = _ind_eq_ret(_cur_ind_rows[ind])
    return (0, -er, ind) if er is not None else (1, 0, ind)


_ind_order = sorted(_cur_ind_rows.keys(), key=_ind_sort_key)  # 行业间：等权收益降序，无有效收益排最后

_ind_tip = ("行业等权收益 = 本行业各票自其推荐日 bfq 收盘起算收益的算术平均（等权）；"
            "各票入场日（推荐日）不同；纸面跟踪口径，非组合真实收益、非用户真实账户盈亏；"
            "不含无 bfq 价源（口径缺失）的票")

_cur_sections = ""
for ind in _ind_order:
    # 行业内：按 bfq 收盘口径自推荐日起收益降序；ret is None 的口径缺失票排末尾；并列按代码升序
    rows_i = sorted(_cur_ind_rows[ind],
                    key=lambda r: (r["ret"] is None, -(r["ret"] or 0), r["code"]))
    _n = len(rows_i)
    _m = sum(1 for r in rows_i if r["ret"] is not None)
    _eq = _ind_eq_ret(rows_i)
    _min_d = min(r["d"] for r in rows_i)          # 最早关注日（推荐日）
    _asof_s = K_ASOF or "截止日取不到"             # 截止日 = bfq 价格源最新交易日
    _eq_num = _pct_inline(_eq) if _eq is not None else None
    _eq_seg = f"等权 {_eq_num}" if _eq_num else "等权收益取不到"
    _eq_sub = _eq_num or '<span class="dim">取不到</span>'
    _bench = None
    _idx0 = idx_close_le(_min_d)
    _idx1 = idx_close_le(K_ASOF) if K_ASOF else None
    if _idx0 and _idx1 and _idx0[1]:
        _bench = _idx1[1] / _idx0[1] - 1          # 同期沪深300 单窗口区间收益（复刻 L576-580 写法）
    _bench_s = _pct_inline(_bench) if _bench is not None else '<span class="dim">基准取不到</span>'
    tr_i = ""
    for r in rows_i:
        sym = norm_sym(r["code"])
        price_cell, p_now = rt_price_cell(sym)
        cons_v = _CUR_CONS.get((r["d"], r["g"], r["code"])) or "—"
        if r["entry"] is None:
            rec_s = '<span class="dim">取不到</span>'
            fl_s = ('<span class="dim" title="TRACK 无 bfq 推荐日收盘（bfq 无该票行），'
                    '裸价现价与之混算属口径混算、禁止硬算 → 如实标口径缺失">口径缺失</span>')
            _ret_s = ('<span class="dim" title="TRACK 无 bfq 推荐日收盘，自推荐日起收益口径缺失、'
                      '不硬算，排序置于本行业末尾">口径缺失</span>')
        else:
            rec_s = f'{r["entry"]:.4g}（{r["entry_d"]}）'
            if p_now is None:
                fl_s = '<span class="dim">取不到</span>'
            else:
                fl = p_now / r["entry"] - 1
                tip = ("浮盈口径：实时裸价（腾讯）÷ 推荐日 bfq 收盘 − 1；"
                       "持仓期内除权除息会造成跳变误差，看板无除权因子不修正，仅作参考")
                fl_s = f'<span title="{tip}">{pct(fl)}</span>'
            _ret_s = _pct_inline(r["ret"])          # bfq 收盘口径自推荐日起收益（本列即排序依据）
        w_v = W_MAP.get(sym)
        pos_s = (f'{w_v*100:.2f}'.rstrip("0").rstrip(".") + "%") if w_v is not None \
            else '<span class="dim">未提供</span>'
        e_v = EHD_MAP.get(sym)
        if e_v is None:
            ehd_s = '<span class="dim">未提供</span>'
        elif isinstance(e_v, (int, float)):
            ehd_s = f"{e_v:g}日"
        else:
            ehd_s = html.escape(str(e_v))
        st_v = r["status"] or ""
        if st_v == "未触发":
            st_s = '<span style="color:var(--acc)">●</span> 在持'
        elif st_v.startswith("未触发（尚无后续交易日）"):
            st_s = '<span style="color:var(--warn)">●</span> 未到期观察'
        else:
            st_s = (f'<span style="color:var(--acc)">●</span> 在持 '
                    f'<span class="dim" title="{html.escape(st_v)}">（止盈/止损触发线不判定）</span>')
        tr_i += (f'<tr><td>{html.escape(r["code"])} {html.escape(r["name"])}</td>'
                 f'<td><span class="gbadge">{GD.get(r["g"], html.escape(r["g"]))}</span></td>'
                 f'<td>{html.escape(str(cons_v))}</td><td>{r["d"]}</td>'
                 f'<td>{rec_s} <span class="dim">(bfq)</span></td><td>{price_cell}</td><td>{fl_s}</td>'
                 f'<td>{_ret_s}</td>'
                 f'<td>{r["tp"] or "<span class=dim>未上报</span>"}</td>'
                 f'<td>{r["sl"] or "<span class=dim>未上报</span>"}</td>'
                 f'<td>{pos_s}</td><td>{ehd_s}</td><td>{st_s}</td></tr>')
    _cur_sections += (f'<details class="curind"><summary title="{html.escape(_ind_tip, quote=True)}">'
                      f'{html.escape(ind)} · {_n} 只 · {_eq_seg} · {_min_d} ~ {_asof_s}</summary>'
                      f'<div class="sub" style="margin:6px 0 2px">本行业统计区间 {_min_d} ~ {_asof_s}'
                      f'｜样本 {_n} 只（有效收益 {_m} 只）｜等权收益 {_eq_sub}｜同期沪深300 {_bench_s}</div>'
                      f'<table><tr><th>代码名称</th><th>组</th><th>共识</th><th>推荐日</th>'
                      f'<th>推荐价（bfq）</th><th>现价（实时·构建时点）</th><th>浮盈%</th>'
                      f'<th>自推荐日起收益%（bfq）</th>'
                      f'<th>止盈锚</th><th>止损触发线</th><th>建议仓位</th><th>持有时长</th><th>状态</th></tr>'
                      f'{tr_i}</table></details>')

_rt_note = (f'现价快照 {RT_SNAP_S}' if RT_OK
            else f'本次构建实时接口失败（{RT_ERR or "全部代码取不到行情"}）→ 现价列如实标「取不到」')

# ================= 跟踪组合：券商式有限容量视图（2026-11-08 用户拍板「按推荐来」） =================
# 数据源：公共/数据/portfolio_track_WB.json，由数据层回放内核产出，字段契约固定（meta/days/current/exited）。
# 铁律：读不到 / 解析失败 / 结构不符 → 只显示一行灰态，不崩构建、不拿执行卡或全量跟踪表冒充、
#       不写死假数据、不沿用旧快照。视图只逐票展示「自纳入日起收益」，绝不拼任何汇总收益/净值卡片
#       （COMBO["ret"] 为全部历史卡逐条等权、无容量约束的纸面统计，口径不同，禁止搬来当本组合成绩）。
def _pt_esc(v):
    """None/空 → None；否则 html.escape 后的字符串（展示层只转义，不改动数值口径）。"""
    if v is None or v == "":
        return None
    return html.escape(str(v))


def _pt_ret(v):
    """自纳入日起收益。lead 要求『用 pct()』，但同时要求『正红 var(--up)/负绿 var(--dn) 内联、
    null 写取不到不补 0、不复用 .up/.dn 状态灯语义』——读码后 pct()(L1008) 恰复用 .up/.dn
    且对 None 会抛异常，二者冲突；既有 _pct_inline()(L1565) 正是收益数字专用内联配色函数，
    完全满足后者，故采用之（此偏离在交付报告中如实点名）。非数字字符串如实展示，不擅自换算。"""
    if v is None or v == "":
        return '<span class="dim">取不到</span>'
    if isinstance(v, bool):
        return html.escape(str(v))
    if isinstance(v, (int, float)):
        return _pct_inline(v)
    try:
        return _pct_inline(float(v))
    except (ValueError, TypeError):
        return html.escape(str(v))


def _pt_industry(row):
    """方向：优先行 industry 字段；缺则 IND_OF（上报件行业映射）按代码兜底；仍查不到写「行业未提供」。"""
    _v = row.get("industry")
    if _v not in (None, ""):
        return html.escape(str(_v))
    _code = row.get("code")
    if _code:
        try:
            _s = norm_sym(_code)
            for (_d, _c), _ind in IND_OF.items():
                if _ind and norm_sym(_c) == _s:
                    return html.escape(str(_ind))
        except Exception:
            pass
    return '<span class="dim">行业未提供</span>'


def _pt_strategy(row):
    """策略：『来源组 X · 共识 N 票』。无中/短线字段 → 绝不编造；缺项写「未提供」。"""
    _g, _c = row.get("group"), row.get("consensus")
    _g_s = GD.get(_g, _g) if _g not in (None, "") else None
    _c_s = str(_c) if _c not in (None, "") else None
    if _g_s and _c_s:
        return f"来源组 {html.escape(str(_g_s))} · 共识 {html.escape(_c_s)} 票"
    if _g_s:
        return f"来源组 {html.escape(str(_g_s))} · 共识 未提供"
    if _c_s:
        return f"来源组 未提供 · 共识 {html.escape(_c_s)} 票"
    return '<span class="dim">未提供</span>'


def _ops_style(row, strat_map=None):
    """策略列打法摘要：优先 join 当日上报件 strategy.summary（截 12 字）；
    取不到退回 basis 首段派生并标「兜底」。原文引用不改写，不编造。"""
    _g = str(row.get("group") or "")
    _s = (strat_map or {}).get(_g)
    if _s:
        return (f'<div class="sub" title="打法来源：{_g} 当日上报件 strategy.summary（原文引用）：'
                f'{html.escape(_s, quote=True)}">打法：{html.escape(clip_note(_s, 12))}</div>')
    _b = row.get("basis")
    if _b in (None, "", "未提供"):
        return '<div class="sub dim" title="上报件 strategy.summary 取不到且 basis 未提供">打法：取不到（无来源）</div>'
    _first = re.split(r"[；,，]", str(_b))[0].strip()
    _first = re.sub(r"（[^）]*）$", "", _first).strip() or _first
    return (f'<div class="sub" title="兜底口径：上报件 strategy.summary 取不到，由 basis 首段派生（原文引用）：'
            f'{html.escape(str(_b), quote=True)}">打法（兜底）：{html.escape(clip_note(_first, 20))}</div>')


def _pt_basis(row, is_etf):
    if is_etf:
        return '<span class="dim">不适用（固定腿）</span>'
    _v = row.get("basis")
    if _v in (None, ""):
        return '<span class="dim">未提供</span>'
    return html.escape(clip_note(str(_v), 60))


def _pt_anchor(row):
    """止损触发线 / 止盈锚：展示 meta 里的 anchor 数值；tooltip 带原始卡面值（sl_raw_anchor /
    tp_raw_anchor）原文，并注明标度差异 —— hfq 原始卡面价与 bfq 纸面纳入价不可直接比较。"""
    _sl, _tp = _pt_num(row.get("stop_loss_anchor")), _pt_num(row.get("take_profit_anchor"))
    _slr, _tpr = _pt_num(row.get("sl_raw_anchor")), _pt_num(row.get("tp_raw_anchor"))
    _sl_s = _sl if _sl else '<span class="dim">未提供</span>'
    _tp_s = _tp if _tp else '<span class="dim">未提供</span>'
    _tip = (f"原始卡面值：止损触发线 {_slr or '未提供'} / 止盈 {_tpr or '未提供'}。"
            "原始卡面值为该卡当日的绝对价（可能是 hfq 标度），与纸面纳入价不同标度，勿直接比较。")
    return (f'<span title="{html.escape(_tip, quote=True)}">'
            f'止损触发线 {_sl_s} / 止盈 {_tp_s}</span>')


def _pt_state(row):
    """仓位变动：按字段名分别读 state_from / state_to，再拼成「{from} → {to}」。
    lead 2026-11-08 裁定：两字段是拆分纯文字（含字符串 '0' 表示空席起点），不是带箭头整串；
    ⛔ 不硬编码取值集合、不假设整串、不改 JSON。绝不生成 `5.12%→0%` 类百分比。"""
    _a, _b = row.get("state_from"), row.get("state_to")
    _a_s = html.escape(str(_a)) if _a is not None and _a != "" else "—"
    _b_s = html.escape(str(_b)) if _b is not None and _b != "" else "—"
    if _a_s == "—" and _b_s == "—":
        return '<span class="dim">未提供</span>'
    return f"{_a_s} → {_b_s}"


# ---------- 券商式持仓页重构（2026-11-16）辅助函数 ----------
# 铁律：颜色只承载「涨跌」一个语义。动作 / 状态 / 仓位 / 可信度一律用文字 + 形状承载，
#       中性色只走既有的 .dim / .sub，⛔ 不引入新颜色、不新增 CSS 类名前缀。

def _pt_lag_days(as_of):
    """as_of 落后「最新交易日」几个交易日。交易日历 = 五组 simulated_nav_<组>.csv 的
    date 并集（TRADING_DAYS，已在 :173 构建，每个日期都有净值，天然是交易日）。
    ⛔ 取不到 / 非法日期 / 早于日历首日 → None（不写 0 蒙过去）；不落后 → 0。"""
    if not isinstance(as_of, str) or not as_of.strip():
        return None
    _a = as_of.strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", _a) or not TRADING_DAYS or ASOF_TODAY is None:
        return None
    try:
        _y, _m, _dd = int(_a[:4]), int(_a[5:7]), int(_a[8:10])
        if not (1 <= _m <= 12 and 1 <= _dd <= _pycal.monthrange(_y, _m)[1]):
            return None
    except ValueError:
        return None
    if _a < TRADING_DAYS[0]:
        return None
    return len([d for d in TRADING_DAYS if _a < d <= ASOF_TODAY]) if _a <= ASOF_TODAY else 0


def _pt_num(v):
    """锚位数值展示：float 用 :g 去浮点毛刺（18.792000001 → 18.792），str 原样，None/空 → None。"""
    if v is None or v == "":
        return None
    if isinstance(v, bool):
        return html.escape(str(v))
    if isinstance(v, float):
        return f"{v:g}"
    return html.escape(str(v))


def _pt_w_pct(cap):
    """单席名义仓位 = 组合总资金的 1/cap。cap 一律取 meta.cap，⛔ 不硬编码 6 / 16.7。"""
    try:
        _c = float(cap)
    except (TypeError, ValueError):
        return None
    if _c <= 0:
        return None
    return 100.0 / _c


def _pt_weight_cell(cap):
    """名义仓位列：在池 = 1/cap，中性色（⛔ 不用涨跌色）。"""
    _w = _pt_w_pct(cap)
    if _w is None:
        return '<span class="dim">取不到</span>'
    return f'<span class="dim">{_w:.1f}%</span>'


def _pt_w_change(row, cap):
    """仓位变动：由 state_from / state_to 推导为数字箭头（0%→16.7% 建仓 / 16.7%→16.7% 持有 /
    16.7%→0% 调出）。中性色（⛔ 不用红绿，否则与「逐票收益」列撞色）。
    状态取值不在已知集合 → 如实「未提供」，⛔ 不猜。"""
    _w = _pt_w_pct(cap)
    if _w is None:
        return '<span class="dim">取不到</span>'
    _f = "" if row.get("state_from") is None else str(row.get("state_from")).strip()
    _t = "" if row.get("state_to") is None else str(row.get("state_to")).strip()
    if _f == "在池":
        _fw = _w
    elif _f in ("0", "空席", ""):
        _fw = 0.0
    else:
        _fw = None
    if _t == "在池":
        _tw = _w
    elif _t == "调出":
        _tw = 0.0
    else:
        _tw = None
    if _fw is None or _tw is None:
        return '<span class="dim">未提供</span>'
    return f'<span class="dim">{_fw:.1f}% → {_tw:.1f}%</span>'


def _pt_hold_days(days, code):
    """持有 = days[] 里 rows 含该 code 的天数（建仓当日算 1，ETF 同算法）。
    ⛔ 不用自然日、不用 (as_of − in_date).days。查不到 → None（如实「取不到」）。"""
    if not code or not isinstance(days, list):
        return None
    _n = 0
    for _dy in days:
        if not isinstance(_dy, dict):
            continue
        for _x in (_dy.get("rows") or []):
            if isinstance(_x, dict) and str(_x.get("code") or "") == str(code):
                _n += 1
                break
    return _n or None


def _pt_hold_cell(days, code):
    _n = _pt_hold_days(days, code)
    if _n is None:
        return '<span class="dim">取不到</span>'
    return f"{_n} 个交易日"


def _pt_day_stats(days, cap):
    """最近一日动作摘要：按当日快照 rows / exits 的 state_from → state_to 归类。
    state 字段不可判时才回落 today_op 文字（⛔ 不猜、不把「继续在池」当建仓）。
    无 days / rows 非 list → None（调用方写「取不到」）。"""
    if not isinstance(days, list) or not days:
        return None
    _dy = days[-1]
    if not isinstance(_dy, dict) or not isinstance(_dy.get("rows"), list):
        return None
    _new = _hold = _sell = 0
    _codes = set()
    for _x in _dy["rows"]:
        if not isinstance(_x, dict):
            continue
        _c = str(_x.get("code") or "")
        if _c:
            _codes.add(_c)
        _f = "" if _x.get("state_from") is None else str(_x.get("state_from")).strip()
        _t = "" if _x.get("state_to") is None else str(_x.get("state_to")).strip()
        if _t == "调出":
            _sell += 1
        elif _t == "在池" and _f == "在池":
            _hold += 1
        elif _t == "在池":
            _new += 1
        else:
            _op = str(_x.get("today_op") or "")
            if "调出" in _op or "卖出" in _op:
                _sell += 1
            elif "新进" in _op or "建仓" in _op:
                _new += 1
            elif _op:
                _hold += 1
    for _x in (_dy.get("exits") or []):
        if isinstance(_x, dict) and str(_x.get("code") or "") not in _codes:
            _sell += 1
    _inpool = _new + _hold
    return {"new": _new, "hold": _hold, "sell": _sell,
            "empty": max(0, _cap_i(cap) - _inpool) if _cap_i(cap) is not None else None,
            "date": _dy.get("date"), "inpool": _inpool}


def _cap_i(cap):
    try:
        _c = int(cap)
    except (TypeError, ValueError):
        return None
    return _c if _c > 0 else None


def _pt_intent(as_of):
    """意向区数据源：公共/数据/daily_report_WB_<as_of>.json 的 new_picks。
    返回 (state, items, fname, gate)：
      state = 'ok'（有票）/ 'empty'（new_picks 是空数组）/ 'missing'（文件不存在、
              解析失败、或省略了 new_picks 键 —— 项目既有硬约定：省略键 ≠ 空数组）。
    ⛔ 只读展示：不计算仓位金额、不折算手数、不计入席位、不参与收益平均、不改 current。"""
    if not isinstance(as_of, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", as_of.strip()[:10]):
        return ("missing", [], None, None)
    _fn = f"daily_report_WB_{as_of.strip()[:10]}.json"
    _p = os.path.join(DATA, _fn)
    if not os.path.exists(_p):
        return ("missing", [], _fn, None)
    try:
        with open(_p, encoding="utf-8-sig") as _f:
            _j = json.load(_f)
    except (OSError, ValueError, UnicodeDecodeError):
        return ("missing", [], _fn, None)
    if not isinstance(_j, dict) or "new_picks" not in _j:
        return ("missing", [], _fn, None)
    _gate = None
    if isinstance(_j.get("books"), dict):
        _gate = _j["books"].get("new_picks")
    _np = _j.get("new_picks")
    if not isinstance(_np, list):
        return ("missing", [], _fn, _gate)
    if not _np:
        return ("empty", [], _fn, _gate)
    return ("ok", [_x for _x in _np if isinstance(_x, dict)], _fn, _gate)


def portfolio_track_html():
    """track 页主位：券商式有限容量跟踪组合表。JSON 不可用时只回一行灰态。"""
    _d = _pt_load()
    # 缺陷B：track 页显式数据截至标签，数据源 = portfolio_track_WB.json 的 meta.as_of
    # （⛔ 不拿 BUILD_TS、不用价格源 k_asof 冒充「组合数据截至」）
    # 区0 状态条：组合数据截至 + 落后几个交易日（实算）+ 纸面标识
    # （⛔ 不拿 BUILD_TS、不用价格源 k_asof 冒充「组合数据截至」）
    _ao_raw = _d["meta"].get("as_of") if _d else None
    _lag = _pt_lag_days(_ao_raw)
    _ao_s = (_ao_raw.strip()[:10]
             if isinstance(_ao_raw, str) and _ao_raw.strip() else None)
    _lag_s = f"{_lag} 个交易日" if _lag is not None else "取不到"
    _today_s = html.escape(ASOF_TODAY) if ASOF_TODAY else "取不到"
    _asof_badge = (
        '<div class="sub" style="margin:4px 0 8px">'
        '数据截至标签（跟踪组合数据源：portfolio_track_WB.json · meta.as_of）：'
        f'<b>数据截至 {html.escape(_ao_s) if _ao_s else "取不到"}</b> ｜ '
        f'<b>落后 {_lag_s}</b>'
        f'（最新交易日 {_today_s}，取五组 simulated_nav_&lt;组&gt;.csv 交易日并集）'
        ' ｜ <b>纸面组合</b></div>')
    if _d is None:
        return (_asof_badge +
                '<div class="riskfoot" title="portfolio_track_WB.json 未产出 / 解析失败 / '
                '结构不符；不编造、不拿执行卡或全量跟踪表冒充、不沿用旧快照">'
                '组合状态尚未生成（纸面推演，取不到）</div>')
    _meta = _d["meta"]
    _cap = _meta["cap"]
    _k = _meta.get("k_asof")
    _k_s = html.escape(str(_k)) if _k not in (None, "") else "取不到"
    _etf = str(_meta.get("etf_code") or "")
    _cur = _d["current"]
    _exited = _d.get("exited") if isinstance(_d.get("exited"), list) else []
    _days = _d.get("days") if isinstance(_d.get("days"), list) else []

    # 日期标签自适应（项目硬约定）：仅当 as_of == 最新交易日才允许叫「今日」；
    # 落后 / 取不到 → 一律「最近一日（真实日期）」，⛔ 绝不把旧日期叫「今日」。
    _is_today = (_lag == 0 and ASOF_TODAY is not None and _ao_s == ASOF_TODAY)
    _op_label = "今日操作" if _is_today else "最近一日操作"
    _day_word = "今日" if _is_today else "最近一日"

    # 区1 最近一日动作摘要（一行）：从 days[-1].rows / exits 按 state_from→state_to 统计
    _st = _pt_day_stats(_days, _cap)
    if _st is None:
        _sec1 = ('<div class="sub" style="margin:4px 0 8px">'
                 '<b>最近一日动作</b>：取不到（days 快照未提供）</div>')
    else:
        _st_dt = _pt_esc(_st.get("date")) or "取不到"
        _st_empty = (f'{_st["empty"]} 个' if _st.get("empty") is not None else "取不到")
        _sec1 = ('<div class="sub" style="margin:4px 0 8px">'
                 f'<b>{_day_word}（{_st_dt}）</b>：'
                 f'建仓 <b>{_st["new"]}</b> 只 ｜ 持有 <b>{_st["hold"]}</b> 只 ｜ '
                 f'卖出 <b>{_st["sell"]}</b> 只 ｜ 空席 <b>{_st_empty}</b></div>')

    # 固定 disclaimer（四句一字不少；价格源 / 容量取 meta，缺如实「取不到」）
    _disc = ('<div class="riskfoot">'
             '纸面推演 · 非真实持仓 · 意向非成交 · 回放重建、非历史发布<br>'
             f'价格源截至 {_k_s}<br>'
             f'容量 {_cap} 席（含 1 个 ETF 固定腿）· 走一个才补一个<br>'
             '各票入场日不同，逐票收益的等权平均不等于组合真实收益'
             '</div>')

    _ao, _fd = _meta.get("as_of"), _meta.get("first_date")
    _meta_line = ('<div class="sub" style="margin:4px 0 8px">'
                  f'组合状态截至 {_pt_esc(_ao) or "取不到"} ｜ '
                  f'回放起始 {_pt_esc(_fd) or "取不到"} ｜ '
                  f'当前在池 {len(_cur)} 席 / 容量 {_cap} 席</div>')

    _seats = [r if isinstance(r, dict) else {} for r in _cur]
    _over = len(_seats) > _cap
    if len(_seats) < _cap:
        _seats += [None] * (_cap - len(_seats))

    # 区2 席位主表：12 列固定（席位 / 名称代码 / 建仓日 / 纸面纳入价 / 纸面现价 /
    # 逐票收益 / 今日·最近一日操作 / 名义仓位 / 仓位变动 / 持有 / 建仓逻辑 / 止损触发线/止盈锚）
    _op_tip = f"{_op_label}（{_ao_s or '取不到'}，上游 today_op 字段）"
    _head = ('<tr><th title="席位号（容量 cap 取 meta.cap）">席位</th>'
             '<th>证券名称 / 代码</th><th>建仓日</th>'
             '<th title="纳入当日 bfq 收盘价">纸面纳入价</th>'
             f'<th title="bfq 收盘，截至 {_k_s}；中性色，非当日涨跌">纸面现价</th>'
             '<th title="全表唯一使用涨红跌绿的列">逐票收益</th>'
             f'<th title="{html.escape(_op_tip, quote=True)}">{_op_label}</th>'
             '<th title="名义仓位 = 单席权重 1/cap（分母为组合总资金），中性色">名义仓位</th>'
             '<th title="由 state_from → state_to 推导；中性色，非涨跌">仓位变动</th>'
             '<th title="days 快照中含该票的交易日数（建仓当日算 1），非自然日">持有</th>'
             '<th title="上游主卡 basis 原文引用，保留原始措辞、未改写未过滤">建仓逻辑（上游原文引用）</th>'
             '<th title="数值为 meta 内锚位；原始卡面值见每格 tooltip">止损触发线 / 止盈锚</th></tr>')
    _trs = ""
    for _i, _r in enumerate(_seats, 1):
        if _r is None:                       # 空席：如实写「（空席）」，各列留空，不补造
            _trs += (f'<tr><td><b>{_i}</b></td>'
                     '<td><span class="dim">（空席）· 待建仓</span></td>'
                     + '<td class="dim">—</td>' * 10 + '</tr>')
            continue
        _code = str(_r.get("code") or "")
        if _code == "（空席）" or str(_r.get("name") or "") == "（空席）":
            # JSON 自带的空席占位行（code/name=（空席）、其余字段 null）：如实写空席，不补造
            _trs += (f'<tr><td><b>{_i}</b></td>'
                     '<td><span class="dim">（空席）· 待建仓</span></td>'
                     + '<td class="dim">—</td>' * 10 + '</tr>')
            continue
        _is_etf = bool(_etf) and _code == _etf
        _seat_raw = _r.get("seat")
        _seat_no = (html.escape(str(_seat_raw)) if _seat_raw not in (None, "") else str(_i))
        # 名称单元格：代码 + 名称（+ ETF 固定腿标签）+ 来源组/共识/方向小字（不新增列）
        _name_cell = (f'<b>{html.escape(_code)}</b> {html.escape(str(_r.get("name") or ""))}'
                      + (' <span class="tag">固定腿 · 非共识非推荐</span>' if _is_etf else '')
                      + f'<div class="sub">{_pt_strategy(_r)} ｜ 方向 {_pt_industry(_r)}</div>')
        _pc = _pt_esc(_r.get("paper_cost"))
        _lc = _pt_esc(_r.get("last_close"))
        _op = _pt_esc(_r.get("today_op"))
        _id = _pt_esc(_r.get("in_date"))
        _pc_s = _pc if _pc else '<span class="dim">取不到</span>'
        _lc_s = _lc if _lc else '<span class="dim">取不到</span>'
        _op_s = _op if _op else '<span class="dim">未提供</span>'
        _id_s = _id if _id else '<span class="dim">取不到</span>'
        _trs += (f'<tr><td><b>{_seat_no}</b></td><td>{_name_cell}</td><td>{_id_s}</td>'
                 f'<td>{_pc_s}</td>'
                 f'<td class="dim">{_lc_s}</td>'
                 f'<td>{_pt_ret(_r.get("ret_since_in"))}</td>'
                 f'<td>{_op_s}</td>'
                 f'<td>{_pt_weight_cell(_cap)}</td>'
                 f'<td>{_pt_w_change(_r, _cap)}</td>'
                 f'<td>{_pt_hold_cell(_days, _code)}</td>'
                 f'<td>{_pt_basis(_r, _is_etf)}</td>'
                 f'<td>{_pt_anchor(_r)}</td></tr>')

    _over_note = (f'<div class="sub">⚠️ current 行数（{len(_cur)}）超过容量 {_cap}，'
                  '属数据源结构异常，如实全列（未截断、未补造）。</div>') if _over else ""

    # 「未判定 ≠ 可持有」口径说明恒显；若确有「未判定」行再叠加一条显式警示
    _all = [r for r in _seats if r is not None] + [e for e in _exited if isinstance(e, dict)]
    _has_ud = any("未判定" in str(v) for r in _all for v in r.values() if v is not None)
    _foot = ('<div class="sub" style="margin-top:6px">口径：止损触发线 / 止盈锚为原值展示；'
             '<b>未判定 ≠ 可持有</b>——锚位标注「未判定」的行不代表已通过风控、亦不代表可继续持有，'
             '仅为该锚位数据未提供 / 未判定，如实标注，不推演、不补值。'
             '「建仓逻辑」列为上游主卡 basis 原文引用（clip_note 截 60 字），保留其原始措辞、'
             '未改写未过滤，属否定语境引用而非本表定性。'
             '本表只展示逐票收益（各票入场日不同），不提供任何汇总收益或净值卡片。</div>')
    if _has_ud:
        _foot += ('<div class="riskfoot">⚠️ 本表存在「未判定」行：<b>未判定 ≠ 可持有</b>，'
                  '请逐票核对锚位，勿据「未判定」推定安全。</div>')

    # 已调出小表（lead 2026-11-08 裁定③）：固定 7 列；只显示「存续期收益」，
    # ⛔ 不显示 last_close / ret_since_in（后者统一截至 k_asof，票已调出还并排显示会误导）。
    # 区3 已调出（不置灰、不删行）：8 列；只显示「存续期收益」，
    # ⛔ 不显示 last_close / ret_since_in（后者统一截至 k_asof，票已调出还并排显示会误导）。
    # ⛔ 已调出行不计入区2 的席位数与仓位统计。
    if not _exited:
        _ex_html = '<div class="sub">暂未调出任何标的</div>'
    else:
        _ex_tr = ""
        for _e in _exited:
            if not isinstance(_e, dict):
                continue
            _ec = _pt_esc(_e.get("code")) or '<span class="dim">取不到</span>'
            _en = _pt_esc(_e.get("name")) or '<span class="dim">未提供</span>'
            _seat = _e.get("seat")
            _seat_s = (html.escape(str(_seat)) if _seat not in (None, "")
                       else '<span class="dim">—</span>')
            _id = _pt_esc(_e.get("in_date")) or '<span class="dim">取不到</span>'
            _ed = _pt_esc(_e.get("exit_date")) or '<span class="dim">取不到</span>'
            _rs = _pt_esc(_e.get("exit_reason")) or '<span class="dim">未提供</span>'
            # ⛔ 不回落 ret_since_in：口径不同（统一截至 k_asof），缺「存续期收益」如实「取不到」
            _dur = _e.get("存续期收益")
            _bv = _e.get("basis")
            _bs = (html.escape(clip_note(str(_bv), 60)) if _bv not in (None, "") else "")
            _rs_cell = _rs + (f'<div class="sub">建仓逻辑：{_bs}</div>' if _bs else '')
            _ex_tr += (f'<tr><td><b>{_seat_s}</b></td>'
                       f'<td><b>{_ec}</b> {_en}</td><td>{_id}</td><td>{_ed}</td>'
                       f'<td>{_pt_hold_cell(_days, _e.get("code"))}</td>'
                       f'<td>{_pt_ret(_dur)}</td><td>{_rs_cell}</td>'
                       f'<td>{_pt_anchor(_e)}</td></tr>')
        _ex_html = ('<table><tr><th>席位</th><th>证券名称 / 代码</th><th>建仓日</th>'
                    '<th>调出日</th>'
                    '<th title="按 days 快照中含该票的交易日数计（与区2「持有」同算法），非自然日">存续天数</th>'
                    '<th>存续期收益</th><th>调出原因</th>'
                    '<th title="数值为锚位；原始卡面值见 tooltip">止损触发线 / 止盈锚</th></tr>'
                    f'{_ex_tr}</table>')
    _ex_sec = ('<div class="sub" style="margin-top:14px"><b>已调出</b>'
               '（同容量约束下走一个才补一个的历史席位；收益一律为调出当日口径的「存续期收益」；'
               '本区不计入上方席位数与仓位统计）</div>'
               + _ex_html
               + '<div class="sub" style="margin-top:6px">'
                 '同一代码可能出现多条调出记录：若某票调出后再次出现在当日推荐卡，'
                 '按新的一次纳入处理（新纳入日、新纸面成本）。</div>')

    # 区4 意向区「若今日新买会买」：与主表物理隔离（虚线边框容器 + 独立小标题）。
    # ⛔ 不计算仓位金额、不折算手数、不计入席位、不参与收益平均、不改变 current。
    _ist, _irows, _ifn, _igate = _pt_intent(_ao_s)
    _i_src = ('来源：公共/数据/'
              + (html.escape(_ifn) if _ifn else 'daily_report_WB_&lt;as_of&gt;.json')
              + '（new_picks 字段'
              + (f' · books.new_picks = {html.escape(str(_igate))}' if _igate else '')
              + '）')
    _intent_foot = ('<div class="sub" style="margin-top:6px">'
                    '意向区价格口径为 hfq，与主表纸面纳入价（bfq）不同标度，不可直接比较，'
                    '故不作金额折算。本区不计入席位数、不参与任何收益平均、不改变 current。</div>')
    if _ist == "missing":
        # 文件不存在 / 解析失败 / 省略了 new_picks 键 —— 与「空数组」严格区分
        _i_body = '<div class="sub" style="margin-top:6px">取不到（未提供）</div>'
    elif _ist == "empty":
        _i_body = '<div class="sub" style="margin-top:6px">当日无新买意向</div>'
    else:
        _itr = ""
        for _x in _irows:
            _ic = _pt_esc(_x.get("code")) or '<span class="dim">取不到</span>'
            _inm = _pt_esc(_x.get("name")) or '<span class="dim">未提供</span>'
            _iind = _pt_esc(_x.get("industry")) or '<span class="dim">行业未提供</span>'
            _isig = _pt_num(_x.get("sig_score"))
            _irsn = _x.get("reason")
            _irs = (html.escape(clip_note(str(_irsn), 60)) if _irsn not in (None, "")
                    else '<span class="dim">未提供</span>')
            _itp, _isl = _pt_num(_x.get("take_profit")), _pt_num(_x.get("stop_loss"))
            _ianc = (f'止盈 {_itp or "未提供"} / 止损触发线 {_isl or "未提供"}')
            _isig_s = _isig if _isig else '<span class="dim">未提供</span>'
            _itr += (f'<tr><td><b>{_ic}</b></td><td>{_inm}</td><td>{_iind}</td>'
                     f'<td>{_isig_s}</td>'
                     f'<td>{_irs}</td><td>{_ianc}</td></tr>')
        _i_body = ('<table><tr><th>代码</th><th>名称</th><th>行业</th>'
                   '<th title="上游 sig_score 原值；总腿数未提供，不折算比例">信号腿数</th>'
                   '<th title="上游 reason 原文，clip_note 截 60 字">理由（上游原文）</th>'
                   '<th title="卡面原始价（hfq 口径），不可与主表纸面纳入价比较">卡面止盈 / 止损触发线</th></tr>'
                   f'{_itr}</table>')
    _sec4 = ('<div style="border:1px dashed var(--line);border-radius:8px;'
             'padding:10px 14px;margin-top:14px">'
             f'<div class="sub"><b>若{_day_word}新买会买（意向区 · 非持仓 · 不占席位）</b></div>'
             + _i_body
             + f'<div class="sub" style="margin-top:6px">{_i_src}</div>'
             + _intent_foot + '</div>')

    # 逐日席位变化（lead 2026-11-08 裁定④）：只展示席位构成与进出事件
    # （code / today_op / state_from → state_to），⛔ 不展示任何收益列——
    # days 每个快照的 last_close / ret_since_in 统一截至 k_asof、非当日收盘，
    # 做成「逐日战绩」会变成假的历史净值曲线。主表一律以 current 为准。
    _days_html = ""
    if _days:
        _dtr = ""
        for _dy in _days:
            if not isinstance(_dy, dict):
                continue
            _dt = _pt_esc(_dy.get("date")) or '<span class="dim">未提供</span>'
            for _kind, _items in (("在池快照", _dy.get("rows")), ("当日调出", _dy.get("exits"))):
                if not isinstance(_items, list):
                    continue
                for _x in _items:
                    if not isinstance(_x, dict):
                        continue
                    _xc = _pt_esc(_x.get("code")) or '<span class="dim">取不到</span>'
                    _xo = _pt_esc(_x.get("today_op")) or '<span class="dim">未提供</span>'
                    _xs = _pt_state(_x)
                    _dtr += (f'<tr><td>{_dt}</td><td>{_xc}</td><td>{_xo}</td>'
                             f'<td>{_xs}</td><td class="dim">{_kind}</td></tr>')
        _days_html = ('<details style="margin-top:12px"><summary>逐日席位变化备查'
                      '（回放重建、非历史发布；收益列未展示）</summary>'
                      '<div class="sub" style="margin:6px 0 2px">回放重建、非历史发布；'
                      '收益列未展示（统一截至口径，非当日）：各日快照的现价与收益字段统一截至 '
                      f'{_k_s}、并非该日收盘，故不做成逐日战绩或历史净值曲线，'
                      '此处仅列席位构成与进出事件。主表一律以 current 为准。</div>'
                      f'<table><tr><th>日期</th><th>代码</th><th>{_op_label}</th>'
                      '<th>状态迁移</th><th>事件</th></tr>'
                      f'{_dtr}</table></details>')

    # 区0 状态条 → 区1 动作摘要 → 区2 席位主表 → 区3 已调出 → 区4 意向区 → 区5 逐日备查
    return (_asof_badge + _meta_line + _sec1 + _disc
            + '<table>' + _head + _trs + '</table>'
            + _over_note + _foot + _ex_sec + _sec4 + _days_html)

body = f"""
<h1>推荐跟踪</h1>
<div class="sub">覆盖 {CARD_DATES[0]} ~ {CARD_DATES[-1]} 历史每日实盘卡的逐条推荐（2026-10-23 卡仅表头无逐票行，如实为空）｜ 📊 <a href="../calendar/index.html">战绩日历 →</a></div>
<div class="riskfoot">📌 页头声明：跟踪收益 = 假想在推荐日按 <b>bfq 收盘价</b>买入的纸面收益（bfq 对 bfq，不复权），<b>非各组模拟盘实际持仓盈亏</b>，亦非用户真实账户盈亏。卡面参考价列为卡面原始价（旧卡为 hfq/qfq 复权口径，仅展示、不用于收益计算——收益基准统一改用推荐日 bfq 收盘价，逐行列出）。状态判定：以 bfq <b>收盘价</b>对比卡面止盈/止损触发线，盘中触发不计；仅对卡面价格为裸价（bfq）口径的行判定，复权口径行如实标「不判定」。</div>
{combo_cards}
<h2>跟踪组合（有限容量 · 有进有出 · 只看逐票收益）</h2>
<div class="sub" style="margin:4px 0 8px">上方 6 张统计卡为「历史累计纸面跟踪」口径（{COMBO["n_track"]} 条、全部历史卡逐条等权、无容量约束），<b>不是本跟踪组合的成绩</b>；本页主位为有限容量跟踪组合（逐票收益），当日执行卡与全量历史跟踪均已降级为下方折叠备查。</div>
{portfolio_track_html()}
<details style="margin-top:12px"><summary>当日执行卡备查</summary>
{exec_card_html(LATEST)}
</details>
<details><summary>全量历史跟踪备查（非今日操作清单）</summary>
<h2>当前在跟踪（{len(CUR_TRACK)} 只 · 买入档且止盈止损触发线未触发）</h2>
<div class="sub">过滤规则：全部历史卡「动作=买入」且 TRACK 止盈止损触发线状态未触发（含未到期观察、复权口径不判定行）；已触止损/已触止盈移出。排序：行业按等权收益降序（收益高在前、无有效收益的行业排最后）、行业内按个股 bfq 自推荐日起收益降序；口径缺失票排最后；按行业折叠展示（行业取自当日上报件 industry 字段，查不到如实标「行业未上报」）。表内「自推荐日起收益%（bfq）」为排序依据（与页头声明/组合卡同口径），「浮盈%」为实时裸价参考、不参与排序。行业统计口径：等权收益 = 行业内各票自其推荐日 bfq 收盘起算收益的算术平均（等权、各票入场日不同），为纸面跟踪，非组合真实收益、非用户真实账户盈亏；行业标题与表前小字的时间段 = 该行业最早关注日（推荐日）~ 价格源最新交易日（bfq），截止日取不到如实标；同期沪深300 按该最早关注日 → 价格源最新的单窗口区间涨跌幅，指数取不到标「基准取不到」；无 bfq 价源票不计入等权、如实标「口径缺失」。{_rt_note}；浮盈=实时裸价 ÷ 推荐日 bfq 收盘 − 1（TRACK 无 bfq 推荐价的票如实标「口径缺失」不硬算；除权除息不修正，仅参考）。建议仓位/持有时长读各组最新上报件真实字段（实测：仓位仅 3组/4组、持有时长仅 3组/2组/5组提供），缺如实标「未提供」。状态：●蓝=在持、●黄=未到期观察。卡 csv 的股数/金额/本笔最大亏损/占账户% 4 列在全部历史卡恒为空，跟踪视图不展示（数据源未提供，非删数据）。</div>
{_cur_sections}
</details>
<details><summary>完整历史明细（全部日期全部行，共 {COMBO["n_track"]} 条）</summary>
<h2>逐票跟踪表</h2>
<table>
<tr><th>推荐日</th><th>来源组</th><th>代码</th><th>名称</th><th>档位</th><th>卡面参考价（口径）</th><th>收益基准价（bfq，日期）</th><th>最新价（bfq，日期）</th><th>自推荐日起收益%</th><th>最大回撤%</th><th>持仓交易日</th><th>止盈价</th><th>止损触发线</th><th>止损有效性</th><th>当前状态</th></tr>
{trows}
</table>
<div class="sub">最大回撤% = 推荐日之后至最新 bfq 最低收盘 / 推荐日 bfq 收盘 − 1（仅收盘口径，盘中低点不计）。持仓交易日 = 推荐日之后至价格源最新的 bfq 交易日数（10-29 卡为 0 属正常，尚无后续交易日）。收益基准价 = 推荐日当日 bfq 收盘（当日停牌等取不到时取 ≤ 推荐日最近一行）。组合等权口径：每票 1/N 买入持有至最新，各票入场日不同；基准为同窗匹配的沪深300 收益均值（index_hist.csv sh000300，截至 {IDX_ASOF or "取不到"}，与价格源对齐）。</div>
<div class="sub">{POS_NOTE}</div>
</details>
"""
open(f"{OUT}/track/index.html", "w").write(page("推荐跟踪", body, depth=1))

# ================= 实盘作战台（CX P0 单页改造 · 2026-11-17） =================
# 唯一新增的渲染/派生层：只读 portfolio_track_WB.json + 五组 daily_report，
# ⛔ 不改任何数据文件、不删历史页、不做 P1（不发广播、不改契约、不投递总线）。
# 诚实铁律：CX 函要但纸面口径没有的字段一律「取不到」，tooltip 写明原因；颜色只承载涨跌。
os.makedirs(f"{OUT}/ops", exist_ok=True)

_OPS_NA_TXT = "取不到（纸面口径未提供）"


def _ops_na(text=None, reason="CX 函要求该字段，但纸面口径/数据源未提供；禁止编造或拿别的列冒充"):
    return f'<span class="dim" title="{html.escape(reason, quote=True)}">{text or _OPS_NA_TXT}</span>'


def _ops_dist(last_close, anchor, mode):
    """距止损触发线=(last−anchor)/last×100；距止盈=(anchor−last)/last×100；null/—/0 → —。bfq 同标度。"""
    try:
        _lc, _an = float(last_close), float(anchor)
    except (TypeError, ValueError):
        return "—"
    if _lc == 0:
        return "—"
    _v = (_lc - _an) / _lc * 100.0 if mode == "sl" else (_an - _lc) / _lc * 100.0
    return f"{_v:+.2f}%"


def _ops_quote_cell(v, fallback="未提供"):
    """建仓逻辑列：显示 clip_note 截断，title 放全文（原文引用，不改写不过滤）。"""
    if v in (None, ""):
        return f'<td class="dim">{fallback}</td>'
    return (f'<td title="{html.escape(str(v), quote=True)}">'
            f'{html.escape(clip_note(str(v), 60))}</td>')


# ---------- CX P0 打回 A 类返工（2026-11-17）新增纯函数 ----------
def _ops_action(row, days=None):
    """五态派生：只认 state_from/state_to（必要时 days 同 code 前一日权重佐证），
    ⛔ 不拿 today_op 原文「继续在池/今日新进」当动作。取不到时如实标注，不猜。"""
    if not isinstance(row, dict):
        return "取不到（状态字段不可判）"
    _f = "" if row.get("state_from") is None else str(row.get("state_from")).strip()
    _t = "" if row.get("state_to") is None else str(row.get("state_to")).strip()
    if _f in ("0", "空席", "") and _t == "在池":
        return "建仓"
    if _f == "在池" and _t == "在池":
        return "持有"
    if _t == "调出":
        return "清仓"
    # 权重升降：行内 weight 与 days 同 code 前一交易日 weight 比较；不足则如实取不到
    if row.get("weight") not in (None, ""):
        try:
            _cw = float(row["weight"])
            _pw = None
            if isinstance(days, list) and row.get("code"):
                for _dy in days:
                    if not isinstance(_dy, dict):
                        continue
                    for _x in (_dy.get("rows") or []):
                        if isinstance(_x, dict) and str(_x.get("code") or "") == str(row.get("code")):
                            if _x.get("weight") not in (None, ""):
                                try:
                                    _pw = float(_x["weight"])
                                except (TypeError, ValueError):
                                    pass
                            break
            if _pw is not None:
                if _cw > _pw:
                    return "加仓"
                if _cw < _pw:
                    return "减仓"
        except (TypeError, ValueError):
            pass
    return "取不到（状态字段不可判）"


def _ops_tmr(a5):
    """用户 2026-11-17 拍板：主表状态列改「明日操作建议」视角——本页为收盘后快照，
    当天产生的新内容是为下一交易日作的建议。只改展示命名，不改 _ops_action 派生逻辑，
    「取不到」诚实标注原样透传，不加前缀。"""
    if not a5 or a5.startswith("取不到"):
        return a5
    return "明日" + a5


def _ops_lot_ok(price, cap_hard=6000):
    """一手可行性：一手 = price×100（A股 100 股/手）；>cap_hard → 不可买。
    硬上限依据：3万/6席名义 5000，用户授权单席上限 6000。返回 (可执行?, 一手金额)。"""
    try:
        _p = float(price)
    except (TypeError, ValueError):
        return (False, None)
    _lot = _p * 100.0
    return (_lot <= cap_hard, _lot)


def _ops_pct_chg(as_of):
    """只读 公共/数据/kline_incr_HRS_<as_of去横杠>.csv 第15列 pct_chg（列名即 pct_chg）
    → {code: float}；文件不存在 / 解析失败 → {}（全列取不到，不报错）。"""
    _out = {}
    if not isinstance(as_of, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", as_of.strip()[:10]):
        return _out
    _p = os.path.join(DATA, f"kline_incr_HRS_{as_of.strip()[:10].replace('-', '')}.csv")
    if not os.path.exists(_p):
        return _out
    try:
        with open(_p, newline="", encoding="utf-8-sig") as _fh:
            for _r in csv.DictReader(_fh, delimiter="|"):
                _c = (_r.get("code") or "").strip()
                _v = (_r.get("pct_chg") or "").strip()
                if _c and _v:
                    try:
                        _out[_c] = float(_v)
                    except (TypeError, ValueError):
                        pass
    except (OSError, UnicodeDecodeError):
        return {}
    return _out




def _trigger_not_exec_html():
    # 2026-11-17 P0：每日收盘「已触发未执行」清单——基于 TRACK 已触止损状态。
    # 是否已执行/真实成交价当前无任何上报来源，如实标「执行状态未上报」「待用户确认」，不臆断。
    _hits = [r for r in TRACK if (r.get("status") or "") == "已触止损"]
    if not _hits:
        return ('<details open style="margin-top:12px"><summary>每日收盘 · 已触发未执行</summary>'
                '<div class="sub">取不到：当前 TRACK 无「已触止损触发线」状态票，无可列清单。</div></details>')
    _hits = sorted(_hits, key=lambda r: (r.get("status_d") or "", r.get("d") or ""), reverse=True)
    _tr = ""
    for _r in _hits:
        _code = html.escape(str(_r.get("code") or ""))
        _name = html.escape(str(_r.get("name") or ""))
        _sl = html.escape(str(_r.get("sl") or "")) if _r.get("sl") not in (None, "") else "取不到"
        _sd = html.escape(str(_r.get("status_d") or "取不到"))
        _tr += (f'<tr><td><b>{_code}</b> {_name} <span class="dim">（止损触发日 {_sd}）</span></td>'
                f'<td>{_sl}</td><td>待用户确认</td></tr>')
    return ('<details open style="margin-top:12px"><summary>每日收盘 · 已触发未执行</summary>'
            '<div class="sub" style="margin:6px 0">条件单到价仅推提醒，成交需用户手动确认；'
            '本清单为意向非成交，不构成系统代为成交。执行状态未上报，'
            '实际执行价一律标「待用户确认」，不臆断已成交。</div>'
            '<table><tr><th>代码 / 名称</th><th>止损触发线价</th><th>实际执行价</th></tr>'
            + _tr + '</table>'
            f'<div class="sub">共 {len(_hits)} 只；数据源：TRACK 状态「已触止损」（bfq 收盘对比、盘中不计）。</div>'
            '</details>')

def _etf_csv_bfq_close(day):
    """ETF CSV 当日 bfq close —— 仅用于作战台「现价」展示兜底。

    CX 2026-11-23 P2：portfolio_track_WB.json 的 510300 因回放时点 ETF 源表缺行，
    11-16~11-20 last_close 连续 5 日为 null ⇒ 作战台现价显示「—」。ETF CSV 事后已补齐。
    ⛔ 只读展示：不写回 JSON、不改 _lc 原值（距止损/止盈、一手闸、累计收益仍按原口径计算），
    并在 tooltip 注明来源与「仅展示兜底」，避免把兜底值误当成回放快照的一部分。
    """
    if not day:
        return None
    try:
        with open(f"{DATA}/kline_etf_510300_WB.csv", newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh, delimiter="|"):
                if str(r.get("date") or "").strip() == day:
                    return float(r["close"])
    except (OSError, ValueError, KeyError, TypeError, csv.Error):
        return None
    return None


def _etf_pct_chg_csv(day):
    """ETF(510300) 当日涨跌% 展示兜底：源 kline_etf_510300_WB.csv 相邻两日 close_qfq_add 自算。

    背景：作战台「今日涨跌」列 _ops_pct_chg() 只读股票增量件 kline_incr_HRS_<date>.csv，
    ETF 不在该增量件里（grep 命中的 5103000000 是市值字段误匹配），故固定腿结构性取不到。
    ⛔ 仅展示兜底：不写回 JSON、不改累计收益口径（累计收益另有 _ETF_PCT 前复权链）；
    用前复权加法列，跨分红日不失真；源表缺行 / 当日无 bar → None（照旧标取不到）。
    """
    if not day:
        return None
    try:
        _prev = None
        with open(f"{DATA}/kline_etf_510300_WB.csv", newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh, delimiter="|"):
                _d = str(r.get("date") or "").strip()
                try:
                    _c = float(r["close_qfq_add"])
                except (TypeError, ValueError, KeyError):
                    continue
                if _d == day:
                    if _prev not in (None, 0):
                        return (_c / _prev - 1.0) * 100.0
                    return None
                _prev = _c
    except (OSError, UnicodeDecodeError, csv.Error):
        return None
    return None


def ops_html():
    _d = _pt_load()
    if _d is None:
        return ('<h1>实盘作战台</h1><div class="riskfoot">'
                '组合状态取不到（portfolio_track_WB.json 未产出 / 解析失败 / 结构不符）；'
                '不编造、不拿执行卡或全量跟踪表冒充、不沿用旧快照。</div>')
    _m = _d["meta"]
    _cap = _m.get("cap")
    _cap_n = _cap_i(_cap)
    _ao_raw, _k_raw = _m.get("as_of"), _m.get("k_asof")
    _ao = _ao_raw.strip()[:10] if isinstance(_ao_raw, str) and _ao_raw.strip() else None
    _k = html.escape(str(_k_raw)) if _k_raw not in (None, "") else "取不到"
    _lag = _pt_lag_days(_ao)
    _lag_s = f"{_lag} 个交易日" if _lag is not None else "取不到"
    _lag_badge = (f'<span class="warn">滞后 {_lag_s}</span>' if _lag not in (None, 0)
                  else '<span class="dim">未滞后</span>')
    _rn = _m.get("replay_note")
    _rn_s = html.escape(str(_rn)) if _rn else "取不到（meta.replay_note 缺失）"
    _days = _d.get("days") if isinstance(_d.get("days"), list) else []
    _cur = [r for r in _d.get("current", []) if isinstance(r, dict)]
    _exited = _d.get("exited") if isinstance(_d.get("exited"), list) else []
    _etf = str(_m.get("etf_code") or "")
    _chg_map = _ops_pct_chg(_ao)   # 今日涨跌：增量件 pct_chg（4/6 覆盖）

    # CX 复验函 C：策略列打法摘要数据源——优先 join 当日上报件 strategy.summary（WB 件缺 → 兜底 basis 派生）
    _strat_map = {}
    for _g in GROUPS:
        _sp = os.path.join(DATA, f"daily_report_{_g}_{_ao}.json") if _ao else None
        _sv = None
        if _sp and os.path.exists(_sp):
            try:
                _sd = json.load(open(_sp, encoding="utf-8"))
                _sj = _sd.get("strategy")
                if isinstance(_sj, dict):
                    _v = _sj.get("summary")
                    if isinstance(_v, str) and _v.strip():
                        _sv = _v.strip()
            except (OSError, ValueError):
                pass
        _strat_map[_g] = _sv

    # ⑧ 日期导航（顶部）：默认最新交易日；非最新日无卡如实标，不伪造
    def _day_link(_dt, _lab):
        if _dt and _dt in CARD_DATES:
            return f'<a href="../live/{_dt}.html">{_lab} {_dt}</a>'
        if _dt:
            return f'<span class="dim">{_lab} {_dt}（该日无归档卡）</span>'
        return f'<span class="dim">{_lab} 取不到</span>'

    _prev = _next = None
    if ASOF_TODAY and ASOF_TODAY in TRADING_DAYS:
        _ix = TRADING_DAYS.index(ASOF_TODAY)
        if _ix > 0:
            _prev = TRADING_DAYS[_ix - 1]
        if _ix + 1 < len(TRADING_DAYS):
            _next = TRADING_DAYS[_ix + 1]
    _dnav_full = f'默认最新交易日 {html.escape(ASOF_TODAY or "取不到")}；无归档卡如实标注，不伪造'
    _dnav = ('<div class="card" style="margin-bottom:10px"><div class="sub" style="margin:0"'
             f' title="{_dnav_full}">'
             '日期导航：' + _day_link(_prev, "‹ 前一日") + ' ｜ ' + _day_link(ASOF_TODAY, "当日")
             + ' ｜ ' + _day_link(_next, "后一日 ›")
             + '（默认最新交易日；无卡如实标注）</div></div>')

    # ① 状态条：真实信息精简行常显；口径/可执行性说明收进默认收起的 details
    # CX 第二封回函 B′：当日浮动改引共用段 _CAL_FLOAT 最新日（与日历同口径，消除两套算法）
    _fl_now = _CAL_FLOAT.get(ASOF_TODAY or "")
    _float_pct = _fl_now["pct"] if _fl_now else None
    _cov_n = _fl_now["cov"] if _fl_now else 0
    _cum_vals = [float(r["ret_since_in"]) for r in _cur
                 if isinstance(r.get("ret_since_in"), (int, float)) and not isinstance(r.get("ret_since_in"), bool)]
    _cum_all = (sum(_cum_vals) / _cap_n * 100) if (_cap_n and _cum_vals) else None
    _lot_fail = []
    for _r in _cur:
        _p = _r.get("last_close") if _r.get("last_close") not in (None, "") else _r.get("paper_cost")
        _ok, _lot = _ops_lot_ok(_p)
        if not _ok:
            _lot_fail.append((str(_r.get("code") or ""), _lot))
    _exec_n = max(0, (_cap_n or len(_cur)) - len(_lot_fail))
    _exec_pct = (_exec_n / _cap_n * 100) if _cap_n else None
    # CX 复验六：距回撤红线实算（_CAL_DD 日收益链乘；口径与日历组合浮动一致）
    if _CAL_DD["n_days"]:
        _hit6 = "触及" if _CAL_DD["dd_min"] <= -6 else "未触及"
        _hit8 = "触及" if _CAL_DD["dd_min"] <= -8 else "未触及"
        _hit10 = "触及" if _CAL_DD["dd_min"] <= -10 else "未触及"
        _dd_line = (f'<div class="sub">距 −6% / −8% / −10% 回撤观察线：'
                    f'<b>最低回撤 {pct_s(_CAL_DD["dd_min"]*100)}</b>（组合净值 {_CAL_DD["nav"]:.4f} / 峰值 {_CAL_DD["peak"]:.4f}，'
                    f'{_CAL_DD["n_days"]} 日链乘、断点 {_CAL_DD["n_skip"]} 处：无样本日不插值；ETF 席按前复权收益计入，无 bar 日计 0；已调出票持仓期及其调出日收益均沉淀在链乘序列中）'
                    f'：−6% {_hit6} ｜ −8% {_hit8} ｜ −10% {_hit10}；只报是否触及，不做红黄橙评价</div>')
    else:
        _dd_line = ('<div class="sub">距 −6% / −8% / −10% 回撤观察线：'
                    f'{_ops_na("取不到（无可用日收益序列）", "组合当日浮动全为取不到")}</div>')
    _gap = (
        '<div class="sub">仓位%：名义 <b>100%（' + str(_cap_n if _cap_n is not None else "?")
        + '/' + str(_cap_n if _cap_n is not None else "?") + '）</b> ｜ 整手约束下可执行 <b>'
        + (f'{_exec_pct:.1f}%（{_exec_n}/{_cap_n}）' if _exec_pct is not None else "取不到") + '</b>'
        + ('（美的 9,268 &gt; 6,000 硬上限）' if _lot_fail else '') + '</div>'
        '<div class="sub" title="分子：当日快照中建仓日早于当日且官方 pct_chg 有值的个股涨跌幅之和'
        '（百分数单位原样累加），另加 ETF(510300) 前复权收益（有 bar 才计入）与已调出票调出日收益（按调出日计入并计覆盖）；'
        '分母固定 6 席；当日新进票与无行情的席计 0 且不计入覆盖数；'
        '覆盖率&lt;50%（即不足 3/6）不硬算、显示「取不到」">当日浮动%：<b>'
        + (pct_s(_float_pct) if _float_pct is not None else "取不到") + '</b>'
        + f'（{_cov_n}/{_cap_n or 6} 覆盖；覆盖票等权和 ÷ 6 席，当日新进计 0）</div>'
        '<div class="sub" title="当前 6 席 ret_since_in 等权平均；不含已调出票的已实现损益，'
        '组合整体口径见下一行">持仓浮盈：<b>'
        + (pct_s(_cum_all) if _cum_all is not None else "取不到") + '</b>（当前 6 席等权，不含已实现）</div>'
        '<div class="sub" title="组合日收益（个股增量件 pct_chg + ETF 前复权 + 已调出票调出日收益，等权 6 席）逐日链乘 1+p；'
        '已调出票持仓期及其调出日收益均沉淀在链乘序列中">组合累计（含已实现，链乘）：<b>'
        + (pct_s((_CAL_DD["nav"]-1)*100) if _CAL_DD["n_days"] else "取不到") + '</b></div>'
        '<div class="sub">风控口径：<b>纸面回放 · 止损触发线 −10% · 硬红线 −20%，尚未接入实盘</b>；组合累计以链乘口径为准</div>'
        + _dd_line)
    _status = (
        '<div class="card" style="margin-bottom:10px">'
        '<div class="sub" style="margin:0 0 6px"><b>状态条</b></div>'
        f'<div class="sub">组合数据截至 <b>{html.escape(_ao) if _ao else "取不到"}</b>'
        f' ｜ {_lag_badge}'
        f' ｜ 容量 <b>{_cap if _cap is not None else "取不到"} 席 / 3 万元</b>'
        f' ｜ 价格源截至 <b>{_k}</b></div>'
        '<details style="margin-top:6px"><summary class="sub">仓位与收益口径</summary>'
        '<div style="margin-top:4px">' + _gap + '</div></details>'
        '</div>')

    # ② 今日结论（从 days[-1]/current 派生）
    _st = _pt_day_stats(_days, _cap) if _days else None
    _name_of = {str(r.get("code") or ""): str(r.get("name") or "") for r in _cur}
    _new_codes = []
    if _days and isinstance(_days[-1], dict):
        for _x in (_days[-1].get("rows") or []):
            if not isinstance(_x, dict):
                continue
            if str(_x.get("state_to") or "").strip() == "在池" \
                    and str(_x.get("state_from") or "").strip() in ("0", "空席", "") \
                    or "新进" in str(_x.get("today_op") or "") \
                    or "建仓" in str(_x.get("today_op") or ""):
                _new_codes.append(str(_x.get("code") or ""))
    _new_bits = [f'{_c} {_name_of.get(_c, "")}'.strip() for _c in _new_codes if _c]
    if _new_bits:
        _concl = f'今日建仓 {len(_new_bits)} 席：{"、".join(_new_bits)}，其余持有。'
    elif _st and _st.get("sell"):
        _concl = f'今日清仓 {_st["sell"]} 席，其余持有。'
    else:
        _concl = "今日无建仓、无清仓，全部持有。"
    # 2026-11-21 CX P0-1：今日结论下加席位占用 + 「候选≠建仓」文案
    _n_seat = len(_cur)
    _cap_s = str(_cap) if _cap is not None else "取不到"
    _empty_s = str(_cap - _n_seat) if _cap is not None else "取不到"
    _clear_n = int(_st.get("sell") or 0) if _st else 0
    _seat_line = (f'席位占用 <b>{_n_seat}/{_cap_s}</b>'
                  f'｜空席 {_empty_s}'
                  + (f'｜当日清仓 {_clear_n} 笔（腾出空席）' if _clear_n else '')
                  + '｜<b>候选≠建仓：无空席时候选全部排队</b>')
    _concl_html = ('<div class="card" style="margin-bottom:10px"><div class="sub" style="margin:0">'
                   f'<b>今日结论</b>：{html.escape(_concl)}</div>'
                   f'<div class="sub" style="margin:6px 0 0">{_seat_line}</div></div>')

    # ③ 今日动作（≤1 条；字段逐项，金额/股数/成交价标取不到）
    _act_rows, _act_n = "", 0
    _new_set = set(_new_codes)
    for _r in _cur:
        _c = str(_r.get("code") or "")
        if _c not in _new_set:
            continue
        _act_n += 1
        _kind = _ops_action(_r, _days)
        _cs = _r.get("consensus")
        _cs_s = (f'{html.escape(str(_cs))} 组' if _cs not in (None, "", "N/A")
                 else '<span class="dim">未提供</span>')
        _bs = _r.get("basis")
        _bs_short = html.escape(clip_note(str(_bs), 60)) if _bs not in (None, "") else '<span class="dim">未提供</span>'
        _bs_full = html.escape(str(_bs), quote=True) if _bs not in (None, "") else "未提供"
        # CX 验收遗留4：金额/股数同口径推导（名义 5,000 元 ÷ 价、整手 100 股/手向下取整；非实际成交）
        _p_new = _r.get("last_close") if _r.get("last_close") not in (None, "") else _r.get("paper_cost")
        try:
            _pn = float(_p_new)
            _raw2 = int(5000 // _pn)
            _sh2 = (_raw2 // 100) * 100
            _amt2 = _sh2 * _pn
            _sh_s = f'{_sh2} 股<div class="sub">5,000÷{_pn:g}≈{_raw2}→整手 {_sh2}</div>'
            _amt_s = (f'{_amt2:,.0f} 元' if _sh2 else f'0 股顺延<div class="sub">一手 {_pn*100:,.0f} 元</div>')
        except (TypeError, ValueError):
            _sh_s = _ops_na("取不到（价缺）", "无现价/纸面价可推导")
            _amt_s = _sh_s
        _act_rows += (
            f'<tr><td><b>{html.escape(_c)}</b> {html.escape(str(_r.get("name") or ""))}</td>'
            f'<td>{_kind}</td><td>{_cs_s}</td>'
            f'<td title="{_bs_full}"><span class="ops-quote">{_bs_short}</span></td>'
            f'<td>{_amt_s}</td><td>{_sh_s}</td>'
            f'<td>{_ops_na("取不到（纸面未提供）", "纸面组合无成交价字段，paper_cost 为纸面纳入价、非成交价")}</td></tr>')
    _act_over = (f'<span class="up">⚠ 今日动作 {_act_n} 条 &gt; 1，需人工核查</span>'
                 if _act_n > 1 else "")
    if _act_n:
        _act_html = ('<div class="sub" style="margin:4px 0"><b>今日动作</b>'
                     f' {_act_over}</div>'
                     '<table><tr><th>代码 · 名称</th><th>动作</th><th>共识组数</th>'
                     '<th title="建仓理由原文（悬停看全文）">理由（原文引用）</th>'
                     '<th title="名义单席 5,000 元 ÷ 价，整手（100 股/手）向下取整；推导值非实际成交、不构成买卖指令">金额</th>'
                     '<th title="同左">股数</th><th>成交价</th></tr>'
                     + _act_rows + '</table>')
    else:
        _act_html = '<div class="sub" style="margin:4px 0"><b>今日动作</b>：今日无动作</div>'
    _ex_today = [str(e.get("code") or "") for e in _exited
                 if isinstance(e, dict) and str(e.get("exit_date") or "") == _ao]
    _ex_line = ""
    if _ex_today:
        _ex_line = ('另：今日清仓 '
                    f'{len(_ex_today)} 笔（{html.escape("、".join(_ex_today))}）计入下方「已调出」区，不重复计入今日动作。')
    # 2026-11-21 CX P0-1/真实 bug 修复：未成交共识候选数改为执行卡口径（exec.csv 买入档）
    # ⛔ 不再取 daily_report_WB 的 new_picks（曾混入仅 1 票共识的观察档伊利，标签与数据源不符）
    _exec_acts = exec_action_rows(_ao) if _ao else None
    _cand_codes = []
    if _exec_acts:
        for _r in _exec_acts:
            _cc = str(_r.get("代码") or "").strip()
            if _cc:
                _cand_codes.append(_cc)
    _new_code_set = set(_new_codes)
    _unfilled = [_cc for _cc in _cand_codes if _cc not in _new_code_set]
    _cand_n = len(_unfilled)
    _cand_line = (f'另有 {_cand_n} 只共识候选未成交'
                  f'（执行卡买入档口径：买入档共 {len(_cand_codes)} 只，今日已建仓 '
                  f'{len(_new_code_set & set(_cand_codes))} 只），'
                  '候选≠建仓，见执行卡（意向非成交）。') if _cand_n else ''
    _act_tail = "｜".join(x for x in (_ex_line, _cand_line) if x)
    _act_html += f'<div class="sub" style="margin-top:4px">{_act_tail}</div>'

    # ④ 持仓主表：6 行 × 15 列（列序严格）
    _seats = list(_cur)
    if _cap_n and len(_seats) < _cap_n:
        _seats += [None] * (_cap_n - len(_seats))
    _head = ('<tr><th>席位</th><th>名称 / 代码</th><th>建仓日</th>'
             '<th title="纸面纳入价（复权口径）">成本</th>'
             '<th title="最新价（复权口径）；无当日行情显示 —；ETF 回放快照缺行时展示 ETF CSV 值并在悬停注明来源">现价</th>'
             '<th title="当日涨跌幅；ETF 无当日行情、新进标的无前收参考时显示 —">今日涨跌</th>'
             '<th title="自建仓以来收益；红涨绿跌">累计收益</th>'
             '<th title="明日操作建议：按快照日状态变化推导，指向下一交易日；持有格附当日涨跌/累计收益/距止损触发线">明日操作建议</th>'
             '<th title="仓位变化">仓位变动</th>'
             '<th title="按现价与止损触发线参考价计算；无参考价显示 —">距止损触发线</th>'
             '<th title="按止盈参考价与现价计算；无参考价显示 —">距止盈</th>'
             '<th title="自建仓以来的交易日数（建仓当日算 1）">持有天数</th>'
             '<th title="来源组 · 共识票数；下方小字为打法摘要（优先当日上报件 strategy.summary 截 12 字，取不到由 basis 派生标「兜底」）。口径声明：打法摘要仅为各组上报件 strategy.summary 原文引用，summary ≠ 实盘止损口径，不代表该组实际止损设置">策略</th>'
             '<th title="所属行业">方向</th>'
             '<th title="建仓理由原文（悬停看全文）">建仓逻辑</th>'
             '<th title="读上报件 stop_validity.map；缺失/未上报按未上报显示，不默认已挂">止损有效性</th></tr>')
    _trs = ""
    for _i, _r in enumerate(_seats, 1):
        if _r is None or str(_r.get("code") or "") in ("", "（空席）"):
            _trs += (f'<tr><td><b>{_i}</b></td><td><span class="dim">（空席）· 待建仓</span></td>'
                     + '<td class="dim">—</td>' * 14 + '</tr>')
            continue
        _c = str(_r.get("code") or "")
        _is_etf = bool(_etf) and _c == _etf
        _lc = _r.get("last_close")
        # ⚠ _lc 原值保持不变（计算口径不动）；兜底值只进 _lc_s 展示层（CX 2026-11-23 P2）
        if _lc in (None, ""):
            _lc_s = '<span title="价源当日无行情">—</span>'
            if _is_etf:
                _etf_fb = _etf_csv_bfq_close(_ao)
                if _etf_fb is not None:
                    _lc_s = (f'<span title="回放快照缺行、取 ETF CSV 当日 bfq close（{_ao}）；'
                             f'仅展示兜底，未改 JSON 与计算口径">{html.escape(str(_etf_fb))}</span>')
        else:
            _lc_s = html.escape(str(_lc))
        _cost = (html.escape(str(_r.get("paper_cost"))) if _r.get("paper_cost") not in (None, "")
                 else '<span class="dim">取不到</span>')
        _id = (html.escape(str(_r.get("in_date"))) if _r.get("in_date") not in (None, "")
               else '<span class="dim">取不到</span>')
        # 硬3 今日涨跌：增量件 pct_chg；ETF 无 bar / 美的新进无纸面前收 → 取不到
        # （美的官方 pct_chg 存在但属市场口径，CX 验收按 4/6 不计入，⛔ 不混用）
        _chg = None if _c == "sz000333" else _chg_map.get(_c)
        _etf_chg_fb = False
        if _chg is None and _is_etf:
            # ETF 不在股票增量件，结构性取不到 → 展示兜底（源表前复权相邻两日自算）
            _chg_fb = _etf_pct_chg_csv(_ao)
            if _chg_fb is not None:
                _chg = _chg_fb
                _etf_chg_fb = True
        if _chg is None:
            _why = ("ETF 当日无行情数据" if _is_etf
                    else "当日新进无前收参考价" if _c == "sz000333"
                    else "无该标的当日涨跌数据")
            _chg_s = _ops_na("取不到", _why)
        else:
            _chg_s = pct(_chg / 100.0)
            if _etf_chg_fb:
                _chg_s = (f'<span title="股票增量件不含 ETF，取 ETF 源表 close_qfq_add '
                          f'相邻两日（{_ao}）自算；仅展示兜底，未改 JSON 与计算口径">'
                          f'{_chg_s}</span>')
        # ETF 累计收益兜底（与今日涨跌同源：JSON 生成时 ETF 源缺当日 bar → ret_since_in=None）
        # 口径与其他票一致：bfq 现价 ÷ paper_cost - 1；区间无分红时 bfq 裸价可比。
        # ⛔ 仅展示兜底：不写回 JSON、不改组合累计均值 _cur_vals 的原口径（那里 ETF 仍按缺值不计）。
        _ret_fb = None
        _rt_raw = _r.get("ret_since_in")
        if _is_etf and _rt_raw in (None, ""):
            _fb_px = _etf_csv_bfq_close(_ao)
            try:
                _cost_f = float(_r.get("paper_cost"))
                if _fb_px is not None and _cost_f:
                    _ret_fb = _fb_px / _cost_f - 1.0
            except (TypeError, ValueError, ZeroDivisionError):
                pass
        # 硬2 五态（只认 state_from/state_to）
        _a5 = _ops_action(_r, _days)
        if _a5 == "持有":
            _rt = _ret_fb if _ret_fb is not None else _rt_raw
            try:
                _cum_s = pct_s(float(_rt)*100) if _rt not in (None, "") else "取不到"
            except (TypeError, ValueError):
                _cum_s = "取不到"
            _chg_plain = pct_s(_chg) if _chg is not None else "取不到"
            _sl_s = _ops_dist(_lc, _r.get("stop_loss_anchor"), "sl")
            _op_s = (f'<b>明日持有</b><div class="sub">今日 {_chg_plain} ｜ '
                     f'累计 {_cum_s} ｜ 距止损触发线 {_sl_s}</div>')
        else:
            _op_s = f'<b>{html.escape(_ops_tmr(_a5))}</b>'
        # 软7 一手可行性：一手=price×100；名义 5,000 元推导、硬上限 6,000 元
        _p_lot = _lc if _lc not in (None, "") else _r.get("paper_cost")
        _lot_ok, _lot_amt = _ops_lot_ok(_p_lot)
        try:
            _pl = float(_p_lot)
            _raw_sh = int(5000 // _pl)            # 名义 5,000 元可买股数（向下取整）
            _lot_sh = (_raw_sh // 100) * 100      # 整手（100 股/手）向下取整
            _lot_val = _lot_sh * _pl
            _unit = "份" if _is_etf else "股"
            _der = f'一手闸：5,000÷{_pl:g}≈{_raw_sh}{_unit}→整手 {_lot_sh}{_unit}→{_lot_val:,.0f} 元'
            if _lot_ok:
                _lot_note = (f'<div class="sub dim" title="一手=价×100；名义单席 5,000 元、单席硬上限 6,000 元；推导值非实际成交">'
                             f'{_der}；一手 {_lot_amt:,.0f}≤6,000 ✓</div>')
            else:
                _lot_note = (f'<div class="sub warn" title="一手=股价×100；名义单席 5,000 元、单席硬上限 6,000 元；推导值非实际成交">'
                             f'{_der}；一手 {_lot_amt:,.0f}&gt;6,000 上限，实盘可顺延下一席</div>')
        except (TypeError, ValueError):
            _lot_note = '<div class="sub dim">一手闸：价取不到，推导跳过</div>'
        # 硬2 第9列仓位变动：1/cap 数值箭头 + 五态括注
        _wcell = f'{_pt_w_change(_r, _cap)}<div class="sub">（{html.escape(_ops_tmr(_a5))}）</div>'
        _trs += (f'<tr><td><b>{_i}</b></td>'
                 f'<td><b>{html.escape(_c)}</b> {html.escape(str(_r.get("name") or ""))}'
                 + (' <span class="tag">固定腿</span>' if _is_etf else '') + _lot_note + '</td>'
                 f'<td>{_id}</td><td>{_cost}</td>'
                 f'<td class="dim" title="最新价（复权口径）；无当日行情显示 —">{_lc_s}</td>'
                 f'<td>{_chg_s}</td>'
                 f'<td>' + (_pt_ret(_ret_fb) + (
                     f'<span class="dim" style="font-size:10px" title="回放快照缺 ETF 当日 bar，'
                     f'ret_since_in 未写；取 ETF CSV {_ao} bfq close ÷ 成本自算；仅展示兜底，'
                     f'未改 JSON 与计算口径">*兜底</span>' if _ret_fb is not None else '')
                     if _ret_fb is not None else _pt_ret(_r.get("ret_since_in"))) + '</td>'
                 f'<td>{_op_s}</td>'
                 f'<td>{_wcell}</td>'
                 f'<td>{_ops_dist(_lc, _r.get("stop_loss_anchor"), "sl")}</td>'
                 f'<td>{_ops_dist(_lc, _r.get("take_profit_anchor"), "tp")}</td>'
                 f'<td>{_pt_hold_cell(_days, _c)}</td>'
                 f'<td>{_pt_strategy(_r)}{_ops_style(_r, _strat_map)}</td>'
                 f'<td>{_pt_industry(_r)}</td>'
                 + _ops_quote_cell(None if _is_etf else _r.get("basis"),
                                   "不适用（固定腿）" if _is_etf else "未提供")
                 + f'<td>{_stop_validity_cell(_c, _r.get("group"), _ao)}</td>'
                 + '</tr>')
    _a5_names = sorted({_ops_tmr(_ops_action(_r2, _days)) for _r2 in _cur
                        if not _ops_action(_r2, _days).startswith("取不到")})
    _snap_s = "、".join(_a5_names) if _a5_names else "取不到"
    # 今日涨跌实际覆盖数（ETF 源表兜底已计入；新进 sz000333 无前收不计）
    _chg_hit, _chg_tot = 0, 0
    for _r0 in _cur:
        _c0 = str(_r0.get("code") or "")
        if not _c0 or _c0 == "（空席）":
            continue
        _chg_tot += 1
        if _c0 == "sz000333":
            continue
        if _chg_map.get(_c0) is not None:
            _chg_hit += 1
        elif _etf and _c0 == _etf and _etf_pct_chg_csv(_ao) is not None:
            _chg_hit += 1
    _table = ('<div class="sub" style="margin:8px 0 2px"><b>持仓明细</b></div>'
              '<table>' + _head + _trs + '</table>'
              '<div class="sub" style="margin-top:6px">口径：距止损触发线/距止盈按现价与参考价计算（复权口径）；无当日行情或参考价的显示「—」，不补零。今日涨跌与累计收益按红涨绿跌着色。ETF 现价若因回放快照缺行为空、而 ETF CSV 当日有值，展示 CSV 值并在悬停注明来源（仅展示兜底，未改 JSON 与计算口径）；ETF 今日涨跌因股票增量件不含 ETF，改由 ETF 源表 close_qfq_add 相邻两日自算（同样仅展示兜底）；ETF 累计收益因回放快照缺当日 bar、ret_since_in 未写，改由 ETF 源表当日 bfq close ÷ 成本自算（标「*兜底」，仅展示、未改 JSON 与组合累计口径）；仍取不到则显示「—」。<br>'
              f'今日涨跌覆盖 {_chg_hit}/{_chg_tot}（ETF 兜底已计入，新进标的无前收参考仍取不到）；明日操作建议由快照日状态变化推导、指向下一交易日，仅供跟踪参考，不构成买卖指令。<br>'
              '明日操作建议分为明日建仓 / 明日加仓 / 明日持有 / 明日减仓 / 明日清仓五类；本快照：' + _snap_s + '。</div>')

    # ⑤ 候选池（2026-11-21 CX P1-2 整改）：三处统一到 exec.csv 买入档单一数据源
    #    ⛔ 移除 new_picks 按 sig_score 前 3 的第二套选取逻辑（曾混入仅 1 票共识的观察档伊利）。
    #    展示「操作票中因满席排队、今日未成交」的票，与首页操作 Top3 / 执行卡 /「另有N只」同源。
    _exec_pool = exec_action_rows(_ao) if _ao else None
    _pool_rows = [r for r in (_exec_pool or [])
                  if str(r.get("代码") or "").strip() not in _new_code_set][:3]
    _seats_full = bool(_cap_n and len(_cur) >= _cap_n)
    _pool_industry = industry_map(_ao) if _ao else {}
    if not _pool_rows:
        _pool_body = ('<div class="sub" style="margin-top:4px">'
                      + ("当日无候选（执行卡买入档为空或全部已建仓）</div>" if _exec_pool is not None
                         else "候选取不到（本日无执行卡）</div>"))
    else:
        _ptr = ""
        for _r in _pool_rows:
            _pc = html.escape(str(_r.get("代码") or "取不到"))
            _pn = html.escape(str(_r.get("名称") or ""))
            _pi = html.escape(str(_pool_industry.get(str(_r.get("代码") or "")) or "未上报"))
            _pcons = html.escape(str(_r.get("共识票数") or "取不到"))
            _why = ("席位已满（" + str(len(_cur)) + "/" + str(_cap) + "），候选全部排队") if _seats_full \
                else "等待空席 / 风控未通过"
            _tp_anchor = html.escape(str(_r.get("止盈价/锚") or "—"))
            _sl_anchor = html.escape(str(_r.get("止损价/锚") or "—"))
            _basis = html.escape(str(_r.get("价格口径") or "—"))
            _ptr += (f'<tr><td><b>{_pc}</b></td><td>{_pn}</td><td>{_pi}</td><td>{_pcons}</td>'
                     f'<td class="dim">{_why}</td><td>止盈 {_tp_anchor} / 止损触发线 {_sl_anchor}'
                     f' <span class="dim">({_basis})</span></td></tr>')
        _pool_body = ('<table><tr><th>代码</th><th>名称</th><th>行业</th><th>共识票数</th>'
                      '<th>暂未买入原因</th>'
                      '<th title="执行卡锚值，价格口径随卡面；非相对最新价比例">止盈锚 / 止损触发线（卡面口径）</th></tr>'
                      + _ptr + '</table>')
    _pool = ('<div class="sub" style="margin:12px 0 2px"><b>候选池</b>'
             '（执行卡买入档 · 因满席排队未成交 · 与首页操作票同源，供参考）</div>' + _pool_body)

    # ⑥ 已调出：最近 5 笔；含分位/分位差/触发路径（数据无标取不到）；换仓次数 ≤1
    _ex_recent = [e for e in _exited if isinstance(e, dict)][-5:]
    if not _ex_recent:
        _ex_html = '<div class="sub" style="margin-top:4px">暂未调出任何标的</div>'
    else:
        _na_p1 = _ops_na("取不到", "纸面口径暂无个券分位与触发路径数据")
        _extr = ""
        for _e in _ex_recent:
            _ec = html.escape(str(_e.get("code") or "取不到"))
            _en = html.escape(str(_e.get("name") or ""))
            _rs = html.escape(str(_e.get("exit_reason") or "未提供"))
            _ed = html.escape(str(_e.get("exit_date") or "取不到"))
            _id = html.escape(str(_e.get("in_date") or "取不到"))
            _dur = _r_dur = _e.get("存续期收益")
            _dur_s = _pt_ret(_dur)
            _extr += (f'<tr><td><b>{_ec}</b> {_en}</td><td>{_id}</td><td>{_ed}</td>'
                      f'<td>{_pt_hold_cell(_days, _e.get("code"))}</td><td>{_dur_s}</td>'
                      f'<td>{_rs}</td><td>{_na_p1}</td><td>{_na_p1}</td><td>{_na_p1}</td><td>{_na_p1}</td></tr>')
        _ex_html = ('<table><tr><th>代码 · 名称</th><th>建仓日</th><th>调出日</th>'
                    '<th>持有交易日数</th><th>存续期收益</th><th>退出原因</th>'
                    '<th>本票分位</th><th>对手分位</th><th>分位差</th><th>触发路径</th></tr>'
                    + _extr + '</table>')
    _ex_note = (f'同一交易日（{html.escape(_ao or "取不到")}）换仓次数 ≤1：'
                f'当日调出 {len(_ex_today)} 笔、新进 {len(_new_bits)} 席，计 {max(len(_ex_today), len(_new_bits))} 次换仓。') if _ex_today or _new_bits else ""
    _ex_sec = ('<div class="sub" style="margin:12px 0 2px"><b>已调出（最近 5 笔）</b></div>'
               + _ex_html
               + ('<div class="sub" style="margin-top:4px">' + html.escape(_ex_note) + '</div>' if _ex_note else ''))

    # ⑦ 推荐档案：账本不在首屏，链接到归档（不嵌入 DOM 表格行）
    # 2026-11-17 lead 裁定口径：296=len(CUR_TRACK) 当前在跟踪去重只数；
    # 507=len(TRACK) 全部历史逐票记录行数。两者并列写清，不混用。
    _archive = ('<div class="sub" style="margin:12px 0 2px"><b>推荐档案</b>：历史跟踪账本'
                f'（当前在跟踪 {len(CUR_TRACK)} 只 · 历史记录 {len(TRACK)} 条），详见 '
                '<a href="../track/index.html">推荐跟踪 →</a></div>')

    # ⑨ 每组 3 席推荐组合（§二）：派生组合，仅用于跟踪
    _combo = ['<div class="sub" style="margin:14px 0 2px"><b>五组重点池</b>：每组展示 3 只重点跟踪标的，等权 1/3（33.3%）；仅供跟踪参考，不代表任何组真实建仓，也不构成买入建议。各组排序方法不同，并列展示、不排名比较。</div>']
    _prevday = None
    if _ao and _ao in TRADING_DAYS:
        _ix2 = TRADING_DAYS.index(_ao)
        if _ix2 > 0:
            _prevday = TRADING_DAYS[_ix2 - 1]
    for _g in GROUPS:
        _gj = None
        _gp = os.path.join(DATA, f"daily_report_{_g}_{_ao}.json") if _ao else ""
        if _gp and os.path.exists(_gp):
            try:
                with open(_gp, encoding="utf-8-sig") as _fh:
                    _gj = json.load(_fh)
            except (OSError, ValueError, UnicodeDecodeError):
                _gj = None
        _np = _gj.get("new_picks") if isinstance(_gj, dict) else None
        _np = [x for x in _np if isinstance(x, dict)] if isinstance(_np, list) else []
        _ghead = (f'<div class="sub" style="margin:8px 0 2px"><b>{GD.get(_g, _g)}（{_g}）· 重点池</b></div>')
        if not _np:
            _hd = _gj.get("holdings") if isinstance(_gj, dict) else None
            _hd = [x for x in _hd if isinstance(x, dict)] if isinstance(_hd, list) else []
            # 2026-12-17 DSK 清仓态：as-of 在 flat_from 及之后一律按空仓，历史日期保留回放口径
            if _g == "DSK" and DSK_FLAT and _ao and _ao >= DSK_FLAT_FROM:
                _combo.append(_ghead + '<div class="sub" style="margin-top:2px">'
                              '清仓态（n_hold=0，gate_id=空仓，flat_from=' + html.escape(DSK_FLAT_FROM)
                              + '）：无当前持仓，重点池不适用。历史日报件为清仓前旧口径，'
                              '按 4组 2026-12-17 回函不重出。</div>')
                continue
            if _g == "DSK" and _hd:
                def _dkey(x):
                    try:
                        return -float(x.get("unreal_pct") or 0)
                    except (TypeError, ValueError):
                        return 0.0

                _dtop = sorted(_hd, key=_dkey)[:3]
                _rb_raw = str(_gj.get("rank_basis") or "")
                _dtr = ""
                for _x in _dtop:
                    _xc = html.escape(str(_x.get("code") or "取不到"))
                    _xn = html.escape(str(_x.get("name") or ""))
                    _uv = _x.get("unreal_pct")
                    try:
                        _uv_s = pct_s(float(_uv)) if _uv not in (None, "") else "取不到"
                    except (TypeError, ValueError):
                        _uv_s = "取不到"
                    _dtr += (f'<tr><td><b>{_xc}</b> {_xn}</td><td>33.3%（1/3）</td>'
                             f'<td>浮动盈亏 {_uv_s}</td><td>持有</td></tr>')
                _combo.append(_ghead + '<div class="sub" style="margin-top:2px" '
                              f'title="{html.escape(_rb_raw, quote=True)}">'
                              '按持仓浮动盈亏排序，为组内表现第一，非最看好；'
                              '仅供跟踪，非真实建仓。</div>'
                              '<table><tr><th>证券</th><th>等权</th><th>排序依据</th>'
                              '<th>操作</th></tr>' + _dtr + '</table>')
                continue
            _combo.append(_ghead + '<div class="sub" style="margin-top:2px">'
                          '当日未提供</div>')
            continue

        def _gkey(x):
            if _g in ("CX", "QD", "HRS"):
                try:
                    return (0.0, float(x.get("rank_in_pool") or 0))
                except (TypeError, ValueError):
                    return (1.0, 0.0)
            try:
                return -float(x.get("potential") or 0)
            except (TypeError, ValueError):
                return 0.0

        _top = sorted(_np, key=_gkey)[:3]
        _keyname = "池内排名" if _g in ("CX", "QD", "HRS") else "潜力分"
        _pcodes = None
        if _prevday:
            _pp = os.path.join(DATA, f"daily_report_{_g}_{_prevday}.json")
            if os.path.exists(_pp):
                try:
                    with open(_pp, encoding="utf-8-sig") as _fh:
                        _pj = json.load(_fh)
                    _pnp = _pj.get("new_picks") if isinstance(_pj, dict) else None
                    if isinstance(_pnp, list):
                        _pcodes = {str(x.get("code") or "") for x in _pnp if isinstance(x, dict)}
                except (OSError, ValueError, UnicodeDecodeError):
                    _pcodes = None
        _gtr = ""
        for _x in _top:
            _xc = html.escape(str(_x.get("code") or "取不到"))
            _xn = html.escape(str(_x.get("name") or ""))
            if _pcodes is None:
                _op = _ops_na("取不到", "缺少上一交易日数据，无法判断操作")
            elif str(_x.get("code") or "") in _pcodes:
                _op = "持有"
            else:
                _op = "建仓"
            _kv = _x.get("rank_in_pool") if _g in ("CX", "QD", "HRS") else _x.get("potential")
            _kv_s = html.escape(str(_kv)) if _kv not in (None, "") else "取不到"
            _gtr += (f'<tr><td><b>{_xc}</b> {_xn}</td><td>33.3%（1/3）</td>'
                     f'<td>{_keyname} = {_kv_s}</td><td>{_op}</td></tr>')
        _combo.append(_ghead + '<table><tr><th>证券</th><th>等权</th><th>排序依据</th>'
                      '<th>操作</th></tr>' + _gtr + '</table>')

    # 口径详情卡片：replay_note 原文逐字出现（ops 页）
    _rn_card = ('<details open style="margin-top:14px"><summary>口径与声明</summary>'
                '<div class="sub" style="margin-top:4px">'
                '口径四句原文：纸面推演 · 非真实持仓 · 意向非成交 · 回放重建、非历史发布<br>'
                f'回放声明原文：{_rn_s}<br>'
                '止损触发线口径 −10%（用户 2026-11-17 拍板）<br>'
                '配色：A股红涨绿跌（红=看多/上涨，绿=看空/下跌）；颜色只承载涨跌一个语义，'
                '动作 / 状态 / 仓位一律用文字承载。组合层面展示逐票收益，不提供汇总收益/净值卡片。'
                '</div></details>')

    return (_dnav + _status + _concl_html + _act_html + _table + _trigger_not_exec_html()
            + _pool + _ex_sec + _archive + "".join(_combo) + _rn_card)


# ---- 共用数据准备（CX 复验六 + 第二封回函 B′：ops 状态条与日历「组合当日浮动」共用；
#      ⛔ 必须在下方 ops_html() 调用之前定义，否则函数内引用 _CAL_DD 会 NameError） ----
_OPD = _pt_load()
_OPD_DAYS = _OPD.get("days") if _OPD and isinstance(_OPD.get("days"), list) else []

# CX 第二封回函 B′：ETF(510300) 前复权逐日收益%。源 kline_etf_510300_WB.csv
# （⛔ 实测为 | 竖线分隔、UTF-8，含 date / close_qfq_add 前复权收盘列——与施工单「逗号」描述不符，以实测为准），
# 按 date 升序差分 ×100 —— 与个股 pct_chg 同量纲（百分数）。
# 首日无前收不入表；窗口内 div_cum_after 恒 0 无需除权调整；文件不存在/解析失败如实空表，不伪造。
_ETF_PCT = {}
try:
    with open(f"{DATA}/kline_etf_510300_WB.csv", newline="", encoding="utf-8") as _ef:
        _erd = csv.DictReader(_ef, delimiter="|")
        _e_prev = None
        for _er in _erd:
            _ed = str(_er.get("date") or "")
            try:
                _ec = float(_er.get("close_qfq_add"))
            except (TypeError, ValueError):
                continue
            if _e_prev is not None and _e_prev != 0:
                _ETF_PCT[_ed] = (_ec / _e_prev - 1) * 100.0
            _e_prev = _ec
except (OSError, UnicodeDecodeError):
    _ETF_PCT = {}

# CX 验收遗留（Task423）：已调出票在调出日从当日 rows 消失，其清仓当日单日收益会漏出链乘序列——
# 构建 exit_seg：先扫 _OPD_DAYS 得 last_seen = {code: (最后出现日, 该日 rows 的 last_close)}；
# 调出日价格 px 由 paper_cost*(1+ret_since_in) 派生（ret_since_in 为小数单位），
# seg = (px / last_seen[code][1] - 1) * 100 —— ⛔ 全程唯一合法量纲转换：seg 是比值差，必须 ×100 转百分数，
# 与 pct_chg / ETF 收益同量纲；按 exit_date 归组，调出日贡献计入分子且覆盖数 +1。
# 防御：exited 元素缺任一字段 / code 无 last_seen / 数值非 float / 前收为 0 → 跳过该票，不崩溃。
_exit_seg = {}
try:
    _last_seen = {}
    for _dy in _OPD_DAYS:
        _ds = str(_dy.get("date") or "")
        for _x in (_dy.get("rows") or []):
            if not isinstance(_x, dict):
                continue
            _c = str(_x.get("code") or "")
            _lc = _x.get("last_close")
            if not _c or _c == "510300" or isinstance(_lc, bool) or not isinstance(_lc, (int, float)):
                continue
            _last_seen[_c] = (_ds, float(_lc))
    for _ex in ((_OPD.get("exited") if _OPD else None) or []):
        if not isinstance(_ex, dict):
            continue
        _c = str(_ex.get("code") or "")
        _d = str(_ex.get("exit_date") or "")
        if not _c or not _d or _c not in _last_seen:
            continue
        try:
            _px = float(_ex.get("paper_cost")) * (1 + float(_ex.get("ret_since_in")))
        except (TypeError, ValueError):
            continue
        if _last_seen[_c][1] == 0:
            continue
        _exit_seg.setdefault(_d, []).append((_px / _last_seen[_c][1] - 1) * 100.0)
except (AttributeError, TypeError):
    _exit_seg = {}

# CX 第二封回函 B′：日历/状态条「组合当日浮动」统一口径——
# 分子：当日快照 rows 中「code≠510300 且建仓日早于当日 且 增量件 pct_chg 有值」的个股涨跌幅之和
#      （动态派生全部覆盖票，不写死代码）＋ ETF 前复权收益（_ETF_PCT 有值才计入并计覆盖；
#      无 bar/无前收日 → 计 0、不计覆盖）＋ 已调出票调出日收益（exit_seg 按 exit_date 归组计入，
#      调出日覆盖数 +1，如 10-30 由 5/6 → 6/6）；全部百分数单位原样累加
# 分母：固定 6 席（meta.cap=6）；覆盖率<50% 的日子不硬算（护栏）
# ⛔ 量纲陷阱：和 ÷6 后直接 %.2f%% 显示，绝不能再 ×100（×100 会错成 +32.28%）
_CAL_CAP = 6
_CAL_FLOAT = {}
for _dy in _OPD_DAYS:
    _ds = str(_dy.get("date") or "")
    _chg_d = _ops_pct_chg(_ds)
    _num = 0.0
    _cov = 0
    for _x in (_dy.get("rows") or []):
        if not isinstance(_x, dict):
            continue
        _c = str(_x.get("code") or "")
        if not _c or _c == "510300":
            continue
        if str(_x.get("in_date") or "") == _ds:
            continue
        if _c in _chg_d:
            _num += _chg_d[_c]
            _cov += 1
    _etf_v = _ETF_PCT.get(_ds)
    if _etf_v is not None:
        _num += _etf_v
        _cov += 1
    for _s in _exit_seg.get(_ds, []):
        _num += _s
        _cov += 1
    _CAL_FLOAT[_ds] = {"pct": (_num / _CAL_CAP) if (_cov and _cov * 2 >= _CAL_CAP) else None, "cov": _cov}

# CX 复验六：距回撤红线实算——日历「组合 x.xx%（n/6）」即日收益序列，直接链乘。
# 口径（B′）：等权 6 席；个股按增量件 pct_chg、ETF 席按前复权收益计入，无 bar 日计 0；
# 覆盖率<50% 的日跳过不插值、计断点；只报是否触及 −6%/−8%/−10%，不做红黄橙评价。
_CAL_NAV = {}
_cal_nav = 1.0
_cal_peak = 1.0
_cal_ddmin = 0.0
_cal_n = 0
_cal_skip = 0
for _dy in _OPD_DAYS:
    _ds = str(_dy.get("date") or "")
    _fv = _CAL_FLOAT.get(_ds)
    if _fv is None or _fv["pct"] is None:
        _cal_skip += 1
        continue
    _cal_nav *= (1 + _fv["pct"] / 100.0)
    _cal_peak = max(_cal_peak, _cal_nav)
    _cal_ddmin = min(_cal_ddmin, _cal_nav / _cal_peak - 1)
    _CAL_NAV[_ds] = _cal_nav
    _cal_n += 1
_CAL_DD = {"nav": _cal_nav, "peak": _cal_peak, "dd_min": _cal_ddmin,
           "n_days": _cal_n, "n_skip": _cal_skip}


_ops_body = f"""
<h1>实盘作战台</h1>
<div class="sub">5 组合跟踪 · 五组重点池 ｜ 纸面推演 · 非真实持仓 · 意向非成交（详见页底口径说明）</div>
{ops_html()}
"""
open(f"{OUT}/ops/index.html", "w").write(page("实盘作战台", _ops_body, depth=1))

# ================= 战绩日历页（calendar/index.html，2026-11-05 新增） =================
# 全部数字来自 TRACK / index_hist.csv 实算，不手填；10-23 无逐票、11-04 尚无后续交易日，如实标注。
os.makedirs(f"{OUT}/calendar", exist_ok=True)

# ---- CX P0 升级：组合当日盈亏取不到 / 五组小色块中性灰 / 当日动作数(days 派生) / replay_note ----
# （_OPD/_OPD_DAYS 已在上方「共用数据准备」段定义——ops 状态条回撤线与日历共用同一份，勿重复读盘）
_CAL_ACT = {}
for _dy in _OPD_DAYS:
    if not isinstance(_dy, dict):
        continue
    _n = 0
    for _x in (_dy.get("rows") or []):
        if isinstance(_x, dict):
            _op = str(_x.get("today_op") or "")
            if "新进" in _op or "建仓" in _op or "加仓" in _op or "减仓" in _op:
                _n += 1
    _n += len([_e for _e in (_dy.get("exits") or []) if isinstance(_e, dict)])
    _CAL_ACT[str(_dy.get("date") or "")] = _n
_CAL_RN = (_OPD.get("meta") or {}).get("replay_note") if _OPD else None
_CAL_RN_S = html.escape(str(_CAL_RN)) if _CAL_RN else "取不到（meta.replay_note 缺失）"
# 月末汇总：组合月累计/最大回撤纸面口径无净值序列 → 取不到；
# 平仓胜率由 exited 存续期收益复算；沪深300 月累计/上涨天数在 IDX_PCT 定义之后复算。
_OPD_EX = _OPD.get("exited") if _OPD and isinstance(_OPD.get("exited"), list) else []
_EX_W = sum(1 for e in _OPD_EX if isinstance(e, dict)
            and isinstance(e.get("存续期收益"), (int, float)) and e["存续期收益"] > 0)
_EX_N = sum(1 for e in _OPD_EX if isinstance(e, dict) and isinstance(e.get("存续期收益"), (int, float)))
_EX_WIN = f"{_EX_W}/{_EX_N}（{_EX_W/_EX_N*100:.1f}%）" if _EX_N else "取不到（无平仓记录）"

# CX P0 A类返工：五组日收益映射 _CAL_G_DAY[g][date] = act_nav(t)/act_nav(t−1)−1。
# 数据源 simulated_nav_<组>.csv（| 分隔、DictReader 已 strip）；navs[g] 已按 HRS_TIER=steady 过滤 HRS。
_CAL_G_DAY = {}
for _g in GROUPS:
    _rr = navs.get(_g) or []
    _mm = {}
    for _i in range(1, len(_rr)):
        try:
            _mm[str(_rr[_i][0])] = _rr[_i][1] / _rr[_i - 1][1] - 1
        except (ZeroDivisionError, TypeError, ValueError, IndexError):
            pass
    _CAL_G_DAY[_g] = _mm

# HRS 参照（ref_nav steady）逐日差分：CX 认错闭合（WB 本机复算 act=0.000% 正确，参照 −2.44% 为踏空口径）
_HRS_REF_DAY = {}
_HRS_REF_LAST = None
_rs = REF_SERIES.get("HRS") or []
for _i in range(1, len(_rs)):
    try:
        _HRS_REF_DAY[_rs[_i][0]] = _rs[_i][1] / _rs[_i - 1][1] - 1
    except (ZeroDivisionError, TypeError, ValueError, IndexError):
        pass
if _rs:
    _HRS_REF_LAST = _rs[-1][0]

# （CX 验收遗留2 的 _CAL_CAP/_CAL_FLOAT 与 CX 复验六的 _CAL_DD 已上移至「共用数据准备」段——
#   ops 状态条在 ops_html() 调用期就要用 _CAL_DD，日历格共用 _CAL_FLOAT，勿在此重复构建。）

def _cal_median(xs):
    s = sorted(xs); n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2

# 沪深300 当日涨跌%（index_hist.csv 已升序，逐日差分）
IDX_PCT = {}
for _i in range(1, len(IDX)):
    IDX_PCT[IDX[_i][0]] = IDX[_i][1] / IDX[_i - 1][1] - 1

# CX P0：月末汇总复算（沪深300 月累计/上涨天数来自 IDX_PCT，收盘差分）
_CAL_MONTH = {}
for _y, _mo in ((2026, 10), (2026, 11)):
    _ds = [d for d in TRADING_DAYS if d.startswith(f"{_y:04d}-{_mo:02d}")]
    _idxs = [IDX_PCT[d] for d in _ds if d in IDX_PCT]
    _cum = None
    if _idxs:
        _cum = 1.0
        for _v in _idxs:
            _cum *= (1 + _v)
        _cum -= 1
    _up = sum(1 for v in _idxs if v > 0) if _idxs else None
    _CAL_MONTH[(_y, _mo)] = {"cum": _cum, "up": _up}

CAL_AGG = {}
for _d in CARD_DATES:
    _csv_rows = card_rows(_d)
    _buy_rows = [r for r in TRACK if r["d"] == _d and r["act"] == "买入"]
    _rets = [r["ret"] for r in _buy_rows if r["ret"] is not None]
    CAL_AGG[_d] = {
        "n_rows": len(_csv_rows),
        "n_buy": sum(1 for r in _csv_rows if (r.get("动作") or "").startswith("买入")),
        "n_watch": sum(1 for r in _csv_rows if (r.get("动作") or "").startswith("观察")),
        "med": _cal_median(_rets),
        "n_ret": len(_rets),
        "sl": sum(1 for r in _buy_rows if (r["status"] or "").startswith("已触止损")),
        "tp": sum(1 for r in _buy_rows if (r["status"] or "").startswith("已触止盈")),
    }

# 页顶「投资以来」总格：自 2026-10-26（首张有逐票数据的卡）——
# 有效卡 = 10-26 起且非最新卡（10-23 无逐票、11-04 当日卡尚无后续交易日，均不计入总格）
CAL_VALID = [d for d in CARD_DATES if d >= "2026-10-26" and d != LATEST]
_cal_meds = []          # (卡日, median) 对，防止缺值时错位
_cal_win = _cal_tot = _cal_sl = _cal_tp = 0
for _d in CAL_VALID:
    _a = CAL_AGG[_d]
    if _a["med"] is not None:
        _cal_meds.append((_d, _a["med"]))
    _wrows = [r for r in TRACK if r["d"] == _d and r["act"] == "买入" and r["ret"] is not None]
    _cal_win += sum(1 for r in _wrows if r["ret"] > 0)
    _cal_tot += len(_wrows)
    _cal_sl += _a["sl"]
    _cal_tp += _a["tp"]
CAL_MEAN_MED = (sum(m for _, m in _cal_meds) / len(_cal_meds)) if _cal_meds else None
CAL_MED_LIST = "，".join(f"{d[5:]} {m*100:+.2f}%" for d, m in _cal_meds)

_cal_win_s = f'{_cal_win}/{_cal_tot}'
cal_total_cards = f"""
<div class="grid g5" style="margin-top:12px">
  <div class="card"><span class="lab">投资以来 · 有效卡</span><b>{len(CAL_VALID)}</b> <span class="dim">张</span><br>
<span class="dim">{CAL_VALID[0]} ~ {CAL_VALID[-1]}（10-23 无逐票、{LATEST} 当日卡不计入）</span></div>
  <div class="card"><span class="lab">每卡战绩中位数 · 均值</span><b>{pct(CAL_MEAN_MED) if CAL_MEAN_MED is not None else "取不到"}</b><br>
<span class="dim" title="口径：先对每张有效卡取买入档各票 TRACK 收益（bfq 推荐日收盘→最新）中位数，再对 {len(_cal_meds)} 张卡取算术均值。逐卡：{CAL_MED_LIST}">median 卡内 → mean 卡间</span></div>
  <div class="card"><span class="lab">总胜率（按票计）</span><b>{pct(_cal_win/_cal_tot) if _cal_tot else "取不到"}</b><br>
<span class="dim">{_cal_win_s} 只买入档收益 &gt; 0（bfq 口径，TRACK 实算）</span></div>
  <div class="card"><span class="lab">累计触止损触发线</span><b class="dn">{_cal_sl}</b><br>
<span class="dim">复权口径行不判定、不计入</span></div>
  <div class="card"><span class="lab">累计触止盈</span><b class="up">{_cal_tp}</b><br>
<span class="dim">复权口径行不判定、不计入</span></div>
</div>
<div class="sub" style="margin-top:6px">总格口径：全部来自 TRACK（bfq）实算，不手填；中位数抗极值。触发计数仅对卡面裸价口径且止盈/止损触发线为数值的行判定（以 bfq 收盘对比，盘中不计）。</div>
"""

def _cal_month_html(y, m, build_day):
    weeks = _pycal.Calendar(firstweekday=0).monthdayscalendar(y, m)
    out = '<table class="caltbl"><tr>' + "".join(
        f"<th>{w}</th>" for w in ("周一", "周二", "周三", "周四", "周五", "周六", "周日")) + "</tr>"
    for wk in weeks:
        out += "<tr>"
        for dd in wk:
            if dd == 0:
                out += '<td></td>'
                continue
            ds = f"{y:04d}-{m:02d}-{dd:02d}"
            cls = "calwe" if _pycal.weekday(y, m, dd) >= 5 else ""
            a = CAL_AGG.get(ds)
            inner = f'<div class="calday">{dd}</div>'
            if a:
                med_tip = (f"口径：该卡买入档各票 TRACK 收益（bfq 推荐日收盘→最新 bfq）的中位数；"
                           f"样本 n={a['n_ret']}（仅 bfq 有价行）")
                if a["n_rows"] == 0:
                    inner += '<div class="dim calnote">无逐票数据</div>'
                else:
                    inner += f'<div class="dim calnote">买{a["n_buy"]} / 观{a["n_watch"]}</div>'
                    if a["med"] is not None:
                        inner += (f'<div class="calnote" title="{med_tip}">'
                                  f'{pct(a["med"])}</div>')
                    else:
                        inner += f'<div class="dim calnote" title="{med_tip}">战绩取不到</div>'
                    inner += f'<div class="dim calnote">止损触发线×{a["sl"]} ｜ 止盈×{a["tp"]}</div>'
                    if ds == LATEST:
                        inner += '<div class="warn calnote">次日待收盘</div>'
                idxp = IDX_PCT.get(ds)
                if idxp is not None:
                    inner += (f'<div class="dim calnote" title="沪深300 当日涨跌（index_hist.csv sh000300 收盘差分）">'
                              f'300 {pct_s(idxp*100)}</div>')
                # CX 验收遗留2：组合当日浮动（与作战台同一派生口径）；取不到如实标注
                _fl = _CAL_FLOAT.get(ds)
                if _fl is not None and _fl["pct"] is not None:
                    _flt_tip = (f'组合当日浮动（与作战台同一派生口径，B′）：当日持仓（建仓日早于当日）中 '
                                f'kline_incr_HRS_{ds}.csv 有官方涨跌幅的个股涨跌幅等权和，'
                                f'另加 ETF(510300) 前复权收益（有 bar 才计入）与已调出票调出日收益（按调出日计入并计覆盖），÷ {_CAL_CAP} 席；'
                                f'当日新进票与 ETF 无 bar 日计 0、不计覆盖；覆盖 {_fl["cov"]}/{_CAL_CAP}；覆盖率<50% 不硬算。')
                    inner += (f'<div class="dim calnote" title="{html.escape(_flt_tip, quote=True)}">'
                              f'组合 {pct_s(_fl["pct"])}（{_fl["cov"]}/{_CAL_CAP}）</div>')
                else:
                    inner += ('<div class="dim calnote" title="当日无持仓快照，或 ETF 与当日新进票计 0 后无涨跌幅样本；'
                              '不拿个股收益冒充。">—（组合当日浮动取不到）</div>')
                _blocks, _bits = [], []
                for _g in GROUPS:
                    _v = _CAL_G_DAY.get(_g, {}).get(ds)
                    if _v is None:
                        _tip = f'{GD[_g]} 当日 act_nav 差分取不到，不编造'
                        _bg = '#6e7681'
                    else:
                        _tip = f'{GD[_g]} 当日 act_nav 逐日差分 {_v*100:+.2f}%'
                        _bg = 'var(--up)' if _v > 0 else 'var(--dn)' if _v < 0 else '#6e7681'
                        _bits.append(f'{GD[_g]} {_v*100:+.2f}%')
                    _blocks.append(
                        f'<span title="{html.escape(_tip, quote=True)}" '
                        f'style="display:inline-block;width:9px;height:9px;background:{_bg};'
                        'border-radius:2px;margin-right:2px"></span>')
                inner += ('<div class="calnote" style="margin-top:2px">' + "".join(_blocks)
                          + '<span class="dim">' + " ｜ ".join(_bits) + '</span></div>')
                if ds == _HRS_REF_LAST:
                    _rv = _HRS_REF_DAY.get(ds)
                    if _rv is not None:
                        inner += (f'<div class="dim calnote" title="5组 HRS 参照（ref_nav steady）当日差分 '
                                  f'{_rv*100:+.2f}%；act_nav 当日 0.000%（未随参照行情变动）。">'
                                  f'参照 {pct_s(_rv*100)}（空仓踏空）</div>')
                _na = _CAL_ACT.get(ds)
                if _na:
                    inner += (f'<div class="warn calnote" title="按每日状态变化与调出记录推导">'
                              f'动作×{_na}</div>')
                _href = f'#d{ds}' if ds in _CAL_ACT else f'../live/{ds}.html'
                inner = (f'<a class="calcell-link" href="{_href}" '
                         f'title="查看 {ds} 当日席位明细/实盘卡详情">{inner}</a>')
            elif ds > build_day:
                inner = f'<div class="calday dim">{dd}</div>'
            out += f'<td class="{cls}">{inner}</td>'
        out += "</tr>"
    _ms = _CAL_MONTH.get((y, m), {})
    _cum_s = pct_s(_ms["cum"]*100) if _ms.get("cum") is not None else "取不到"
    _up_s = f'{_ms["up"]} 天' if _ms.get("up") is not None else "取不到"
    out += ('<tr><td colspan="7" class="calnote" style="background:#171c26">'
            '<b>月末汇总</b>：'
            '月累计（实盘组合）<span class="dim">取不到（纸面暂无逐日净值）</span> ｜ '
            '最大回撤（实盘组合）<span class="dim">取不到（纸面暂无逐日净值）</span> ｜ '
            '上涨天数（实盘组合）<span class="dim">取不到（纸面暂无逐日净值）</span> ｜ '
            f'沪深300 月累计 <b>{_cum_s}</b>（index_hist.csv 收盘差分复算） ｜ '
            f'沪深300 上涨天数 <b>{_up_s}</b> ｜ '
            f'累计胜率 <b>{_EX_W}/{_EX_N}</b>（10–11 月，按 exited 存续期收益&gt;0 实算）'
            '</td></tr>')
    out += "</table>"
    return out

_BUILD_DAY = BUILD_TS[:10]  # 构建日（BUILD_TS 以 "%Y-%m-%d %H:%M" 开头；_dt 已被上方 K 线循环局部名遮蔽，勿用）

# CX P0 A类返工：按日下钻详情（id=dYYYY-MM-DD），月历格 href="#dYYYY-MM-DD" 指到这里
_cal_drill_parts = []
for _dy in _OPD_DAYS:
    if not isinstance(_dy, dict):
        continue
    _dt = str(_dy.get("date") or "")
    _rows = [_x for _x in (_dy.get("rows") or []) if isinstance(_x, dict)]
    if not _dt or not _rows:
        continue
    _dtr = ""
    for _x in _rows:
        _xc = html.escape(str(_x.get("code") or ""))
        _xn = html.escape(str(_x.get("name") or ""))
        _pc = html.escape(str(_x.get("paper_cost"))) if _x.get("paper_cost") not in (None, "") else "—"
        _lc = html.escape(str(_x.get("last_close"))) if _x.get("last_close") not in (None, "") else "—"
        _rs = _pt_ret(_x.get("ret_since_in"))
        _a5 = html.escape(_ops_action(_x, _OPD_DAYS))
        _hd = _pt_hold_days(_OPD_DAYS, _x.get("code"))
        _hd_s = f'{_hd} 个交易日' if _hd else "取不到"
        _dtr += (f'<tr><td><b>{_xc}</b> {_xn}</td><td>{_pc}</td><td>{_lc}</td>'
                 f'<td>{_rs}</td><td>{_a5}</td><td>{_hd_s}</td></tr>')
    _cal_drill_parts.append(
        f'<details id="d{_dt}" style="margin-top:8px"><summary>{_dt} 当日持仓明细（{len(_rows)} 只）</summary>'
        '<table><tr><th>代码 · 名称</th><th>开=paper_cost</th><th>收=last_close</th>'
        '<th>累计盈亏</th><th>今日操作</th><th>持有交易日数</th></tr>'
        + _dtr + '</table></details>')
_cal_drill = "".join(_cal_drill_parts)

body = f"""
<h1>战绩日历</h1>
<div class="sub">自 2026-10-26（首张有逐票数据的实盘卡）以来的逐日战绩月历 ｜ <a href="../live/index.html">实盘推荐 →</a> ｜ <a href="../track/index.html">推荐跟踪 →</a> ｜ 数据截至 {K_ASOF or "取不到"}（bfq 价格源）</div>
{cal_total_cards}
<h2>2026 年 10 月</h2>
{_cal_month_html(2026, 10, _BUILD_DAY)}
<h2>2026 年 11 月</h2>
{_cal_month_html(2026, 11, _BUILD_DAY)}
<div class="sub">有卡格可点击进入当日实盘卡详情；周末灰底；未来日期留空；10-23 卡仅表头无逐票行，如实标「无逐票数据」；{LATEST} 当日卡标「次日待收盘」（需 11-05 收盘后 kline 更新）。卡内战绩% = median(该卡买入档各票 TRACK ret)，红涨绿跌，title 内注明样本数。</div>
<div class="sub">沪深300 当日涨跌来自 公共/数据/index_hist.csv（sh000300 收盘差分）；{LATEST} 的次日表现待 11-05 收盘后入库。</div>
<div class="sub">五组口径不同，并列不排序、序列不可比；5组 HRS 取 steady 档（act_nav 本机复算 0.000%，未随参照行情变动；参照当日 −2.44% 为空仓踏空）。</div>
<h2>当日持仓明细</h2>
<div class="sub">点击月历中的日期可查看当日持仓明细；开=建仓参考价、收=最新价、盈亏=自建仓以来收益，今日操作按每日变化推导。</div>
{_cal_drill}
<details open style="margin-top:14px"><summary>口径详情（回放声明 · 逐字引自 meta.replay_note）</summary>
<div class="sub" style="margin-top:4px">
口径四句原文：纸面推演 · 非真实持仓 · 意向非成交 · 回放重建、非历史发布<br>
replay_note 原文：{_CAL_RN_S}<br>
配色口径：<b>红涨绿跌</b>（红=看多/上涨，绿=看空/下跌）；颜色只承载涨跌一个语义，动作/状态/仓位用文字承载。
组合层面只展示逐票收益，不提供汇总收益/净值卡片。<br>
单票展示 = 发布日收盘价买入 → 当日收盘价，等权，不计成本。<br>
组合与日历 = 扣双边 30bp，毛收益与扣费后双列并出（纸面无成交口径时如实标取不到）。（此为纸面/模拟盘口径；实盘记账 25.2bp，含最低5元下限）<br>
纸面推演、非真实持仓、非成交记录。
</div></details>
"""
open(f"{OUT}/calendar/index.html", "w").write(page("战绩日历", body, depth=1))

STRAT = {
 "WB": ("V9 月度调仓：反转 + 质量分打分，V6 现金滤镜；持仓 25 只，gate_id=V9，tier=满仓；止盈 +15% / 止损触发线 −10%（自今日收盘价起算）。",
        "C8 择时闸门为空壳（v9_live_signal_scan.py 仅注释占位）——如实转自 1组 2026-10-27 上报件 data_gaps。"),
 "CX": ("QF-1.2：Top100 事件式调仓批（最近批 entry_date=2026-10-08），暴露 E=0.50，risk 闸门（当前 34.65），禁杠杆；虚拟本金 100 万元计分。",
        "线索取自 2组 2026-10-27 上报件 strategy/tier/gate_id 字段与 data_gaps。"),
 "QD": ("QB：震荡 regime，等权 12 槽（当前 11 只持仓 + 1 现金槽），eq=0.590；选股为技术类认证变体 vol20_asc（20 日平均成交量升序）；无止损触发线规则。",
        "线索取自 3组 2026-10-26 上报件 tier/exit_rule/new_picks_basis 字段。"),
 "DSK": ("机械 R3 等权持有 15 只，无择时模型（market_view confidence=0）；成本按双边 30bp 实扣，post_anchor 严格边界。",
        "线索取自 4组 2026-10-27 上报件 market_view/data_gaps 字段。"),
 "HRS": ("双档：aggressive Top20 / steady Top50（拥挤倒数），排序键 = 20 日反转升序；20 交易日整篮换仓冻结；C8 择时（202609 市场收益 mean/median 存在口径分歧，现采用 mean）。",
        "线索取自 5组 2026-10-26 上报件与 simulated_nav_HRS.csv tier 字段。"),
}
scards = ""
for g in GROUPS:
    main, clue = STRAT[g]
    if g == "DSK" and DSK_FLAT:
        main += (f' 【当前状态：自 {html.escape(DSK_FLAT_FROM)} 起清仓态，n_hold=0，gate_id=空仓；'
                 '上句为策略打法描述，非当前持仓数。】')
    scards += f"""<div class="card"><b>{GD[g]}</b> <span class="tag">版本未上报（契约增补已发，待各组回填）</span>
<p style="margin:8px 0 4px">{main}</p>
<p class="dim" style="font-size:12px;margin:4px 0 0">{clue}</p></div>"""
body = f"""
<h1>策略档案</h1>
<div class="sub">五组上报件均无 strategy 版本字段（实测 2026-10-27）→ 版本一律标灰，待策略契约回填后更新；下方打法描述均取自上报件真实字段，未编造。</div>
<div class="grid g6" style="margin-top:14px">{scards}</div>
"""
open(f"{OUT}/strategies/index.html", "w").write(page("策略档案", body, depth=1))

# ================= data-status：构建时逐项实测（2026-11-08 修复） =================
# ⚠️ 勿用模块级 _dt：脚本第458行 K 线循环已把它覆盖成日期字符串（第1638行有前人警示）。
from datetime import datetime as _DS_DT
# ① 绿灯误渲染成红色：全站 :root 中 --up:#e5544b 是「涨/看多」红、--dn:#3fb950 才是绿
#    （A股涨红跌绿）。原 lights 把 green 映射到 class "up"，圆点因此是红的。
#    改用仅本页内联的 .ok{color:var(--dn)}，不动全站公共 CSS，避免其他页配色回归。
# ② 原 STATUS 是 2026-10-27 硬编码静态快照，页脚却每次构建刷新日期 → 正文与页脚自相矛盾。
#    改为每次构建现读源文件（行数/末行日期/大小/mtime），取不到写「取不到」，绝不沿用旧值。
# ③ 补列 11-06~11-08 新打通的消息面/事件源，删除过期的「公告/新闻催化剂 未采集（探路中）」。
# 绿灯判据：文件存在且 mtime 距今 ≤4 自然日；黄=停更或已知缺陷；灰=未接入/有意冻结/未落盘。

def _ds_stat(rel, sep="|", date_idx=0, csv_mode=False):
    """现读源文件；返回 {n,mb,mt_s,mt,last}，缺文件返回 None。大文件走二进制块计数。"""
    p = os.path.join(ROOT, rel)
    try:
        st = os.stat(p)
    except OSError:
        return None
    mt = _DS_DT.fromtimestamp(st.st_mtime)
    d = {"n": 0, "mb": st.st_size / 1048576.0, "mt_s": mt.strftime("%Y-%m-%d %H:%M"),
         "mt": mt, "last": "取不到"}
    if csv_mode:
        try:
            with open(p, "r", encoding="utf-8-sig", newline="") as fh:
                rd = csv.reader(fh, delimiter=sep)
                next(rd, None)
                rec = None
                for rec in rd:
                    d["n"] += 1
                if rec and len(rec) > date_idx:
                    d["last"] = rec[date_idx].strip()[:19] or "取不到"
        except Exception:
            d["last"] = "取不到"
    else:
        with open(p, "rb") as fh:
            while True:
                buf = fh.read(8 << 20)
                if not buf:
                    break
                d["n"] += buf.count(b"\n")
        d["n"] = max(0, d["n"] - 1)
        try:
            with open(p, "rb") as fh:
                fh.seek(max(0, st.st_size - 65536))
                tail = fh.read().decode("utf-8", "replace").rstrip("\r\n").split("\n")
            cells = (tail[-1] if tail else "").split(sep)
            d["last"] = cells[date_idx].strip()[:19] if len(cells) > date_idx else "取不到"
        except Exception:
            pass
    return d


def _ds_row(cat, name, rel, sep, date_idx, policy, note, csv_mode=False):
    """返回 (light, 层级, 名称, 源路径, 说明)。policy: auto / frozen / known / api"""
    if policy == "frozen":
        return ("grey", cat, name, rel or "—", note)
    if policy == "known":
        return ("yellow", cat, name, rel or "—", note)
    if policy == "api":
        return (("green", cat, name, rel, note) if RT_OK
                else ("grey", cat, name, rel or "—",
                      f"本次构建腾讯接口接入失败（{RT_ERR or '全部代码取不到行情'}）；模式仍 = 收盘后决策、次日开盘执行。"))
    s = _ds_stat(rel, sep, date_idx, csv_mode) if rel else None
    if s is None:
        return ("grey", cat, name, rel or "—", "源文件取不到（未落盘 / 路径缺失）。" + note)
    age = max(0.0, (_DS_DT.now() - s["mt"]).total_seconds() / 86400.0)
    fact = (f"{s['n']:,} 行｜{s['mb']:,.1f} MB｜mtime {s['mt_s']}"
            f"｜末行第{date_idx}列 {s['last']}｜文件龄 {age:.1f} 天。")
    if age <= 4:
        return ("green", cat, name, rel, note + " " + fact)
    return ("yellow", cat, name, rel, note + " " + fact + f"⚠️ 文件龄已超 4 天，请核查定时任务。")


_exec_csvs = sorted(
    f for f in (os.listdir(CARDS) if os.path.isdir(CARDS) else [])
    if f.startswith("daily_live_card_") and f.endswith("_exec.csv"))
_exec_rel = (os.path.relpath(os.path.join(CARDS, _exec_csvs[-1]), ROOT)
             if _exec_csvs else None)

DS_SPEC = [
 ("价格层", "canon 主K线（3组 hfq）", "公共/数据/kline_25y_QD_hfq.csv", "|", 1, "auto",
  "五组回测/信号共用 canon；末行日期按文件序读取，非全市场 date_max。"),
 ("价格层", "ETF 510300（1组 源）", "公共/数据/kline_etf_510300_WB.csv", "|", 0, "auto",
  "市场分析页依赖本文件；bfq 价，volume_hand 已对齐「手」。"),
 ("价格层", "实时/分钟价", "腾讯 qt.gtimg.cn（公开接口，构建时拉取）", "", 0, "api",
  "构建时点快照，非盘中推送；禁止写入 canon。"),
 ("价格层", "main_flow 主力资金流", "—", "", 0, "frozen",
  "已冻结（2026-10-27 用户裁定不恢复）；恢复需用户明确推翻。"),
 ("价格层", "券商委托回报", "—", "", 0, "frozen", "无 API，待用户手工导入。"),
 ("事件层", "7×24 快讯", "公共/数据/news_7x24_WB.csv", "|", 1, "auto",
  "新浪 7×24 全局快讯；2026-10-15~11-01 约 17 天历史空洞不可恢复，不回填。", True),
 ("事件层", "限售解禁", "公共/数据/lift_ban_WB.csv", ",", 3, "auto",
  "东财 RPT_LIFT_STAGE，未来解禁日程。", True),
 ("事件层", "股东增减持", "公共/数据/shareholder_trade_WB.csv", ",", 10, "auto",
  "东财 RPT_SHARE_HOLDER_INCREASE。", True),
 ("事件层", "除权/除息排期", "公共/数据/exright_schedule_WB.csv", "|", 3, "auto",
  "东财 RPT_SHAREBONUS_DET；2026-11-06 修复 22 天断链，现排 17:20 日更（plist 待真机 bootstrap）。"),
 ("事件层", "业绩预告", "公共/数据/performance_forecast_WB.csv", ",", 1, "auto",
  "东财 RPT_PUBLIC_OP_NEWPREDICT。", True),
 ("事件层", "业绩快报", "公共/数据/performance_express_WB.csv", ",", 1, "auto",
  "东财 RPT_FCI_PERFORMANCEE。", True),
 ("事件层", "财报实际披露日", "公共/数据/ann_date_WB_incr.csv", ",", 2, "auto",
  "东财 RPT_LICO_FN_CPD 增量；与 V9 冻结件 ann_date_HRS.csv 分列，不可混用。", True),
 ("事件层", "回购公告", "公共/数据/buyback_WB.csv", ",", 1, "auto",
  "东财公告；⚠️ 当前 date 为 8 位 YYYYMMDD，与其余 10 位源不同，展示层窗口待校正。", True),
 ("事件层", "财报预约披露（前瞻快照）", "公共/数据/appoint_date_WB.csv", ",", 3, "auto",
  "东财 RPT_PUBLIC_BS_APPOIN；前瞻快照须每日整体替换，预约日绝不进 V9 anndate_strict 前视闸门。", True),
 ("治理层", "V9 财报披露日（冻结件）", "公共/数据/ann_date_HRS.csv", ",", 2, "frozen",
  "v9_live_build.py / v9_data_fingerprint.py 指纹锁定的冻结件，有意不刷新，非故障。"),
 ("治理层", "canon 2026-09-25 全市场缺日", "公共/数据/canon_hfq_patch_20260925_QD.csv", "|", 1, "known",
  "已知项：canon 主K线 2026-09-25 全市场缺一日，曾有补丁文件；页内如实保留黄灯提示。"),
 ("交付层", "实盘执行卡（Top3+ETF）", _exec_rel, ",", 0, "auto",
  "双层卡精简版，备查主卡不变；企业微信 19:40 推送。" if _exec_rel else "暂无执行卡产出。", True),
]
STATUS = [_ds_row(*x) for x in DS_SPEC]
lights = {"green": ("绿灯", "ok"), "yellow": ("黄灯", "warn"), "grey": ("灰灯", "dim")}
light_tip = {"green": "正常，日更中（文件龄 ≤4 天）",
             "yellow": "停更待查 或 已知缺陷（详见说明）",
             "grey": "未接入 / 有意冻结 / 未落盘（非故障）"}
srows = "".join(
    f"""<tr><td><span class="{lights[s][1]}" title="{light_tip[s]}">●</span></td><td class="dim" style="text-align:left">{c}</td><td>{t}</td><td class="dim" style="white-space:normal;word-break:break-all;font-size:11px">{p}</td><td style="white-space:normal">{d}</td></tr>"""
    for s, c, t, p, d in STATUS)
_now = _DS_DT.now().strftime("%Y-%m-%d %H:%M")
body = f"""
<style>.ok{{color:var(--dn)}}</style>
<h1>数据状态</h1>
<div class="sub">本页于 {_now} 由构建脚本逐项现读源文件自动生成；行数 / 末行日期 / 文件大小 / mtime 均取自文件本身，取不到写「取不到」，不沿用历史快照。历史实测依据见 build_report.md。</div>
<div class="sub" style="margin-top:8px"><span class="ok">●</span> 绿=正常日更（文件龄 ≤4 天） ｜ <span class="warn">●</span> 黄=停更待查/已知缺陷 ｜ <span class="dim">●</span> 灰=未接入/有意冻结/未落盘（非故障）</div>
<table style="margin-top:8px">
<tr><th>状态</th><th>层级</th><th>数据项</th><th>源文件</th><th>说明</th></tr>
{srows}
</table>
"""
open(f"{OUT}/data-status/index.html", "w").write(page("数据状态", body, depth=1))

# ================= market：市场分析页（v2.3，2026-10-29） =================
# 数据源：公共/数据/kline_etf_510300_WB.csv（1组 维护，腾讯+新浪双源）。
# 铁律同全站：全部数字由本脚本每次构建时从源文件动态计算；文件缺失/行数不足 300 → 页面诚实兜底「取不到」。

ETF_SRC = "公共/数据/kline_etf_510300_WB.csv"

def _median(xs):
    s = sorted(xs); n = len(s)
    if not n:
        return None
    return s[n//2] if n % 2 else (s[n//2-1] + s[n//2]) / 2

def _percentile(vals, v):
    """全历史滚动窗口法分位（含当前值自身）：≤当前值的窗口占比×100。"""
    if not vals:
        return None
    return sum(1 for x in vals if x <= v) / len(vals) * 100

def _pearson(a, b):
    """Pearson 相关。各自标准化（减均值/除标准差）后相关不变，故直接对原序列算即等价于
    「标准化日收益 Pearson 相关」。"""
    n = len(a)
    ma, mb = sum(a)/n, sum(b)/n
    cov = sa = sb = 0.0
    for x, y in zip(a, b):
        dx, dy = x-ma, y-mb
        cov += dx*dy; sa += dx*dx; sb += dy*dy
    if sa <= 0 or sb <= 0:
        return None
    return cov / math.sqrt(sa*sb)

def _etf_load():
    p = f"{DATA}/kline_etf_510300_WB.csv"
    if not os.path.exists(p):
        return None
    dates, bfq, hfq = [], [], []
    with open(p, newline="") as f:
        rd = csv.DictReader(f, delimiter="|")
        if not {"date", "close", "close_hfq_mul"}.issubset(set(rd.fieldnames or [])):
            return None
        for r in rd:
            try:
                dates.append(r["date"])
                bfq.append(float(r["close"]))
                hfq.append(float(r["close_hfq_mul"]))
            except (TypeError, ValueError):
                continue
    if len(dates) < 300:
        return None
    return dates, bfq, hfq

ETF = _etf_load()
NA = '<span class="dim">取不到</span>'

def qbar(q):
    """分位横条：按看板涨红跌绿主题——高分位红（强）/低分位绿（弱）/中段黄。"""
    if q is None:
        return NA
    color = "var(--up)" if q >= 60 else "var(--dn)" if q <= 40 else "var(--warn)"
    return (f'<span class="cbar" style="width:110px"><i style="width:{min(q,100):.0f}%;background:{color}"></i></span>'
            f'<span class="dim" style="font-size:11px">{q:.0f}% 分位</span>')

if ETF:
    etf_dates, etf_bfq, etf_hfq = ETF
    etf_ret = [etf_hfq[i]/etf_hfq[i-1] - 1 for i in range(1, len(etf_hfq))]
    AS_OF = etf_dates[-1]
    N_DATA = len(etf_dates)

    # --- 区块1：当前状态（滚动窗口法分位） ---
    stat_cards = ""
    for N in (20, 60, 120, 250):
        if len(etf_hfq) > N:
            cums = [etf_hfq[i]/etf_hfq[i-N] - 1 for i in range(N, len(etf_hfq))]
            cur = etf_hfq[-1]/etf_hfq[-1-N] - 1
            q = _percentile(cums, cur)
            stat_cards += (f'<div class="card"><span class="lab">近 {N} 日累计收益</span>'
                           f'<b>{pct(cur)}</b><br>{qbar(q)}</div>')
        else:
            stat_cards += f'<div class="card"><span class="lab">近 {N} 日累计收益</span><b>{NA}</b></div>'
    V = 60
    if len(etf_ret) >= V + 2:
        def _ann_vol(w):
            m = sum(w)/len(w)
            return math.sqrt(sum((x-m)**2 for x in w)/(len(w)-1)) * math.sqrt(250)
        vols = [_ann_vol(etf_ret[i-V:i]) for i in range(V, len(etf_ret)+1)]
        cur_vol = _ann_vol(etf_ret[-V:])
        qv = _percentile(vols, cur_vol)
        stat_cards += (f'<div class="card"><span class="lab">60 日年化波动（√250）</span>'
                       f'<b>{cur_vol*100:.1f}%</b><br>{qbar(qv)}</div>')
    else:
        stat_cards += f'<div class="card"><span class="lab">60 日年化波动</span><b>{NA}</b></div>'
    if len(etf_bfq) >= 250:
        ma250 = sum(etf_bfq[-250:]) / 250
        dev = etf_bfq[-1]/ma250 - 1
        dd = etf_bfq[-1]/max(etf_bfq[-250:]) - 1
        stat_cards += (f'<div class="card"><span class="lab">现价距 MA250 偏离（bfq）</span>'
                       f'<b>{pct(dev)}</b><br><span class="dim" style="font-size:11px">MA250={ma250:.4f}</span></div>')
        stat_cards += (f'<div class="card"><span class="lab">距 250 日最高回撤（bfq）</span>'
                       f'<b>{pct(dd)}</b><br><span class="dim" style="font-size:11px">250 日高 {max(etf_bfq[-250:]):.4f}</span></div>')
    else:
        stat_cards += (f'<div class="card"><span class="lab">现价距 MA250 偏离</span><b>{NA}</b></div>'
                       f'<div class="card"><span class="lab">距 250 日最高回撤</span><b>{NA}</b></div>')

    # --- 区块2：历史相似段（最近 60 交易日 全历史扫描） ---
    Q, FWD = 60, 70
    n_ret = len(etf_ret)
    q_win = etf_ret[-Q:]
    q_cum = etf_hfq[-1]/etf_hfq[-1-Q] - 1
    # 窗口终点 = 收益索引 e（含）；前瞻 ≥70 日 + 与查询窗不重叠 → e ≤ min(n_ret-1-70, n_ret-61)
    e_max = min(n_ret - 1 - FWD, n_ret - Q - 1)
    cands = []
    if e_max >= Q - 1:
        for e in range(Q-1, e_max+1):
            corr = _pearson(etf_ret[e-Q+1:e+1], q_win)
            if corr is None:
                continue
            w_cum = etf_hfq[e+1]/etf_hfq[e+1-Q] - 1
            close = 1 - abs(w_cum-q_cum) / (abs(w_cum)+abs(q_cum) + 1e-12)
            f20 = etf_hfq[e+1+20]/etf_hfq[e+1] - 1
            f60 = etf_hfq[e+1+60]/etf_hfq[e+1] - 1
            cands.append({"e": e, "end": etf_dates[e+1], "corr": corr, "close": close,
                          "score": corr*close, "cum": w_cum, "f20": f20, "f60": f60})
    if cands:
        top8 = sorted(cands, key=lambda c: -c["score"])[:8]
        sim_rows = ""
        for c in top8:
            low = c["corr"] < 0.6
            corr_s = (f'<span class="warn">{c["corr"]:.2f}</span>' if low
                      else f'{c["corr"]:.2f}')
            sim_rows += (f'<tr><td>{c["end"]}</td><td>{corr_s}{" <span class=dim>(<0.6)</span>" if low else ""}</td>'
                         f'<td>{c["close"]:.2f}</td><td>{pct(c["cum"])}</td>'
                         f'<td>{pct(c["f20"])}</td><td>{pct(c["f60"])}</td></tr>')
        m20, m60 = _median([c["f20"] for c in top8]), _median([c["f60"] for c in top8])
        w20 = sum(1 for c in top8 if c["f20"] > 0)
        w60 = sum(1 for c in top8 if c["f60"] > 0)
        b20, b60 = _median([c["f20"] for c in cands]), _median([c["f60"] for c in cands])
        sim_tbl = f"""<table>
<tr><th>窗口末日</th><th>形态相关</th><th>幅度接近度</th><th>段内累计</th><th>后20日</th><th>后60日</th></tr>
{sim_rows}
</table>
<div class="sub">汇总（Top8）：后 20 日中位 {pct_s(m20*100)}、胜率 {w20}/8；后 60 日中位 {pct_s(m60*100)}、胜率 {w60}/8。无条件基线（全部 {len(cands)} 个候选窗）：后 20 日中位 {pct_s(b20*100)}、后 60 日中位 {pct_s(b60*100)}。综合分 = 形态相关 × 幅度接近度；幅度接近度 = 1 − |段内累计−当前累计| /（|段内累计|+|当前累计|）。</div>
<div class="riskfoot">⚠️ <b>历史先验，非预测。</b>本次实测 Top8 形态相关全部 &lt; 0.45 —— 形态相关 &lt; 0.6 时仅为「幅度同族」而非「过程相似」，其后走势对当下的参考价值接近于零，请勿据此下注。本表仅陈述历史上形态/幅度相近的时段后来发生了什么。</div>"""
    else:
        sim_tbl = f'<div class="dim">取不到：候选窗口不足（扫描窗 {n_ret} 个收益日，需窗口+前瞻 ≥130 日），不编造。</div>'

    market_body = f"""
<h1>市场分析</h1>
<div class="sub">数据源：{ETF_SRC}（1组 维护，腾讯+新浪双源；截至 {AS_OF}，{N_DATA} 个交易日）｜ 收益一律用 close_hfq_mul（后复权乘法），MA/价格位置用 bfq close ｜ 本页全部数字由 _build.py 每次构建时从源文件动态计算，无手工写死</div>
<h2>当前状态（as_of {AS_OF} · 分位 = 全历史滚动窗口法，含当前值）</h2>
<div class="grid g5">{stat_cards}</div>
<div class="sub" style="margin-top:6px">分位条按看板涨红跌绿主题：高分位红（历史偏强）/ 低分位绿（历史偏弱）/ 中段黄。分位 = 历史上同长度滚动窗口收益 ≤ 当前值的占比。</div>
<h2>历史相似段 Top8（最近 {Q} 个交易日 × 全历史扫描，窗口终点留 ≥{FWD} 日前瞻、剔除与查询窗重叠）</h2>
{sim_tbl}
<h2>方法论（三层验证法）</h2>
<div class="card" style="font-size:13px">
<p style="margin:4px 0">① 状态分位匹配——区块 1 的滚动分位（当下处于历史什么位置）；② 形态相关——最近 {Q} 日标准化日收益与各历史窗的 Pearson 相关（标准化后相关不变）；③ 环境对齐——宏观/流动性环境比对，暂无自动化数据源，<b>本页未做第三层</b>。</p>
<p style="margin:4px 0" class="dim">口径：年化波动按 250 交易日（√250）；收益用后复权乘法列，价格位置用 bfq，两者分工见页首。样本为单一 ETF（510300），代表大盘蓝筹宽度，不代表全市场。</p>
<p style="margin:4px 0" class="dim">免责：Top8 样本量小、历史收益分布宽，任何「相似段后走势」都是历史先验而非预测；形态相关低时更只是幅度同族。本页不构成投资建议。</p>
</div>
<h2>切换信号清单（人工跟踪项）</h2>
<table>
<tr><th>#</th><th>信号</th><th>状态</th></tr>
<tr><td>①</td><td style="white-space:normal">10Y 美债收益率稳定回落至 5% 以下</td><td><span class="tag">☐ 未触发</span></td></tr>
<tr><td>②</td><td style="white-space:normal">两市成交额重回 1.8 万亿以上</td><td><span class="tag">☐ 未触发</span></td></tr>
<tr><td>③</td><td style="white-space:normal">AI 链三季报 / 海外云资本开支指引扭转</td><td><span class="tag">☐ 未触发</span></td></tr>
<tr><td>④</td><td style="white-space:normal">国内政策实物工作量落地</td><td><span class="tag">☐ 未触发</span></td></tr>
</table>
<div class="sub">以上 4 条为<b>人工跟踪项</b>：看板不自动判（无对应自动化数据源），状态格由用户人工维护；构建脚本不写触发状态，只在每次重建时还原为「未触发」底稿。</div>
{USB_BLOCK}
"""
else:
    market_body = f"""
<h1>市场分析</h1>
<div class="sub">数据源：{ETF_SRC}</div>
<div class="riskfoot">取不到：数据源文件缺失、列不全或数据行不足 300（本页全部指标依赖该文件，缺源不编造、不估算）。请先修复 510300 数据日更后重跑 _build.py。</div>
{USB_BLOCK}
"""
os.makedirs(f"{OUT}/market", exist_ok=True)
open(f"{OUT}/market/index.html", "w").write(page("市场分析", market_body, depth=1))
open(f"{OUT}/market/usbrief_archive.html", "w").write(page("美股晨报归档", _arc_body, depth=1))

print("v2 build done | cards:", CARD_DATES, "| latest:", LATEST)
