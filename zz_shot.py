# -*- coding: utf-8 -*-
"""截图核对存储池页（含总览与台账），用完清理。"""
import os
import subprocess
import sys
import time
from datetime import datetime

sys.path.insert(0, '/home/monstorix/Git/OA')
os.chdir('/home/monstorix/Git/OA')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'oa.settings')
import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.sessions.backends.signed_cookies import SessionStore  # noqa: E402
from django.db import connection  # noqa: E402
from django.test import Client  # noqa: E402

from core import rbac  # noqa: E402
from core.models import Doc, DocPoolLog, OAUser  # noqa: E402

MARK = '__shotpool__'
people = [u for u in OAUser.objects.exclude(id=1)
          if rbac.group_key_for(u) == 'reporter'][:2]


def cleanup():
    ids = list(Doc.objects.filter(DocTitle__startswith=MARK).values_list('id', flat=True))
    if ids:
        marks = ','.join(['%s'] * len(ids))
        with connection.cursor() as cur:
            for table in ('doc_tags', 'doc_reporters', 'doc_revisions', 'doc_edit_locks'):
                try:
                    cur.execute('DELETE FROM %s WHERE doc_id IN (%s)' % (table, marks), ids)
                except Exception:
                    pass
            cur.execute('DELETE FROM doc WHERE id IN (%s)' % marks, ids)
    DocPoolLog.objects.filter(cond_text__contains=MARK).delete()


cleanup()
for person in people:
    for i in range(3):
        Doc.objects.create(DocTitle=MARK + ' %s %d' % (person.username, i),
                           DocContent='<p>x</p>', Reporter=person.id, type=0,
                           status=1, ver=1, DocData=datetime(2026, 1 + i, 8, 9),
                           gjdata=datetime(2026, 1 + i, 8, 9))

st = SessionStore()
st['uid'] = 1
st.save()
client = Client(HTTP_HOST='localhost')
client.cookies[settings.SESSION_COOKIE_NAME] = st.session_key

# 给第一位记者归档两篇（产生台账），第二位留热区做对比
if people:
    client.post('/docs/archive/apply/', {'mode': 'date', 'from': '2026-01-01',
                                         'to': '2026-02-28', 'action': 'archive'})

PORT = 8031
SHOT = '/tmp/visual-shots'
os.makedirs(SHOT, exist_ok=True)
server = subprocess.Popen([sys.executable, 'manage.py', 'runserver', '127.0.0.1:%d' % PORT,
                           '--noreload'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(4)
try:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={'width': 1440, 'height': 1100})
        ctx.add_cookies([{'name': settings.SESSION_COOKIE_NAME, 'value': st.session_key,
                          'domain': '127.0.0.1', 'path': '/'}])
        page = ctx.new_page()
        page.goto('http://127.0.0.1:%d/docs/archive/' % PORT, wait_until='load')
        page.wait_for_timeout(400)
        page.screenshot(path=SHOT + '/30-archive-overview.png', full_page=True)
        print('总览表行数:', page.locator('section.app-list').first.locator('tbody tr').count())
        print('台账行数:', page.locator('section.app-list').last.locator('tbody tr').count())
        page.goto('http://127.0.0.1:%d/docs/?pool=1&reporter=%d' % (PORT, people[0].id),
                  wait_until='load')
        page.wait_for_timeout(300)
        page.screenshot(path=SHOT + '/31-docs-pool-filter.png')
        print('筛选页提示:', page.locator('text=当前筛选').count())
        browser.close()
finally:
    server.terminate()
    cleanup()
    print('已清理夹具')
