"""Anti-fuite transversal : aucune sentinelle hors du retour voulu (T12, A-01, A-14).

Chaque verbe (bibliothèque et CLI) est joué en nominal et sur ses chemins
d'erreur avec un mot de passe et des secrets sentinelles. La sentinelle ne doit
apparaître ni dans l'argv ni dans les options de `spawn` (hors `input`, canal
voulu du secret), ni dans le journal, ni dans `repr` des objets, ni dans
`str`/`repr`/`args` d'une exception et de sa chaîne `__cause__`/`__context__`,
ni sur stdout ou stderr.
"""

import dataclasses
import getpass
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from linuxtools.keepassxc.cli import main
from linuxtools.keepassxc.client import KeePassXC
from linuxtools.keepassxc.config import KeePassXCConfig
from linuxtools.keepassxc.models import EntryQuery, NewEntry

from .conftest import (
    CLE_OPENSSH,
    CLE_PEM,
    MOT_DE_PASSE,
    SECRET_FORGEJO,
    SECRET_GITHUB,
    EspionSpawn,
    FauxStdin,
    JournalEspion,
    _prive,
    ajouter_cle_ssh,
    creer_base,
    ecrire_toml,
    faux_askpass,
)

SECRET_NOUVEAU = "nouveau-secret-sentinelle"
MOT_DE_PASSE_FAUX = "mdp-faux-sentinelle"
MOT_DE_PASSE_INIT = "mdp-init-sentinelle"
SENTINELLES = (
    MOT_DE_PASSE,
    MOT_DE_PASSE_FAUX,
    MOT_DE_PASSE_INIT,
    SECRET_FORGEJO,
    SECRET_GITHUB,
    SECRET_NOUVEAU,
    "cle-openssh-sentinelle",  # corps de CLE_OPENSSH (clé ancienne)
    "cle-pem-sentinelle",  # corps de CLE_PEM (clé nouvelle)
)
_FORGEJO = EntryQuery(word="forgejo")
_DEPLOY = EntryQuery(word="deploy")


@dataclass
class Env:
    """Contexte d'un scénario : base jetable, espions, objets à inspecter."""

    dossier: Path
    config: KeePassXCConfig
    journal: JournalEspion
    spawn: EspionSpawn
    monkeypatch: pytest.MonkeyPatch
    objets: list[object] = field(default_factory=list)
    codes: list[int] = field(default_factory=list)

    def client(self, mot_de_passe: str = MOT_DE_PASSE) -> KeePassXC:
        client = KeePassXC(
            self.config,
            self.journal,
            password=mot_de_passe,
            spawn=self.spawn,
            sleep=lambda _: None,
        )
        self.objets.append(client)
        return client

    def stdin(self, contenu: bytes, *, terminal: bool = False) -> None:
        self.monkeypatch.setattr(sys, "stdin", FauxStdin(contenu, terminal=terminal))


def _nouvelle() -> NewEntry:
    return NewEntry(
        folder=("Scripts",), label="neuf", username="fred", secret=SECRET_NOUVEAU
    )


# --- Bibliothèque : chaque scénario ; True si une exception est attendue -----


def _get_ok(env: Env) -> None:
    env.client().get_secret(_FORGEJO)


def _get_mauvais_mdp(env: Env) -> None:
    env.client(MOT_DE_PASSE_FAUX).get_secret(_FORGEJO)


def _get_ambigu(env: Env) -> None:
    env.client().get_secret(EntryQuery(word="token"))


def _add_ok(env: Env) -> None:
    entree = _nouvelle()
    env.objets.append(entree)
    env.client().add(entree)


def _add_dossier_absent(env: Env) -> None:
    entree = dataclasses.replace(_nouvelle(), folder=("Absent",))
    env.objets.append(entree)
    env.client().add(entree)


def _add_mauvais_mdp(env: Env) -> None:
    env.client(MOT_DE_PASSE_FAUX).add(_nouvelle())


def _update_ok(env: Env) -> None:
    env.client().update_secret(_FORGEJO, SECRET_NOUVEAU)


def _update_ambigu(env: Env) -> None:
    env.client().update_secret(EntryQuery(word="token"), SECRET_NOUVEAU)


def _update_mauvais_mdp(env: Env) -> None:
    env.client(MOT_DE_PASSE_FAUX).update_secret(_FORGEJO, SECRET_NOUVEAU)


def _create_config(env: Env) -> KeePassXCConfig:
    cle = _prive(env.dossier / "init.key", b"cle-init")
    return KeePassXCConfig(database=env.dossier / "init.kdbx", key_file=cle)


def _create_ok(env: Env) -> None:
    config = _create_config(env)
    env.objets.append(config)
    KeePassXC.create(config, env.journal, password=MOT_DE_PASSE_INIT)


def _create_existant(env: Env) -> None:
    config = dataclasses.replace(_create_config(env), database=env.config.database)
    KeePassXC.create(config, env.journal, password=MOT_DE_PASSE_INIT)


def _create_mdp_non_utf8(env: Env) -> None:
    mdp = _prive(env.dossier / "init.pw", MOT_DE_PASSE_INIT.encode() + b"\xff\n")
    config = dataclasses.replace(_create_config(env), password_file=mdp)
    KeePassXC.create(config, env.journal)


def _clip_ok(env: Env) -> None:
    env.client().copy_to_clipboard(_FORGEJO, 5)


def _clip_wl_copy_echoue(env: Env) -> None:
    env.spawn.echecs["wl-copy"] = subprocess.CalledProcessError(1, ["wl-copy"])
    env.client().copy_to_clipboard(_FORGEJO)


def _clip_wl_copy_absent(env: Env) -> None:
    env.spawn.echecs["wl-copy"] = FileNotFoundError(2, "wl-copy")
    env.client().copy_to_clipboard(_FORGEJO)


def _clip_effacement_impossible(env: Env) -> None:
    env.spawn.echecs["wl-copy --clear"] = PermissionError(13, "wl-copy")
    env.client().copy_to_clipboard(_FORGEJO)


def _clip_attente_interrompue(env: Env) -> None:
    def interrompre(_: float) -> None:
        raise KeyboardInterrupt

    client = KeePassXC(
        env.config,
        env.journal,
        password=MOT_DE_PASSE,
        spawn=env.spawn,
        sleep=interrompre,
    )
    env.objets.append(client)
    client.copy_to_clipboard(_FORGEJO)


def _pipe_ok(env: Env) -> None:
    env.client().pipe_secret(_FORGEJO, ["age", "-e"])


def _pipe_introuvable(env: Env) -> None:
    env.spawn.echecs["age"] = FileNotFoundError(2, "age")
    env.client().pipe_secret(_FORGEJO, ["age"])


def _pipe_permission_refusee(env: Env) -> None:
    env.spawn.echecs["age"] = PermissionError(13, "age")
    env.client().pipe_secret(_FORGEJO, ["age"])


def _pipe_ambigu(env: Env) -> None:
    env.client().pipe_secret(EntryQuery(word="token"), ["age"])


def _ssh_add_ok(env: Env) -> None:
    ajouter_cle_ssh(env.config)
    env.client().ssh_add(_DEPLOY, lifetime=60)


def _ssh_add_piece_jointe(env: Env) -> None:
    # Clé jointe et phrase (mot de passe) : env = chemin de l'aide et n° de fd
    faux_askpass(env.dossier, env.monkeypatch)
    pieces = {"id_ed25519": CLE_OPENSSH.encode()}
    ajouter_cle_ssh(env.config, SECRET_NOUVEAU, pieces=pieces)
    env.client().ssh_add(_DEPLOY)


def _ssh_add_refus(env: Env) -> None:
    ajouter_cle_ssh(env.config, attributs={})
    env.client().ssh_add(_DEPLOY)


# --- CLI ---------------------------------------------------------------------


def _cli(env: Env, argv: list[str], stdin: bytes = b"") -> None:
    env.stdin(stdin)
    env.codes.append(main(argv, env.client()))


def _cli_add(env: Env) -> None:
    _cli(env, ["add", "Scripts/cli", "--user", "fred"], SECRET_NOUVEAU.encode())


def _cli_update(env: Env) -> None:
    _cli(env, ["update", "forgejo"], SECRET_NOUVEAU.encode())


def _cli_update_ambigu(env: Env) -> None:
    _cli(env, ["update", "token"], SECRET_NOUVEAU.encode())


def _cli_update_non_utf8(env: Env) -> None:
    _cli(env, ["update", "forgejo"], SECRET_NOUVEAU.encode() + b"\xff")


def _cli_clip(env: Env) -> None:
    _cli(env, ["clip", "forgejo"])


def _cli_pipe(env: Env) -> None:
    _cli(env, ["pipe", "forgejo", "--", "age", "-e"])


def _cli_pipe_ambigu(env: Env) -> None:
    _cli(env, ["pipe", "token", "--", "age"])


def _cli_ssh_add(env: Env) -> None:
    ajouter_cle_ssh(env.config)
    _cli(env, ["ssh-add", "deploy"])


def _cli_ssh_add_refus(env: Env) -> None:
    ajouter_cle_ssh(env.config, attributs={})
    _cli(env, ["ssh-add", "deploy"])


def _cli_update_cle(env: Env) -> None:
    # Rotation : l'ancienne clé (OpenSSH) est remplacée par la nouvelle (PEM)
    ajouter_cle_ssh(env.config, CLE_OPENSSH)
    _cli(env, ["update", "deploy"], CLE_PEM.encode() + b"\n")


def _cli_add_attach_key(env: Env) -> None:
    # Clé jointe (ancienne clé) et sa phrase lue sur stdin
    cle = _prive(env.dossier / "id_ed25519", CLE_OPENSSH.encode() + b"\n")
    argv = ["add", "Scripts/cle", "--user", "fred", "--attach-key", str(cle)]
    _cli(env, argv, SECRET_NOUVEAU.encode())


def _cli_init(env: Env) -> None:
    config = _create_config(env)
    ecrire_toml(env.dossier, env.monkeypatch, config)
    env.stdin(b"", terminal=True)
    env.monkeypatch.setattr(getpass, "getpass", lambda _="": MOT_DE_PASSE_INIT)
    env.codes.append(main(["init"]))
    # Deuxième appel : base existante
    env.codes.append(main(["init"]))


SCENARIOS: dict[str, tuple[Callable[[Env], None], bool]] = {
    "get_secret": (_get_ok, False),
    "get_secret_mauvais_mdp": (_get_mauvais_mdp, True),
    "get_secret_ambigu": (_get_ambigu, True),
    "add": (_add_ok, False),
    "add_dossier_absent": (_add_dossier_absent, True),
    "add_mauvais_mdp": (_add_mauvais_mdp, True),
    "update_secret": (_update_ok, False),
    "update_secret_ambigu": (_update_ambigu, True),
    "update_secret_mauvais_mdp": (_update_mauvais_mdp, True),
    "create": (_create_ok, False),
    "create_existant": (_create_existant, True),
    "create_mdp_non_utf8": (_create_mdp_non_utf8, True),
    "clip": (_clip_ok, False),
    "clip_wl_copy_echoue": (_clip_wl_copy_echoue, True),
    "clip_wl_copy_absent": (_clip_wl_copy_absent, True),
    "clip_effacement_impossible": (_clip_effacement_impossible, True),
    "clip_attente_interrompue": (_clip_attente_interrompue, True),
    "pipe_secret": (_pipe_ok, False),
    "pipe_secret_introuvable": (_pipe_introuvable, False),
    "pipe_secret_permission_refusee": (_pipe_permission_refusee, True),
    "pipe_secret_ambigu": (_pipe_ambigu, True),
    "ssh_add": (_ssh_add_ok, False),
    "ssh_add_piece_jointe": (_ssh_add_piece_jointe, False),
    "ssh_add_refus": (_ssh_add_refus, True),
    "cli_add": (_cli_add, False),
    "cli_update": (_cli_update, False),
    "cli_update_ambigu": (_cli_update_ambigu, False),
    "cli_update_non_utf8": (_cli_update_non_utf8, False),
    "cli_clip": (_cli_clip, False),
    "cli_pipe": (_cli_pipe, False),
    "cli_pipe_ambigu": (_cli_pipe_ambigu, False),
    "cli_ssh_add": (_cli_ssh_add, False),
    "cli_ssh_add_refus": (_cli_ssh_add_refus, False),
    "cli_update_cle": (_cli_update_cle, False),
    "cli_add_attach_key": (_cli_add_attach_key, False),
    "cli_init": (_cli_init, False),
}

# Codes de retour attendus de `main` par scénario CLI : un court-circuit avant la
# lecture du secret ne doit pas laisser le scénario vert (F27)
CODES: dict[str, tuple[int, ...]] = {
    "cli_add": (0,),
    "cli_update": (0,),
    "cli_update_ambigu": (1,),
    "cli_update_non_utf8": (2,),
    "cli_clip": (0,),
    "cli_pipe": (0,),
    "cli_pipe_ambigu": (1,),
    "cli_ssh_add": (0,),
    "cli_ssh_add_refus": (1,),
    "cli_update_cle": (0,),
    "cli_add_attach_key": (0,),
    "cli_init": (0, 1),
}


def _chaine(erreur: BaseException) -> list[BaseException]:
    """L'exception et toute sa chaîne `__cause__` / `__context__`."""
    vues: list[BaseException] = []
    a_voir: list[BaseException | None] = [erreur]
    while a_voir:
        courante = a_voir.pop()
        if courante is not None and all(courante is not v for v in vues):
            vues.append(courante)
            a_voir += [courante.__cause__, courante.__context__]
    return vues


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_aucune_fuite_du_secret(
    scenario: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fonction, doit_lever = SCENARIOS[scenario]
    env = Env(
        tmp_path, creer_base(tmp_path), JournalEspion(), EspionSpawn(), monkeypatch
    )
    levees: list[BaseException] = []

    try:
        fonction(env)
    except BaseException as erreur:  # noqa: BLE001 - on inspecte aussi KeyboardInterrupt
        levees.append(erreur)

    assert bool(levees) is doit_lever
    assert tuple(env.codes) == CODES.get(scenario, ())
    sortie = capsys.readouterr()
    textes = [sortie.out, sortie.err, *env.journal.messages]
    textes += [repr(objet) for objet in env.objets]
    for argv, options in env.spawn.appels:
        # `input` est le canal voulu du secret ; tout le reste doit en être vide
        textes += argv
        textes += [repr(v) for k, v in options.items() if k != "input"]
    for premiere in levees:
        for maillon in _chaine(premiere):
            textes += [str(maillon), repr(maillon), repr(maillon.args)]
    for texte in textes:
        for sentinelle in SENTINELLES:
            assert sentinelle not in texte, f"{sentinelle!r} fuit dans {texte!r}"
