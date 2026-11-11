"""Дискретно-событийная модель СМО, вариант 2."""
from __future__ import annotations
from collections import deque
from dataclasses import dataclass
import heapq
import math
import random

DEFAULTS = dict(sources=3, workers=2, capacity=6, interval_min=1.0,
                interval_max=4.0, service_rate=0.7, horizon=120.0, seed=42)
ACTIONS = dict(GENERATED="Создан кадр", BUFFERED="Запись в буфер", REFUSED="Выбивание",
               SELECTED="Выбор по LIFO", STARTED="Начало обработки", COMPLETED="Обработка завершена")


def number(value, name, lo, hi, integer=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{name}: нужно конечное число")
    if not lo <= value <= hi or (integer and int(value) != value):
        raise ValueError(f"{name}: допустимо от {lo} до {hi}" + (" (целое)" if integer else ""))
    return int(value) if integer else float(value)


def validate_config(data=None):
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError("Параметры должны быть объектом")
    c = {k: data.get(k, v) for k, v in DEFAULTS.items()}
    for k, lo, hi, integer in [
        ("sources", 1, 12, True), ("workers", 1, 12, True), ("capacity", 1, 64, True),
        ("interval_min", 0.0001, 100000, False), ("interval_max", 0.0001, 100000, False),
        ("service_rate", 0.0001, 10000, False), ("horizon", 0.001, 100000, False),
        ("seed", 0, 2147483647, True)]:
        c[k] = number(c[k], k, lo, hi, integer)
    if c["interval_min"] >= c["interval_max"]:
        raise ValueError("Минимальный интервал должен быть меньше максимального")
    intervals = data.get("source_intervals")
    rates = data.get("worker_rates")
    if intervals is not None:
        if not isinstance(intervals, list) or len(intervals) != c["sources"]:
            raise ValueError("Нужна пара интервалов для каждой камеры")
        clean = []
        for pair in intervals:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("Для камеры нужны два числа: a и b")
            a, b = [number(x, "Интервал камеры", .0001, 100000) for x in pair]
            if a >= b:
                raise ValueError("У каждой камеры a должно быть меньше b")
            clean.append([a, b])
        c["source_intervals"] = clean
    else:
        c["source_intervals"] = [[c["interval_min"], c["interval_max"]] for _ in range(c["sources"])]
    if rates is not None:
        if not isinstance(rates, list) or len(rates) != c["workers"]:
            raise ValueError("Нужна интенсивность для каждого прибора")
        c["worker_rates"] = [number(x, "Интенсивность прибора", .0001, 10000) for x in rates]
    else:
        c["worker_rates"] = [c["service_rate"]] * c["workers"]
    return c


@dataclass
class FrameRequest:
    id: int
    sourceId: int
    sourceNumber: int
    createdAt: float
    startedAt: float = -1
    finishedAt: float = -1
    status: str = "CREATED"
    slot: int | None = None

    def key(self):
        return self.createdAt, self.id

    def getSourceId(self):
        return self.sourceId

    def getTimes(self):
        return [self.createdAt, self.startedAt, self.finishedAt]

    def setState(self, status, now):
        self.status = status
        if status == "PROCESSING":
            self.startedAt = now
        elif status == "DONE":
            self.finishedAt = now

    def as_dict(self):
        return dict(id=self.id, source=self.sourceId, number=self.sourceNumber,
                    label=f"И{self.sourceId}.{self.sourceNumber}", created=self.createdAt,
                    started=self.startedAt, finished=self.finishedAt, status=self.status,
                    slot=self.slot)


class CameraSource:
    def __init__(self, id, a, b, seed):
        self.id, self.minInterval, self.maxInterval = id, a, b
        self._rng = random.Random(f"{seed}:source:{id}")
        self._number = 0

    def generate(self, now, id):
        self._number += 1
        return FrameRequest(id, self.id, self._number, now)

    def nextArrival(self, now):
        return now + self._rng.uniform(self.minInterval, self.maxInterval)


@dataclass
class Event:
    time: float
    type: str
    objectId: int
    serial: int = 0

    def getTime(self): return self.time
    def getType(self): return self.type
    def getObjectId(self): return self.objectId

    def as_dict(self):
        return dict(time=self.time, type=self.type, objectId=self.objectId, serial=self.serial)


class EventCalendar:
    def __init__(self):
        self._events = []
        self._serial = 0

    def schedule(self, time, type, objectId):
        if type not in ("FINISH", "ARRIVAL") or not math.isfinite(time) or time < 0:
            raise ValueError("Некорректное событие")
        self._serial += 1
        event = Event(time, type, objectId, self._serial)
        heapq.heappush(self._events, (time, 0 if type == "FINISH" else 1, event.serial, event))

    def nextTime(self):
        return self._events[0][0] if self._events else None

    def popNext(self):
        return heapq.heappop(self._events)[3]

    def closeArrivals(self):
        self._events = [item for item in self._events if item[3].type != "ARRIVAL"]
        heapq.heapify(self._events)

    def snapshot(self):
        return [item[3].as_dict() for item in sorted(self._events)]


class FrameBuffer:
    def __init__(self, capacity):
        self.slots = [None] * capacity

    def isEmpty(self):
        return not any(self.slots)

    def findFreeRing(self, start):
        for offset in range(len(self.slots)):
            i = (start + offset) % len(self.slots)
            if self.slots[i] is None:
                return i
        return None

    def evictOldest(self):
        occupied = [i for i, r in enumerate(self.slots) if r is not None]
        if not occupied:
            raise ValueError("Буфер пуст")
        i = min(occupied, key=lambda i: self.slots[i].key())
        r, self.slots[i] = self.slots[i], None
        r.status = "REFUSED"
        return i, r

    def insert(self, index, request):
        if not 0 <= index < len(self.slots) or self.slots[index] is not None:
            raise ValueError("Ячейка должна быть свободна")
        self.slots[index] = request
        request.slot, request.status = index, "WAITING"

    def takeNewest(self):
        occupied = [i for i, r in enumerate(self.slots) if r is not None]
        if not occupied:
            raise ValueError("Буфер пуст")
        i = max(occupied, key=lambda i: self.slots[i].key())
        r, self.slots[i] = self.slots[i], None
        return r


def moment():
    return dict(n=0, mean=0.0, m2=0.0)


def observe(m, value):
    m["n"] += 1
    delta = value - m["mean"]
    m["mean"] += delta / m["n"]
    m["m2"] += delta * (value - m["mean"])


def moment_result(m):
    return dict(mean=m["mean"] if m["n"] else None,
                variance=max(0.0, m["m2"] / (m["n"] - 1)) if m["n"] > 1 else None)


class Statistics:
    def __init__(self, n, k, logging=True):
        self.generated, self.refused, self.completed = [0]*n, [0]*n, [0]*n
        self._moments = [{key: moment() for key in ("wait", "service", "system")} for _ in range(n)]
        self._all = {key: moment() for key in ("wait", "service", "system")}
        self.busyTime, self._busySince, self._workerCompleted = [0.0]*k, [None]*k, [0]*k
        self.journal = deque(maxlen=300)
        self._logging, self._serial = logging, 0
        self.lastActions = []

    def record(self, action, request, now, workerId=-1):
        i = request.sourceId
        if action == "GENERATED": self.generated[i] += 1
        elif action == "REFUSED": self.refused[i] += 1
        elif action == "STARTED":
            self._busySince[workerId] = now
        elif action == "COMPLETED":
            self.completed[i] += 1
            self._workerCompleted[workerId] += 1
            self.busyTime[workerId] += now - self._busySince[workerId]
            self._busySince[workerId] = None
            values = dict(wait=request.startedAt-request.createdAt,
                          service=request.finishedAt-request.startedAt,
                          system=request.finishedAt-request.createdAt)
            for key, value in values.items():
                observe(self._moments[i][key], value)
                observe(self._all[key], value)
        if self._logging:
            self._serial += 1
            r = request.as_dict()
            entry = dict(seq=self._serial, time=now, action=action, title=ACTIONS[action],
                         request=r, worker=workerId, slot=request.slot)
            self.journal.append(entry)
            self.lastActions.append(entry)

    def showResults(self, horizon):
        sources = []
        for i, g in enumerate(self.generated):
            metrics = {key: moment_result(m) for key, m in self._moments[i].items()}
            sources.append(dict(source=i, generated=g, refused=self.refused[i], completed=self.completed[i],
                                remaining=g-self.refused[i]-self.completed[i],
                                refusal=self.refused[i]/g if g else None, **metrics))
        workers = []
        for i, busy in enumerate(self.busyTime):
            active = self._busySince[i]
            busy += max(0.0, horizon-active) if active is not None else 0.0
            workers.append(dict(worker=i, busy=busy, completed=self._workerCompleted[i],
                                utilization=busy/horizon if horizon > 0 else 0.0))
        generated, refused, completed = sum(self.generated), sum(self.refused), sum(self.completed)
        return dict(time=horizon, generated=generated, refused=refused, completed=completed,
                    remaining=generated-refused-completed, refusal=refused/generated if generated else None,
                    sources=sources, workers=workers,
                    utilization=sum(w["utilization"] for w in workers)/len(workers),
                    **{key: moment_result(m) for key, m in self._all.items()})


class FrameProcessor:
    def __init__(self, id, rate, seed):
        self.id, self.serviceRate = id, rate
        self.currentRequest, self.finishTime = None, None
        self._rng = random.Random(f"{seed}:worker:{id}")

    def isFree(self):
        return self.currentRequest is None

    def start(self, request, now):
        if not self.isFree(): raise ValueError("Прибор занят")
        self.currentRequest = request
        request.setState("PROCESSING", now)
        duration = -math.log(1.0-self._rng.random())/self.serviceRate
        self.finishTime = max(now+duration, math.nextafter(now, math.inf))
        return self.finishTime

    def finish(self, now):
        if self.isFree(): raise ValueError("Прибор уже свободен")
        r = self.currentRequest
        r.setState("DONE", now)
        self.currentRequest, self.finishTime = None, None
        return r


class IntakeDispatcher:
    def __init__(self, buffer, statistics):
        self.buffer, self.statistics = buffer, statistics
        self.writePointer = 0

    def onGenerated(self, request, now):
        self.statistics.record("GENERATED", request, now)
        i = self.buffer.findFreeRing(self.writePointer)
        if i is None:
            i, victim = self.buffer.evictOldest()
            self.statistics.record("REFUSED", victim, now)
        self.buffer.insert(i, request)
        self.writePointer = (i+1) % len(self.buffer.slots)
        self.statistics.record("BUFFERED", request, now)


class ServiceDispatcher:
    def __init__(self, buffer, workers, calendar, statistics):
        self.buffer, self.workers, self.calendar, self.statistics = buffer, workers, calendar, statistics
        self.processorPointer = 0

    def findFreeProcessor(self):
        for offset in range(len(self.workers)):
            i = (self.processorPointer+offset) % len(self.workers)
            if self.workers[i].isFree(): return i
        return None

    def dispatch(self, now):
        while not self.buffer.isEmpty():
            i = self.findFreeProcessor()
            if i is None: return
            request = self.buffer.takeNewest()
            self.statistics.record("SELECTED", request, now)
            t = self.workers[i].start(request, now)
            self.calendar.schedule(t, "FINISH", i)
            self.statistics.record("STARTED", request, now, i)
            self.processorPointer = (i+1) % len(self.workers)


class SimulationModel:
    def __init__(self, config=None, request_limit=None, logging=True):
        self.config = validate_config(config)
        if request_limit is not None:
            request_limit = number(request_limit, "Число заявок", 1, 200000, True)
        self.requestLimit, self._logging = request_limit, logging
        self.initialize()

    def initialize(self):
        c = self.config
        self.now, self.steps, self.requestId = 0.0, 0, 0
        self.horizon = c["horizon"]
        self.sources = [CameraSource(i, *pair, c["seed"]) for i, pair in enumerate(c["source_intervals"])]
        self.workers = [FrameProcessor(i, rate, c["seed"]) for i, rate in enumerate(c["worker_rates"])]
        self.buffer, self.calendar = FrameBuffer(c["capacity"]), EventCalendar()
        self.statistics = Statistics(c["sources"], c["workers"], self._logging)
        self.intake = IntakeDispatcher(self.buffer, self.statistics)
        self.dispatch = ServiceDispatcher(self.buffer, self.workers, self.calendar, self.statistics)
        self.done, self.generationClosed, self.generationEnd = False, False, None
        self.lastEvent = None
        for source in self.sources:
            self._scheduleArrival(source, 0.0)

    def _scheduleArrival(self, source, now):
        t = source.nextArrival(now)
        if self.requestLimit is not None or t <= self.horizon:
            self.calendar.schedule(t, "ARRIVAL", source.id)

    def _closeGeneration(self, time):
        self.generationClosed, self.generationEnd = True, time
        self.calendar.closeArrivals()

    def step(self):
        if self.done: return False
        if self.steps >= 2000000: raise ValueError("Слишком много событий: увеличьте интервалы или уменьшите T")
        self.statistics.lastActions = []
        t = self.calendar.nextTime()
        if self.requestLimit is None and not self.generationClosed and (t is None or t > self.horizon):
            self._closeGeneration(self.horizon)
        if self.calendar.nextTime() is None:
            self.now = max(self.now, self.generationEnd or 0.0)
            self.done = True
            return False
        event = self.calendar.popNext()
        self.now, self.lastEvent = event.time, event
        self.steps += 1
        if event.type == "ARRIVAL":
            source = self.sources[event.objectId]
            self.requestId += 1
            request = source.generate(self.now, self.requestId)
            self.intake.onGenerated(request, self.now)
            if self.requestLimit is not None and self.requestId >= self.requestLimit:
                self._closeGeneration(self.now)
            else:
                self._scheduleArrival(source, self.now)
        else:
            worker = self.workers[event.objectId]
            request = worker.finish(self.now)
            self.statistics.record("COMPLETED", request, self.now, worker.id)
        self.dispatch.dispatch(self.now)
        if self.calendar.nextTime() is None:
            if not self.generationClosed:
                self._closeGeneration(self.horizon if self.requestLimit is None else self.now)
            self.now = max(self.now, self.generationEnd)
            self.done = True
        return True

    def run(self, cancelled=None, progress=None):
        if cancelled and cancelled(): raise InterruptedError("Расчёт остановлен")
        while not self.done:
            self.step()
            if self.steps % 256 == 0:
                if cancelled and cancelled(): raise InterruptedError("Расчёт остановлен")
                if progress: progress(self.requestId)
        if cancelled and cancelled(): raise InterruptedError("Расчёт остановлен")
        return self.statistics.showResults(self.now)

    def snapshot(self):
        stats = self.statistics.showResults(self.now)
        calendar = self.calendar.snapshot()
        next_arrivals = {e["objectId"]: e["time"] for e in calendar if e["type"] == "ARRIVAL"}
        workers = []
        for w in self.workers:
            workers.append(dict(id=w.id, rate=w.serviceRate, free=w.isFree(), finish=w.finishTime,
                                request=w.currentRequest.as_dict() if w.currentRequest else None))
        sources = []
        for s in self.sources:
            sources.append(dict(id=s.id, a=s.minInterval, b=s.maxInterval, next=next_arrivals.get(s.id)))
        return dict(time=self.now, step=self.steps, done=self.done,
                    phase="done" if self.done else "drain" if self.generationClosed else "arrival",
                    generationEnd=self.generationEnd, config=self.config,
                    event=self.lastEvent.as_dict() if self.lastEvent else None,
                    ub=self.intake.writePointer, up=self.dispatch.processorPointer,
                    buffer=[r.as_dict() if r else None for r in self.buffer.slots],
                    sources=sources, workers=workers, calendar=calendar, stats=stats,
                    actions=self.statistics.lastActions, journal=list(self.statistics.journal))
