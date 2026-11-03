# -*- coding: utf-8 -*-
"""盘点 Django 原生能力的使用度（数据库/验证/CRUD/运维接口）。

用途：框架复盘时快速回答「哪些原生能力已经用上、哪些还在手写」，
输出计数而不是泛泛而谈。配合 HANDOVER/09 使用。
用法：python3 tools/django_audit.py
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

FILES = []
for d in ('core', 'oa'):
    for f in sorted(os.listdir(d)):
        if f.endswith('.py'):
            FILES.append(os.path.join(d, f))
FILES.append('manage.py')

SRC = {p: io.open(p, encoding='utf-8').read() for p in FILES}

CHECKS = {
    '原生 SQL（cursor/cur.execute）': r'\b(?:cursor|cur)\.execute\(',
    'ORM annotate/Subquery/OuterRef': r'\.annotate\(|Subquery\(|OuterRef\(',
    'ORM F()/Q()': r'\bF\("|\bQ\(',
    'ORM bulk_create/bulk_update': r'bulk_create|bulk_update',
    'select_related/prefetch_related': r'select_related|prefetch_related',
    'transaction.atomic': r'transaction\.atomic',
    '自研分页 page_slice': r'page_slice\(',
    'Django Paginator': r'Paginator\(',
    'django.forms / ModelForm': r'from django import forms|ModelForm|forms\.Form',
    'CBV（views.generic）': r'django\.views\.generic',
    'contrib.auth（login/authenticate）': r'from django\.contrib\.auth|authenticate\(|login\(',
    '自研认证（signed cookie + uid）': r'SESSION_COOKIE_NAME|session\[.uid.\]',
    'permission_required/user_passes_test': r'permission_required|user_passes_test',
    '自研守卫 role_required/perm_required': r'@role_required|@perm_required',
    'django.core.cache': r'from django\.core\.cache|cache\.get\(|cache\.set\(',
    '自研 TTL 缓存': r'_CACHE\[|CACHE_TTL',
    'get_object_or_404': r'get_object_or_404',
    'reverse()': r'\breverse\(',
    '硬编码 redirect("/…")': r'redirect\("/|redirect\(f"/',
    'logging': r'^import logging|logging\.getLogger',
    'print( 调试残留': r'(?m)^\s*print\(',
    'handler404/500': r'handler404|handler500',
    'WhiteNoise': r'whitenoise',
}

print('=== Django 原生接口使用情况 ===')
for label, pattern in CHECKS.items():
    per_file = {}
    total = 0
    rx = re.compile(pattern, re.M)
    for path, text in SRC.items():
        n = len(rx.findall(text))
        if n:
            per_file[path] = n
            total += n
    top = ', '.join('%s×%d' % (os.path.basename(k), v)
                    for k, v in sorted(per_file.items(), key=lambda kv: -kv[1])[:4])
    print('  %-34s %4d   %s' % (label, total, top))

print('\n=== 原生 SQL 分布（按文件）===')
for path, text in sorted(SRC.items()):
    n = len(re.findall(r'\b(?:cursor|cur)\.execute\(', text))
    if n:
        print('  %-34s %3d' % (path, n))

print('\n=== 模型 Meta 使用 ===')
models = SRC.get('core/models.py', '')
for key in ('managed = False', 'db_table', 'indexes', 'constraints', 'unique_together'):
    print('  %-18s %d' % (key, models.count(key)))
print('  模型类数:', len(re.findall(r'(?m)^class \w+\(models\.Model\)', models)))

print('\n=== 手写校验函数 ===')
val = SRC.get('core/common.py', '')
print('  common.py 校验/解析函数:', len(re.findall(r'(?m)^def (?:password_error|username_error|parse_date|to_int|parse_ids)', val)))
