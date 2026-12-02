"""以行政區季成交中位數預估下一季，事件樣本按事件去重。"""
from collections import defaultdict
from functools import lru_cache
from statistics import median
import re


def quarter(label):
    year, q = label.split("Q")
    return int(year) * 4 + int(q) - 1


def points(history):
    return {quarter(q): price for q, price, count in history if price > 0 and count >= 3}


def baseline(series, q):
    changes = [series[t] / series[t-1] - 1 for t in range(q-3, q+1)
               if t in series and t-1 in series]
    return median(changes) / 2 if len(changes) >= 3 else None


@lru_cache(maxsize=1)
def event_index(data_version, events_version):
    from . import repository as repo
    by_area = defaultdict(list)
    cases = defaultdict(lambda: defaultdict(list))
    towns = repo._load_data()["towns"]
    for row in repo._events():
        date = re.fullmatch(r"(\d{4})-(0[1-9]|1[0-2])(?:-\d{2})?", row.get("日期", ""))
        if not date or row.get("狀態") == "預計" or not row.get("行政區"):
            continue
        q = int(date[1])*4 + (int(date[2])-1)//3
        category = row.get("分類") or row["類型"]
        name = row["名稱"] + row.get("節點", "")
        if row["類型"] == "事件" and re.search("地震|淹水|颱風|土石流", name):
            category = "地震" if "地震" in name else "風災" if "颱風" in name else "水土災害"
        if row["類型"] == "建設":
            if re.search("工廠|設廠|新廠|封裝廠|封測.*廠|晶圓廠|廠房", name):
                category = "工廠"
            elif re.search("總部|百貨|商場|巨蛋|會展中心", name):
                category = "地標"
            phase = row.get("節點", "")
            category += "・" + next((s for s, pattern in [
                ("施工", "動工|開工"), ("啟用", "通車|量產|完工|啟用|營運")
            ] if re.search(pattern, phase)), "其他進度")
        for code in repo._project_places(row)[0]:
            title = row["名稱"] + ("・" + row["節點"] if row.get("節點") else "")
            by_area[code].append((q, category, title))
            series = points(towns.get(code, {}).get("history", []))
            drift = baseline(series, q)
            if drift is not None and q+1 in series and q in series:
                cases[category][(q, row["編號"] or title)].append(series[q+1]/series[q]-1-drift)
    return by_area, cases


def forecast(code, detail, data_version, events_version):
    series = points(detail.get("history", []))
    if not series:
        return
    last = max(series)
    if last != quarter(detail["history"][-1][0]):
        return
    by_area, cases = event_index(data_version, events_version)
    events = by_area[code]

    def estimate(q):
        rate = baseline(series, q)
        if rate is None:
            return None, []
        adjustments, notes = [], []
        for category in sorted({kind for t, kind, _ in events if t == q}):
            peers = [median(values) for (t, _), values in cases[category].items() if t < q]
            if len(peers) >= 3:
                adjustments.append(median(peers) * len(peers)/(len(peers)+5))
                titles = sorted({title for t, kind, title in events if t == q and kind == category})
                notes.append(f"{'、'.join(titles)}（{len(peers)} 個同類歷史案例）")
        return series[q]*(1+rate+(median(adjustments) if adjustments else 0)), notes

    prediction, notes = estimate(last)
    if prediction is None:
        return
    errors = []
    carry_errors = []
    trend_errors = []
    selection_errors = []
    adjusted = 0
    covered = 0
    trials = 0
    latest_check = None
    for q in sorted(series):
        if q+1 in series:
            past, past_notes = estimate(q)
            if past is not None:
                trend = series[q]*(1+baseline(series,q))
                if len(errors) >= 5:
                    previous = [carry_errors, trend_errors, errors]
                    chosen = min(range(3),key=lambda i: sum(previous[i]))
                    selection_errors.append(abs([series[q],trend,past][chosen]-series[q+1]))
                carry_errors.append(abs(series[q]-series[q+1]))
                trend_errors.append(abs(series[q]*(1+baseline(series,q))-series[q+1]))
                adjusted += bool(past_notes)
                error = abs(past-series[q+1])
                if len(errors) >= 5:
                    radius = sorted(errors)[(4*len(errors)+4)//5-1]
                    trials += 1
                    covered += error <= radius
                errors.append(error)
                latest_check = {"quarter": f"{(q+1)//4} Q{(q+1)%4+1}",
                                "estimate": round(past, 2), "actual": series[q+1]}
    if len(errors) < 3:
        return
    mae = sum(errors)/len(errors)
    year, season = divmod(last+1, 4)
    basis = "事件調整依據：" + "、".join(notes) if notes else "本季無足夠同類事件案例，採近期價格趨勢。"
    lines = []
    for q, _, title in sorted(set(events), reverse=True):
        if q-1 in series and q+1 in series:
            a, b = series[q-1], series[q+1]
            lines.append(f"{title}（{q//4} Q{q%4+1}）｜{a:g} → {b:g} 萬／坪（{(b/a-1)*100:+.1f}%）")
    start = last
    while start-1 in series:
        start -= 1
    return dict(label=f"{year} Q{season+1} 約 {prediction:.1f} 萬／坪",
                text=f"{basis} 逐季回測 {len(errors)} 次，平均絕對誤差 {mae:.1f} 萬／坪。",
                history=[series[q] for q in range(start,last+1)], predict=[round(prediction,2)],
                cutoff=f"{last//4} Q{last%4+1}", target=f"{year} Q{season+1}",
                trend_estimate=round(series[last]*(1+baseline(series,last)), 2),
                event_basis=notes,
                tested=len(errors), adjusted=adjusted,
                mae=[round(sum(v)/len(v), 2) for v in (carry_errors, trend_errors, errors)],
                radius=sorted(errors)[(4*len(errors)+4)//5-1] if len(errors)>=5 else None,
                covered=covered, trials=trials, latest_check=latest_check,
                selection_count=len(selection_errors),
                selection_mae=round(sum(selection_errors)/len(selection_errors),2) if selection_errors else None,
                selection_baseline=round(sum(carry_errors[-len(selection_errors):])/len(selection_errors),2) if selection_errors else None,
                comparisons=lines)


def comparable_towns(code, names, detail, towns, directory):
    """只用事件前四季的相對價格路徑選同縣市對照地區。"""
    local = points(detail.get("history", []))
    dates = [p.get("date") for p in detail.get("policies", []) if p.get("scope") == "本區"]
    dates += [m.get("date") for p in detail.get("projects", []) if p.get("scope") == "本區"
              for m in p["milestones"] if m.get("status") != "預計"]
    result = {}
    candidates = [(name[1], t.get("history", []), points(t.get("history", [])))
                  for k, t in towns.items() if k != code and (name := directory.get(k)) and name[2] == names[2]]
    for date in set(dates):
        match = re.match(r"^(\d{4})-(0[1-9]|1[0-2])", date or "")
        if not match:
            continue
        q = int(match[1])*4 + (int(match[2])-1)//3
        before = range(q-4, q)
        if str(q) in result or not all(t in local for t in before):
            continue
        scores = [(sum(abs(series[t]/series[q-4]-local[t]/local[q-4]) for t in before), name, history)
                  for name, history, series in candidates if all(t in series for t in before)]
        if scores:
            _, name, history = min(scores)
            result[str(q)] = {"name": name, "history": [h for h in history if abs(quarter(h[0])-q)<=4 and h[2]>=3]}
    return result
