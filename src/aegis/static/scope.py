"""`aegis static --suggest-scope`: koddaki/kaynaklardaki hostlardan `scope.yaml` TASLAĞI (TDD-1 §13.1).

Taslak yetki beyanı boş üretilir: aktif ağ testleri (A15) kullanıcı beyanı doldurmadan başlamaz. Hostlar
yalnızca öneridir; kullanıcı kendi sistemi olmayanları silmelidir.
"""

from __future__ import annotations

import yaml

from aegis.core.hints import StaticResult

HEADER = """\
# scope.yaml TASLAĞI — `aegis static --suggest-scope` üretti ({app}).
# Bu hostlar uygulamanın kodunda/kaynaklarında görülen adreslerdir: KENDİ sistemleriniz olmayanları
# allowed_hosts'tan SİLİN. authorization bölümü boşken aktif testler (IDOR, yeniden oynatma) başlamaz.
"""


def suggest_scope(result: StaticResult) -> str:
    data = {
        "schema_version": 1,
        "authorization": {"statement": "", "owner": "", "date": None},
        "targets": {"apps": [result.app.app_id]},
        "network": {
            "allowed_hosts": list(result.hints.candidate_hosts),
            "denied_hosts": ["*.google.com", "*.googleapis.com", "*.facebook.com"],
            "active_tests": {
                "authz": False,
                "allow_mutating_methods": False,
                "max_requests": 300,
                "rate_limit_rps": 2,
            },
        },
    }
    body = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
    return HEADER.format(app=result.app.app_id) + body
