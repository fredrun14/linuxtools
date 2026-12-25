"""``gpgkeys.workstation`` : import des sous-clés sur le poste (T9, T11, [SEC])."""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime, workstation

from .conftest import Call, FakeSystem, Reply

PASSWORD = "sentinelle-mot-de-passe"
FPR = "A" * 40
OTHER = "B" * 40
ARMORED = b"SOUS-CLES"
VAULT = f"gpg-{FPR}-sous-cles.kdbx"


def _listing(fingerprint: str, *, master: str = "#", subkey: str = "+") -> bytes:
    """Sortie ``--with-colons`` d'une maître et de sa sous-clé de signature."""
    return (
        f"sec:-:255:22:0000:1::::::cESC:::{master}::ed25519:::0:\n"
        f"fpr:::::::::{fingerprint}:\n"
        f"ssb:-:255:22:0001:1::::::s:::{subkey}::ed25519::\n"
        f"fpr:::::::::{'C' * 40}:\n"
    ).encode()


def _system(
    listing: bytes, pieces: dict[str, bytes] | None = None
) -> tuple[FakeSystem, list[bytes]]:
    """Coffre portant ``pieces`` et trousseau jetable qui liste ``listing``.

    Rend aussi les octets reçus par ``gpg --import``.
    """
    held = {"secret_subkeys.asc": ARMORED} if pieces is None else pieces
    imported: list[bytes] = []

    def reply(call: Call) -> Reply:
        if "attachment-export" in call.argv:
            name = call.argv[-2]
            if name not in held:
                return 1, b""
            os.write(call.pass_fds[0], held[name])
        elif "--import" in call.argv:
            imported.append(call.data or b"")
        elif "--with-colons" in call.argv:
            return 0, listing
        return 0, b""

    return FakeSystem(reply=reply), imported


def _read(
    tmp_path: Path, system: FakeSystem, name: str = VAULT
) -> tuple[bytes, runtime.Key]:
    return workstation.read_subkeys(
        tmp_path / name, PASSWORD, tmp_path, system.ctx(tmp_path)
    )


def test_read_subkeys_refuse_maitre_secrete(tmp_path: Path) -> None:
    system, _ = _system(_listing(FPR, master="+"))

    with pytest.raises(runtime.GpgKeysError, match="maître secrète"):
        _read(tmp_path, system)


def test_read_subkeys_refuse_coffre_maitre(tmp_path: Path) -> None:
    pieces = {"secret_subkeys.asc": ARMORED, "secret_key.asc": b"MAITRE"}
    system, _ = _system(_listing(FPR), pieces)

    with pytest.raises(runtime.GpgKeysError, match=r"secret_key\.asc"):
        _read(tmp_path, system)


@pytest.mark.parametrize("piece", ["secret_key.asc", "secret_key.gpg"])
def test_read_subkeys_refuse_piece_maitre_trop_grosse(
    tmp_path: Path, piece: str
) -> None:
    """Une pièce au-delà de la borne de lecture reste une pièce présente."""
    pieces = {"secret_subkeys.asc": ARMORED, piece: b"x" * 1_000_001}
    system, _ = _system(_listing(FPR), pieces)

    with pytest.raises(runtime.GpgKeysError, match=piece):
        _read(tmp_path, system)


def test_read_subkeys_refuse_empreinte_differente(tmp_path: Path) -> None:
    system, _ = _system(_listing(OTHER))

    with pytest.raises(runtime.GpgKeysError, match="empreinte"):
        _read(tmp_path, system)


def test_read_subkeys_refuse_sans_sous_cle_secrete(tmp_path: Path) -> None:
    system, _ = _system(_listing(FPR, subkey="#"))

    with pytest.raises(runtime.GpgKeysError, match="aucune sous-clé secrète"):
        _read(tmp_path, system)


@pytest.mark.parametrize(
    "name",
    [
        f"gpg-{FPR}-maitre.kdbx",
        f"gpg-{FPR[:-1]}-sous-cles.kdbx",
        f"copie-gpg-{FPR}-sous-cles.kdbx",
        f"gpg-{FPR}-sous-cles.kdbx.bak",
        "coffre.kdbx",
    ],
)
def test_read_subkeys_refuse_nom_inattendu(tmp_path: Path, name: str) -> None:
    system, _ = _system(_listing(FPR))

    with pytest.raises(runtime.GpgKeysError, match="nom attendu"):
        _read(tmp_path, system, name)

    assert system.calls == []


def test_read_subkeys_rend_les_octets_inspectes(tmp_path: Path) -> None:
    system, imported = _system(_listing(FPR))

    data, key = _read(tmp_path, system)

    assert (data, key.fingerprint, key.has_secret) == (b"SOUS-CLES", FPR, False)
    assert imported == [b"SOUS-CLES"]
    exports = [c.argv[-2] for c in system.calls if "attachment-export" in c.argv]
    assert exports.count("secret_subkeys.asc") == 1


def test_propose_gpg_conf_existant_inchange(tmp_path: Path, system: FakeSystem) -> None:
    conf = tmp_path / "gpg.conf"
    conf.write_text("keyid-format   0xlong\n# cert-digest-algo SHA512\n", "utf-8")

    workstation.propose_gpg_conf(tmp_path, system.ctx(tmp_path), dry_run=False)

    assert conf.read_text("utf-8") == (
        "keyid-format   0xlong\n# cert-digest-algo SHA512\n"
    )
    said = "".join(system.said)
    assert "cert-digest-algo SHA512\n" in said
    assert "weak-digest SHA1\n" in said
    assert "keyid-format 0xlong" not in said
    assert "# Affichage" not in said


def _answering(system: FakeSystem, root: Path, answer: str) -> runtime.Ctx:
    """``Ctx`` dont toute question reçoit ``answer``."""
    return dataclasses.replace(system.ctx(root), ask=lambda _prompt: answer)


def test_propose_gpg_conf_absent_cree_apres_oui(
    tmp_path: Path, system: FakeSystem
) -> None:
    workstation.propose_gpg_conf(
        tmp_path, _answering(system, tmp_path, "oui"), dry_run=False
    )

    conf = tmp_path / "gpg.conf"
    assert conf.read_text("utf-8") == runtime.GPG_CONF
    assert conf.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("answer", ["", "non", "o"])
def test_propose_gpg_conf_absent_refuse(
    tmp_path: Path, system: FakeSystem, answer: str
) -> None:
    workstation.propose_gpg_conf(
        tmp_path, _answering(system, tmp_path, answer), dry_run=False
    )

    assert list(tmp_path.iterdir()) == []


def test_propose_gpg_conf_dry_run_n_ecrit_rien(
    tmp_path: Path, system: FakeSystem
) -> None:
    workstation.propose_gpg_conf(
        tmp_path, _answering(system, tmp_path, "oui"), dry_run=True
    )

    assert list(tmp_path.iterdir()) == []
    assert str(tmp_path / "gpg.conf") in "".join(system.said)


def test_propose_gpg_conf_lien_symbolique_refuse(
    tmp_path: Path, system: FakeSystem
) -> None:
    """Un lien pendant passe pour absent : la création ne le suit pas."""
    target = tmp_path / "ailleurs"
    (tmp_path / "gpg.conf").symlink_to(target)

    with pytest.raises(runtime.GpgKeysError, match=r"gpg\.conf"):
        workstation.propose_gpg_conf(
            tmp_path, _answering(system, tmp_path, "oui"), dry_run=False
        )

    assert not target.exists()


def test_propose_gpg_conf_illisible_leve(tmp_path: Path, system: FakeSystem) -> None:
    (tmp_path / "gpg.conf").mkdir()

    with pytest.raises(runtime.GpgKeysError, match=r"gpg\.conf"):
        workstation.propose_gpg_conf(tmp_path, system.ctx(tmp_path), dry_run=False)


def test_propose_gpg_conf_complet_le_dit(tmp_path: Path, system: FakeSystem) -> None:
    (tmp_path / "gpg.conf").write_text(runtime.GPG_CONF, "utf-8")

    workstation.propose_gpg_conf(tmp_path, system.ctx(tmp_path), dry_run=False)

    assert system.said == [f"{tmp_path / 'gpg.conf'} porte déjà les réglages.\n"]


def test_propose_gpg_conf_lien_vers_un_fichier_reste_en_lecture(
    tmp_path: Path, system: FakeSystem
) -> None:
    target = tmp_path / "dotfiles"
    target.write_text("armor\n", "utf-8")
    (tmp_path / "gpg.conf").symlink_to(target)

    workstation.propose_gpg_conf(
        tmp_path, _answering(system, tmp_path, "oui"), dry_run=False
    )

    assert target.read_text("utf-8") == "armor\n"
    assert "weak-digest SHA1\n" in "".join(system.said)
