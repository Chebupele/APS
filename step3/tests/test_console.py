import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"step3"))
from parking.experiments import run_auto
from parking.reports import save_result


class ConsoleTests(unittest.TestCase):
    def run_cli(self, arguments=(), inputs=""):
        return subprocess.run([sys.executable, str(ROOT/"run.py"), *arguments],
                              input=inputs, encoding="utf-8", capture_output=True,
                              cwd=ROOT, timeout=30)

    def test_menu_step_journal_stats_and_exit(self):
        r = self.run_cli(inputs="1\n\nj\ns\nq\n0\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        for text in ["Шаг 1", "УБ -> Б1", "И0.1", "Календарь:", "По камерам"]:
            self.assertIn(text, r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_invalid_command_does_not_advance_model(self):
        r = self.run_cli(["step"], inputs="oops\n0\n1001\nq\n")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.count("Введите число от 1 до 1000"), 3)
        self.assertNotIn("Шаг 1 |", r.stdout)

    def test_batch_steps_reach_complete_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)/"short.json"
            config.write_text(json.dumps(dict(config=dict(horizon=3))), encoding="utf-8")
            r = self.run_cli(["step", "--config", str(config)], inputs="1000\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("все принятые заявки дообслужены", r.stdout)
        self.assertIn("осталось: 0", r.stdout)
        self.assertIn("Событий больше нет", r.stdout)

    def test_invalid_config_is_a_readable_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp)/"bad.json"
            config.write_text('{"config":{"capacity":0}}', encoding="utf-8")
            r = self.run_cli(["auto", "--config", str(config)])
        self.assertEqual(r.returncode, 1)
        self.assertIn("capacity", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_refusal_shows_replacement_and_other_slots(self):
        r = self.run_cli(["step", "--config", "step3/example.json"], inputs="6\n\nq\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        output = r.stdout.split("Шаг 7 |", 1)[1]
        self.assertIn("[! ОТКАЗ", output)
        self.assertIn("И2.1: выбит из Б2", output)
        self.assertIn("И3.2: записан в Б2", output)
        buffer = output.split("БУФЕР ПОСЛЕ КОМАНДЫ", 1)[1].split("ПРИБОРЫ ПОСЛЕ КОМАНДЫ", 1)[0]
        rows = {cells[0]: cells for line in buffer.splitlines()
                if len(cells := [x.strip() for x in line.split("|")]) == 5 and cells[0].startswith("Б")}
        self.assertEqual(rows["Б2 *"][1:3], ["И2.1", "И3.2"])
        self.assertEqual(rows["Б0"][1:3], ["И0.2", "И0.2"])
        self.assertEqual(rows["Б1"][1:3], ["И2.2", "И2.2"])
        self.assertEqual(rows["Б3"][1:3], ["И3.1", "И3.1"])
        self.assertIn("УБ -> Б3 (было Б2)", output)

    def test_batch_retains_refusals_before_last_event(self):
        r = self.run_cli(["step", "--config", "step3/example.json"], inputs="10\nq\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        output = r.stdout.split("Шаг 10 |", 1)[1]
        self.assertIn("И2.1: выбит из Б2", output)
        self.assertIn("И3.1: выбит из Б3", output)
        self.assertIn("Пришло: 9 | Отказов: 2 | Начали: 3 | Завершили: 1", output)
        self.assertLess(output.index("И2.1: выбит"), output.index("И3.1: выбит"))

    def test_completion_and_reassignment_are_both_visible(self):
        r = self.run_cli(["step", "--config", "step3/example.json"], inputs="8\n\nq\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        output = r.stdout.split("Шаг 9 |", 1)[1]
        self.assertIn("[ГОТОВО", output)
        self.assertIn("И1.1: обработан прибором П1", output)
        self.assertIn("И1.2: выбран из Б3 по LIFO", output)
        self.assertIn("И1.2: начал обработку на П1", output)
        self.assertIn("Завершили: 1", output)

    def test_exports_match_calculated_totals(self):
        r = run_auto(dict(sources=2, workers=1, capacity=1, interval_min=.01,
                          interval_max=.02, service_rate=.1), dict(pilot=100, limit=200))
        with tempfile.TemporaryDirectory() as tmp:
            save_result(r, tmp)
            directory = Path(tmp)
            saved = json.loads((directory/"result.json").read_text(encoding="utf-8"))
            with (directory/"sources.csv").open(encoding="utf-8-sig", newline="") as f:
                sources = list(csv.DictReader(f, delimiter=";"))
            with (directory/"workers.csv").open(encoding="utf-8-sig", newline="") as f:
                workers = list(csv.DictReader(f, delimiter=";"))
        self.assertEqual(saved["stats"], r["stats"])
        self.assertEqual(sum(int(s["generated"]) for s in sources), r["stats"]["generated"])
        self.assertEqual(sum(int(w["completed"]) for w in workers), r["stats"]["completed"])
        self.assertEqual([float(s["p_refusal"]) for s in sources],
                         [s["refusal"] for s in r["stats"]["sources"]])


if __name__ == "__main__":
    unittest.main()
