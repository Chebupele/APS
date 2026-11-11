"""Таблицы CSV/JSON и графики автоматических экспериментов."""
import csv
import json
from pathlib import Path


def save_result(result, directory, comparison=False):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    (directory/"result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    runs = result["rows"] if comparison else [result]
    with (directory/"sources.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["parameter", "value", "seed", "status", "source", "generated", "refused",
                         "completed", "p_refusal", "wait_mean_s", "service_mean_s", "system_mean_s",
                         "wait_variance_s2", "service_variance_s2"])
        for run in runs:
            for s in run["stats"]["sources"]:
                writer.writerow([result.get("parameter", ""), run.get("value", ""), run["seed"],
                                 run["status"], s["source"], s["generated"], s["refused"], s["completed"],
                                 s["refusal"], s["wait"]["mean"], s["service"]["mean"],
                                 s["system"]["mean"], s["wait"]["variance"], s["service"]["variance"]])
    with (directory/"workers.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["parameter", "value", "seed", "worker", "completed", "busy_s", "utilization"])
        for run in runs:
            for w in run["stats"]["workers"]:
                writer.writerow([result.get("parameter", ""), run.get("value", ""), run["seed"],
                                 w["worker"], w["completed"], w["busy"], w["utilization"]])
    return directory


def save_charts(result, directory, comparison=False):
    # Импорт отдельно: пошаговый режим не зависит от библиотеки графиков.
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import PercentFormatter

    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10})
    if comparison:
        names = dict(workers="Число приборов k", capacity="Ёмкость буфера M",
                     sources="Число камер n", service_rate="Интенсивность μ, 1/с",
                     arrival_scale="Множитель интенсивности поступления")
        fig, axes = plt.subplots(2, 2, figsize=(11, 7), constrained_layout=True)
        x = [r["value"] for r in result["rows"]]
        metrics = [("Вероятность отказа", lambda s: s["refusal"], True),
                   ("Среднее ожидание, с", lambda s: s["wait"]["mean"], False),
                   ("Среднее время в системе, с", lambda s: s["system"]["mean"], False),
                   ("Средняя загрузка приборов", lambda s: s["utilization"], True)]
        for ax, (title, getter, percent) in zip(axes.flat, metrics):
            y = [getter(r["stats"]) for r in result["rows"]]
            ax.plot(x, y, "o-", color="#197b65", linewidth=1.5)
            uncertain = [(v, val) for v, val, r in zip(x, y, result["rows"])
                         if r["status"] != "converged" and val is not None]
            if uncertain:
                ax.scatter(*zip(*uncertain), color="#b64d3e", marker="x", s=80,
                           label="Точность не подтверждена", zorder=4)
                ax.legend(fontsize=8)
            ax.set(title=title, xlabel=names[result["parameter"]],
                   ylim=(0, max([v for v in y if v is not None] or [1])*1.1 or 1))
            if percent:
                ax.set_ylim(0, 1.05)
                ax.set_yticks([0, .25, .5, .75, 1])
                ax.yaxis.set_major_formatter(PercentFormatter(1))
            ax.grid(axis="y", alpha=.2)
        fig.suptitle("Мониторинг парковок. Сравнение конфигураций")
    else:
        stats = result["stats"]
        sources, workers = stats["sources"], stats["workers"]
        fig, axes = plt.subplots(3, 3, figsize=(13, 9), constrained_layout=True)
        specifications = [
            ("Создано кадров", sources, lambda s: s["generated"], False),
            ("Вероятность отказа", sources, lambda s: s["refusal"], True),
            ("Обработано кадров", sources, lambda s: s["completed"], False),
            ("Среднее ожидание, с", sources, lambda s: s["wait"]["mean"], False),
            ("Среднее обслуживание, с", sources, lambda s: s["service"]["mean"], False),
            ("Среднее время в системе, с", sources, lambda s: s["system"]["mean"], False),
            ("Дисперсия ожидания, с²", sources, lambda s: s["wait"]["variance"], False),
            ("Дисперсия обслуживания, с²", sources, lambda s: s["service"]["variance"], False),
            ("Загрузка приборов", workers, lambda w: w["utilization"], True),
        ]
        for ax, (title, rows, getter, percent) in zip(axes.flat, specifications):
            labels = [("И"+str(r["source"])) if "source" in r else "П"+str(r["worker"]) for r in rows]
            values = [getter(r) for r in rows]
            ax.bar(labels, [v if v is not None else float("nan") for v in values], color="#428d79")
            for i, value in enumerate(values):
                if value is None: ax.text(i, 0, "нет данных", rotation=90, va="bottom", ha="center", fontsize=8)
            ax.set(title=title, ylim=(0, None))
            if percent:
                ax.set_ylim(0, 1)
                ax.yaxis.set_major_formatter(PercentFormatter(1))
            ax.grid(axis="y", alpha=.2)
            ax.set_axisbelow(True)
        status = "критерий выполнен" if result["status"] == "converged" else "точность не подтверждена"
        fig.suptitle(f"Мониторинг парковок. N = {stats['generated']}, seed = {result['seed']}; {status}")
    for extension in ("png", "svg"):
        fig.savefig(directory/("charts."+extension), dpi=150)
    plt.close(fig)
