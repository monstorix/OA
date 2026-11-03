# -*- coding: utf-8 -*-
"""扫描「去旧站化」候选点：旧站兼容开关、旧文件名回退、旧角色映射、遗留列。

旧站下线后按 HANDOVER/08 的 D3 清理；本工具用来复核「是否还有残留」，
数字归零即可认为去旧站化完成。
用法：python3 tools/legacy_scan.py
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

PY = []
for d in ('core', 'oa', 'tools'):
    for f in sorted(os.listdir(d)):
        if f.endswith('.py'):
            PY.append(os.path.join(d, f))

TPL = []
for root, _, fs in os.walk('templates'):
    TPL += [os.path.join(root, f) for f in fs if f.endswith('.html')]

PATTERNS = {
    'OA_LEGACY_ASP 开关': r'OA_LEGACY_ASP',
    'register.asp 302 兼容': r'register\.asp',
    'v1/ 旧站目录引用': r'\bv1/',
    'site.yaml.asp 回退': r'site\.yaml\.asp',
    '旧中文角色映射 urole': r'urole_of\(|DEFAULT_UROLE_MAP|legacy_urole',
    'auth.role_of 废弃函数': r'\brole_of\(',
    'legacy 管理命令': r'manage\.py legacy|LEGACY_UROLE',
    'migrate（旧数据迁移/体检）': r'migrate_views|migrate_guide',
}

print('=== 旧站耦合点 ===')
for label, pat in PATTERNS.items():
    hits = []
    for path in PY + TPL:
        s = io.open(path, encoding='utf-8', errors='replace').read()
        n = len(re.findall(pat, s))
        if n:
            hits.append((path, n))
    total = sum(n for _, n in hits)
    top = ', '.join('%s×%d' % (os.path.basename(p), n) for p, n in sorted(hits, key=lambda kv: -kv[1])[:4])
    print('  %-26s %3d  %s' % (label, total, top))

print('\n=== 遗留列（数据库实际存在与否）===')
import sys
sys.path.insert(0, '.')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'oa.settings')
import django  # noqa: E402

django.setup()
from django.db import connection  # noqa: E402

with connection.cursor() as cur:
    cur.execute("SHOW COLUMNS FROM oauser")
    cols = [r[0] for r in cur.fetchall()]
print('  oauser 列:', cols)
print('  是否仍有 urole:', 'urole' in cols)

print('\n=== 旧站文件 ===')
for p in ('v1', 'config/site.yaml.asp'):
    print('  %-24s %s' % (p, '存在' if os.path.exists(p) else '不存在'))
