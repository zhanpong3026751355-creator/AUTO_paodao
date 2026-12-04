# -*- coding: utf-8 -*-
"""Central path resolution for source runs and PyInstaller builds.

``PROJECT_ROOT`` is the writable application directory (repository root in a
source checkout, the executable directory in a frozen build).  ``RESOURCE_ROOT``
is the read-only resource directory (identical to ``PROJECT_ROOT`` for source
runs, ``sys._MEIPASS`` for PyInstaller one-file builds).
"""

import os
import sys


def _project_root():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


PROJECT_ROOT = _project_root()
RESOURCE_ROOT = os.path.abspath(
    getattr(sys, "_MEIPASS", PROJECT_ROOT) if getattr(sys, "frozen", False) else PROJECT_ROOT
)

ASSETS_DIR = os.path.join(RESOURCE_ROOT, "assets")
TEMPLATES_DIR = os.path.join(ASSETS_DIR, "templates")
SPAWN_TEMPLATES_DIR = os.path.join(ASSETS_DIR, "spawn_templates")
POINT_TEMPLATES_DIR = os.path.join(ASSETS_DIR, "point_templates")
ROUTE_TEMPLATES_DIR = os.path.join(ASSETS_DIR, "route_templates")

DATA_DIR = os.path.join(RESOURCE_ROOT, "data")
MODELS_DIR = os.path.join(RESOURCE_ROOT, "models")
TOOLS_DIR = os.path.join(RESOURCE_ROOT, "tools")

RUNTIME_DIR = os.path.join(PROJECT_ROOT, "runtime_data")
ACCOUNTS_FILE = os.path.join(PROJECT_ROOT, "accounts.txt")
PLAY_MODE_SIGNAL_FILE = os.path.join(PROJECT_ROOT, ".auto_flow_play_mode_seen.flag")


def resource_path(*parts):
    return os.path.join(RESOURCE_ROOT, *parts)


def template_path(name):
    return os.path.join(TEMPLATES_DIR, name)


def spawn_template_path(name):
    return os.path.join(SPAWN_TEMPLATES_DIR, name)


def point_template_path(name):
    return os.path.join(POINT_TEMPLATES_DIR, name)


def route_template_path(name):
    return os.path.join(ROUTE_TEMPLATES_DIR, name)


def data_path(name):
    return os.path.join(DATA_DIR, name)


def model_path(name):
    return os.path.join(MODELS_DIR, name)


def runtime_path(name):
    return os.path.join(RUNTIME_DIR, name)


def ensure_runtime_dir():
    os.makedirs(RUNTIME_DIR, exist_ok=True)
    return RUNTIME_DIR
