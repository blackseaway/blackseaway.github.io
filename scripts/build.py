"""Build the static site into _site/ (EN / RO / BG / FI / ET / LT).

python scripts/build.py           build with DeepL translation of articles (if key present)
python scripts/build.py --offline build without calling DeepL
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import re
import shutil
import sys
from collections import Counter
from email.utils import format_datetime
from pathlib import Path

import markdown
import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape

from cards import news_card, og_card
from common import CONFIG, CONTENT, DATA, ROOT, iso, load_json, now_utc, parse_iso, save_json, site_config

OUT = ROOT / "_site"
POST_TR_FILE = DATA / "post_translations.json"
OFFLINE = "--offline" in sys.argv
