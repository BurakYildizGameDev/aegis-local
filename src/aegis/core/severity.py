"""Şiddet tablosu — ADR 0006, altın kural K6.

Oracle'lar yalnızca `rule_id` + `confidence` üretir; şiddet `config/severity_rules.yaml`'dan atanır.
Böylece kullanıcı risk iştahına göre şiddetleri koddan bağımsız değiştirebilir.

Biçim:
    version: 1
    rules:
      STAB-CRASH-001: high
      STATIC-SECRET-*: high     # joker: en uzun (en özgül) desen kazanır
"""

from __future__ import annotations

from fnmatch import fnmatchcase
from pathlib import Path

import yaml

from aegis.core.errors import ConfigError
from aegis.core.findings import Severity


class SeverityRules:
    def __init__(self, rules: dict[str, Severity]) -> None:
        self._exact = {k: v for k, v in rules.items() if "*" not in k}
        # özgüllük: daha uzun desen önce
        self._patterns = sorted(((k, v) for k, v in rules.items() if "*" in k), key=lambda kv: -len(kv[0]))

    def severity_for(self, rule_id: str) -> Severity:
        if rule_id in self._exact:
            return self._exact[rule_id]
        for pattern, severity in self._patterns:
            if fnmatchcase(rule_id, pattern):
                return severity
        raise KeyError(
            f"severity_rules.yaml'da tanımsız kural: {rule_id} (her yeni rule_id eklenmeli — Ek B)"
        )

    def __contains__(self, rule_id: object) -> bool:
        if not isinstance(rule_id, str):
            return False
        try:
            self.severity_for(rule_id)
        except KeyError:
            return False
        return True

    def rule_ids(self) -> list[str]:
        return sorted([*self._exact, *(p for p, _ in self._patterns)])


def load_severity_rules(path: Path) -> SeverityRules:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"şiddet tablosu bulunamadı: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: YAML ayrıştırılamadı: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("rules"), dict):
        raise ConfigError(f"{path}: beklenen biçim: {{version: 1, rules: {{RULE-ID: severity}}}}")
    rules: dict[str, Severity] = {}
    valid = ", ".join(s.value for s in Severity)
    for rule_id, value in data["rules"].items():
        try:
            rules[str(rule_id)] = Severity(str(value).lower())
        except ValueError:
            raise ConfigError(f"{path}: {rule_id}: geçersiz şiddet {value!r}; geçerli: {valid}") from None
    return SeverityRules(rules)
