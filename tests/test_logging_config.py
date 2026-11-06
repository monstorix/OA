"""logs 组迁入：业务日志命名空间与 stderr 出口（生产即 journal）。"""

from __future__ import annotations

import logging

import pytest
from django.conf import settings

pytestmark = pytest.mark.unit


def test_logging_config_and_sink():
    cfg = settings.LOGGING
    assert "oa" in cfg["loggers"], "缺少 oa 业务日志命名空间"
    handler = cfg["loggers"]["oa"]["handlers"][0]
    assert cfg["handlers"][handler]["class"].endswith("StreamHandler"), \
        "日志应走 StreamHandler（stderr→journal）"
    assert "django.request" in cfg["loggers"], "Django 请求日志未接入"
    assert logging.getLogger("oa.docs").isEnabledFor(logging.INFO), "oa 日志级别未生效"
