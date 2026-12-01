#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GEO 文案自测站自动化入口。

    python geo_run.py fetch                     # 拉取事实/查询/限额
    python geo_run.py check drafts/ --product P01
    python geo_run.py batch drafts/ --product P01 --dry-run
    python geo_run.py batch drafts/ --product P01
    python geo_run.py report
    python geo_run.py export --map t1=drafts/best_p01.txt

令牌优先级：--token > 环境变量 GEO_TOKEN > 当前目录 .token 文件
"""
import sys

from geoauto.cli import main

if __name__ == "__main__":
    sys.exit(main())
