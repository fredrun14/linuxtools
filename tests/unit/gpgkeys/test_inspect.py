"""``gpgkeys.runtime.inspect_export`` : contenu réel d'un fichier de clé (T3)."""

from __future__ import annotations

from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime

from .conftest import Call, FakeSystem, Reply

FIRST = "A" * 40
SECOND = "B" * 40


def _listing(*fingerprints: str) -> bytes:
    """Sortie ``--with-colons`` de clés sans maître secrète."""
    return "".join(
        f"sec:-:255:22:0000:1::::::cESC:::#::ed25519:::0:\nfpr:::::::::{fpr}:\n"
        for fpr in fingerprints
    ).encode()


def _public_listing(*fingerprints: str) -> bytes:
    """Sortie ``--with-colons`` de ``--list-keys``."""
    return "".join(
        f"pub:-:255:22:0000:1::::::cESC::::::ed25519:::0:\nfpr:::::::::{fpr}:\n"
        for fpr in fingerprints
    ).encode()


def _holding(*fingerprints: str, public: tuple[str, ...] = ()) -> FakeSystem:
    """Trousseau portant ces clés secrètes, plus les clés publiques ``public``."""

    def reply(call: Call) -> Reply:
        if "--list-secret-keys" in call.argv:
            return 0, _listing(*fingerprints)
        if "--list-keys" in call.argv:
            return 0, _public_listing(*fingerprints, *public)
        return 0, b""

    return FakeSystem(reply=reply)


def test_inspect_export_refuse_deux_cles(tmp_path: Path) -> None:
    system = _holding(FIRST, SECOND)

    with pytest.raises(runtime.GpgKeysError, match="2"):
        runtime.inspect_export(b"DEUX", tmp_path, system.ctx(tmp_path))


def test_inspect_export_refuse_cle_publique_d_un_tiers(tmp_path: Path) -> None:
    system = _holding(FIRST, public=(SECOND,))

    with pytest.raises(runtime.GpgKeysError, match="une seule clé"):
        runtime.inspect_export(b"CLE+TIERS", tmp_path, system.ctx(tmp_path))


def test_inspect_export_refuse_trop_gros(tmp_path: Path) -> None:
    system = _holding(FIRST)
    data = b"x" * (runtime.MAX_EXPORT_BYTES + 1)

    with pytest.raises(runtime.GpgKeysError, match="gros"):
        runtime.inspect_export(data, tmp_path, system.ctx(tmp_path))

    assert system.calls == []
    assert list(tmp_path.iterdir()) == []


def test_inspect_export_accepte_la_taille_maximale(tmp_path: Path) -> None:
    system = _holding(FIRST)
    data = b"x" * 1_000_000

    key = runtime.inspect_export(data, tmp_path, system.ctx(tmp_path))

    assert (key.fingerprint, key.has_secret) == (FIRST, False)
    assert system.calls[0].data == data


@pytest.mark.parametrize("fingerprints", [(FIRST,), (), (FIRST, SECOND)])
def test_inspect_export_supprime_le_trousseau_meme_en_echec(
    tmp_path: Path, fingerprints: tuple[str, ...]
) -> None:
    system = _holding(*fingerprints)

    if len(fingerprints) == 1:
        runtime.inspect_export(b"CLE", tmp_path, system.ctx(tmp_path))
    else:
        with pytest.raises(runtime.GpgKeysError):
            runtime.inspect_export(b"CLE", tmp_path, system.ctx(tmp_path))

    home = Path(system.calls[0].argv[2])
    assert (home.parent, home.name[:2]) == (tmp_path, "g-")
    assert system.calls[-1].argv == [
        "/usr/bin/gpgconf",
        "--homedir",
        str(home),
        "--kill",
        "all",
    ]
    assert list(tmp_path.iterdir()) == []


def test_inspect_export_supprime_le_trousseau_si_l_arret_echoue(
    tmp_path: Path,
) -> None:
    def reply(call: Call) -> Reply:
        if call.argv[0] == "/usr/bin/gpgconf":
            raise FileNotFoundError(2, "absent", call.argv[0])
        return 0, _listing(FIRST)

    system = FakeSystem(reply=reply)

    with pytest.raises(FileNotFoundError):
        runtime.inspect_export(b"CLE", tmp_path, system.ctx(tmp_path))

    assert list(tmp_path.iterdir()) == []
