"""调度健康门禁回归：broken/磁盘不足/失败惩罚节点不派发。"""
import json
import pytest

from server.gpu import scheduler
from server.core import dump


class _FakeCur:
    def execute(self, *a, **k):
        return self
    def fetchone(self):
        return {'c': 0}


class _FakeCon:
    def __enter__(self):
        return self
    def __exit__(self, *a):
        pass
    def execute(self, *a, **k):
        return _FakeCur()


_HOSTS: list = []


def _job(**kw):
    base = {'id': 'job_x', 'project_id': 'prj_x',
            'config_snapshot': dump({'primaryBackend': 'hunyuan3d',
                                     'fallbackBackends': ['triposr']})}
    base.update(kw)
    return base


def _host(hid, *, caps=None, online=True, health='ok', disk=100.0,
          enabled=True, streak=0, running=0, maxc=1):
    return {'id': hid, 'name': hid, 'enabled': enabled, 'maxConcurrentJobs': maxc,
            'status': {'online': online, 'health': health, 'diskFree': disk,
                       'caps': caps or {'hunyuan3d': True}, 'runningJobs': running}}


@pytest.fixture
def gate(monkeypatch):
    monkeypatch.setattr(scheduler, 'db', lambda: _FakeCon())
    streak_of = {}

    def fake_list():
        return _HOSTS
    monkeypatch.setattr(scheduler.hosts, 'list_hosts', fake_list)

    def fake_streak(hid):
        return streak_of.get(hid, 0)
    monkeypatch.setattr(scheduler.hosts, 'host_failure_streak', fake_streak)

    class Gate:
        hosts = _HOSTS
        streaks = streak_of
    return Gate


def test_picks_healthy_host(gate):
    _HOSTS[:] = [_host('h1'), _host('h2')]
    h, backend = scheduler._pick_host(_job())
    assert h and h['id'] == 'h1'
    assert backend == 'hunyuan3d'


def test_skips_broken_host(gate):
    _HOSTS[:] = [_host('bad', health='broken', caps={'hunyuan3d': True}),
                 _host('good', caps={'hunyuan3d': True})]
    h, _ = scheduler._pick_host(_job())
    assert h and h['id'] == 'good'


def test_skips_low_disk_host(gate):
    _HOSTS[:] = [_host('full', disk=3.0, caps={'hunyuan3d': True}),
                 _host('ok', caps={'hunyuan3d': True})]
    h, _ = scheduler._pick_host(_job())
    assert h and h['id'] == 'ok'


def test_skips_penalized_host(gate):
    gate.streaks['h1'] = scheduler.hosts._FAIL_MAX_STREAK
    _HOSTS[:] = [_host('h1', caps={'hunyuan3d': True}),
                 _host('h2', caps={'hunyuan3d': True})]
    h, _ = scheduler._pick_host(_job())
    assert h and h['id'] == 'h2'


def test_no_host_when_all_unhealthy(gate):
    _HOSTS[:] = [_host('b1', health='broken'), _host('b2', disk=2.0)]
    assert scheduler._pick_host(_job()) == (None, None)


def test_respects_capability(gate):
    # 自检 caps 不含 hunyuan3d → 不派（避免假能力）
    _HOSTS[:] = [_host('nohy', caps={'blender': True})]
    assert scheduler._pick_host(_job()) == (None, None)
