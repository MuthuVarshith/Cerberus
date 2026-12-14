"""`cerberus agent` moves temporary directories under artifacts/tmp for the duration of one call only.

tempfile.tempdir is process-global. When it leaked out of repair.cli.main, later host-unsafe
sandboxes in the same process were created below autonomous-pr-fixer/pytest.ini, pytest adopted
that file's directory as rootdir, and JUnit test IDs gained an `artifacts.tmp.…` prefix
(tests/test_reproduction.py failed whenever it ran after the CLI demo test).
"""
import argparse
import tempfile

import pytest

from repair import cli


def _fake_parser(func):
    class _Parser:
        def parse_args(self, argv):
            return argparse.Namespace(func=func)

    return _Parser()


def test_cli_uses_project_tempdir_during_the_call_and_restores_it(monkeypatch, tmp_path):
    target = tmp_path / "cerberus-tmp"
    monkeypatch.setenv("CERBERUS_TMPDIR", str(target))
    monkeypatch.setattr(tempfile, "tempdir", None)
    seen = []

    def run(args):
        seen.append(tempfile.gettempdir())
        return 0

    monkeypatch.setattr(cli, "build_parser", lambda: _fake_parser(run))
    assert cli.main([]) == 0
    assert seen == [str(target)]
    assert tempfile.tempdir is None


def test_cli_restores_tempdir_when_the_command_raises(monkeypatch, tmp_path):
    monkeypatch.setenv("CERBERUS_TMPDIR", str(tmp_path / "cerberus-tmp"))
    previous = str(tmp_path / "previous")
    monkeypatch.setattr(tempfile, "tempdir", previous)

    def boom(args):
        raise RuntimeError("command failed")

    monkeypatch.setattr(cli, "build_parser", lambda: _fake_parser(boom))
    with pytest.raises(RuntimeError):
        cli.main([])
    assert tempfile.tempdir == previous


def test_cli_restores_tempdir_on_argparse_exit(monkeypatch, tmp_path):
    monkeypatch.setenv("CERBERUS_TMPDIR", str(tmp_path / "cerberus-tmp"))
    monkeypatch.setattr(tempfile, "tempdir", None)
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert tempfile.tempdir is None
