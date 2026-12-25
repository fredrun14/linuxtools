"""Publication et vérification des coffres de ``gpgkeys.runtime`` (T7, T8, [SEC])."""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime

from .conftest import Call, FakeSystem, Reply

FPR = "A" * 40
SIGN = "C" * 40
ENCR = "D" * 40
PUBLIC = b"ASC-PUBLIQUE"
REVOCATION = b"REVOCATION"
CONTENT = b"coffre chiffre" * 100


def _names(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir())


def _source_and_support(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "travail.kdbx"
    source.write_bytes(CONTENT)
    support = tmp_path / "support"
    support.mkdir()
    return source, support


def test_publish_refuse_fichier_present(tmp_path: Path) -> None:
    source, support = _source_and_support(tmp_path)
    (support / "coffre.kdbx").write_bytes(b"ancien coffre")

    with pytest.raises(runtime.GpgKeysError, match="existe déjà"):
        runtime.publish(source, support / "coffre.kdbx")

    assert (support / "coffre.kdbx").read_bytes() == b"ancien coffre"
    assert _names(support) == ["coffre.kdbx"]


def test_publish_cree_en_0600(tmp_path: Path) -> None:
    source, support = _source_and_support(tmp_path)
    previous = os.umask(0o277)
    try:
        runtime.publish(source, support / "coffre.kdbx")
    finally:
        os.umask(previous)

    published = support / "coffre.kdbx"
    assert stat.S_IMODE(published.stat().st_mode) == 0o600
    assert published.read_bytes() == CONTENT
    assert _names(support) == ["coffre.kdbx"]


def test_publish_relecture_differente_ne_laisse_rien(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, support = _source_and_support(tmp_path)
    synced: list[int] = []

    def corrupt(descriptor: int, _offset: int, _length: int, _advice: int) -> None:
        # Le support rend autre chose que ce qui a été écrit.
        assert synced == [descriptor], "cache abandonné avant le fsync"
        os.pwrite(descriptor, b"X", 0)

    monkeypatch.setattr(os, "fsync", synced.append)
    monkeypatch.setattr(os, "posix_fadvise", corrupt)

    with pytest.raises(runtime.GpgKeysError, match="relecture"):
        runtime.publish(source, support / "coffre.kdbx")

    assert _names(support) == []


def _disk_full(_descriptor: int) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def test_publish_erreur_d_ecriture_retire_le_temporaire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, support = _source_and_support(tmp_path)
    monkeypatch.setattr(os, "fsync", _disk_full)

    with pytest.raises(runtime.GpgKeysError, match="No space left"):
        runtime.publish(source, support / "coffre.kdbx")

    assert _names(support) == []


def test_publish_synchronise_le_dossier_du_support(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, support = _source_and_support(tmp_path)
    synced: list[tuple[int, list[str]]] = []
    real_fsync = os.fsync

    def record(descriptor: int) -> None:
        synced.append((os.fstat(descriptor).st_ino, _names(support)))
        real_fsync(descriptor)

    monkeypatch.setattr(os, "fsync", record)

    runtime.publish(source, support / "coffre.kdbx")

    # Dernier fsync : le dossier, une fois le nom final posé.
    assert synced[-1][0] == support.stat().st_ino
    assert "coffre.kdbx" in synced[-1][1]


def _keep(path: Path, *, missing_ok: bool = False) -> None:
    raise OSError(errno.EIO, "Input/output error", str(path))


@pytest.mark.parametrize("disk_full", [False, True])
def test_publish_temporaire_impossible_a_retirer_est_signale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disk_full: bool
) -> None:
    source, support = _source_and_support(tmp_path)
    monkeypatch.setattr(Path, "unlink", _keep)
    if disk_full:
        monkeypatch.setattr(os, "fsync", _disk_full)

    with pytest.raises(runtime.GpgKeysError) as excinfo:
        runtime.publish(source, support / "coffre.kdbx")

    (temporary,) = [n for n in _names(support) if n != "coffre.kdbx"]
    assert temporary.startswith(".coffre.kdbx.tmp-")
    assert str(support / temporary) in str(excinfo.value)
    assert ("No space left" in str(excinfo.value)) is disk_full


def _listing(kind: str, presence: str, subkeys: tuple[str, ...]) -> bytes:
    """Sortie ``--with-colons`` d'une clé ; ``presence`` : « + » ou « # »."""
    lines = [f"{kind}:-:255:22:0000:1::::::cESC:::{presence}::ed25519:::0:"]
    lines.append(f"fpr:::::::::{FPR}:")
    for fingerprint in subkeys:
        lines.append("ssb:-:255:22:0000:1::::::s:::+::ed25519::")
        lines.append(f"fpr:::::::::{fingerprint}:")
    return ("\n".join(lines) + "\n").encode()


# Ce que chaque fichier de clé apporte : présence de la maître, sous-clés.
KEYS = {
    b"ASC-MAITRE": ("+", (SIGN, ENCR)),
    b"ASC-SOUS": ("#", (SIGN, ENCR)),
}


class _Bench:
    """Coffre et trousseau simulés au travers du ``FakeSystem``."""

    def __init__(self, tmp_path: Path, attachments: dict[str, bytes]) -> None:
        self.attachments = attachments
        self.imported: dict[str, bytes] = {}
        self.system = FakeSystem(reply=self._reply)
        ctx = self.system.ctx(tmp_path)
        home = tmp_path / "gnupg"
        (home / "openpgp-revocs.d").mkdir(parents=True)
        (home / "openpgp-revocs.d" / f"{FPR}.rev").write_bytes(REVOCATION)
        self.home = str(home)
        self.base = tmp_path / "jetables"
        self.base.mkdir()
        self.keyring = runtime.Keyring(home, ctx)
        self.vault = runtime.Vault(tmp_path / "c.kdbx", "mdp", tmp_path / "cfg", ctx)

    def _reply(self, call: Call) -> Reply:
        argv = call.argv
        if argv[0].endswith("keepassxc-cli"):
            return self._vault_reply(argv[-2], call.pass_fds)
        if argv[0].endswith("gpgconf"):
            return 0, b""
        home = argv[2]
        if "--dearmor" in argv:
            return 0, b"BIN:" + (call.data or b"")
        exported = {
            "--export": PUBLIC,
            "--export-secret-keys": b"ASC-MAITRE",
            "--export-secret-subkeys": b"ASC-SOUS",
        }.get(argv[-3])
        if exported:
            return 0, exported
        if "--import" in argv:
            return self._import_reply(home, call.data or b"")
        presence, subkeys = KEYS[
            b"ASC-MAITRE" if home == self.home else self.imported[home]
        ]
        kind = "sec" if "--list-secret-keys" in argv else "pub"
        return 0, _listing(kind, presence, subkeys)

    def _import_reply(self, home: str, data: bytes) -> Reply:
        if data not in KEYS:
            return 2, b""
        self.imported[home] = data
        return 0, b""

    def _vault_reply(self, name: str, pass_fds: tuple[int, ...]) -> Reply:
        if name not in self.attachments:
            return 1, b""
        os.write(pass_fds[0], self.attachments[name])
        return 0, b""

    def verify(
        self,
        kind: runtime.VaultKind,
        fingerprint: str = FPR,
        originals: dict[str, bytes] | None = None,
    ) -> None:
        runtime.verify_vault(
            self.vault, kind, fingerprint, self.keyring, self.base, originals
        )


def _master() -> dict[str, bytes]:
    return {
        "secret_key.asc": b"ASC-MAITRE",
        "secret_key.gpg": b"BIN:ASC-MAITRE",
        "public_key.asc": PUBLIC,
        "revocation.rev": REVOCATION,
    }


def _subkeys() -> dict[str, bytes]:
    return {"secret_subkeys.asc": b"ASC-SOUS", "public_key.asc": PUBLIC}


def test_verify_vault_sous_cles_refuse_la_maitre(tmp_path: Path) -> None:
    attachments = _subkeys() | {"secret_subkeys.asc": b"ASC-MAITRE"}
    bench = _Bench(tmp_path, attachments)

    with pytest.raises(runtime.GpgKeysError, match=r"secret_subkeys.asc.*maître"):
        bench.verify(runtime.VaultKind.SUBKEYS)


@pytest.mark.parametrize("name", ["secret_key.asc", "secret_key.gpg", "revocation.rev"])
def test_verify_vault_sous_cles_refuse_une_piece_de_la_maitre(
    tmp_path: Path, name: str
) -> None:
    bench = _Bench(tmp_path, _subkeys() | {name: b"PIECE"})

    with pytest.raises(runtime.GpgKeysError, match=name):
        bench.verify(runtime.VaultKind.SUBKEYS)


def test_verify_vault_sous_cles_refuse_un_coffre_devenu_illisible(
    tmp_path: Path,
) -> None:
    """F01 : support retiré après les deux lectures, la maître passe pour absente."""
    bench = _Bench(tmp_path, _subkeys() | {"secret_key.asc": b"ASC-MAITRE"})
    served = bench.system.reply
    reads: list[str] = []

    def unplugged(call: Call) -> Reply:
        if "attachment-export" in call.argv:
            reads.append(call.argv[-2])
            if len(reads) >= 3:
                return 1, b""
        return served(call)

    bench.system.reply = unplugged

    with pytest.raises(runtime.GpgKeysError, match=r"public_key\.asc.*non concluant"):
        bench.verify(runtime.VaultKind.SUBKEYS)


@pytest.mark.parametrize("name", list(_master()))
def test_verify_vault_refuse_piece_manquante(tmp_path: Path, name: str) -> None:
    attachments = _master()
    del attachments[name]
    bench = _Bench(tmp_path, attachments)

    with pytest.raises(runtime.GpgKeysError, match=name):
        bench.verify(runtime.VaultKind.MASTER)


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("secret_key.asc", b"ASC-MAI"),
        ("secret_key.gpg", b"BIN:ASC-MAI"),
        ("public_key.asc", PUBLIC[:-1]),
        ("revocation.rev", REVOCATION[:-1]),
    ],
)
def test_verify_vault_refuse_piece_tronquee(
    tmp_path: Path, name: str, content: bytes
) -> None:
    bench = _Bench(tmp_path, _master() | {name: content})

    with pytest.raises(runtime.GpgKeysError, match=name):
        bench.verify(runtime.VaultKind.MASTER)


def test_verify_vault_maitre_refuse_la_maitre_absente(tmp_path: Path) -> None:
    attachments = _master() | {
        "secret_key.asc": b"ASC-SOUS",
        "secret_key.gpg": b"BIN:ASC-SOUS",
    }
    bench = _Bench(tmp_path, attachments)

    with pytest.raises(runtime.GpgKeysError, match=r"secret_key.asc.*absente"):
        bench.verify(runtime.VaultKind.MASTER)


@pytest.mark.parametrize("kind", list(runtime.VaultKind))
def test_verify_vault_refuse_autre_empreinte(
    tmp_path: Path, kind: runtime.VaultKind
) -> None:
    master = kind is runtime.VaultKind.MASTER
    bench = _Bench(tmp_path, _master() if master else _subkeys())

    with pytest.raises(runtime.GpgKeysError, match="empreinte"):
        bench.verify(kind, fingerprint="B" * 40)


@pytest.mark.parametrize("subkeys", [(), (SIGN,)])
@pytest.mark.parametrize("kind", list(runtime.VaultKind))
def test_verify_vault_refuse_sous_cle_absente(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: runtime.VaultKind,
    subkeys: tuple[str, ...],
) -> None:
    master = kind is runtime.VaultKind.MASTER
    content = b"ASC-MAITRE" if master else b"ASC-SOUS"
    bench = _Bench(tmp_path, _master() if master else _subkeys())
    # Le trousseau a deux sous-clés, le fichier sauvegardé en a moins.
    monkeypatch.setitem(KEYS, b"ASC-INCOMPLET", (KEYS[content][0], subkeys))
    name = runtime.ATTACHMENTS[kind][0]
    bench.attachments[name] = b"ASC-INCOMPLET"
    if master:
        bench.attachments["secret_key.gpg"] = b"BIN:ASC-INCOMPLET"

    with pytest.raises(runtime.GpgKeysError, match=rf"{name}.*sous-clés"):
        bench.verify(kind)


def test_verify_vault_sous_cles_refuse_une_autre_cle_publique(tmp_path: Path) -> None:
    bench = _Bench(tmp_path, _subkeys() | {"public_key.asc": b"ASC-AUTRE"})

    with pytest.raises(runtime.GpgKeysError, match=r"public_key\.asc"):
        bench.verify(runtime.VaultKind.SUBKEYS)


@pytest.mark.parametrize("kind", list(runtime.VaultKind))
def test_verify_vault_accepte_un_coffre_conforme(
    tmp_path: Path, kind: runtime.VaultKind
) -> None:
    attachments = _master() if kind is runtime.VaultKind.MASTER else _subkeys()
    bench = _Bench(tmp_path, attachments)

    bench.verify(kind, originals=dict(attachments))

    assert list(bench.base.iterdir()) == []


@pytest.mark.parametrize("name", list(_subkeys()))
def test_verify_vault_coffre_neuf_compare_aux_originaux(
    tmp_path: Path, name: str
) -> None:
    bench = _Bench(tmp_path, _subkeys())
    originals = _subkeys() | {name: b"ORIGINAL"}

    with pytest.raises(runtime.GpgKeysError, match=rf"{name}.*original"):
        bench.verify(runtime.VaultKind.SUBKEYS, originals=originals)


def test_vault_name() -> None:
    assert runtime.vault_name(FPR, runtime.VaultKind.MASTER) == f"gpg-{FPR}-maitre.kdbx"
    assert (
        runtime.vault_name(FPR, runtime.VaultKind.SUBKEYS)
        == f"gpg-{FPR}-sous-cles.kdbx"
    )


@pytest.mark.parametrize("kind", list(runtime.VaultKind))
def test_parse_vault_name_relit_vault_name(kind: runtime.VaultKind) -> None:
    fingerprint = "0123456789ABCDEF" * 2 + "01234567"
    name = runtime.vault_name(fingerprint, kind)

    assert runtime.parse_vault_name(name) == (fingerprint, kind)


@pytest.mark.parametrize(
    "name",
    [
        "coffre.kdbx",
        f"gpg-{FPR[:-1]}-maitre.kdbx",
        f"gpg-{FPR}A-maitre.kdbx",
        f"gpg-{FPR.lower()}-maitre.kdbx",
        f"gpg-{FPR}-autre.kdbx",
        f"copie-gpg-{FPR}-maitre.kdbx",
        f"gpg-{FPR}-maitre.kdbx.bak",
        f"{'B' * 40}-gpg-{FPR}-maitre.kdbx",
    ],
)
def test_parse_vault_name_refuse_un_autre_nom(name: str) -> None:
    assert runtime.parse_vault_name(name) is None


def test_collect_gpg_vient_du_asc(tmp_path: Path) -> None:
    bench = _Bench(tmp_path, {})

    pieces = runtime.collect(bench.keyring, FPR, runtime.VaultKind.MASTER)

    assert pieces == _master()
    argvs = [call.argv for call in bench.system.calls]
    assert sum("--export-secret-keys" in argv for argv in argvs) == 1


def test_collect_sous_cles_sans_la_maitre(tmp_path: Path) -> None:
    bench = _Bench(tmp_path, {})

    pieces = runtime.collect(bench.keyring, FPR, runtime.VaultKind.SUBKEYS)

    assert pieces == _subkeys()
    assert not any("--export-secret-keys" in call.argv for call in bench.system.calls)
