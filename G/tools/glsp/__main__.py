#!/usr/bin/env python3
"""Điểm vào CLI cho `python3 -m tools.glsp` hoặc `python3 tools/glsp/__main__.py`."""

import os
import sys

# Đảm bảo import được `compiler.*` và `tools.*` dù chạy từ thư mục nào
_G_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _G_ROOT not in sys.path:
    sys.path.insert(0, _G_ROOT)

from tools.glsp.server import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
