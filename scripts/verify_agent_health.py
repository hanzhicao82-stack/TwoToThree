#!/usr/bin/env python3
"""验收 GPU 节点健康：登录控制面后，对每个注册主机探测/深检，输出结构化 JSON。

用法（对齐 scripts/verify_print_release.py 的验收范式）：
    VERIFY_BASE=https://3d.6.lovesun.top \
    SIMPLE_ADMIN_USER=admin SIMPLE_ADMIN_PASSWORD=... \
    python scripts/verify_agent_health.py [--require-cap hunyuan3d,blender] [--deep]

语义：
  - 列出 /api/gpu/hosts；selfreg 主机直接读其 health/caps/check 状态
    （agent 启动时已真实自检），ssh 主机 POST /hosts/{id}/probe 触发深检
  - 汇总：passed=存在至少一台 enabled+online 且 health in (ok,degraded) 的节点；
    --require-cap 时进一步要求某台该节点 caps 含全部要求能力
  - broken/全离线/缺能力 → exit 1（发布门槛失败）

默认只读状态；加 --deep 会对 selfreg 也发 probe 刷新（代价小）。
"""
from __future__ import annotations
import argparse
import json
import os
import sys
import httpx

base = os.environ.get('VERIFY_BASE', 'http://127.0.0.1:8000')


def _login(client: httpx.Client) -> None:
    user = os.environ.get('SIMPLE_ADMIN_USER', 'admin')
    pw = os.environ.get('SIMPLE_ADMIN_PASSWORD', '')
    if not pw:
        raise RuntimeError('需要 SIMPLE_ADMIN_PASSWORD 环境变量（验收用管理员口令）')
    r = client.post('/api/auth/login', data={'username': user, 'password': pw})
    if r.status_code != 303 and r.status_code != 302:
        raise RuntimeError(f'登录失败 HTTP {r.status_code}: {r.text[:200]}')
    client.headers['Cookie'] = '; '.join(f'{k}={v}' for k, v in client.cookies.items())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--require-cap', default='', help='逗号分隔的必需能力，如 hunyuan3d,blender')
    ap.add_argument('--deep', action='store_true', help='对 selfreg 也发 probe 刷新（默认只读状态）')
    args = ap.parse_args()
    require = [c.strip() for c in args.require_cap.split(',') if c.strip()]

    hosts: list[dict] = []
    try:
        with httpx.Client(base_url=base, timeout=60) as client:
            _login(client)
            r = client.get('/api/gpu/hosts')
            r.raise_for_status()
            hosts = r.json()
            for h in hosts:
                if h.get('provider') == 'selfreg':
                    if args.deep:
                        # probe 触发 agent 重跑自检，刷新 health/caps/check
                        client.post(f"/api/gpu/hosts/{h['id']}/probe", timeout=120)
                        h['status'] = _fresh_status(client, h['id'])
                elif h.get('enabled') and h.get('status', {}).get('online'):
                    # SSH 主机：深检（真实自检），可能耗时 10-60s
                    deep = client.post(f"/api/gpu/hosts/{h['id']}/probe", timeout=300)
                    if deep.status_code == 200:
                        h['status'] = deep.json()
    except httpx.HTTPError as exc:
        print(json.dumps({'passed': False, 'error': f'控制面不可达: {exc}'}, ensure_ascii=False))
        return 1

    rows = []
    for h in hosts:
        s = h.get('status') or {}
        rows.append({
            'id': h.get('id'), 'name': h.get('name'), 'provider': h.get('provider'),
            'enabled': bool(h.get('enabled')), 'online': bool(s.get('online')),
            'health': s.get('health'), 'diskFreeGB': s.get('diskFree'),
            'caps': sorted(k for k, v in (s.get('caps') or {}).items() if v),
            'summary': (s.get('check') or {}).get('summary'),
            'lastError': s.get('lastError'),
        })
    usable = [r for r in rows if r['enabled'] and r['online'] and r['health'] in ('ok', 'degraded')]
    cap_ok = True
    if require:
        cap_ok = any(all(c in r['caps'] for c in require) for r in usable)
    passed = bool(usable) and cap_ok
    print(json.dumps({
        'passed': passed,
        'hostCount': len(rows),
        'usableCount': len(usable),
        'requireCap': require,
        'requireCapSatisfied': cap_ok,
        'hosts': rows,
    }, ensure_ascii=False, indent=2))
    return 0 if passed else 1


def _fresh_status(client: httpx.Client, hid: str) -> dict:
    try:
        r = client.get('/api/gpu/hosts')
        for h in r.json():
            if h.get('id') == hid:
                return h.get('status') or {}
    except Exception:
        pass
    return {}


if __name__ == '__main__':
    sys.exit(main())
