"""
ALGO V1 - Платформа для диагностики и тестирования математических навыков
"""

__version__ = "1.0.0"
__author__ = "ALGO Team"

# UZ-C1: the phrases of the server in Uzbek next to the Russian ones. Without ALGO_UZ_TEXTS=1 nothing below runs and src.core.uz is never imported.
import os as _os
if _os.environ.get("ALGO_UZ_TEXTS") == "1":
    from src.core.uz.rewrite import install as _uz_install
    _uz_install()
