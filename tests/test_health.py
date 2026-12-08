import subprocess

from orchard import awake, stats
from orchard.node import health


def test_thermal_normal():
    text = "Note: No thermal warning level has been recorded\nNote: No CPU power status has been recorded\n"
    assert health.parse_therm(text) == {"thermal": "normal", "cpu_speed_limit": 100}


def test_thermal_throttled():
    text = "CPU_Scheduler_Limit \t= 100\nCPU_Available_CPUs \t= 12\nCPU_Speed_Limit \t= 62\n"
    assert health.parse_therm(text) == {"thermal": "slowed down by heat", "cpu_speed_limit": 62}


def test_memory_pressure_levels():
    assert health.memory_state(1, 70) == {"memory_pressure": "normal", "memory_free_percent": 70}
    assert health.memory_state(2, 20)["memory_pressure"] == "high"
    assert health.memory_state(4, 5)["memory_pressure"] == "critical"
    assert health.memory_state(None, None)["memory_pressure"] == "unknown"


def test_keep_awake_runs_caffeinate_only_while_busy(monkeypatch):
    started = []

    class Proc:
        def __init__(self, args, **kw):
            started.append(args)
            self.stopped = False

        def terminate(self):
            self.stopped = True

        def poll(self):
            return 0 if self.stopped else None

    monkeypatch.setattr(subprocess, "Popen", Proc)
    keeper = awake.KeepAwake()
    with keeper.busy():
        with keeper.busy():
            assert len(started) == 1
            assert started[0][:2] == ["caffeinate", "-i"]
        assert keeper.process is not None
    assert keeper.process is None


def test_speed_records_are_kept_per_model(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHARD_CONFIG_DIR", str(tmp_path))
    stats.record("org/a", 55.4)
    stats.record("org/a", 61.0)
    stats.record("org/b", 0)  # ignored
    assert stats.speeds() == {"org/a": 61}
