"""Автоматические прогоны и сравнение параметров."""
import math
from .model import SimulationModel, validate_config, number

Z = 1.643  # Доверительная вероятность 0.9, пособие


def wilson(refused, total):
    if not total:
        return [0.0, 1.0]
    p = refused / total
    d = 1 + Z*Z/total
    center = (p + Z*Z/(2*total))/d
    radius = Z*math.sqrt(p*(1-p)/total + Z*Z/(4*total*total))/d
    return [max(0, center-radius), min(1, center+radius)]


def required_sample(p, delta):
    return math.ceil(Z*Z*(1-p)/(p*delta*delta)) if p and p > 0 else None


def run_auto(config, options=None, cancelled=None, progress=None):
    config = validate_config(config)
    options = options or {}
    if not isinstance(options, dict):
        raise ValueError("Параметры эксперимента должны быть объектом")
    pilot = number(options.get("pilot", 1000), "Начальная выборка", 100, 200000, True)
    limit = number(options.get("limit", 50000), "Предельная выборка", pilot, 200000, True)
    delta = number(options.get("delta", .1), "Относительная погрешность", .02, .3)
    trials = number(options.get("trials", 8), "Число уточнений", 2, 12, True)
    n, previous, history = pilot, None, []
    status, reason, result = "limited", "", None
    for iteration in range(trials):
        if cancelled and cancelled(): raise InterruptedError("Расчёт остановлен")
        trial_config = dict(config, seed=(config["seed"]+iteration) % 2147483648)
        def report(count):
            if progress:
                progress(dict(iteration=iteration+1, target=n, generated=count,
                              message=f"Прогон {iteration+1}: {count} / {n} заявок"))
        report(0)
        model = SimulationModel(trial_config, n, logging=False)
        result = model.run(cancelled, report)
        if cancelled and cancelled(): raise InterruptedError("Расчёт остановлен")
        populations = [result] + result["sources"]
        estimates, enough, stable = [], True, previous is not None
        needed = n
        for i, row in enumerate(populations):
            p, count = row["refusal"], row["generated"]
            req = required_sample(p, delta)
            row["confidence90"] = wilson(row["refused"], count)
            row["required"] = req
            estimates.append(p)
            if req is None or count < req:
                enough = False
            if req is None:
                needed = max(needed, n*2)
            elif count:
                needed = max(needed, math.ceil(req*n/count))
            else:
                needed = limit
            if previous is None or p is None or p == 0 or previous[i] is None:
                stable = False
            elif abs(p-previous[i])/p > delta:
                stable = False
        history.append(dict(iteration=iteration+1, seed=trial_config["seed"], count=n,
                            refusal=result["refusal"], required=needed,
                            sourceRefusals=estimates[1:], enough=enough, stable=stable))
        if enough and stable:
            status = "converged"
            reason = "Критерий пособия выполнен для общей доли отказов и каждой камеры."
            break
        previous = estimates
        if n >= limit and (not enough or iteration >= 1):
            reason = "Достигнут предел выборки. Заданная точность доли отказов не подтверждена."
            break
        # При достаточном N ещё один независимый прогон проверяет устойчивость p.
        growth = math.ceil(n*1.5) if enough and not stable and iteration > 0 else n
        n = min(limit, max(growth, needed))
    if not reason:
        reason = "Достигнут предел уточнений. Заданная точность доли отказов не подтверждена."
    if any(r["refusal"] == 0 for r in result["sources"]):
        reason += " Для камеры без отказов относительная погрешность не определяется."
    return dict(config=config, options=dict(pilot=pilot, limit=limit, delta=delta, trials=trials),
                status=status, reason=reason, history=history, stats=result,
                seed=history[-1]["seed"], generationEnd=model.generationEnd,
                note="Точность проверяется только для доли отказов; времена и загрузка — оценки прогона. Интервалы Уилсона 90% ориентировочные: последовательные отказы в СМО могут зависеть друг от друга.")


def compare(config, options, cancelled=None, progress=None):
    config = validate_config(config)
    if not isinstance(options, dict): raise ValueError("Нужны параметры сравнения")
    parameter = options.get("parameter", "workers")
    bounds = dict(workers=(1, 12, True), capacity=(1, 64, True),
                  sources=(1, 12, True), service_rate=(.0001, 10000, False),
                  arrival_scale=(.05, 20, False))
    if parameter not in bounds: raise ValueError("Неизвестный параметр сравнения")
    values = options.get("values", [1, 2, 3, 4])
    if not isinstance(values, list) or not 2 <= len(values) <= 12:
        raise ValueError("Для сравнения нужно от 2 до 12 значений")
    values = sorted(set(number(v, "Значение параметра", *bounds[parameter]) for v in values))
    if len(values) < 2: raise ValueError("Нужны разные значения параметра")
    rows = []
    for i, value in enumerate(values):
        if cancelled and cancelled(): raise InterruptedError("Расчёт остановлен")
        c = dict(config)
        if parameter == "arrival_scale":
            c["source_intervals"] = [[a/value, b/value] for a, b in config["source_intervals"]]
            c["interval_min"] /= value
            c["interval_max"] /= value
        else:
            c[parameter] = value
            if parameter == "sources": c.pop("source_intervals")
            if parameter in ("workers", "service_rate"): c.pop("worker_rates")
        def report(p):
            if progress:
                progress(dict(p, point=i+1, points=len(values),
                              message=f"Точка {i+1}/{len(values)}, {parameter}={value}. " + p["message"]))
        run = run_auto(c, options, cancelled, report)
        rows.append(dict(value=value, **run))
    return dict(parameter=parameter, config=config, rows=rows)
