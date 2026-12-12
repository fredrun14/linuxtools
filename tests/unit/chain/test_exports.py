"""Tests des exports publics de ``linuxtools.chain``."""

from __future__ import annotations

from linuxtools import chain


def test_all_exporte_l_api_publique() -> None:
    attendu = [
        "Chain",
        "ChainInstaller",
        "ChainStep",
        "DesktopChannel",
        "GotifyChannel",
        "load_chain",
    ]

    assert chain.__all__ == attendu
    assert all(hasattr(chain, name) for name in attendu)
