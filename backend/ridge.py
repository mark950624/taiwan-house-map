"""Cross-district ridge regression with a fixed four-quarter chronological holdout."""
from collections import defaultdict
from datetime import date
from functools import lru_cache
from math import exp, log
import re

import numpy as np

from . import repository as repo
from .analysis import forecast, points, quarter


def label(q):
    return f"{q//4} Q{q%4+1}"


def features(local, county, volume, q):
    if not all(t in local for t in (q, q-1, q-2, q-4)):
        return None
    if q not in county or q-1 not in county:
        return None
    return [
        log(local[q]/local[q-1]),
        log(local[q-1]/local[q-2]),
        log(local[q]/local[q-4]),
        log(county[q]/county[q-1]),
        log(local[q]/county[q]),
        log(volume[q]),
    ]


def fit(rows):
    x = np.array([r[0] for r in rows])
    y = np.array([r[1] for r in rows])
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale < 1e-10] = 1
    z = (x-mean)/scale
    # Fixed penalty for mean squared loss; intercept is unpenalized.
    w = np.linalg.solve(z.T@z + 0.05*len(y)*np.eye(z.shape[1]), z.T@(y-y.mean()))
    intercept = y.mean()
    return lambda row: exp(float(intercept + ((row-mean)/scale)@w))


def score(errors):
    if not errors:
        return None
    mae = np.abs(errors).mean(axis=0)
    return dict(n=len(errors), carry=round(float(mae[0]), 3), event=round(float(mae[1]), 3), ridge=round(float(mae[2]), 3))


def report():
    repo._events()
    return build(repo.DATA_FILE.stat().st_mtime_ns, repo._events_cache["mtime"])


@lru_cache(maxsize=1)
def build(price_version, events_version):
    data = repo._load_data()
    dates = re.findall(r"\d{4}-\d{2}-\d{2}",data.get("updated",""))
    if not dates:
        return {}, {}
    end = date.fromisoformat(dates[-1])
    # Exclude the quarter containing the last transaction (possibly incomplete).
    last = end.year*4 + (end.month-1)//3 - 1
    start = last-3
    names = repo._town_names()
    rows, areas = [], {}
    for code,town in data["towns"].items():
        name = names.get(code)
        if not name or name[0] in repo.CITYWIDE:
            continue  # Identical citywide series repeated under multiple town codes.
        history = town.get("history", [])
        local = points(history)
        if not local:
            continue
        county = points(data["counties"].get(name[2], {}).get("history", []))
        volume = {quarter(q):n for q,_,n in history}
        inputs = {}
        for q in local:
            x = features(local, county, volume, q)
            if x is None:
                continue
            inputs[q] = x
            if q+1 < start and q+1 in local:
                rows.append((x, log(local[q+1]/local[q])))
        areas[code] = history, local, inputs
    if len(rows)<30:
        return {}, {}
    predict = fit(rows)
    by_q = defaultdict(list)
    all_errors, town_reports = [], {}
    for code,(history,local,inputs) in areas.items():
        errors = []
        for target in range(start,last+1):
            q = target-1
            if target not in local or q not in inputs:
                continue
            prior = [h for h in history if quarter(h[0])<=q]
            event = forecast(code, {"history":prior},price_version,events_version)
            if not event:
                continue
            actual = local[target]
            delta = [local[q]-actual, event["predict"][0]-actual, local[q]*predict(inputs[q])-actual]
            errors.append(delta)
            all_errors.append(delta)
            by_q[target].append(delta)
        q = max(local)
        if errors or (q in inputs and q>=start-1):
            town_reports[code] = {"scores":score(errors)}
            if q in inputs and q>=start-1:
                town_reports[code].update(target=label(q+1), estimate=round(local[q]*predict(inputs[q]),2))
    return dict(start=label(start), end=label(last), train_end=label(start-1), train_n=len(rows),
                areas=sum(bool(r["scores"]) for r in town_reports.values()), scores=score(all_errors),
                quarters=[dict(target=label(q), scores=score(by_q[q])) for q in range(start,last+1)]), town_reports
