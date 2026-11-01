#!/usr/bin/env python3
"""Django 管理入口 —— OA 新栈（v2）。

旧站（AxonASP/VBScript）继续运行在站点根，新栈代码隔离在 v2/ 子目录，
两栈共用同一个 MySQL 库，便于按模块灰度切换。
"""

import os
import sys


def main():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "oa.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "无法导入 Django：请先安装依赖（pip install -r requirements.txt）"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
