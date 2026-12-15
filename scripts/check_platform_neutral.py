"""W2 (Doküman 5): motor, oracle, rapor ve kanıt kodunda platforma özgü kavram denetimi.

Kurallar `scripts/platform_neutral.yaml`'da. Kullanım:
    python scripts/check_platform_neutral.py            # ihlal varsa çıkış kodu 1
    python scripts/check_platform_neutral.py --report   # yalnızca listeler, her zaman 0
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import io
import json
import re
import sys
import tokenize
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import yaml

_DOCSTRING_OWNERS = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
# Kullanıcıya görünen rapor metinleri şablonlarda: Python dışındaki bu dosyalar düz metin olarak taranır.
_TEMPLATE_SUFFIXES = (".j2",)
_JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.DOTALL)


class ConfigError(ValueError):
    """YAML yapılandırma veya tarama hatası."""


@dataclass(frozen=True)
class ForbiddenRule:
    pattern: str
    compiled: re.Pattern[str]
    why: str


@dataclass(frozen=True)
class ExemptEntry:
    path: str
    why: str


@dataclass(frozen=True)
class AllowEntry:
    path: str
    pattern: str
    compiled: re.Pattern[str]
    why: str


@dataclass(frozen=True)
class Config:
    scopes: tuple[str, ...]
    forbidden: tuple[ForbiddenRule, ...]
    exempt: tuple[ExemptEntry, ...]
    allow: tuple[AllowEntry, ...]


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    col: int
    match: str
    pattern: str
    why: str

    def format_line(self) -> str:
        return f"{self.path}:{self.line}:{self.col}: '{self.match}' — {self.why}"

    def to_dict(self) -> dict[str, str | int]:
        return {
            "path": self.path,
            "line": self.line,
            "col": self.col,
            "match": self.match,
            "pattern": self.pattern,
            "why": self.why,
        }


def _require_why(entry: dict[object, object], context: str) -> str:
    why = entry.get("why")
    if not isinstance(why, str) or not why.strip():
        raise ConfigError(f"{context}: 'why' gerekçesi boş olamaz.")
    return why.strip()


def _require_path(entry: dict[object, object], context: str) -> str:
    path = entry.get("path")
    if not isinstance(path, str) or not path.strip():
        raise ConfigError(f"{context}: 'path' alanı boş olamaz.")
    return path.strip().replace("\\", "/")


def _require_pattern(entry: dict[object, object], context: str) -> str:
    pattern = entry.get("pattern")
    if not isinstance(pattern, str) or not pattern:
        raise ConfigError(f"{context}: 'pattern' alanı boş olamaz.")
    return pattern


def _parse_flags(raw_flags: object, context: str) -> int:
    if raw_flags is None or raw_flags == "":
        return 0
    if not isinstance(raw_flags, str):
        raise ConfigError(f"{context}: 'flags' metin olmalıdır.")
    flags = 0
    for ch in raw_flags.strip().lower():
        if ch == "i":
            flags |= re.IGNORECASE
        else:
            raise ConfigError(f"{context}: desteklenmeyen flags değeri '{ch}'.")
    return flags


def load_config(config_path: Path) -> Config:
    """YAML kural dosyasını oku ve doğrula."""
    if not config_path.is_file():
        raise ConfigError(f"Yapılandırma dosyası bulunamadı: {config_path}")
    try:
        raw_text = config_path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"YAML okunamadı ({config_path}): {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError("YAML kökü bir eşleme (dict) olmalıdır.")

    raw_scopes = data.get("scopes") or []
    if not isinstance(raw_scopes, list) or not all(isinstance(s, str) and s.strip() for s in raw_scopes):
        raise ConfigError("'scopes' boş olmayan metin listesi olmalıdır.")
    scopes = tuple(s.strip().strip("/\\").replace("\\", "/") for s in raw_scopes)

    raw_forbidden = data.get("forbidden") or []
    if not isinstance(raw_forbidden, list):
        raise ConfigError("'forbidden' bir liste olmalıdır.")
    forbidden: list[ForbiddenRule] = []
    for idx, item in enumerate(raw_forbidden):
        ctx = f"forbidden[{idx}]"
        if not isinstance(item, dict):
            raise ConfigError(f"{ctx} bir eşleme (dict) olmalıdır.")
        pattern = _require_pattern(item, ctx)
        flags = _parse_flags(item.get("flags"), ctx)
        why_val = item.get("why")
        why = why_val.strip() if isinstance(why_val, str) else ""
        try:
            compiled = re.compile(pattern, flags)
        except re.error as exc:
            raise ConfigError(f"{ctx}: geçersiz düzenli ifade '{pattern}': {exc}") from exc
        forbidden.append(ForbiddenRule(pattern=pattern, compiled=compiled, why=why))

    raw_exempt = data.get("exempt") or []
    if not isinstance(raw_exempt, list):
        raise ConfigError("'exempt' bir liste olmalıdır.")
    exempt: list[ExemptEntry] = []
    for idx, item in enumerate(raw_exempt):
        ctx = f"exempt[{idx}]"
        if not isinstance(item, dict):
            raise ConfigError(f"{ctx} bir eşleme (dict) olmalıdır.")
        exempt.append(ExemptEntry(path=_require_path(item, ctx), why=_require_why(item, ctx)))

    raw_allow = data.get("allow") or []
    if not isinstance(raw_allow, list):
        raise ConfigError("'allow' bir liste olmalıdır.")
    allow: list[AllowEntry] = []
    for idx, item in enumerate(raw_allow):
        ctx = f"allow[{idx}]"
        if not isinstance(item, dict):
            raise ConfigError(f"{ctx} bir eşleme (dict) olmalıdır.")
        path = _require_path(item, ctx)
        pattern = _require_pattern(item, ctx)
        why = _require_why(item, ctx)
        try:
            compiled = re.compile(pattern)
        except re.error as exc:
            raise ConfigError(f"{ctx}: geçersiz düzenli ifade '{pattern}': {exc}") from exc
        allow.append(AllowEntry(path=path, pattern=pattern, compiled=compiled, why=why))

    return Config(
        scopes=scopes,
        forbidden=tuple(forbidden),
        exempt=tuple(exempt),
        allow=tuple(allow),
    )


def _byte_to_char_col(line: str, byte_col: int) -> int:
    # AST bayt ofsetini tokenize'ın karakter sütununa çevir.
    return len(line.encode("utf-8")[:byte_col].decode("utf-8"))


def _docstring_spans(text: str, lines: list[str]) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    tree = ast.parse(text)
    spans: list[tuple[tuple[int, int], tuple[int, int]]] = []
    for node in ast.walk(tree):
        if not isinstance(node, _DOCSTRING_OWNERS) or not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            expr = first.value
            if expr.end_lineno is None or expr.end_col_offset is None:
                continue
            start_col = _byte_to_char_col(lines[expr.lineno - 1], expr.col_offset)
            end_col = _byte_to_char_col(lines[expr.end_lineno - 1], expr.end_col_offset)
            spans.append(((expr.lineno, start_col), (expr.end_lineno, end_col)))
    return spans


def _mask_span(
    lines_chars: list[list[str]],
    start: tuple[int, int],
    end: tuple[int, int],
) -> None:
    start_row, start_col = start
    end_row, end_col = end
    for row in range(start_row, end_row + 1):
        chars = lines_chars[row - 1]
        c0 = start_col if row == start_row else 0
        c1 = end_col if row == end_row else len(chars)
        for idx in range(c0, c1):
            if chars[idx] not in ("\r", "\n"):
                chars[idx] = " "


def _is_docstring_token(
    tok: tokenize.TokenInfo,
    doc_spans: list[tuple[tuple[int, int], tuple[int, int]]],
) -> bool:
    if tok.type != tokenize.STRING:
        return False
    return any(s_start <= tok.start and tok.end <= s_end for s_start, s_end in doc_spans)


def mask_comments_and_docstrings(text: str, rel: str) -> list[str]:
    """Yorum ve docstring token'larını boşlukla maskeleyip satırları döndür."""
    if not text:
        return []
    lines = text.splitlines(keepends=True)
    try:
        doc_spans = _docstring_spans(text, lines)
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (SyntaxError, tokenize.TokenError) as exc:
        raise ConfigError(f"{rel}: Python çözümleme hatası: {exc}") from exc

    # Yorumları ve docstring STRING token'larını satır/sütun bozmadan boşlukla değiştir.
    lines_chars = [list(line) for line in lines]
    for tok in tokens:
        if tok.type == tokenize.COMMENT or _is_docstring_token(tok, doc_spans):
            _mask_span(lines_chars, tok.start, tok.end)
    return ["".join(chars).rstrip("\r\n") for chars in lines_chars]


def _is_exempt(rel: str, exempt: tuple[ExemptEntry, ...]) -> bool:
    return any(rel == entry.path or fnmatch.fnmatchcase(rel, entry.path) for entry in exempt)


def _is_allowed(
    rel: str,
    rule_pattern: str,
    matched_text: str,
    allows: tuple[AllowEntry, ...],
) -> bool:
    for entry in allows:
        if (rel == entry.path or fnmatch.fnmatchcase(rel, entry.path)) and (
            entry.pattern == rule_pattern or entry.compiled.search(matched_text) is not None
        ):
            return True
    return False


def mask_template_comments(text: str) -> list[str]:
    """Jinja yorumlarını ({# ... #}) satır ve sütun bozmadan boşlukla maskele."""
    masked = _JINJA_COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), text)
    return masked.splitlines()


def scan_file(path: Path, rel: str, config: Config) -> list[Finding]:
    """Tek bir Python ya da şablon dosyasını tara ve izinli olmayan bulguları döndür."""
    text = path.read_text(encoding="utf-8")
    if path.suffix in _TEMPLATE_SUFFIXES:
        masked_lines = mask_template_comments(text)
    else:
        masked_lines = mask_comments_and_docstrings(text, rel)
    findings: list[Finding] = []
    for line_no, line_text in enumerate(masked_lines, start=1):
        for rule in config.forbidden:
            for match in rule.compiled.finditer(line_text):
                matched = match.group(0)
                if _is_allowed(rel, rule.pattern, matched, config.allow):
                    continue
                findings.append(
                    Finding(
                        path=rel,
                        line=line_no,
                        col=match.start() + 1,
                        match=matched,
                        pattern=rule.pattern,
                        why=rule.why,
                    )
                )
    return findings


def scan_root(root: Path, config: Config) -> list[Finding]:
    """Kök dizindeki kapsam içi tüm Python dosyalarını tara."""
    aegis_root = root / "src" / "aegis"
    if not aegis_root.is_dir():
        return []

    seen: set[Path] = set()
    targets: list[tuple[str, Path]] = []
    for scope in config.scopes:
        scope_dir = aegis_root / scope
        if not scope_dir.is_dir():
            continue
        files = [
            *scope_dir.rglob("*.py"),
            *(f for suf in _TEMPLATE_SUFFIXES for f in scope_dir.rglob(f"*{suf}")),
        ]
        for py_file in files:
            if not py_file.is_file() or py_file in seen:
                continue
            seen.add(py_file)
            rel = py_file.relative_to(aegis_root).as_posix()
            if not _is_exempt(rel, config.exempt):
                targets.append((rel, py_file))

    targets.sort(key=lambda item: item[0])
    findings: list[Finding] = []
    for rel, py_file in targets:
        findings.extend(scan_file(py_file, rel, config))
    return findings


def _build_parser() -> argparse.ArgumentParser:
    script_dir = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(
        description="src/aegis altındaki kapsamları platforma özgü kavramlara karşı denetler."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=script_dir / "platform_neutral.yaml",
        help="Kural YAML dosyası (varsayılan: scripts/platform_neutral.yaml).",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=script_dir.parent,
        help="Depo kök dizini (varsayılan: betiğin bir üst dizini).",
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Bulguları yalnızca listeler; çıkış kodu her zaman 0 olur.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Bulguları JSON listesi olarak yazdırır.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Komut satırı giriş noktası."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        findings = scan_root(args.root, config)
    except ConfigError as exc:
        print(f"yapılandırma hatası: {exc}", file=sys.stderr)
        return 2

    if args.as_json:
        print(json.dumps([f.to_dict() for f in findings], ensure_ascii=False, indent=2))
    elif findings:
        for finding in findings:
            print(finding.format_line())
        counts = Counter(f.pattern for f in findings)
        print(f"\nÖzet (toplam {len(findings)} bulgu):")
        for pattern, count in counts.items():
            print(f"  {pattern}: {count}")
    else:
        print("Platform bağımsızlık denetimi temiz (0 bulgu).")

    if args.report:
        return 0
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
