"""``gpgkeys.workstation`` : import des sous-clés sur le poste (T9, T11, [SEC])."""

from __future__ import annotations

import dataclasses
import errno
import getpass
import io
import os
import subprocess
import sys
import warnings
from collections.abc import Mapping, Sequence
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
    # public_key.asc : pièce témoin de tout coffre construit par l'outil.
    held = {"secret_subkeys.asc": ARMORED, "public_key.asc": b"PUB", **(pieces or {})}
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


def test_read_subkeys_refuse_un_coffre_devenu_illisible(tmp_path: Path) -> None:
    """F01 : la CLI ne répond plus après la première lecture."""
    system, imported = _system(_listing(FPR), {"secret_key.asc": b"MAITRE"})
    served = system.reply
    reads: list[str] = []

    def unplugged(call: Call) -> Reply:
        if "attachment-export" in call.argv:
            reads.append(call.argv[-2])
            if len(reads) >= 2:
                return 1, b""
        return served(call)

    system.reply = unplugged

    with pytest.raises(runtime.GpgKeysError, match=r"public_key\.asc.*non concluant"):
        _read(tmp_path, system)

    assert imported == []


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


def test_propose_gpg_conf_cree_en_0600_quel_que_soit_l_umask(
    tmp_path: Path, system: FakeSystem
) -> None:
    previous = os.umask(0o277)
    try:
        workstation.propose_gpg_conf(
            tmp_path, _answering(system, tmp_path, "oui"), dry_run=False
        )
    finally:
        os.umask(previous)

    assert (tmp_path / "gpg.conf").stat().st_mode & 0o777 == 0o600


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


def _secret_listing(*subkeys: tuple[str, str, str], master: str = "#") -> bytes:
    """Sortie de ``--list-secret-keys`` : (capacité, expiration, présence)."""
    lines = [
        f"sec:-:255:22:0000:1::::::cESC:::{master}::ed25519:::0:",
        f"fpr:::::::::{FPR}:",
    ]
    for index, (usage, expires, presence) in enumerate(subkeys):
        lines.append(
            f"ssb:-:255:22:000{index}:1:{expires}:::::{usage}:::{presence}::ed25519::"
        )
        lines.append(f"fpr:::::::::{index}{'C' * 39}:")
    return "".join(f"{line}\n" for line in lines).encode()


SIGN_ENCR = (("s", "", "+"), ("e", "", "+"))


def _trousseau(after: bytes, before: bytes = b"") -> FakeSystem:
    """Trousseau qui liste ``before`` avant l'import et ``after`` ensuite."""
    state = {"listing": before}
    clear: list[bytes] = []

    def reply(call: Call) -> Reply:
        if "--import" in call.argv:
            state["listing"] = after
        elif "--with-colons" in call.argv:
            return 0, state["listing"]
        elif "--clearsign" in call.argv:
            clear.append(call.data or b"")
            return 0, b"SIGNE"
        elif "--encrypt" in call.argv:
            return 0, b"CHIFFRE"
        elif "--decrypt" in call.argv:
            return 0, clear[-1]
        return 0, b""

    return FakeSystem(reply=reply)


def _import(tmp_path: Path, system: FakeSystem, answer: str = "oui") -> None:
    ctx = _answering(system, tmp_path, answer)
    key = runtime.parse_keys(_secret_listing(*SIGN_ENCR).decode())[0]
    workstation.import_subkeys(runtime.Keyring(tmp_path, ctx), ARMORED, key, ctx)


def _verbs(system: FakeSystem) -> list[str]:
    """Commande de chaque appel à gpg, après les options communes."""
    return [call.argv[6] for call in system.calls]


def test_import_subkeys_refuse_si_maitre_presente(tmp_path: Path) -> None:
    listing = _secret_listing(*SIGN_ENCR, master="+")
    system = _trousseau(listing, before=listing)

    with pytest.raises(runtime.GpgKeysError, match="maître secrète est présente"):
        _import(tmp_path, system)

    assert _verbs(system) == ["--with-colons"]


def test_import_subkeys_confiance_pour_cette_seule_empreinte(tmp_path: Path) -> None:
    system = _trousseau(_secret_listing(*SIGN_ENCR))

    _import(tmp_path, system)

    stdin = {call.argv[6]: call.data for call in system.calls}
    assert stdin["--import"] == b"SOUS-CLES"
    assert stdin["--import-ownertrust"] == f"{'A' * 40}:6:\n".encode()


@pytest.mark.parametrize("answer", ["", "non", "o"])
def test_import_subkeys_refus_de_confirmation_n_importe_rien(
    tmp_path: Path, answer: str
) -> None:
    system = _trousseau(_secret_listing(*SIGN_ENCR))

    with pytest.raises(runtime.GpgKeysError, match="abandonné"):
        _import(tmp_path, system, answer)

    assert _verbs(system) == ["--with-colons"]
    assert "A" * 40 in "".join(system.said)


@pytest.mark.parametrize(
    "subkeys",
    [
        (("s", "1000", "+"), ("e", "", "+")),
        (("s", "", "+"), ("e", "1000", "+")),
        (("s", "", "+"),),
        (("s", "", "+"), ("e", "", "#")),
    ],
    ids=["signature-expiree", "chiffrement-expire", "sans-chiffrement", "sans-secret"],
)
def test_import_subkeys_sous_cle_expiree_leve(
    tmp_path: Path, subkeys: tuple[tuple[str, str, str], ...]
) -> None:
    system = _trousseau(_secret_listing(*subkeys))

    with pytest.raises(runtime.GpgKeysError, match="sous-clé"):
        _import(tmp_path, system)


@pytest.mark.parametrize(
    "after",
    [_secret_listing(*SIGN_ENCR, master="+"), b""],
    ids=["maitre-presente", "cle-absente"],
)
def test_import_subkeys_etat_final_inattendu_leve(tmp_path: Path, after: bytes) -> None:
    system = _trousseau(after)

    with pytest.raises(runtime.GpgKeysError, match="contrôle"):
        _import(tmp_path, system)


def test_import_subkeys_sec_diese_reimporte_et_accorde_la_confiance(
    tmp_path: Path,
) -> None:
    """A-17, A-18 : une clé déjà en ``sec#`` suit le même chemin qu'une absente."""
    before = _secret_listing(("s", "", "+"))
    system = _trousseau(_secret_listing(*SIGN_ENCR), before=before)

    _import(tmp_path, system)

    assert _verbs(system) == [
        "--with-colons",
        "--import",
        "--import-ownertrust",
        "--with-colons",
        "--local-user",
        "--verify",
        "--encrypt",
        "--decrypt",
    ]


@pytest.mark.parametrize("argv", [[], ["import"], ["autre"]])
def test_main_usage_rend_2(tmp_path: Path, system: FakeSystem, argv: list[str]) -> None:
    assert workstation.main(argv, system.ctx(tmp_path)) == 2
    assert system.calls == []


def _mountinfo(root: Path, fstype: str) -> None:
    """Faux ``/proc`` : un seul montage, la racine, du type donné."""
    (root / "proc/self").mkdir(parents=True, exist_ok=True)
    device = root.stat().st_dev
    (root / "proc/self/mountinfo").write_text(
        f"21 1 {os.major(device)}:{os.minor(device)} / / rw - {fstype} source rw\n",
        encoding="utf-8",
    )


def _poste(system: FakeSystem, tmp_path: Path, **environ: str) -> runtime.Ctx:
    """``Ctx`` d'un poste jetable qui confirme et donne le mot de passe."""
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / VAULT).touch()  # le faux keepassxc-cli n'en lit rien
    _mountinfo(tmp_path, "tmpfs")
    env = {
        "XDG_RUNTIME_DIR": str(tmp_path / "run"),
        "GNUPGHOME": str(tmp_path / "gnupg"),
        **environ,
    }
    return dataclasses.replace(
        system.ctx(tmp_path),
        ask=lambda _prompt: "oui",
        ask_secret=lambda _prompt: PASSWORD,
        environ={name: value for name, value in env.items() if value},
    )


def test_main_echec_rend_1(tmp_path: Path, system: FakeSystem) -> None:
    ctx = _poste(system, tmp_path)

    assert workstation.main(["import", str(tmp_path / "coffre.kdbx")], ctx) == 1
    assert "nom attendu" in "".join(system.said)


def test_main_gpgconf_introuvable_rend_1(tmp_path: Path) -> None:
    """``kill_agent`` laisse remonter l'``OSError`` : message, jamais de trace."""
    fake, _ = _system(_listing(FPR))

    def run(
        argv: Sequence[str],
        data: bytes | None,
        env: Mapping[str, str],
        pass_fds: tuple[int, ...],
    ) -> subprocess.CompletedProcess[bytes]:
        if argv[0] == runtime.GPGCONF:
            raise FileNotFoundError(errno.ENOENT, "introuvable", argv[0])
        return fake.run(argv, data, env, pass_fds)

    ctx = dataclasses.replace(_poste(fake, tmp_path), run=run)

    assert workstation.main(["import", str(tmp_path / VAULT)], ctx) == 1
    assert runtime.GPGCONF in "".join(fake.said)
    assert list((tmp_path / "run").iterdir()) == []


@pytest.mark.parametrize("runtime_dir", ["", None], ids=["vide", "absent"])
def test_main_sans_xdg_runtime_dir_refuse(
    tmp_path: Path, system: FakeSystem, runtime_dir: str | None
) -> None:
    ctx = _poste(system, tmp_path, XDG_RUNTIME_DIR="")
    if runtime_dir == "":
        ctx = dataclasses.replace(ctx, environ={**ctx.environ, "XDG_RUNTIME_DIR": ""})

    assert workstation.main(["import", str(tmp_path / VAULT)], ctx) == 1
    assert "XDG_RUNTIME_DIR" in "".join(system.said)
    assert system.calls == []


@pytest.mark.parametrize("options", [[], ["--dry-run"]], ids=["reel", "simulation"])
def test_main_xdg_runtime_dir_sur_disque_refuse(
    tmp_path: Path, system: FakeSystem, options: list[str]
) -> None:
    ctx = _poste(system, tmp_path)
    _mountinfo(tmp_path, "ext4")

    code = workstation.main(["import", str(tmp_path / VAULT), *options], ctx)

    assert code == 1
    assert "tmpfs" in "".join(system.said)
    assert system.calls == []
    assert list((tmp_path / "run").iterdir()) == []


def _machine(home: Path) -> FakeSystem:
    """Coffre des sous-clés, trousseau jetable et trousseau ``home`` du poste."""
    coffre, _ = _system(_secret_listing(*SIGN_ENCR))
    poste = _trousseau(_secret_listing(*SIGN_ENCR))

    def reply(call: Call) -> Reply:
        if call.argv[1:3] == ["--homedir", str(home)]:
            return poste.reply(call)
        return coffre.reply(call)

    return FakeSystem(reply=reply)


def _on_keyring(system: FakeSystem, home: Path) -> list[str]:
    """Commandes lancées sur le trousseau ``home``."""
    return [c.argv[6] for c in system.calls if c.argv[1:3] == ["--homedir", str(home)]]


def test_main_dry_run_ne_touche_pas_le_trousseau(tmp_path: Path) -> None:
    home = tmp_path / "gnupg"
    system = _machine(home)

    code = workstation.main(
        ["import", str(tmp_path / VAULT), "--dry-run"], _poste(system, tmp_path)
    )

    said = "".join(system.said)
    assert code == 0
    assert _on_keyring(system, home) == []
    assert not home.exists()
    assert "Simulation" in said
    assert FPR in said


def test_main_importe_et_cree_le_trousseau_absent(tmp_path: Path) -> None:
    """``gpg --homedir`` échoue sur un dossier absent : poste neuf."""
    home = tmp_path / "gnupg"
    system = _machine(home)

    code = workstation.main(["import", str(tmp_path / VAULT)], _poste(system, tmp_path))

    assert code == 0
    assert home.stat().st_mode & 0o777 == 0o700
    assert _on_keyring(system, home)[:2] == ["--import", "--import-ownertrust"]
    assert (home / "gpg.conf").read_text("utf-8") == runtime.GPG_CONF
    assert list((tmp_path / "run").iterdir()) == []


def test_main_sans_gnupghome_vise_dot_gnupg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    home = tmp_path / ".gnupg"
    system = _machine(home)
    ctx = _poste(system, tmp_path, GNUPGHOME="")

    assert workstation.main(["import", str(tmp_path / VAULT)], ctx) == 0
    assert "--import" in _on_keyring(system, home)


def test_recap_sans_secret(tmp_path: Path) -> None:
    home = tmp_path / "gnupg"
    coffre, _ = _system(_secret_listing(("s", "1798761600", "+"), ("e", "", "+")))
    poste = _trousseau(_secret_listing(*SIGN_ENCR))

    def reply(call: Call) -> Reply:
        if call.argv[1:3] == ["--homedir", str(home)]:
            return poste.reply(call)
        return coffre.reply(call)

    system = FakeSystem(reply=reply)

    workstation.main(["import", str(tmp_path / VAULT)], _poste(system, tmp_path))

    recap = "".join(system.said).partition("Import terminé")[2]
    assert FPR in recap
    assert "signature : expire le 2027-01-01" in recap
    assert "chiffrement : sans expiration" in recap
    assert f"gpg --edit-key {FPR} passwd" in recap
    said = "".join(system.said)
    assert PASSWORD not in said
    assert "SOUS-CLES" not in said


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, EOFError])
def test_main_interruption_rend_1(
    tmp_path: Path, system: FakeSystem, interruption: type[BaseException]
) -> None:
    def interrupt(_prompt: str) -> str:
        raise interruption

    ctx = dataclasses.replace(_poste(system, tmp_path), ask_secret=interrupt)

    assert workstation.main(["import", str(tmp_path / VAULT)], ctx) == 1
    assert "Interrompu" in "".join(system.said)
    assert list((tmp_path / "run").iterdir()) == []


def test_ask_password_refuse_sans_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    def fallback(_prompt: str) -> str:
        warnings.warn("écho actif", getpass.GetPassWarning, stacklevel=1)
        return "lu en clair"

    monkeypatch.setattr(getpass, "getpass", fallback)

    with pytest.raises(runtime.GpgKeysError, match="terminal"):
        runtime.ask_password("Mot de passe : ")


def test_ask_password_rend_la_saisie(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(getpass, "getpass", lambda prompt: f"saisi:{prompt}")

    assert runtime.ask_password("p") == "saisi:p"


@pytest.mark.parametrize("terminal", [True, False])
def test_default_ctx_pose_gpg_tty_sur_un_terminal(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    terminal: bool,
) -> None:
    class Stdin:
        def isatty(self) -> bool:
            return terminal

        def fileno(self) -> int:
            return 0

    monkeypatch.setattr(sys, "stdin", Stdin())
    monkeypatch.setattr(os, "ttyname", lambda _fd: "/dev/pts/essai")
    monkeypatch.delenv("GPG_TTY", raising=False)

    ctx = runtime.default_ctx()
    ctx.say("bonjour")

    assert ctx.environ.get("GPG_TTY") == ("/dev/pts/essai" if terminal else None)
    assert (ctx.run, ctx.ask_secret) == (runtime.default_run, runtime.ask_password)
    assert (ctx.root, ctx.ask) == (Path("/"), input)
    assert capsys.readouterr().out == "bonjour"


@pytest.mark.parametrize("encoding", ["utf-8", "ascii"])
def test_say_affiche_un_chemin_non_utf8(
    monkeypatch: pytest.MonkeyPatch, encoding: str
) -> None:
    """F11 : « é » en latin-1 dans un nom de fichier, lu en surrogate."""
    written = io.BytesIO()
    stream = io.TextIOWrapper(written, encoding=encoding, newline="")
    monkeypatch.setattr(sys, "stdout", stream)

    runtime.default_ctx().say("/media/cl\udce9\n")
    stream.flush()

    assert written.getvalue() == b"/media/cl\\udce9\n"


def _failing(
    home: Path, verb: str, error: type[BaseException] | None = None
) -> FakeSystem:
    """Poste dont la commande gpg ``verb`` échoue, ou lève ``error``."""
    system = _machine(home)
    served = system.reply

    def reply(call: Call) -> Reply:
        if call.argv[1:3] == ["--homedir", str(home)] and verb in call.argv:
            if error is not None:
                raise error
            return 2, b"SORTIE-DE-GPG"
        return served(call)

    system.reply = reply
    return system


def _run_import(tmp_path: Path, system: FakeSystem) -> tuple[int, str]:
    """Lance la commande sur un poste jetable : code retour et messages."""
    code = workstation.main(["import", str(tmp_path / VAULT)], _poste(system, tmp_path))
    return code, "".join(system.said)


def test_main_annonce_chaque_etape_et_son_resultat(tmp_path: Path) -> None:
    code, said = _run_import(tmp_path, _machine(tmp_path / "gnupg"))

    assert code == 0
    for step in (
        "import des sous-clés",
        "confiance ultime",
        "contrôle du trousseau",
        "essai de signature et de chiffrement",
        "réglages gpg.conf",
    ):
        assert f"Étape : {step}\n" in said
        assert f"  {step} : terminé\n" in said
    assert "sans danger" not in said


def test_main_echec_de_l_essai_dit_le_fait_et_le_restant(tmp_path: Path) -> None:
    code, said = _run_import(tmp_path, _failing(tmp_path / "gnupg", "--clearsign"))

    assert code == 1
    assert (
        "Fait : import des sous-clés, confiance ultime, contrôle du trousseau.\n"
    ) in said
    assert "Reste : essai de signature et de chiffrement, réglages gpg.conf.\n" in said
    assert "Relancer la même commande est sans danger." in said
    assert "signature d'essai (code 2)" in said
    assert "SORTIE-DE-GPG" not in said
    assert "DETAIL-STDERR" not in said


def test_main_interruption_apres_import_dit_le_fait_et_le_restant(
    tmp_path: Path,
) -> None:
    system = _failing(tmp_path / "gnupg", "--import-ownertrust", KeyboardInterrupt)

    code, said = _run_import(tmp_path, system)

    assert code == 1
    assert "Fait : import des sous-clés.\n" in said
    assert "Reste : confiance ultime, " in said
    assert "Relancer la même commande est sans danger." in said
    assert said.endswith("Interrompu.\n")


def test_main_echec_de_gpg_conf_dit_le_fait_et_le_restant(tmp_path: Path) -> None:
    (tmp_path / "gnupg" / "gpg.conf").mkdir(parents=True)

    code, said = _run_import(tmp_path, _machine(tmp_path / "gnupg"))

    assert code == 1
    assert "essai de signature et de chiffrement.\n" in said
    assert "Reste : réglages gpg.conf.\n" in said
    assert "sans danger" in said


def test_main_echec_de_l_import_n_annonce_rien_de_fait(tmp_path: Path) -> None:
    code, said = _run_import(tmp_path, _failing(tmp_path / "gnupg", "--import"))

    assert code == 1
    assert "import de la clé (code 2)" in said
    assert "Fait :" not in said


@pytest.mark.parametrize(
    "error", [None, KeyboardInterrupt], ids=["echec", "interruption"]
)
def test_main_import_incomplet_dit_l_etat_incertain(
    tmp_path: Path, error: type[BaseException] | None
) -> None:
    """F02 : gpg a pu importer une partie des clés avant de s'arrêter."""
    system = _failing(tmp_path / "gnupg", "--import", error)

    code, said = _run_import(tmp_path, system)

    assert code == 1
    assert "L'état du trousseau est incertain" in said
    assert "gpg --list-secret-keys" in said
    assert "Relancer la même commande est sans danger." in said
    assert "Fait :" not in said


def _sans_saisie(system: FakeSystem, tmp_path: Path) -> runtime.Ctx:
    """``Ctx`` du poste qui échoue si le mot de passe est demandé."""

    def forbidden(_prompt: str) -> str:
        pytest.fail("mot de passe demandé")

    return dataclasses.replace(_poste(system, tmp_path), ask_secret=forbidden)


@pytest.mark.parametrize(
    ("state", "message"),
    [
        ("absent", "coffre introuvable"),
        ("dossier", "ce n'est pas un fichier"),
        ("illisible", "coffre illisible"),
    ],
)
def test_main_coffre_inutilisable_refuse_sans_saisie(
    tmp_path: Path,
    system: FakeSystem,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
    message: str,
) -> None:
    ctx = _sans_saisie(system, tmp_path)
    vault = tmp_path / VAULT
    if state != "illisible":
        vault.unlink()
    if state == "dossier":
        vault.mkdir()
    if state == "illisible":
        # Simulé : un test lancé par root lirait un fichier en 0000.
        opened = Path.open

        def denied(path: Path, *args: object, **kwargs: object) -> object:
            if path == vault:
                raise PermissionError(errno.EACCES, "Permission non accordée")
            return opened(path, *args, **kwargs)  # type: ignore[call-overload]

        monkeypatch.setattr(Path, "open", denied)

    code = workstation.main(["import", str(vault)], ctx)

    said = "".join(system.said)
    assert code == 1
    assert f"{vault} : {message}" in said
    assert "mot de passe refusé" not in said
    assert system.calls == []


def test_main_nom_inattendu_refuse_sans_saisie(
    tmp_path: Path, system: FakeSystem
) -> None:
    ctx = _sans_saisie(system, tmp_path)

    assert workstation.main(["import", str(tmp_path / "coffre.kdbx")], ctx) == 1
    assert "nom attendu" in "".join(system.said)


def test_import_subkeys_montre_l_identite_avec_l_empreinte(tmp_path: Path) -> None:
    system = _trousseau(_secret_listing(*SIGN_ENCR))
    ctx = _answering(system, tmp_path, "non")
    key = runtime.parse_keys(_secret_listing(*SIGN_ENCR).decode())[0]
    named = dataclasses.replace(key, uid="Jean Essai <jean@example.org>")

    with pytest.raises(runtime.GpgKeysError, match="abandonné"):
        workstation.import_subkeys(runtime.Keyring(tmp_path, ctx), ARMORED, named, ctx)

    said = "".join(system.said)
    assert FPR in said
    assert "Jean Essai <jean@example.org>" in said


def test_main_refus_sur_un_poste_neuf_ne_cree_rien(tmp_path: Path) -> None:
    """« rien n'est modifié » : pas même le dossier du trousseau."""
    home = tmp_path / "gnupg"
    system = _machine(home)
    ctx = dataclasses.replace(_poste(system, tmp_path), ask=lambda _prompt: "non")

    assert workstation.main(["import", str(tmp_path / VAULT)], ctx) == 1
    assert "rien n'est modifié" in "".join(system.said)
    assert not home.exists()
    assert _on_keyring(system, home) == []


def test_main_recap_donne_les_fichiers_ecrits_et_le_geste_restant(
    tmp_path: Path,
) -> None:
    home = tmp_path / "gnupg"

    _, said = _run_import(tmp_path, _machine(home))

    recap = said.partition("Import terminé")[2]
    assert f"Écrit : sous-clés dans {home}, et {home / 'gpg.conf'}\n" in recap
    assert "Reste à faire : démonter la clé USB des sous-clés et la ranger.\n" in recap


def test_main_recap_n_annonce_pas_un_gpg_conf_non_cree(tmp_path: Path) -> None:
    home = tmp_path / "gnupg"
    home.mkdir()
    (home / "gpg.conf").write_text("armor\n", "utf-8")

    _, said = _run_import(tmp_path, _machine(home))

    recap = said.partition("Import terminé")[2]
    assert f"Écrit : sous-clés dans {home}\n" in recap
