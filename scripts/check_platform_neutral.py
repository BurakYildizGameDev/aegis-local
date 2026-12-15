"""W2 (Doküman 5): motor, oracle, rapor ve kanıt kodunda platforma özgü kavram denetimi.

Kurallar `scripts/platform_neutral.yaml`'da. Kullanım:
    python scripts/check_platform_neutral.py            # ihlal varsa çıkış kodu 1
    python scripts/check_platform_neutral.py --report   # yalnızca listeler, her zaman 0
"""

from __future__ import annotations
