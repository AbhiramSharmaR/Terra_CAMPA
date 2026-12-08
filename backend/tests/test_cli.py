from __future__ import annotations

import json
from pathlib import Path

from geocam_api.sites import cli


def test_validate_cli_fixture(fixture_sites_dir: Path, capsys) -> None:
    code = cli.main(["validate", "--sites-dir", str(fixture_sites_dir), "--json"])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 0
    assert payload["sites"][0]["site_id"] == "FIXTURE-SITE-1"
    assert payload["sites"][0]["valid"] is True
    assert payload["sites"][0]["grade"] == "A"


def test_validate_cli_empty_registry(tmp_path: Path, capsys) -> None:
    code = cli.main(["validate", "--sites-dir", str(tmp_path), "--json"])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert code == 0
    assert payload["sites"] == []
