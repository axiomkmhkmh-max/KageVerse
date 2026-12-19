import json
from pathlib import Path

_DIR = Path(__file__).parent
_CACHE = {}

class _Safe(dict):
    def __missing__(self, k): return "{" + k + "}"

def strings(lang):
    """Base language file + the phase 2/3 extension file (same placeholders in every language)."""
    if lang not in _CACHE:
        d = json.loads((_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        for suffix in ("p23", "p5"):
            extra = _DIR / f"{lang}_{suffix}.json"
            if extra.exists(): d.update(json.loads(extra.read_text(encoding="utf-8")))
        _CACHE[lang] = d
    return _CACHE[lang]

def t(lang, key, **kw):
    s = strings(lang).get(key) or strings("fa").get(key) or key
    return s.format_map(_Safe(kw)) if kw else s
