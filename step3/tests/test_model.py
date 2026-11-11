import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from parking.model import (FrameRequest, FrameBuffer, EventCalendar, Statistics,
                           IntakeDispatcher, ServiceDispatcher, FrameProcessor,
                           SimulationModel, validate_config, moment, observe, moment_result)
from parking.experiments import run_auto, compare, required_sample


def request(id, time=0, source=0):
    return FrameRequest(id, source, id, time)


class RulesTests(unittest.TestCase):
    def test_ring_does_not_shift_slots(self):
        b = FrameBuffer(4)
        b.insert(3, request(1)); b.insert(0, request(2))
        self.assertEqual(b.findFreeRing(3), 1)
        self.assertEqual(b.takeNewest().id, 2)
        self.assertEqual(b.slots[3].id, 1)
        self.assertIsNone(b.slots[0])

    def test_oldest_is_not_necessarily_at_pointer(self):
        b, stats = FrameBuffer(3), Statistics(2, 1)
        b.insert(0, request(3, 3)); b.insert(1, request(1, 1, 1)); b.insert(2, request(2, 2))
        dp = IntakeDispatcher(b, stats); dp.writePointer = 2
        dp.onGenerated(request(4, 4), 4)
        self.assertEqual([r.id for r in b.slots], [3, 4, 2])
        self.assertEqual(stats.refused, [0, 1])
        self.assertEqual(dp.writePointer, 2)

    def test_lifo_tie_breaks_by_id(self):
        b=FrameBuffer(3)
        for i in range(3): b.insert(i, request(i+1, 1))
        self.assertEqual(b.takeNewest().id, 3)
        self.assertEqual(b.evictOldest()[1].id, 1)

    def test_worker_search_wraps_and_skips_busy(self):
        b, cal, st = FrameBuffer(3), EventCalendar(), Statistics(1, 3)
        workers=[FrameProcessor(i, 1, 42) for i in range(3)]
        workers[2].start(request(99), 0)
        b.insert(0,request(1));b.insert(1,request(2))
        dv=ServiceDispatcher(b, workers, cal, st);dv.processorPointer=2
        dv.dispatch(0)
        self.assertEqual(workers[0].currentRequest.id,2)
        self.assertEqual(workers[1].currentRequest.id,1)
        self.assertEqual(workers[2].currentRequest.id,99)
        self.assertEqual(dv.processorPointer,2)
        self.assertTrue(b.isEmpty())

    def test_busy_processors_do_not_move_pointer_or_preempt(self):
        b, cal, st = FrameBuffer(1), EventCalendar(), Statistics(1, 1)
        w=FrameProcessor(0,1,42);running=request(1);w.start(running,0)
        dp=IntakeDispatcher(b,st);dv=ServiceDispatcher(b,[w],cal,st)
        dp.onGenerated(request(2,1),1);dv.dispatch(1)
        dp.onGenerated(request(3,2),2);dv.dispatch(2)
        self.assertIs(w.currentRequest,running)
        self.assertEqual(dv.processorPointer,0)
        self.assertEqual(b.slots[0].id,3)
        self.assertEqual(st.refused,[1])

    def test_calendar_completion_before_arrival_and_stable_order(self):
        c=EventCalendar()
        c.schedule(1,"ARRIVAL",0);c.schedule(1,"FINISH",2)
        c.schedule(1,"ARRIVAL",1);c.schedule(1,"FINISH",0)
        self.assertEqual([(c.popNext().type) for _ in range(2)],["FINISH","FINISH"])
        self.assertEqual([c.popNext().objectId for _ in range(2)],[0,1])

    def test_one_request_starts_without_wait(self):
        m=SimulationModel(request_limit=1)
        m.run()
        st=m.statistics.showResults(m.now)
        self.assertEqual(st["completed"],1)
        self.assertEqual(st["wait"]["mean"],0)
        self.assertEqual(st["remaining"],0)
        self.assertAlmostEqual(st["system"]["mean"],st["service"]["mean"])

    def test_generation_limit_drains_slow_workers(self):
        m=SimulationModel(dict(sources=4, workers=1, capacity=6, interval_min=.01,
                               interval_max=.02, service_rate=.01),request_limit=30)
        st=m.run()
        self.assertGreater(m.now,m.generationEnd)
        self.assertEqual(st["generated"],30)
        self.assertEqual(st["generated"],st["completed"]+st["refused"])
        self.assertEqual(st["remaining"],0)
        self.assertTrue(m.buffer.isEmpty())
        self.assertTrue(all(w.isFree() for w in m.workers))
        self.assertFalse(m.calendar.snapshot())

    def test_time_horizon_stops_arrivals_but_completes_work(self):
        m=SimulationModel(dict(sources=1,workers=1,capacity=3,interval_min=.1,
                               interval_max=.2,service_rate=.01,horizon=.5))
        st=m.run()
        self.assertGreater(st["time"],.5)
        self.assertEqual(m.generationEnd,.5)
        self.assertTrue(all(a["request"]["created"]<=.5 for a in m.statistics.journal))
        self.assertEqual(st["remaining"],0)

    def test_empty_time_interval_is_accounted(self):
        m=SimulationModel(dict(interval_min=10,interval_max=20,horizon=1))
        st=m.run()
        self.assertEqual(st["time"],1)
        self.assertEqual(st["generated"],0)
        self.assertIsNone(st["refusal"])
        self.assertEqual(st["utilization"],0)

    def test_partial_busy_time_and_sample_variance(self):
        st=Statistics(1,1);r=request(1,1)
        st.record("GENERATED",r,1);r.setState("PROCESSING",2);st.record("STARTED",r,2,0)
        self.assertAlmostEqual(st.showResults(3)["workers"][0]["utilization"],1/3)
        r.setState("DONE",4);st.record("COMPLETED",r,4,0)
        result=st.showResults(5)
        self.assertEqual(result["wait"]["mean"],1)
        self.assertEqual(result["service"]["mean"],2)
        self.assertAlmostEqual(result["utilization"],.4)
        self.assertIsNone(result["wait"]["variance"])
        a=moment()
        for x in [1,2,3]:observe(a,x)
        self.assertEqual(moment_result(a),dict(mean=2,variance=1))

    def test_invariants_at_every_step(self):
        for seed in [1,42,999]:
            m=SimulationModel(dict(sources=4,workers=2,capacity=3,
                                   interval_min=.2,interval_max=.5,service_rate=.7,seed=seed),
                              request_limit=250)
            last=-1
            while not m.done:
                m.step();st=m.statistics.showResults(m.now)
                self.assertGreaterEqual(m.now,last);last=m.now
                queued=[r for r in m.buffer.slots if r]
                busy=[w.currentRequest for w in m.workers if not w.isFree()]
                self.assertEqual(st["remaining"],len(queued)+len(busy))
                self.assertEqual(st["generated"],st["completed"]+st["refused"]+len(queued)+len(busy))
                self.assertEqual(len({r.id for r in queued+busy}),len(queued)+len(busy))
                if queued:self.assertTrue(all(not w.isFree() for w in m.workers))
                for w in st["workers"]:self.assertTrue(0<=w["utilization"]<=1+1e-12)

    def test_reproducible_step_and_auto_core(self):
        a,b=SimulationModel(request_limit=400),SimulationModel(request_limit=400,logging=False)
        while not a.done:a.step()
        self.assertEqual(a.statistics.showResults(a.now),b.run())
        self.assertEqual(a.generationEnd,b.generationEnd)

    def test_validation_rejects_bad_numbers_and_dimensions(self):
        for config in [dict(sources=True),dict(workers=1.5),dict(service_rate=float("nan")),
                       dict(horizon=float("inf")),dict(interval_min=4,interval_max=1),
                       dict(source_intervals=[[1,2]]),dict(worker_rates=[1]),
                       dict(capacity=0)]:
            with self.subTest(config=config),self.assertRaises(ValueError):validate_config(config)


class ExperimentTests(unittest.TestCase):
    def test_formula(self):
        self.assertEqual(required_sample(.1,.1),math.ceil(1.643**2*.9/(.1*.1**2)))
        self.assertIsNone(required_sample(0,.1))

    def test_no_refusals_does_not_claim_precision(self):
        r=run_auto(dict(sources=1,workers=2,interval_min=100,interval_max=200,service_rate=100),
                   dict(pilot=100,limit=200,trials=3))
        self.assertEqual(r["status"],"limited")
        self.assertEqual(r["stats"]["refused"],0)
        self.assertEqual(r["stats"]["generated"],200)
        self.assertGreater(r["stats"]["confidence90"][1],0)

    def test_overload_converges_and_has_no_unfinished(self):
        r=run_auto(dict(sources=2,workers=1,capacity=1,interval_min=.01,interval_max=.02,service_rate=.1),
                   dict(pilot=100,limit=1000))
        self.assertEqual(r["status"],"converged")
        self.assertGreaterEqual(len(r["history"]),2)
        self.assertEqual(r["stats"]["remaining"],0)
        self.assertTrue(r["history"][-1]["stable"])

    def test_cancellation(self):
        with self.assertRaises(InterruptedError):run_auto({},cancelled=lambda:True)

    def test_comparison_rebuilds_device_parameters(self):
        r=compare(dict(worker_rates=[.7,1.2]),dict(parameter="workers",values=[1,3],pilot=100,limit=100))
        self.assertEqual([len(x["stats"]["workers"]) for x in r["rows"]],[1,3])
        self.assertEqual(r["rows"][1]["config"]["worker_rates"],[.7,.7,.7])
        self.assertTrue(all(x["stats"]["remaining"]==0 for x in r["rows"]))


if __name__=="__main__":
    unittest.main()
