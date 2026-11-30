"""Where things live. Every path is found relative to this folder, so the repo can be moved or cloned anywhere.
The Python interpreter for the child scripts can be set once with the environment variable SMOOTH_PYTHON.

Order used for the Python interpreter:
  1. the environment variable SMOOTH_PYTHON (full path to python.exe), if set and the file exists
  2. the Python that is running this file (sys.executable)
"""
import os
import subprocess
import sys

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(SCRIPTS)
REPO = os.path.dirname(TOOLS)
UPSCALE_DIR = os.path.join(TOOLS, "upscale-models")


def python_exe():
    env = os.environ.get("SMOOTH_PYTHON", "")
    if env and os.path.isfile(env):
        return env
    return sys.executable


PYTHON = python_exe()

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
