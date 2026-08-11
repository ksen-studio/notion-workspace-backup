#!/usr/bin/env python3
"""Minimal self-check for notion-workspace-backup.py. No framework, no fixtures.

Covers read_credentials() — the one piece of non-network, security-adjacent
logic in the script (env var precedence, file permission enforcement, missing
keys, broken JSON). Everything else in notion-workspace-backup.py talks to the
real Notion API and isn't worth mocking for a personal-scale script.

Run: python3 test-notion-workspace-backup.py
"""

import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "notion_workspace_backup", Path(__file__).parent / "notion-workspace-backup.py"
)
nb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nb)


def _reset(tmp_path: Path) -> None:
    nb.CREDENTIALS_FILE = tmp_path / ".notion-workspace-backup.json"
    os.environ.pop(nb.ENV_VAR_TOKEN, None)
    os.environ.pop(nb.ENV_VAR_FILETOKEN, None)


def _expect_exit(tmp_path: Path) -> None:
    try:
        nb.read_credentials()
    except SystemExit:
        return
    raise AssertionError("expected SystemExit, got a return")


def test_no_credentials(tmp_path: Path) -> None:
    _reset(tmp_path)
    _expect_exit(tmp_path)


def test_env_vars_take_precedence_over_file(tmp_path: Path) -> None:
    _reset(tmp_path)
    nb.CREDENTIALS_FILE.write_text(json.dumps({"token_v2": "FROM_FILE", "file_token": "FROM_FILE"}))
    nb.CREDENTIALS_FILE.chmod(0o600)
    os.environ[nb.ENV_VAR_TOKEN] = "FROM_ENV"
    os.environ[nb.ENV_VAR_FILETOKEN] = "FROM_ENV"
    assert nb.read_credentials() == ("FROM_ENV", "FROM_ENV")


def test_valid_file(tmp_path: Path) -> None:
    _reset(tmp_path)
    nb.CREDENTIALS_FILE.write_text(json.dumps({"token_v2": "TOK", "file_token": "FTOK"}))
    nb.CREDENTIALS_FILE.chmod(0o600)
    assert nb.read_credentials() == ("TOK", "FTOK")


def test_loose_permissions_rejected(tmp_path: Path) -> None:
    _reset(tmp_path)
    nb.CREDENTIALS_FILE.write_text(json.dumps({"token_v2": "TOK", "file_token": "FTOK"}))
    nb.CREDENTIALS_FILE.chmod(0o644)
    if os.name == "posix":
        _expect_exit(tmp_path)
    else:
        # No permission bit to check on this platform — the file is used as-is.
        assert nb.read_credentials() == ("TOK", "FTOK")


def test_missing_key(tmp_path: Path) -> None:
    _reset(tmp_path)
    nb.CREDENTIALS_FILE.write_text(json.dumps({"token_v2": "TOK"}))
    nb.CREDENTIALS_FILE.chmod(0o600)
    _expect_exit(tmp_path)


def test_broken_json(tmp_path: Path) -> None:
    _reset(tmp_path)
    nb.CREDENTIALS_FILE.write_text("not json")
    nb.CREDENTIALS_FILE.chmod(0o600)
    _expect_exit(tmp_path)


TESTS = [
    test_no_credentials,
    test_env_vars_take_precedence_over_file,
    test_valid_file,
    test_loose_permissions_rejected,
    test_missing_key,
    test_broken_json,
]


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        for test in TESTS:
            test(tmp_path)
            print(f"PASS: {test.__name__}")
    print(f"{len(TESTS)}/{len(TESTS)} passed")


if __name__ == "__main__":
    main()
