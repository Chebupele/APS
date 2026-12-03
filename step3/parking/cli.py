"""Консольное управление моделью."""
import argparse
import json
from pathlib import Path
import sys
from .model import DEFAULTS, SimulationModel, validate_config
from .experiments import run_auto, compare
from .reports import save_result, save_charts


def f(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}"


def table(headers, rows):
    rows = [[str(value) for value in row] for row in rows]
    widths = [max(len(str(h)), *(len(row[i]) for row in rows)) for i, h in enumerate(headers)]
    print(" | ".join(str(h).ljust(w) for h, w in zip(headers, widths)))
    print("-+-".join("-"*w for w in widths))
    for row in rows:
        print(" | ".join(value.ljust(w) for value, w in zip(row, widths)))


def show_stats(stats):
    print(f"\nВремя: {f(stats['time'])} с. Создано: {stats['generated']}; "
          f"обработано: {stats['completed']}; отказы: {stats['refused']}; осталось: {stats['remaining']}.")
    print("\nПо камерам (время — в секундах, дисперсия — в с²):")
    table(["Камера", "Создано", "Отказы", "Готово", "p отказа", "t ожид.", "t обсл.", "t сист.", "D ожид.", "D обсл."],
          [[f"И{s['source']}", s["generated"], s["refused"], s["completed"], f(s["refusal"]),
            f(s["wait"]["mean"]), f(s["service"]["mean"]), f(s["system"]["mean"]),
            f(s["wait"]["variance"]), f(s["service"]["variance"])] for s in stats["sources"]])
    print("\nПо приборам:")
    table(["Прибор", "Обработано", "Занят, с", "Загрузка"],
          [[f"П{w['worker']}", w["completed"], f(w["busy"]), f(w["utilization"])]
           for w in stats["workers"]])
    print("Времена — по завершённым заявкам; «—» — недостаточно данных.")


def action_text(a):
    r = a["request"]["label"]
    if a["action"] == "GENERATED": return f"{r}: создан камерой И{a['request']['source']}"
    if a["action"] == "BUFFERED": return f"{r}: записан в Б{a['slot']}"
    if a["action"] == "REFUSED": return f"{r}: выбит из Б{a['slot']} как самый старый"
    if a["action"] == "SELECTED": return f"{r}: выбран из Б{a['slot']} по LIFO"
    if a["action"] == "STARTED": return f"{r}: начал обработку на П{a['worker']}"
    return f"{r}: обработан прибором П{a['worker']}"


def show_state(model):
    s = model.snapshot()
    phase = "завершён" if s["done"] else "дообслуживание" if s["phase"] == "drain" else "генерация"
    print("\n" + "="*76)
    print(f"Шаг {s['step']} | t = {f(s['time'])} с | {phase} | УБ -> Б{s['ub']} | УП -> П{s['up']}")
    print("КАМЕРЫ: " + " ".join(f"И{x['id']}" for x in s["sources"]))
    print("    |  ДП: запись по кольцу, выбивание самой старой заявки")
    print("    v")
    for start in range(0, len(s["buffer"]), 8):
        print("БУФЕР: " + " ".join(f"[Б{i}: {r['label'] if r else '-'}]"
                                  for i, r in enumerate(s["buffer"])
                                  if start <= i < start+8))
    print("    |  ДВ: LIFO, свободный прибор по кольцу")
    print("    v")
    for w in s["workers"]:
        r = w["request"]
        print(f"П{w['id']}: " + (f"{r['label']}, завершение в {f(w['finish'])} с" if r else "свободен"))
    stats = s["stats"]
    print(f"Создано: {stats['generated']} | готово: {stats['completed']} | "
          f"выбито: {stats['refused']} | в системе: {stats['remaining']}")
    if s["actions"]:
        print("\nДействия последнего события:")
        for a in s["actions"]: print("  " + action_text(a))
    print("\nКалендарь:")
    if s["calendar"]:
        table(["Время, с", "Событие", "Объект"],
              [[f(e["time"]), "FINISH" if e["type"] == "FINISH" else "ARRIVAL",
                ("П" if e["type"] == "FINISH" else "И")+str(e["objectId"])] for e in s["calendar"]])
    else: print("  Событий больше нет.")


def step_mode(config):
    model = SimulationModel(config)
    print("\nИ0.3 — третий кадр камеры И0. ДП и ДВ — алгоритмы.")
    print("Один шаг = одно событие и вызванные им действия диспетчеров.")
    show_state(model)
    while not model.done:
        command = input("\nEnter — шаг; число — несколько шагов; j — журнал; s — статистика; q — выход: ").strip().lower()
        if command == "q": return
        if command == "s":
            show_stats(model.statistics.showResults(model.now))
            continue
        if command == "j":
            for a in model.statistics.journal:
                print(f"{a['seq']:>4}  t={f(a['time'])}  {action_text(a)}")
            continue
        if command and (not command.isdigit() or not 1 <= int(command) <= 1000):
            print("Введите число от 1 до 1000 или команду из подсказки.")
            continue
        for _ in range(int(command or 1)):
            if not model.step(): break
        show_state(model)
    print("\nГенерация завершена, все принятые заявки дообслужены.")
    show_stats(model.statistics.showResults(model.now))


def print_run(result):
    print("\n" + result["reason"])
    print(f"Последний seed: {result['seed']}. Прогонов: {len(result['history'])}.")
    table(["Прогон", "Seed", "N", "p отказа", "N достаточно", "p устойчиво"],
          [[h["iteration"], h["seed"], h["count"], f(h["refusal"]),
            "да" if h["enough"] else "нет", "да" if h["stable"] else "нет"] for h in result["history"]])
    show_stats(result["stats"])


def automatic(config, options, output, parameter=None, values=None):
    print("\nРасчёт. Для остановки нажмите Ctrl+C.")
    last = [None]
    def progress(p):
        key = (p.get("point", 0), p["iteration"])
        if last[0] != key:
            print(p["message"], flush=True)
            last[0] = key
    comparison = parameter is not None
    if comparison:
        result = compare(config, dict(options, parameter=parameter, values=values), progress=progress)
        print("\nСравнение по параметру " + parameter)
        table(["Значение", "N", "p отказа", "t ожид.", "t сист.", "Загрузка", "Критерий"],
              [[r["value"], r["stats"]["generated"], f(r["stats"]["refusal"]),
                f(r["stats"]["wait"]["mean"]), f(r["stats"]["system"]["mean"]),
                f(r["stats"]["utilization"]), "выполнен" if r["status"] == "converged" else "не подтверждён"]
               for r in result["rows"]])
    else:
        result = run_auto(config, options, progress=progress)
        print_run(result)
    directory = save_result(result, output, comparison)
    try:
        save_charts(result, directory, comparison)
        print(f"\nГрафики: {(directory/'charts.png').resolve()}")
    except ImportError:
        print("\nДля графиков установите matplotlib: py -3 -m pip install -r requirements.txt")
        print("Таблицы и JSON сохранены; после установки повторите расчёт.")
    print(f"Результаты: {directory.resolve()}")
    return result


def configure(current):
    fields = [
        ("sources", "Число камер n", int), ("workers", "Число приборов k", int),
        ("capacity", "Число ячеек M", int), ("interval_min", "Интервал a, с", float),
        ("interval_max", "Интервал b, с", float), ("service_rate", "Интенсивность μ, 1/с", float),
        ("horizon", "Остановить генерацию в T, с", float), ("seed", "Seed", int)]
    draft = {k: current[k] for k in DEFAULTS}
    print("Enter оставляет прежнее значение. Для дробных чисел можно использовать точку или запятую.")
    for key, label, convert in fields:
        while True:
            raw = input(f"{label} [{draft[key]}]: ").strip()
            if not raw: break
            try:
                draft[key] = convert(raw.replace(",", "."))
                break
            except ValueError: print("Нужно число.")
    return validate_config(draft)


def menu(config, options, output):
    print("\nИСХОДНЫЕ УСЛОВИЯ ВАРИАНТА 2\n"
          "Бизнес-домен: мониторинг занятости парковок.\n"
          "ИБ    - независимые источники бесконечного типа (камеры).\n"
          "ИЗ2   - интервалы поступления равномерные: U(a, b).\n"
          "ПЗ1   - время обслуживания экспоненциальное: Exp(μ).\n"
          "Д1ОЗ1 - запись в общий буфер по кольцу от УБ.\n"
          "Д1ОО3 - при переполнении выбивается самая старая заявка в буфере.\n"
          "Д2П2  - выбор свободного прибора по кольцу от УП.\n"
          "Д2Б2  - выбор самой новой заявки из буфера (LIFO).\n"
          "ОР2   - графики результатов автоматического режима.\n"
          "ОД2   - схема состояния системы в пошаговом режиме.\n"
          "ДП и ДВ - алгоритмы; приборы - обработчики кадров.\n"
          "После остановки генерации оставшиеся заявки дообслуживаются.")
    while True:
        print("\nМОНИТОРИНГ ПАРКОВОК — ВАРИАНТ 2")
        print(f"n={config['sources']}, k={config['workers']}, M={config['capacity']}, "
              f"U({config['interval_min']}, {config['interval_max']}), "
              f"μ={config['service_rate']}, T={config['horizon']}, seed={config['seed']}")
        print("1 — Пошаговый режим\n2 — Автоматический расчёт\n3 — Изменить параметры\n"
              "4 — Сравнить число приборов\n0 — Выход")
        choice = input("> ").strip()
        try:
            if choice == "0": return
            if choice == "1": step_mode(config)
            elif choice == "2": automatic(config, options, output/"auto")
            elif choice == "3": config = configure(config)
            elif choice == "4":
                raw = input("Количество приборов через пробел [1 2 3 4]: ").strip() or "1 2 3 4"
                values = [int(v) for v in raw.split()]
                automatic(config, options, output/"compare", "workers", values)
            else: print("Выберите пункт 0–4.")
        except (ValueError, OSError) as exc: print("Ошибка:", exc)
        except KeyboardInterrupt: print("\nРасчёт остановлен. Возврат в меню.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="СМО: мониторинг парковок, вариант 2")
    parser.add_argument("mode", nargs="?", choices=["step", "auto", "compare"], help="Без режима открывается меню")
    parser.add_argument("--config", type=Path, help="JSON с полями config и options")
    parser.add_argument("--output", type=Path, default=Path("results"), help="Папка для результатов")
    parser.add_argument("--parameter", choices=["workers", "capacity", "sources", "service_rate", "arrival_scale"],
                        default="workers", help="Параметр для compare")
    parser.add_argument("--values", nargs="+", type=float, default=[1, 2, 3, 4], help="Значения для compare")
    args = parser.parse_args(argv)
    try:
        data = json.loads(args.config.read_text(encoding="utf-8-sig")) if args.config else {}
        if not isinstance(data, dict): raise ValueError("В файле конфигурации ожидается объект JSON")
        config, options = validate_config(data.get("config")), data.get("options") or {}
        if not isinstance(options, dict): raise ValueError("options должен быть объектом")
        if args.mode == "step": step_mode(config)
        elif args.mode == "auto": automatic(config, options, args.output)
        elif args.mode == "compare": automatic(config, options, args.output, args.parameter, args.values)
        else: menu(config, options, args.output)
        return 0
    except (EOFError, KeyboardInterrupt):
        print("\nРабота остановлена.")
        return 0
    except (OSError, ValueError) as exc:
        print("Ошибка:", exc, file=sys.stderr)
        return 1
