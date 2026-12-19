"""Approximate X (Twitter) weighted length: URLs count 23, most scripts 1 (Arabic included),
emoji and CJK count 2."""
import re
from . import config

_URL = re.compile(r"https?://\S+")
_LIGHT = [(0, 4351), (8192, 8205), (8208, 8223), (8242, 8247)]


def _w(ch):
    cp = ord(ch)
    return 1 if any(a <= cp <= b for a, b in _LIGHT) else 2


def weighted_length(text):
    total = 0
    last = 0
    for m in _URL.finditer(text):
        total += sum(_w(c) for c in text[last:m.start()]) + config.X_URL_WEIGHT
        last = m.end()
    total += sum(_w(c) for c in text[last:])
    return total
