"""Themis listesinin biçimini ve sabit girdilerini doğrular."""

import re
from pathlib import Path
from typing import Any

import yaml

LIST_PATH = Path(__file__).parents[3] / "scripts" / "ci" / "gercek" / "themis.yaml"
RAW_PREFIX = "https://raw.githubusercontent.com/the-themis-benchmarks/home/"
COMMIT_PATTERN = re.compile(r"[0-9a-f]{40}")
HASH_PATTERN = re.compile(r"[0-9a-f]{64}")
APP_NAME_PATTERN = re.compile(r"[a-z0-9-]+")


def load_list() -> dict[str, Any]:
    """YAML listesini sözlük olarak yükler."""
    with LIST_PATH.open(encoding="utf-8") as stream:
        value: Any = yaml.safe_load(stream)
    assert isinstance(value, dict)
    return value


def test_list_has_expected_application_and_error_counts() -> None:
    data = load_list()
    apps: dict[str, Any] = data["uygulamalar"]

    assert len(apps) == 10
    errors = [error_id for app in apps.values() for error_id in app["hatalar"]]
    assert len(errors) == 12
    assert len(set(errors)) == len(errors)
    assert all(re.fullmatch(r"[0-9]+", error_id) for error_id in errors)


def test_application_metadata_matches_the_expected_format() -> None:
    apps: dict[str, Any] = load_list()["uygulamalar"]
    commits: set[str] = set()

    for name, app in apps.items():
        assert APP_NAME_PATTERN.fullmatch(name)
        address: str = app["adres"]
        assert address.startswith(RAW_PREFIX)
        remainder = address[len(RAW_PREFIX) :]
        commit, separator, path = remainder.partition("/")
        assert separator
        assert COMMIT_PATTERN.fullmatch(commit)
        commits.add(commit)
        assert path.endswith(".apk")
        assert re.fullmatch(r"[0-9a-f]{64}", app["sha256"])
        assert app["dosya"] == f"{name}.apk"

    assert len(commits) == 1


def test_errors_have_valid_signatures_and_optional_scripts() -> None:
    apps: dict[str, Any] = load_list()["uygulamalar"]
    commit = next(app["adres"][len(RAW_PREFIX) :].partition("/")[0] for app in apps.values())
    missing_scripts: list[str] = []

    for app in apps.values():
        for error_id, error in app["hatalar"].items():
            signature: list[Any] = error["imza"]
            assert len(signature) == 2
            assert all(isinstance(item, str) and item.strip() for item in signature)
            if "betik" in error:
                script: str = error["betik"]
                assert script.startswith(f"{RAW_PREFIX}{commit}/")
                assert script.endswith(".py")
                assert HASH_PATTERN.fullmatch(error["betik_sha256"])
            else:
                missing_scripts.append(error_id)
                assert "betik_sha256" not in error

    assert missing_scripts == ["2736"]
