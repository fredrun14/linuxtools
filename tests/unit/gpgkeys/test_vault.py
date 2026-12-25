"""``gpgkeys.runtime.Vault``, seul point de contact avec keepassxc-cli (T5, [SEC])."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime

from .conftest import Call, FakeSystem, Reply

PASSWORD = "sentinelle-mot-de-passe"
ENTRY = "A" * 40


def _vault(tmp_path: Path, system: FakeSystem) -> runtime.Vault:
    return runtime.Vault(
        tmp_path / "coffre.kdbx", PASSWORD, tmp_path / "config", system.ctx(tmp_path)
    )


def test_mot_de_passe_absent_des_argv_env_repr_et_erreurs(
    tmp_path: Path, system: FakeSystem
) -> None:
    vault = _vault(tmp_path, system)
    vault.create(ENTRY, {"public_key.asc": b"PUB"})
    system.reply = lambda _call: (1, PASSWORD.encode())

    with pytest.raises(runtime.GpgKeysError) as excinfo:
        vault.read(ENTRY, "public_key.asc")

    assert system.calls, "aucun lancement relevé"
    for call in system.calls:
        assert PASSWORD not in " ".join(call.argv)
        assert PASSWORD not in " ".join(call.env.values())
    assert PASSWORD not in repr(vault)
    assert str(tmp_path / "coffre.kdbx") in repr(vault)
    assert PASSWORD not in str(excinfo.value)


def test_create_lance_les_commandes_attendues(
    tmp_path: Path, system: FakeSystem
) -> None:
    received: list[bytes] = []

    def reply(call: Call) -> Reply:
        received.extend(os.pread(fd, 100, 0) for fd in call.pass_fds)
        return 0, b""

    system.reply = reply

    _vault(tmp_path, system).create(ENTRY, {"a.asc": b"AAA", "b.gpg": b"\x00BB"})

    path = str(tmp_path / "coffre.kdbx")
    first, second = (call.pass_fds[0] for call in system.calls[2:])
    cli = "/usr/bin/keepassxc-cli"
    imported = [cli, "attachment-import", "-q", path, ENTRY]
    assert [call.argv for call in system.calls] == [
        [cli, "db-create", "-q", "-p", "-t", "1000", path],
        [cli, "add", "-q", path, ENTRY],
        [*imported, "a.asc", f"/proc/self/fd/{first}"],
        [*imported, "b.gpg", f"/proc/self/fd/{second}"],
    ]
    once = b"sentinelle-mot-de-passe\n"
    assert [call.data for call in system.calls] == [once + once, once, once, once]
    assert received == [b"AAA", b"\x00BB"]
    assert {call.env["XDG_CONFIG_HOME"] for call in system.calls} == {
        str(tmp_path / "config")
    }
    assert {call.env["LANG"] for call in system.calls} == {"C"}


def test_read_ferme_le_descripteur(tmp_path: Path, system: FakeSystem) -> None:
    def reply(call: Call) -> Reply:
        os.write(call.pass_fds[0], b"\x00PIECE")
        return 0, b""

    system.reply = reply

    content = _vault(tmp_path, system).read(ENTRY, "public_key.asc")

    (call,) = system.calls
    (descriptor,) = call.pass_fds
    assert content == b"\x00PIECE"
    assert call.argv == [
        "/usr/bin/keepassxc-cli",
        "attachment-export",
        "-q",
        str(tmp_path / "coffre.kdbx"),
        ENTRY,
        "public_key.asc",
        f"/proc/self/fd/{descriptor}",
    ]
    with pytest.raises(OSError, match="Bad file descriptor"):
        os.fstat(descriptor)


def test_create_passe_t_1000(tmp_path: Path, system: FakeSystem) -> None:
    _vault(tmp_path, system).create(ENTRY, {})

    creation = system.calls[0].argv
    assert creation[creation.index("-t") + 1] == "1000"


def test_read_code_non_nul_leve(tmp_path: Path, system: FakeSystem) -> None:
    system.reply = lambda _call: (1, b"")

    with pytest.raises(runtime.GpgKeysError) as excinfo:
        _vault(tmp_path, system).read(ENTRY, "public_key.asc")

    assert str(excinfo.value) == "mot de passe refusé ou coffre altéré"


def test_read_piece_trop_grosse_leve(tmp_path: Path, system: FakeSystem) -> None:
    def reply(call: Call) -> Reply:
        os.write(call.pass_fds[0], b"x" * 1_000_001)
        return 0, b""

    system.reply = reply

    with pytest.raises(runtime.GpgKeysError, match="grosse"):
        _vault(tmp_path, system).read(ENTRY, "public_key.asc")


@pytest.mark.parametrize(("code", "expected"), [(0, True), (1, False)])
def test_contains_suit_la_lecture(
    tmp_path: Path, system: FakeSystem, code: int, expected: bool
) -> None:
    system.reply = lambda _call: (code, b"")

    assert _vault(tmp_path, system).contains(ENTRY, "revocation.rev") is expected


def test_cli_introuvable_leve(tmp_path: Path, system: FakeSystem) -> None:
    def absent(call: Call) -> Reply:
        raise FileNotFoundError(2, "absent", call.argv[0])

    system.reply = absent

    with pytest.raises(runtime.GpgKeysError, match="keepassxc-cli"):
        _vault(tmp_path, system).create(ENTRY, {})
