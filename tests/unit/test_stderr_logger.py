"""`StderrLogger` : journal sur stderr, sans couleur."""

import pytest

from linuxtools.logging import StderrLogger


def test_log_info_ecrit_sur_stderr_pas_sur_stdout(
    capsys: pytest.CaptureFixture[str],
) -> None:
    StderrLogger().log_info("a")

    sortie = capsys.readouterr()
    assert sortie.out == ""
    assert sortie.err == "a\n"


def test_log_warning_prefixe_warning(capsys: pytest.CaptureFixture[str]) -> None:
    StderrLogger().log_warning("b")

    assert capsys.readouterr().err == "WARNING: b\n"


def test_log_error_prefixe_error(capsys: pytest.CaptureFixture[str]) -> None:
    StderrLogger().log_error("c")

    assert capsys.readouterr().err == "ERROR: c\n"
