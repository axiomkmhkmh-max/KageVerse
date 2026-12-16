import json
from pathlib import Path

_DIR = Path(__file__).parent
_CACHE = {}

class _Safe(dict):
    def __missing__(self, k): return "{" + k + "}"

def strings(lang):
    if lang not in _CACHE:
        _CACHE[lang] = json.loads((_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    return _CACHE[lang]

def t(lang, key, **kw):
    s = strings(lang).get(key) or strings("fa").get(key) or key
    return s.format_map(_Safe(kw)) if kw else s
