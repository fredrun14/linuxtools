"""``gpgkeys.runtime.Keyring``, seul point de contact avec gpg (T2, [SEC])."""

from __future__ import annotations

from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime

from .conftest import Call, FakeSystem, Reply

FPR = "A" * 40


def _keyring(tmp_path: Path, system: FakeSystem) -> runtime.Keyring:
    return runtime.Keyring(tmp_path / "gnupg", system.ctx(tmp_path))


def test_gpg_passe_toujours_homedir(tmp_path: Path, system: FakeSystem) -> None:
    _keyring(tmp_path, system).list_secret()

    (call,) = system.calls
    assert call.argv == [
        "/usr/bin/gpg",
        "--homedir",
        str(tmp_path / "gnupg"),
        "--charset",
        "utf-8",
        "--batch",
        "--with-colons",
        "--list-secret-keys",
    ]
    assert call.env == {"LANG": "C"}


@pytest.mark.parametrize(
    ("method", "args"),
    [
        ("export_public", (FPR,)),
        ("export_secret", (FPR,)),
        ("export_secret_subkeys", (FPR,)),
        ("dearmor", (b"armure",)),
    ],
)
def test_export_vide_leve(
    tmp_path: Path, system: FakeSystem, method: str, args: tuple[object, ...]
) -> None:
    # gpg rend 0 sans rien écrire pour une clé inconnue.
    with pytest.raises(runtime.GpgKeysError, match="vide"):
        getattr(_keyring(tmp_path, system), method)(*args)


@pytest.mark.parametrize(
    ("method", "option"),
    [
        ("export_public", "--export"),
        ("export_secret", "--export-secret-keys"),
        ("export_secret_subkeys", "--export-secret-subkeys"),
    ],
)
def test_export_en_ascii_empreinte_apres_double_tiret(
    tmp_path: Path, system: FakeSystem, method: str, option: str
) -> None:
    system.reply = lambda _call: (0, b"BLOC")

    result = getattr(_keyring(tmp_path, system), method)(FPR)

    assert result == b"BLOC"
    assert system.calls[0].argv[6:] == ["--armor", option, "--", FPR]


def test_dearmor_passe_l_armure_sur_l_entree(
    tmp_path: Path, system: FakeSystem
) -> None:
    system.reply = lambda _call: (0, b"BINAIRE")

    assert _keyring(tmp_path, system).dearmor(b"armure") == b"BINAIRE"
    assert (system.calls[0].argv[6:], system.calls[0].data) == (
        ["--dearmor"],
        b"armure",
    )


def test_code_non_nul_leve_sans_sortie(tmp_path: Path, system: FakeSystem) -> None:
    system.reply = lambda _call: (2, b"SORTIE-SECRETE")

    with pytest.raises(runtime.GpgKeysError) as excinfo:
        _keyring(tmp_path, system).list_secret()

    message = str(excinfo.value)
    assert "code 2" in message
    assert "SORTIE-SECRETE" not in message
    assert "DETAIL-STDERR" not in message


def test_gpg_introuvable_leve(tmp_path: Path, system: FakeSystem) -> None:
    def absent(_call: Call) -> Reply:
        raise FileNotFoundError(2, "absent", "/usr/bin/gpg")

    system.reply = absent

    with pytest.raises(runtime.GpgKeysError, match="/usr/bin/gpg"):
        _keyring(tmp_path, system).list_secret()


def test_identite_placee_apres_double_tiret(tmp_path: Path, system: FakeSystem) -> None:
    _keyring(tmp_path, system).generate_primary("--export <e@x.fr>")

    assert system.calls[0].argv[6:] == [
        "--quick-generate-key",
        "--",
        "--export <e@x.fr>",
        "ed25519",
        "cert",
        "never",
    ]


def test_add_subkey_empreinte_apres_double_tiret(
    tmp_path: Path, system: FakeSystem
) -> None:
    _keyring(tmp_path, system).add_subkey(FPR, "cv25519", "encr", "2y")

    assert system.calls[0].argv[6:] == [
        "--quick-add-key",
        "--",
        FPR,
        "cv25519",
        "encr",
        "2y",
    ]


# Bloc « ~/.gnupg/gpg.conf » du workflow 2026, § 2.
WORKFLOW_GPG_CONF = """\
# Affichage
keyid-format 0xlong
with-fingerprint
list-options show-uid-validity
verify-options show-uid-validity

# Préférences, du plus fort au plus faible
personal-cipher-preferences AES256 AES192 AES
personal-digest-preferences SHA512 SHA384 SHA256
personal-compress-preferences ZLIB BZIP2 ZIP Uncompressed
default-preference-list SHA512 SHA384 SHA256 AES256 AES192 AES ZLIB BZIP2 ZIP \
Uncompressed

# Certifications
cert-digest-algo SHA512
weak-digest SHA1

# Exports sans les signatures de tiers
export-options export-minimal
"""


def test_setup_ecrit_gpg_conf_et_agent_conf(tmp_path: Path, system: FakeSystem) -> None:
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o755)

    _keyring(tmp_path, system).setup()

    assert home.stat().st_mode & 0o777 == 0o700
    assert (home / "gpg.conf").read_text(encoding="utf-8") == WORKFLOW_GPG_CONF
    agent_conf = (home / "gpg-agent.conf").read_text(encoding="utf-8")
    assert agent_conf == "no-allow-external-cache\n"
    assert system.calls == []


def test_setup_dossier_impossible_leve(tmp_path: Path, system: FakeSystem) -> None:
    (tmp_path / "gnupg").write_text("un fichier", encoding="utf-8")

    with pytest.raises(runtime.GpgKeysError, match="gnupg"):
        _keyring(tmp_path, system).setup()


def test_revocation_lit_le_certificat_de_gnupg(
    tmp_path: Path, system: FakeSystem
) -> None:
    revocs = tmp_path / "gnupg" / "openpgp-revocs.d"
    revocs.mkdir(parents=True)
    (revocs / f"{FPR}.rev").write_bytes(b"CERTIFICAT")

    assert _keyring(tmp_path, system).revocation(FPR) == b"CERTIFICAT"


@pytest.mark.parametrize("content", [None, b""])
def test_revocation_absente_ou_vide_leve(
    tmp_path: Path, system: FakeSystem, content: bytes | None
) -> None:
    revocs = tmp_path / "gnupg" / "openpgp-revocs.d"
    revocs.mkdir(parents=True)
    if content is not None:
        (revocs / f"{FPR}.rev").write_bytes(content)

    with pytest.raises(runtime.GpgKeysError, match="révocation"):
        _keyring(tmp_path, system).revocation(FPR)


def test_import_key_passe_les_octets_sur_l_entree(
    tmp_path: Path, system: FakeSystem
) -> None:
    _keyring(tmp_path, system).import_key(b"CLE")

    assert (system.calls[0].argv[6:], system.calls[0].data) == (["--import"], b"CLE")


def test_trust_ultimate_ne_vise_que_l_empreinte(
    tmp_path: Path, system: FakeSystem
) -> None:
    _keyring(tmp_path, system).trust_ultimate(FPR)

    assert system.calls[0].argv[6:] == ["--import-ownertrust"]
    assert system.calls[0].data == f"{FPR}:6:\n".encode()


def test_kill_agent_arrete_l_agent_de_ce_trousseau(
    tmp_path: Path, system: FakeSystem
) -> None:
    system.reply = lambda _call: (2, b"")  # aucun agent : sans conséquence

    _keyring(tmp_path, system).kill_agent()

    assert system.calls[0].argv == [
        "/usr/bin/gpgconf",
        "--homedir",
        str(tmp_path / "gnupg"),
        "--kill",
        "all",
    ]


class _FakeGpg:
    """gpg factice : ``--decrypt`` rend le clair reçu par ``--encrypt``."""

    def __init__(self) -> None:
        self._clear = b""

    def __call__(self, call: Call) -> Reply:
        if "--list-secret-keys" in call.argv:
            return 0, b""
        if "--decrypt" in call.argv:
            return 0, self._clear
        if "--encrypt" in call.argv:
            self._clear = call.data or b""
            return 0, b"CHIFFRE"
        if "--clearsign" in call.argv:
            return 0, b"SIGNE"
        return 0, b"x"


def test_prove_signe_verifie_chiffre_et_dechiffre(
    tmp_path: Path, system: FakeSystem
) -> None:
    system.reply = _FakeGpg()

    _keyring(tmp_path, system).prove(FPR)

    assert [(c.argv[6:], c.data) for c in system.calls][1] == (["--verify"], b"SIGNE")
    assert [c.argv[6:] for c in system.calls] == [
        ["--local-user", FPR, "--clearsign"],
        ["--verify"],
        ["--encrypt", "--recipient", FPR],
        ["--decrypt"],
    ]
    assert system.calls[3].data == b"CHIFFRE"


def test_prove_dechiffrement_different_leve(tmp_path: Path, system: FakeSystem) -> None:
    gpg = _FakeGpg()
    system.reply = lambda call: (0, b"AUTRE") if "--decrypt" in call.argv else gpg(call)

    with pytest.raises(runtime.GpgKeysError, match="déchiffr"):
        _keyring(tmp_path, system).prove(FPR)


def _use_everything(keyring: runtime.Keyring, tmp_path: Path) -> None:
    """Passe par toutes les opérations du trousseau."""
    keyring.setup()
    revocs = tmp_path / "gnupg" / "openpgp-revocs.d"
    revocs.mkdir()
    (revocs / f"{FPR}.rev").write_bytes(b"CERTIFICAT")
    keyring.list_secret()
    keyring.generate_primary("Nom <e@x.fr>")
    keyring.add_subkey(FPR, "ed25519", "sign", "2y")
    keyring.export_public(FPR)
    keyring.export_secret(FPR)
    keyring.export_secret_subkeys(FPR)
    keyring.dearmor(b"armure")
    keyring.revocation(FPR)
    keyring.import_key(b"CLE")
    keyring.trust_ultimate(FPR)
    keyring.prove(FPR)
    keyring.kill_agent()


def test_aucun_argument_ne_porte_la_phrase(tmp_path: Path, system: FakeSystem) -> None:
    system.reply = _FakeGpg()

    _use_everything(_keyring(tmp_path, system), tmp_path)

    arguments = [a for c in system.calls for a in c.argv]
    assert [a for a in arguments if a.startswith("--passphrase")] == []
    assert "loopback" not in arguments
    assert "--pinentry-mode" not in arguments
    home = ["--homedir", str(tmp_path / "gnupg")]
    assert [c.argv for c in system.calls if c.argv[1:3] != home] == []
    assert len(system.calls) == 14


@pytest.mark.parametrize(
    ("method", "args", "operation"),
    [
        ("import_key", (b"CLE",), "import de la clé"),
        ("trust_ultimate", ("A" * 40,), "accord de la confiance"),
        ("list_secret", (), "lecture des clés secrètes"),
        ("list_public", (), "lecture des clés publiques"),
        ("generate_primary", ("--decrypt",), "génération de la clé maître"),
        ("add_subkey", ("A" * 40, "ed25519", "sign", "2y"), "ajout d'une sous-clé"),
        ("export_public", ("A" * 40,), "export de la clé publique"),
        ("export_secret", ("A" * 40,), "export de la clé secrète"),
        ("export_secret_subkeys", ("A" * 40,), "export des sous-clés"),
        ("dearmor", (b"CLE",), "conversion en binaire"),
        ("prove", ("A" * 40,), "signature d'essai"),
    ],
)
def test_erreur_gpg_nomme_l_operation(
    tmp_path: Path, method: str, args: tuple[object, ...], operation: str
) -> None:
    system = FakeSystem(reply=lambda _call: (2, b"SORTIE-DE-GPG"))
    keyring = runtime.Keyring(tmp_path, system.ctx(tmp_path))

    with pytest.raises(runtime.GpgKeysError) as caught:
        getattr(keyring, method)(*args)

    assert str(caught.value) == f"gpg a échoué : {operation} (code 2)"
