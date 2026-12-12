"""Motifs et bornes uniques du runtime, réutilisés par la spec et l'installeur (F02)."""

from __future__ import annotations

import re
from types import ModuleType

import pytest

from linuxtools.chain import installer, runtime, spec


def _patterns(module: ModuleType) -> list[re.Pattern[str]]:
    return [v for v in vars(module).values() if isinstance(v, re.Pattern)]


def test_runtime_expose_les_motifs_et_bornes_publics() -> None:
    assert runtime.URL_RE.fullmatch("http://192.168.50.10:8080")
    assert runtime.URL_RE.fullmatch("ftp://hote") is None
    assert runtime.TOKEN_ENV_RE.fullmatch("GOTIFY_TOKEN")
    assert runtime.TOKEN_ENV_RE.fullmatch("gotify") is None
    assert runtime.SAFE_PATH_RE.fullmatch("/etc/linuxtools/chain.env")
    assert runtime.SAFE_PATH_RE.fullmatch("relatif") is None
    assert runtime.SAFE_PATH_RE.fullmatch("/a b") is None
    assert not hasattr(runtime, "MAX_EXIT_CODE")


@pytest.mark.parametrize("module", [spec, installer])
def test_spec_et_installeur_ne_redefinissent_aucun_motif_du_runtime(
    module: ModuleType,
) -> None:
    shared = {
        runtime.URL_RE.pattern,
        runtime.TOKEN_ENV_RE.pattern,
        runtime.SAFE_PATH_RE.pattern,
    }
    own = [
        p
        for p in _patterns(module)
        if p.pattern in shared and not any(p is q for q in _patterns(runtime))
    ]

    assert own == []
