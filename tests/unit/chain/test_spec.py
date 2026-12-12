"""Tests de la spécification de chaîne : schéma TOML fermé et rendu (T3, [SEC])."""

from __future__ import annotations

import json
import shlex
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from linuxtools.chain import runtime
from linuxtools.chain.spec import (
    MARKER,
    Chain,
    ChainStep,
    DesktopChannel,
    GotifyChannel,
    load_chain,
)

RUNTIME = "/usr/local/libexec/linuxtools-chain/sauvegarde.py"

GOTIFY_TOML = """name = "sauvegarde"
scope = "user"
on_calendar = "*-*-* 03:00:00"
policy = "continue"

[notify]
channel = "gotify"
url = "http://192.168.50.10:8080"
token_env = "GOTIFY_TOKEN"
environment_file = "/etc/linuxtools/chain.env"

[[step]]
unit = "backup-verify.service"
nothing_to_do = true

[[step]]
unit = "backup-apply.service"
"""

DESKTOP_TOML = """name = "sauvegarde"
scope = "user"
on_calendar = "daily"
policy = "stop"
persistent = false

[notify]
channel = "desktop"

[[step]]
unit = "backup-apply.service"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "chaine.toml"
    path.write_text(text, encoding="utf-8")
    return path


def load_text(tmp_path: Path, text: str) -> Chain:
    return load_chain(write(tmp_path, text))


def gotify_chain(scope: str = "user") -> Chain:
    return Chain(
        name="sauvegarde",
        scope=scope,
        on_calendar="daily",
        persistent=True,
        policy="stop",
        channel=GotifyChannel(
            url="http://192.168.50.10:8080",
            token_env="GOTIFY_TOKEN",
            environment_file="/etc/linuxtools/chain.env",
        ),
        steps=(ChainStep("a.service", nothing_to_do=True), ChainStep("b.service")),
    )


def desktop_chain(scope: str = "user") -> Chain:
    return Chain(
        name="sauvegarde",
        scope=scope,
        on_calendar="daily",
        persistent=True,
        policy="continue",
        channel=DesktopChannel(),
        steps=(ChainStep("a.service"),),
    )


def exec_start(content: str) -> list[str]:
    line = next(x for x in content.splitlines() if x.startswith("ExecStart="))
    return shlex.split(line.removeprefix("ExecStart="))


# --- load_chain : lecture ---------------------------------------------------


def test_load_chain_refuse_cle_inconnue(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="extra"):
        load_text(tmp_path, "extra = 1\n" + GOTIFY_TOML)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('channel = "gotify"', 'channel = "gotify"\nextra = 1'),
        ("nothing_to_do = true", "nothing_to_do = true\nextra = 1"),
        ('channel = "desktop"', 'channel = "desktop"\nurl = "http://h"'),
    ],
)
def test_load_chain_refuse_cle_inconnue_dans_une_sous_table(
    tmp_path: Path, old: str, new: str
) -> None:
    base = DESKTOP_TOML if "desktop" in old else GOTIFY_TOML
    with pytest.raises(ValueError, match=r"extra|url"):
        load_text(tmp_path, base.replace(old, new))


def test_load_chain_lit_chaine_complete(tmp_path: Path) -> None:
    chain = load_text(tmp_path, GOTIFY_TOML)

    assert chain == Chain(
        name="sauvegarde",
        scope="user",
        on_calendar="*-*-* 03:00:00",
        persistent=True,
        policy="continue",
        channel=GotifyChannel(
            url="http://192.168.50.10:8080",
            token_env="GOTIFY_TOKEN",
            environment_file="/etc/linuxtools/chain.env",
        ),
        steps=(
            ChainStep("backup-verify.service", nothing_to_do=True),
            ChainStep("backup-apply.service"),
        ),
    )


def test_load_chain_lit_canal_bureau_et_persistent_explicite(tmp_path: Path) -> None:
    chain = load_text(tmp_path, DESKTOP_TOML)

    assert chain.channel == DesktopChannel()
    assert chain.persistent is False


@pytest.mark.parametrize(
    "line",
    [
        'name = "sauvegarde"\n',
        'scope = "user"\n',
        'on_calendar = "daily"\n',
        'policy = "stop"\n',
        '[notify]\nchannel = "desktop"\n',
        '[[step]]\nunit = "backup-apply.service"\n',
        'channel = "desktop"\n',
        'unit = "backup-apply.service"\n',
    ],
)
def test_load_chain_refuse_cle_obligatoire_absente(tmp_path: Path, line: str) -> None:
    text = DESKTOP_TOML.replace(line, "")

    with pytest.raises(ValueError, match="obligatoire"):
        load_text(tmp_path, text)


def test_load_chain_refuse_cle_obligatoire_absente_du_canal_gotify(
    tmp_path: Path,
) -> None:
    text = GOTIFY_TOML.replace('token_env = "GOTIFY_TOKEN"\n', "")

    with pytest.raises(ValueError, match="token_env"):
        load_text(tmp_path, text)


@pytest.mark.parametrize(
    ("old", "new", "cle"),
    [
        ('name = "sauvegarde"', "name = 1", "name"),
        ('scope = "user"', "scope = 1", "scope"),
        ('on_calendar = "daily"', "on_calendar = 3", "on_calendar"),
        ('policy = "stop"', "policy = true", "policy"),
        ("persistent = false", 'persistent = "non"', "persistent"),
        ('channel = "desktop"', "channel = 1", "channel"),
        ('channel = "desktop"', "channel = [1]", "channel"),
        ('unit = "backup-apply.service"', "unit = 3", "unit"),
    ],
)
def test_load_chain_refuse_type_faux(
    tmp_path: Path, old: str, new: str, cle: str
) -> None:
    with pytest.raises(ValueError, match=cle):
        load_text(tmp_path, DESKTOP_TOML.replace(old, new))


@pytest.mark.parametrize(
    ("cle", "valeur"),
    [("url", "3"), ("token_env", "3"), ("environment_file", "3")],
)
def test_load_chain_refuse_type_faux_du_canal_gotify(
    tmp_path: Path, cle: str, valeur: str
) -> None:
    ligne = next(x for x in GOTIFY_TOML.splitlines() if x.startswith(cle))

    with pytest.raises(ValueError, match=cle):
        load_text(tmp_path, GOTIFY_TOML.replace(ligne, f"{cle} = {valeur}"))


def test_load_chain_refuse_table_ou_liste_mal_formee(tmp_path: Path) -> None:
    sans_notify = DESKTOP_TOML.replace('[notify]\nchannel = "desktop"\n', "")
    notify_scalaire = 'notify = "x"\n' + sans_notify
    with pytest.raises(ValueError, match="notify"):
        load_text(tmp_path, notify_scalaire)
    step_scalaire = DESKTOP_TOML.replace(
        '[[step]]\nunit = "backup-apply.service"\n', ""
    ).replace('name = "sauvegarde"', 'name = "sauvegarde"\nstep = "x"')
    with pytest.raises(ValueError, match="step"):
        load_text(tmp_path, step_scalaire)
    step_vide = DESKTOP_TOML.replace(
        '[[step]]\nunit = "backup-apply.service"\n', ""
    ).replace('name = "sauvegarde"', 'name = "sauvegarde"\nstep = []')
    with pytest.raises(ValueError, match="step"):
        load_text(tmp_path, step_vide)
    step_non_table = DESKTOP_TOML.replace(
        '[[step]]\nunit = "backup-apply.service"\n', ""
    ).replace('name = "sauvegarde"', 'name = "sauvegarde"\nstep = [1]')
    with pytest.raises(ValueError, match="step"):
        load_text(tmp_path, step_non_table)


def test_load_chain_refuse_toml_invalide_avec_le_fichier(tmp_path: Path) -> None:
    path = write(tmp_path, "name = = 1\n")

    with pytest.raises(ValueError, match=r"chaine\.toml") as exc:
        load_chain(path)

    assert exc.value.__cause__ is not None


# --- load_chain : valeurs [SEC] ---------------------------------------------


@pytest.mark.parametrize(
    "unit",
    [
        "a%b.service",
        "a$b.service",
        "a\\b.service",
        "a@b.service",
        "a b.service",
        "a\nb.service",
        "a;b.service",
        "a.timer",
        "../x.service",
        "-Hx.service",
        "",
    ],
)
def test_load_chain_refuse_unite_avec_caractere_dangereux(
    tmp_path: Path, unit: str
) -> None:
    texte = DESKTOP_TOML.replace(
        'unit = "backup-apply.service"', f"unit = {json.dumps(unit)}"
    )

    with pytest.raises(ValueError, match="unit"):
        load_text(tmp_path, texte)


@pytest.mark.parametrize("valeur", ["1", "0", '"true"', "1.5", "[true]"])
def test_load_chain_refuse_nothing_to_do_non_booleen(
    tmp_path: Path, valeur: str
) -> None:
    texte = GOTIFY_TOML.replace("nothing_to_do = true", f"nothing_to_do = {valeur}")

    with pytest.raises(ValueError, match="nothing_to_do"):
        load_text(tmp_path, texte)


@pytest.mark.parametrize(("valeur", "attendu"), [("true", True), ("false", False)])
def test_load_chain_accepte_nothing_to_do_booleen(
    tmp_path: Path, valeur: str, attendu: bool
) -> None:
    texte = GOTIFY_TOML.replace("nothing_to_do = true", f"nothing_to_do = {valeur}")

    assert load_text(tmp_path, texte).steps[0].nothing_to_do is attendu


def test_load_chain_nothing_to_do_est_faux_par_defaut(tmp_path: Path) -> None:
    chain = load_text(tmp_path, GOTIFY_TOML)

    assert [s.nothing_to_do for s in chain.steps] == [True, False]


@pytest.mark.parametrize("valeur", ["3", "true"])
def test_load_chain_refuse_nothing_exit_comme_cle_inconnue(
    tmp_path: Path, valeur: str
) -> None:
    """Aucune rétrocompatibilité : clé inconnue, sans message de migration."""
    texte = GOTIFY_TOML.replace("nothing_to_do = true", f"nothing_exit = {valeur}")

    with pytest.raises(ValueError, match="clé inconnue 'nothing_exit'") as exc:
        load_text(tmp_path, texte)

    assert "nothing_to_do" not in str(exc.value)


def test_load_chain_refuse_policy_inconnue(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="policy"):
        load_text(tmp_path, GOTIFY_TOML.replace('"continue"', '"ignore"'))


def test_load_chain_refuse_doublon_d_etape(tmp_path: Path) -> None:
    texte = GOTIFY_TOML.replace("backup-apply.service", "backup-verify.service")

    with pytest.raises(ValueError, match=r"backup-verify\.service"):
        load_text(tmp_path, texte)


@pytest.mark.parametrize(
    "unit", ["sauvegarde-chain.service", "sauvegarde-chain-run.service"]
)
def test_chain_refuse_etape_nommee_comme_une_unite_de_la_chaine(unit: str) -> None:
    with pytest.raises(ValueError, match=rf"step : .*{unit}.*unité de la chaîne"):
        Chain(
            "sauvegarde", "user", "daily", True, "stop", DesktopChannel(),
            (ChainStep("a.service"), ChainStep(unit)),
        )  # fmt: skip


def test_chain_accepte_etape_d_une_autre_chaine() -> None:
    chain = Chain(
        "sauvegarde", "user", "daily", True, "stop", DesktopChannel(),
        (ChainStep("autre-chain-run.service"),),
    )  # fmt: skip

    assert chain.steps[0].unit == "autre-chain-run.service"


def test_load_chain_refuse_desktop_en_scope_systeme(tmp_path: Path) -> None:
    texte = DESKTOP_TOML.replace('scope = "user"', 'scope = "system"')

    with pytest.raises(ValueError, match="desktop"):
        load_text(tmp_path, texte)


def test_load_chain_refuse_canal_inconnu(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="channel"):
        load_text(tmp_path, DESKTOP_TOML.replace('"desktop"', '"mail"'))


@pytest.mark.parametrize(
    ("ancien", "nouveau", "cle"),
    [
        ('name = "sauvegarde"', 'name = "Sauv"', "name"),
        ('name = "sauvegarde"', 'name = "-sauv"', "name"),
        ('name = "sauvegarde"', 'name = "a b"', "name"),
        ('name = "sauvegarde"', 'name = "a%b"', "name"),
        ('name = "sauvegarde"', 'name = "a\\nb"', "name"),
        ('name = "sauvegarde"', 'name = ""', "name"),
        ('name = "sauvegarde"', f'name = "{"a" * 42}"', "name"),
        ('scope = "user"', 'scope = "root"', "scope"),
        ('on_calendar = "daily"', 'on_calendar = "daily%"', "on_calendar"),
        ('on_calendar = "daily"', 'on_calendar = "a\\nExecStart=x"', "on_calendar"),
        ('on_calendar = "daily"', 'on_calendar = ""', "on_calendar"),
    ],
)
def test_load_chain_refuse_valeur_hors_motif(
    tmp_path: Path, ancien: str, nouveau: str, cle: str
) -> None:
    with pytest.raises(ValueError, match=cle):
        load_text(tmp_path, DESKTOP_TOML.replace(ancien, nouveau))


@pytest.mark.parametrize(
    ("ancien", "nouveau", "cle"),
    [
        ('"http://192.168.50.10:8080"', '"ftp://h"', "url"),
        ('"http://192.168.50.10:8080"', '"http://a b"', "url"),
        ('"http://192.168.50.10:8080"', '"http://h/%41"', "url"),
        ('"http://192.168.50.10:8080"', '"http://h\\n"', "url"),
        ('"GOTIFY_TOKEN"', '"gotify_token"', "token_env"),
        ('"GOTIFY_TOKEN"', '"A B"', "token_env"),
        ('"GOTIFY_TOKEN"', '"1ABC"', "token_env"),
        ('"/etc/linuxtools/chain.env"', '"chain.env"', "environment_file"),
        ('"/etc/linuxtools/chain.env"', '"/etc/a b"', "environment_file"),
        ('"/etc/linuxtools/chain.env"', '"/etc/$X"', "environment_file"),
        ('"/etc/linuxtools/chain.env"', '"/etc/a%b"', "environment_file"),
    ],
)
def test_load_chain_refuse_canal_gotify_hors_motif(
    tmp_path: Path, ancien: str, nouveau: str, cle: str
) -> None:
    with pytest.raises(ValueError, match=cle):
        load_text(tmp_path, GOTIFY_TOML.replace(ancien, nouveau))


@pytest.mark.parametrize("valeur", [1, 0, "true", None])
def test_chain_step_refuse_nothing_to_do_non_booleen_construit_a_la_main(
    valeur: object,
) -> None:
    with pytest.raises(ValueError, match="nothing_to_do"):
        ChainStep("a.service", valeur)  # type: ignore[arg-type]


def test_chain_step_nothing_to_do_est_faux_par_defaut() -> None:
    assert ChainStep("a.service").nothing_to_do is False


def test_load_chain_notify_success_vrai(tmp_path: Path) -> None:
    texte = GOTIFY_TOML.replace(
        'policy = "continue"', 'policy = "continue"\nnotify_success = true'
    )

    assert load_text(tmp_path, texte).notify_success is True


def test_load_chain_notify_success_absent_vaut_faux(tmp_path: Path) -> None:
    assert load_text(tmp_path, GOTIFY_TOML).notify_success is False


@pytest.mark.parametrize("valeur", ['"oui"', "1"])
def test_load_chain_notify_success_non_booleen_refuse(
    tmp_path: Path, valeur: str
) -> None:
    texte = GOTIFY_TOML.replace(
        'policy = "continue"', f'policy = "continue"\nnotify_success = {valeur}'
    )

    with pytest.raises(ValueError, match="notify_success"):
        load_text(tmp_path, texte)


@pytest.mark.parametrize("valeur", [1, 0, "true", None])
def test_chain_refuse_notify_success_non_booleen_construit_a_la_main(
    valeur: object,
) -> None:
    with pytest.raises(ValueError, match="notify_success"):
        Chain(
            "a",
            "user",
            "daily",
            True,
            "stop",
            DesktopChannel(),
            (ChainStep("a.service"),),
            valeur,  # type: ignore[arg-type]
        )


def test_chain_refuse_etapes_vides_construites_a_la_main() -> None:
    with pytest.raises(ValueError, match="step"):
        Chain("a", "user", "daily", True, "stop", DesktopChannel(), ())


# --- units ------------------------------------------------------------------


def test_units_rend_un_seul_timer() -> None:
    units = gotify_chain().units(RUNTIME)

    assert sorted(units) == [
        "sauvegarde-chain-run.service",
        "sauvegarde-chain.service",
        "sauvegarde-chain.timer",
    ]
    assert [n for n in units if n.endswith(".timer")] == ["sauvegarde-chain.timer"]
    timer = units["sauvegarde-chain.timer"]
    assert "OnCalendar=daily" in timer
    assert "Persistent=true" in timer
    assert "Unit=sauvegarde-chain.service" in timer
    assert all(
        "[Timer]" not in v for n, v in units.items() if n != "sauvegarde-chain.timer"
    )


def test_units_rend_la_marque_nothing_dans_l_argv_du_run() -> None:
    units = gotify_chain().units(RUNTIME)

    argv = exec_start(units["sauvegarde-chain-run.service"])

    assert argv[argv.index("--step") :][:4] == [
        "--step",
        "a.service=nothing",
        "--step",
        "b.service",
    ]


def test_units_persistent_faux_n_ecrit_pas_persistent() -> None:
    chain = desktop_chain()
    chain = Chain(**{**chain.__dict__, "persistent": False})

    assert "Persistent" not in chain.units(RUNTIME)["sauvegarde-chain.timer"]


def test_units_run_contient_notify_success_si_vrai() -> None:
    chain = Chain(**{**desktop_chain().__dict__, "notify_success": True})

    argv = exec_start(chain.units(RUNTIME)["sauvegarde-chain-run.service"])

    assert argv[-1] == "--notify-success"
    assert argv.count("--notify-success") == 1


def test_units_trigger_sans_notify_success() -> None:
    chain = Chain(**{**desktop_chain().__dict__, "notify_success": True})

    argv = exec_start(chain.units(RUNTIME)["sauvegarde-chain.service"])

    assert "--notify-success" not in argv


def test_units_sans_notify_success_rendu_inchange() -> None:
    units = desktop_chain().units(RUNTIME)

    assert exec_start(units["sauvegarde-chain-run.service"]) == [
        "/usr/bin/python3",
        "-I",
        RUNTIME,
        "run",
        "sauvegarde",
        "--policy",
        "continue",
        "--step",
        "a.service",
        "--desktop",
        "--user",
    ]


@pytest.mark.parametrize("modele", [desktop_chain, gotify_chain])
def test_units_notify_success_ne_change_que_l_option_de_l_execstart(
    modele: Callable[[], Chain],
) -> None:
    sans = modele().units(RUNTIME)
    avec = replace(modele(), notify_success=True).units(RUNTIME)

    assert avec.keys() == sans.keys()
    for name, content in sans.items():
        if name == "sauvegarde-chain-run.service":
            assert avec[name].replace(" --notify-success", "") == content
            assert avec[name] != content
        else:
            assert avec[name] == content


@pytest.mark.parametrize("scope", ["system", "user"])
def test_units_durcissement_selon_le_scope(scope: str) -> None:
    units = gotify_chain(scope).units(RUNTIME)

    for name in ("sauvegarde-chain.service", "sauvegarde-chain-run.service"):
        content = units[name]
        assert "Type=oneshot" in content
        # F04 : durcissement limité au scope système (PrivateUsers implicite
        # en scope user, effet sur systemctl/busctl --user non évalué)
        assert ("NoNewPrivileges=true" in content) is (scope == "system")
        assert ("PrivateTmp=true" in content) is (scope == "system")
        assert ("ProtectSystem=strict" in content) is (scope == "system")
        assert ("ProtectHome=true" in content) is (scope == "system")


def test_units_contiennent_le_marqueur_linuxtools_chain() -> None:
    units = gotify_chain().units(RUNTIME)

    assert MARKER == "linuxtools.chain"
    for content in units.values():
        description = next(
            x for x in content.splitlines() if x.startswith("Description=")
        )
        assert MARKER in description


def test_units_ne_contiennent_pas_le_jeton(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinelle = "SENTINELLE-JETON-0123456789"
    monkeypatch.setenv("GOTIFY_TOKEN", sentinelle)

    units = gotify_chain().units(RUNTIME)

    for content in units.values():
        assert sentinelle not in content
        assert "X-Gotify-Key" not in content
        assert "Environment=" not in content.replace("EnvironmentFile=", "")


def test_units_gotify_charge_le_fichier_d_environnement_run_et_trigger() -> None:
    units = gotify_chain().units(RUNTIME)

    for name in ("sauvegarde-chain.service", "sauvegarde-chain-run.service"):
        assert "EnvironmentFile=/etc/linuxtools/chain.env" in units[name]
    assert "EnvironmentFile" not in units["sauvegarde-chain.timer"]


def test_units_desktop_sans_fichier_d_environnement() -> None:
    units = desktop_chain().units(RUNTIME)

    assert all("EnvironmentFile" not in content for content in units.values())


@pytest.mark.parametrize(
    "chemin",
    ["relatif.py", "/a b.py", "/a%b.py", "/a$b.py", "/a\nb.py", "", "/a;b"],
)
def test_units_refuse_runtime_path_dangereux(chemin: str) -> None:
    with pytest.raises(ValueError, match="runtime_path"):
        gotify_chain().units(chemin)


# --- contrat d'interface avec le runtime ------------------------------------


@pytest.mark.parametrize(
    "chain",
    [
        gotify_chain("user"),
        gotify_chain("system"),
        desktop_chain("user"),
        replace(gotify_chain("user"), notify_success=True),
        replace(desktop_chain("user"), notify_success=True),
    ],
)
def test_units_execstart_acceptes_par_le_parseur_du_runtime(chain: Chain) -> None:
    units = chain.units(RUNTIME)
    parser = runtime._build_parser()  # contrat d'interface avec le runtime
    user = chain.scope == "user"

    for kind, name in (
        ("run", "sauvegarde-chain-run.service"),
        ("trigger", "sauvegarde-chain.service"),
    ):
        argv = exec_start(units[name])
        assert argv[:3] == ["/usr/bin/python3", "-I", RUNTIME]
        args = parser.parse_args(argv[3:])
        assert args.command == kind
        assert args.name == "sauvegarde"
        assert args.user is user
        if isinstance(chain.channel, GotifyChannel):
            assert args.gotify == chain.channel.url
            assert args.token_env == chain.channel.token_env
            assert args.desktop is False
        else:
            assert args.desktop is True
            assert args.gotify is None
            assert args.token_env is None
        if kind == "run":
            assert args.policy == chain.policy
            assert args.step == [(s.unit, s.nothing_to_do) for s in chain.steps]
            assert args.notify_success is chain.notify_success
