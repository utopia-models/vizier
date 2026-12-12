#!/usr/bin/env python3
"""eagle_live.py: the Eagle Live server entry point. Runs vizier.py (the file name is kept for the VIZIER_* config and deployed units).
  python3 eagle_live.py [--host H] [--port P] [--config vizier.env]"""
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.argv[0] = str(HERE / "vizier.py")
runpy.run_path(str(HERE / "vizier.py"), run_name="__main__")
