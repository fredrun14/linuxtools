"""Cycle de ``gpgkeys`` côté poste avec les vrais ``gpg`` et ``keepassxc-cli`` (T26).

La clé et les deux coffres sont fabriqués par les briques de ``runtime``
(``create`` et ``backup`` de la session live ne sont pas couverts ici). Tout vit
dans un bac jetable à chemin court (limite des sockets de l'agent) : ``HOME``,
``GNUPGHOME`` et les dossiers XDG. La phrase est donnée par un faux programme de
saisie ; sans affichage ni terminal, aucune fenêtre ne peut s'ouvrir. Le vrai
``~/.gnupg`` est comparé avant et après.
"""

from __future__ import annotations

import os
import pwd
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime, workstation

pytestmark = [
    pytest.mark.integration,
    # Hors CI les outils peuvent manquer (saut) ; en CI leur absence doit échouer.
    pytest.mark.skipif(
        not all(Path(tool).exists() for tool in (runtime.GPG, runtime.KEEPASSXC_CLI))
        and not os.environ.get("CI"),
        reason="gpg ou keepassxc-cli absent",
    ),
]

# Sentinelles : elles ne doivent apparaître ni dans un argv ni dans une sortie.
PHRASE = "sentinelle-phrase-jetable-7c1f"
PASSWORD = "sentinelle-coffre-jetable-93ab"
_DAY = 86400

# Protocole Assuan réduit : toute commande est acceptée, GETPIN rend la phrase.
_PINENTRY = """#!/bin/sh
echo "OK pret"
while read -r command rest; do
  case "$command" in
    GETPIN) echo GETPIN >> "{log}"; printf 'D %s\\nOK\\n' '{phrase}' ;;
    BYE) echo OK; exit 0 ;;
    *) echo OK ;;
  esac
done
"""


@dataclass
class Sandbox:
    """Bac jetable : dossiers, accès système enveloppé et relevé des lancements."""

    root: Path
    launched: list[str] = field(default_factory=list)
    outputs: list[bytes] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    homes: set[Path] = field(default_factory=set)

    def __post_init__(self) -> None:
        for name in ("home", "run", "config", "work", "support", "root/proc/self"):
            (self.root / name).mkdir(mode=0o700, parents=True)
        # Contrôle tmpfs simulé : la racine factice déclare tout en mémoire.
        device = (self.root / "run").stat().st_dev
        number = f"{os.major(device)}:{os.minor(device)}"
        (self.root / "root/proc/self/mountinfo").write_text(
            f"21 1 {number} / / rw - tmpfs source rw\n", encoding="utf-8"
        )
        self.pinentry_log = self.root / "pinentry.log"
        self.pinentry = self.root / "pinentry"
        self.pinentry.write_text(
            _PINENTRY.format(log=self.pinentry_log, phrase=PHRASE), encoding="utf-8"
        )
        self.pinentry.chmod(0o700)

    def environ(self, home: Path | None = None) -> dict[str, str]:
        """Environnement minimal : ni affichage, ni bus, ni terminal."""
        return {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "HOME": str(self.root / "home"),
            "GNUPGHOME": str(home or self.root / "home/.gnupg"),
            "XDG_RUNTIME_DIR": str(self.root / "run"),
            "XDG_CONFIG_HOME": str(self.root / "config"),
        }

    def run(
        self,
        argv: Sequence[str],
        data: bytes | None,
        env: Mapping[str, str],
        pass_fds: tuple[int, ...],
    ) -> subprocess.CompletedProcess[bytes]:
        """``default_run``, faux programme de saisie déclaré à chaque trousseau."""
        self.launched.append(" ".join([*argv, *env.values()]))
        home: Path | None = None
        if argv[0] in (runtime.GPG, runtime.GPGCONF):
            home = Path(argv[2])
            # Garde-fou : jamais un trousseau hors du bac.
            assert argv[1] == "--homedir"
            assert home.is_relative_to(self.root), home
            self._declare_pinentry(home)
        result = runtime.default_run(argv, data, env, pass_fds)
        self.outputs += [result.stdout, result.stderr]
        if home is not None and argv[0] == runtime.GPGCONF:
            self._remove_socket_dir(home)
        return result

    def _declare_pinentry(self, home: Path) -> None:
        """Ajoute le faux programme à ``gpg-agent.conf`` avant le premier agent."""
        if not home.is_dir():
            return
        self.homes.add(home)
        conf = home / "gpg-agent.conf"
        line = f"pinentry-program {self.pinentry}\n"
        content = conf.read_text("utf-8") if conf.exists() else ""
        if line not in content:
            conf.write_text(content + line, encoding="utf-8")

    def _remove_socket_dir(self, home: Path) -> None:
        """Retire le dossier de sockets que GnuPG crée sous ``/run/user``."""
        runtime.default_run(
            [runtime.GPGCONF, "--homedir", str(home), "--remove-socketdir"],
            None,
            self.environ(home),
            (),
        )

    def close(self) -> None:
        """Arrête les agents des trousseaux encore présents."""
        for home in self.homes:
            if home.is_dir():
                runtime.Keyring(home, self.ctx(home)).kill_agent()

    def ctx(self, home: Path | None = None) -> runtime.Ctx:
        """``Ctx`` qui confirme toujours et donne le mot de passe du coffre."""
        return runtime.Ctx(
            run=self.run,
            ask=self._confirm,
            ask_secret=self._password,
            say=self.said.append,
            root=self.root / "root",
            environ=self.environ(home),
        )

    def _confirm(self, prompt: str) -> str:
        self.said.append(prompt)
        return "oui"

    def _password(self, prompt: str) -> str:
        self.said.append(prompt)
        return PASSWORD

    def new_home(self) -> Path:
        """Trousseau vide, à chemin court."""
        return Path(tempfile.mkdtemp(prefix="k-", dir=self.root))

    def gpg(self, home: Path, *args: str, data: bytes | None = None) -> bytes:
        """``gpg`` direct, pour les gestes que ``Keyring`` ne porte pas."""
        result = self.run(
            [runtime.GPG, "--homedir", str(home), "--batch", *args],
            data,
            self.environ(home),
            (),
        )
        assert result.returncode == 0, result.stderr.decode(errors="replace")
        return result.stdout

    def vault(self, name: str) -> runtime.Vault:
        """Coffre du support, ouvert avec le bon mot de passe."""
        return runtime.Vault(
            self.root / "support" / name, PASSWORD, self.root / "config", self.ctx()
        )

    def assert_no_secret(self) -> None:
        """Ni phrase ni mot de passe dans les argv, environnements et sorties."""
        for sentinel in (PHRASE, PASSWORD):
            assert not [line for line in self.launched if sentinel in line]
            assert sentinel not in "".join(self.said)
            assert not [out for out in self.outputs if sentinel.encode() in out]


def _metadata(folder: Path) -> dict[str, tuple[int, int, int]]:
    """Droits, taille et date de chaque entrée, sans lire aucun contenu."""
    if not folder.exists():
        return {}
    return {
        str(path): (status.st_mode, status.st_size, status.st_mtime_ns)
        for path in (folder, *folder.rglob("*"))
        for status in (path.lstat(),)
    }


def _contents(folder: Path) -> dict[str, bytes]:
    """Contenu de chaque fichier ordinaire d'un trousseau jetable."""
    return {
        str(path.relative_to(folder)): path.read_bytes()
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


@dataclass(frozen=True)
class Material:
    """Clé jetable et ses deux coffres, publiés sur le support."""

    sandbox: Sandbox
    fingerprint: str

    def name(self, kind: runtime.VaultKind) -> str:
        return runtime.vault_name(self.fingerprint, kind)

    def piece(self, kind: runtime.VaultKind, name: str) -> bytes:
        return self.sandbox.vault(self.name(kind)).read(self.fingerprint, name)


def _save(sandbox: Sandbox, keyring: runtime.Keyring, fingerprint: str) -> None:
    """Construit, publie puis vérifie les deux coffres avec les briques du runtime."""
    for kind in runtime.VaultKind:
        name = runtime.vault_name(fingerprint, kind)
        pieces = runtime.collect(keyring, fingerprint, kind)
        work = sandbox.root / "work" / name
        runtime.Vault(work, PASSWORD, sandbox.root / "config", sandbox.ctx()).create(
            fingerprint, pieces
        )
        runtime.publish(work, sandbox.root / "support" / name)
        runtime.verify_vault(
            sandbox.vault(name),
            kind,
            fingerprint,
            keyring,
            sandbox.root / "run",
            originals=pieces,
        )


@pytest.fixture(scope="module")
def material() -> Iterator[Material]:
    """Fabrique la clé et les coffres ; tue les agents et efface tout à la fin."""
    real = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".gnupg"
    before = _metadata(real)
    # /tmp et un préfixe court : le chemin d'un socket d'agent est limité.
    root = Path(tempfile.mkdtemp(prefix="gk-", dir="/tmp"))
    try:
        sandbox = Sandbox(root)
        with pytest.MonkeyPatch.context() as patch:
            for name, value in sandbox.environ().items():
                patch.setenv(name, value)
            for name in (
                "DISPLAY",
                "WAYLAND_DISPLAY",
                "DBUS_SESSION_BUS_ADDRESS",
                "GPG_TTY",
            ):
                patch.delenv(name, raising=False)
            try:
                home = sandbox.new_home()
                keyring = runtime.Keyring(home, sandbox.ctx(home))
                keyring.setup()
                keyring.generate_primary("Essai Jetable <essai@example.org>")
                fingerprint = keyring.list_secret()[0].fingerprint
                keyring.add_subkey(fingerprint, "ed25519", "sign", "2y")
                keyring.add_subkey(fingerprint, "cv25519", "encr", "2y")
                _save(sandbox, keyring, fingerprint)
                yield Material(sandbox, fingerprint)
                # La phrase est bien venue du faux programme, et de lui seul.
                assert "GETPIN" in sandbox.pinentry_log.read_text("utf-8")
                sandbox.assert_no_secret()
            finally:
                sandbox.close()
    finally:
        shutil.rmtree(root)
        assert _metadata(real) == before, (
            "le vrai ~/.gnupg a changé ; un usage normal de gpg pendant le test "
            "(signature d'un commit, par exemple) peut aussi faire échouer ce contrôle"
        )


@dataclass(frozen=True)
class Workstation:
    """Trousseau d'un poste déjà habité : autre clé, confiance et ``gpg.conf``."""

    home: Path
    other: str


@pytest.fixture
def poste(material: Material) -> Workstation:
    sandbox = material.sandbox
    home = sandbox.new_home()
    (home / "gpg.conf").write_text("# à moi\nkeyid-format long\n", encoding="utf-8")
    keyring = runtime.Keyring(home, sandbox.ctx(home))
    keyring.generate_primary("Autre Cle <autre@example.org>")
    other = keyring.list_secret()[0].fingerprint
    keyring.trust_ultimate(other)
    keyring.kill_agent()
    return Workstation(home, other)


def _import(material: Material, home: Path, vault: Path, *options: str) -> int:
    """Lance la commande du poste sur le trousseau ``home``."""
    return workstation.main(
        ["import", str(vault), *options], material.sandbox.ctx(home)
    )


def _subkeys_vault(material: Material) -> Path:
    return material.sandbox.root / "support" / material.name(runtime.VaultKind.SUBKEYS)


def test_coffres_portent_leurs_pieces_et_le_support_rien_d_autre(
    material: Material,
) -> None:
    """A-04, A-15."""
    support = material.sandbox.root / "support"

    every = {name for names in runtime.ATTACHMENTS.values() for name in names}

    for kind in runtime.VaultKind:
        vault = material.sandbox.vault(material.name(kind))
        held = {n for n in every if vault.contains(material.fingerprint, n)}
        assert held == set(runtime.ATTACHMENTS[kind]), kind

    assert sorted(path.name for path in support.iterdir()) == sorted(
        material.name(kind) for kind in runtime.VaultKind
    )
    assert {path.stat().st_mode & 0o777 for path in support.iterdir()} == {0o600}


def test_import_en_sec_diese_sans_toucher_au_reste(
    material: Material, poste: Workstation
) -> None:
    """A-03, A-10."""
    sandbox = material.sandbox
    keyring = runtime.Keyring(poste.home, sandbox.ctx(poste.home))
    conf = (poste.home / "gpg.conf").read_bytes()
    other = next(k for k in keyring.list_secret() if k.fingerprint == poste.other)

    assert _import(material, poste.home, _subkeys_vault(material)) == 0

    keys = {key.fingerprint: key for key in keyring.list_secret()}
    assert set(keys) == {poste.other, material.fingerprint}
    assert keys[poste.other] == other
    imported = keys[material.fingerprint]
    assert (imported.has_secret, imported.capabilities) == (False, "c")
    assert (imported.algorithm, imported.expires) == ("ed25519", None)
    assert [(s.capabilities, s.algorithm, s.has_secret) for s in imported.subkeys] == [
        ("s", "ed25519", True),
        ("e", "cv25519", True),
    ]
    for sub in imported.subkeys:
        assert sub.expires is not None
        assert 728 * _DAY < sub.expires - time.time() <= 731 * _DAY
    trust = sandbox.gpg(poste.home, "--export-ownertrust").decode()
    assert f"{material.fingerprint}:6:\n" in trust
    assert f"{poste.other}:6:\n" in trust
    assert (poste.home / "gpg.conf").read_bytes() == conf
    assert list((sandbox.root / "run").iterdir()) == []
    sandbox.assert_no_secret()


def test_maitre_restauree_depuis_son_coffre_certifie(material: Material) -> None:
    """A-05 : dans un trousseau vide, la maître restaurée certifie une autre clé."""
    sandbox = material.sandbox
    third = sandbox.new_home()
    runtime.Keyring(third, sandbox.ctx(third)).generate_primary(
        "Tiers <tiers@example.org>"
    )
    other = runtime.Keyring(third, sandbox.ctx(third)).list_secret()[0].fingerprint
    public = runtime.Keyring(third, sandbox.ctx(third)).export_public(other)
    home = sandbox.new_home()
    keyring = runtime.Keyring(home, sandbox.ctx(home))
    keyring.setup()

    keyring.import_key(
        material.piece(runtime.VaultKind.MASTER, "secret_key.asc"),
    )
    keyring.import_key(public)
    sandbox.gpg(home, "--local-user", material.fingerprint, "--quick-sign-key", other)

    assert keyring.list_secret()[0].has_secret
    signatures = sandbox.gpg(home, "--with-colons", "--check-signatures", other)
    # « sig:! » : signature vérifiée ; champ 5 : identifiant de la clé signataire.
    signers = {
        line.split(":")[4]
        for line in signatures.decode().splitlines()
        if line.startswith("sig:!:")
    }
    assert material.fingerprint[-16:] in signers


def test_certificat_de_revocation_revoque_la_cle(material: Material) -> None:
    """A-05."""
    sandbox = material.sandbox
    home = sandbox.new_home()
    keyring = runtime.Keyring(home, sandbox.ctx(home))
    keyring.setup()
    keyring.import_key(material.piece(runtime.VaultKind.MASTER, "public_key.asc"))
    certificate = material.piece(runtime.VaultKind.MASTER, "revocation.rev")

    def validity() -> str:
        listing = sandbox.gpg(home, "--with-colons", "--list-keys").decode()
        lines = listing.splitlines()
        return next(line for line in lines if line.startswith("pub:")).split(":")[1]

    assert validity() != "r"
    # GnuPG préfixe le bloc d'un « : » pour éviter un import par mégarde.
    keyring.import_key(certificate.replace(b":-----BEGIN", b"-----BEGIN"))

    assert validity() == "r"


def test_coffre_de_sous_cles_portant_la_maitre_refuse(
    material: Material, poste: Workstation
) -> None:
    """A-09 : le trousseau du poste reste identique, octet à octet."""
    sandbox = material.sandbox
    forged = sandbox.new_home() / material.name(runtime.VaultKind.SUBKEYS)
    runtime.Vault(forged, PASSWORD, sandbox.root / "config", sandbox.ctx()).create(
        material.fingerprint,
        {
            "secret_subkeys.asc": material.piece(
                runtime.VaultKind.MASTER, "secret_key.asc"
            ),
            "public_key.asc": material.piece(
                runtime.VaultKind.MASTER, "public_key.asc"
            ),
        },
    )
    before = _contents(poste.home)
    start = len(sandbox.said)

    code = _import(material, poste.home, forged)

    assert code == 1
    assert "porte la clé maître secrète" in "".join(sandbox.said[start:])
    assert _contents(poste.home) == before
    assert list((sandbox.root / "run").iterdir()) == []
    sandbox.assert_no_secret()


def test_simulation_sans_effet(material: Material, poste: Workstation) -> None:
    """A-14 : le coffre est lu et inspecté, le trousseau du poste intact."""
    sandbox = material.sandbox
    before = _contents(poste.home)
    start = len(sandbox.said)

    code = _import(material, poste.home, _subkeys_vault(material), "--dry-run")

    said = "".join(sandbox.said[start:])
    assert code == 0
    assert "Simulation" in said
    assert material.fingerprint in said
    assert _contents(poste.home) == before
    assert list((sandbox.root / "run").iterdir()) == []
    sandbox.assert_no_secret()
