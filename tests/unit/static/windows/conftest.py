"""Windows statik analiz testleri `--extra windows` (pefile, dnfile, olefile, asn1crypto) ister;
yoksa atlanır."""

from __future__ import annotations

import importlib.util

_MISSING = [m for m in ("pefile", "dnfile", "olefile", "asn1crypto") if importlib.util.find_spec(m) is None]

collect_ignore_glob = ["test_*.py"] if _MISSING else []
