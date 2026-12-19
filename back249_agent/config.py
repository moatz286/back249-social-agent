import os
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
HISTORY_FILE = DATA_DIR / "history.json"
DRAFT_DIR = ROOT / "drafts"

MODEL = os.getenv("BACK249_MODEL") or "claude-sonnet-5-5"
EFFORT = os.getenv("BACK249_EFFORT") or "low"  # low | medium | high
SITE_URL = os.getenv("APP_URL", "https://back-in-249.web.app")
GRAPH_VERSION = os.getenv("FB_GRAPH_VERSION", "v23.0")

# Safe by default: nothing is published unless DRY_RUN=0 is set (the workflows do this).
DRY_RUN = os.getenv("DRY_RUN", "1") != "0"

X_LIMIT = 280
X_URL_WEIGHT = 23

PILLARS = [
    "feature_spotlight",
    "nostalgia",
    "community_prompt",
    "tip",
    "behind_the_scenes",
]
