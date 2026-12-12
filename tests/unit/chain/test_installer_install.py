"""Tests de ``ChainInstaller.install`` (T4, [SEC])."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from linuxtools.chain.installer import ChainInstaller
from linuxtools.chain.spec import MARKER
from linuxtools.deploy.models import DeployTarget
from tests.unit.chain.installer_support import (
    ADMIN,
    EXEC_CONDITION,
    RUNTIME_DIR,
    SHOW_STEP,
    SHOW_UNIT,
    NullLogger,
    make_chain,
    make_target,
    mutating,
    step_props,
    unit_props,
)

# --- Sondes : refus motivés, échec fermé --------------------------------------


@pytest.mark.parametrize(
    ("props", "raison"),
    [
        (step_props(kind="simple"), "oneshot"),
        (step_props(remain="yes"), "RemainAfterExit"),
        (step_props(load="not-found"), "chargée"),
    ],
)
def test_install_refuse_si_etape_non_oneshot_ou_remainafterexit(
    props: str, raison: str
) -> None:
    chain = make_chain()
    executor = make_target(chain, steps={"backup-apply.service": props})
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "backup-apply.service" in outcome.messages[0]
    assert raison in outcome.messages[0]
    assert mutating(executor) == []


@pytest.mark.parametrize(
    "unit",
    [
        "sauvegarde-chain.timer",
        "sauvegarde-chain.service",
        "sauvegarde-chain-run.service",
    ],
)
def test_install_refuse_unite_etrangere_sans_marqueur(unit: str) -> None:
    chain = make_chain()
    executor = make_target(chain)
    executor.on(
        "systemctl",
        "show",
        "-p",
        SHOW_UNIT,
        "--",
        unit,
        stdout=unit_props(f"{ADMIN}/{unit}", "Unité d'un autre outil"),
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert unit in outcome.messages[0]
    assert "marqueur" in outcome.messages[0]
    assert mutating(executor) == []


def test_install_accepte_unite_existante_avec_marqueur() -> None:
    chain = make_chain()
    executor = make_target(chain)
    executor.on(
        "systemctl",
        "show",
        "-p",
        SHOW_UNIT,
        "--",
        "sauvegarde-chain-run.service",
        stdout=unit_props(f"{ADMIN}/sauvegarde-chain-run.service", f"{MARKER} : run"),
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    assert installer.install().success is True


# --- Sonde ExecCondition (étapes nothing_to_do) -------------------------------

CONDITION_IGNOREE = EXEC_CONDITION.replace("ignore_errors=no", "ignore_errors=yes")


@pytest.mark.parametrize(
    ("sortie", "raison"),
    [
        ("", "ExecCondition absent"),
        ("\n", "ExecCondition absent"),
        (CONDITION_IGNOREE, "ignore"),
        (EXEC_CONDITION + CONDITION_IGNOREE, "ignore"),
    ],
)
def test_install_refuse_etape_nothing_to_do_sans_condition_utilisable(
    sortie: str, raison: str
) -> None:
    chain = make_chain()
    executor = make_target(chain, conditions={"backup-verify.service": sortie})
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "backup-verify.service" in outcome.messages[0]
    assert raison in outcome.messages[0]
    assert mutating(executor) == []


def test_install_accepte_etape_nothing_to_do_avec_condition() -> None:
    chain = make_chain()
    executor = make_target(chain)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    assert installer.install().success is True
    assert (
        "systemctl",
        "show",
        "-p",
        "ExecCondition",
        "--",
        "backup-verify.service",
    ) in [c.argv for c in executor.calls if c.probe]


def test_install_sonde_la_condition_en_scope_user() -> None:
    chain = make_chain(scope="user")
    executor = make_target(chain, root=False)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    installer.install()

    assert (
        "systemctl",
        "--user",
        "show",
        "-p",
        "ExecCondition",
        "--",
        "backup-verify.service",
    ) in [c.argv for c in executor.calls]


def test_install_ne_sonde_jamais_la_condition_d_une_etape_non_marquee() -> None:
    chain = make_chain()
    executor = make_target(chain)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    installer.install()

    sondes = [c.argv for c in executor.calls if "ExecCondition" in c.argv]
    assert all("backup-apply.service" not in argv for argv in sondes)
    assert len(sondes) == 1


def test_install_dry_run_sonde_la_condition_sans_ecrire() -> None:
    chain = make_chain()
    executor = make_target(chain, conditions={"backup-verify.service": ""})
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install(dry_run=True)

    assert outcome.success is False
    assert "ExecCondition absent" in outcome.messages[0]
    assert mutating(executor) == []


def test_install_refuse_une_sonde_execcondition_en_echec_sans_le_dire_absent() -> None:
    """F24 : un rc non nul n'est pas un « ExecCondition absent » trompeur."""
    chain = make_chain()
    executor = make_target(
        chain,
        conditions={"backup-verify.service": EXEC_CONDITION},
        condition_rc={"backup-verify.service": 1},
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "sortie de sonde inattendue" in outcome.messages[0]
    assert "absent" not in outcome.messages[0]
    assert mutating(executor) == []


RUNTIME_MARKER = r"^# linuxtools\.chain"


def test_install_refuse_unite_dont_la_description_contient_le_marqueur_ailleurs() -> (
    None
):
    chain = make_chain()
    executor = make_target(chain)
    executor.on(
        "systemctl",
        "show",
        "-p",
        SHOW_UNIT,
        "--",
        "sauvegarde-chain.timer",
        stdout=unit_props(
            f"{ADMIN}/sauvegarde-chain.timer", f"autre unité ({MARKER} cité)"
        ),
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "sauvegarde-chain.timer" in outcome.messages[0]
    assert mutating(executor) == []


def test_install_refuse_runtime_etranger_sans_marqueur() -> None:
    chain = make_chain()
    executor = make_target(chain)
    runtime = f"{RUNTIME_DIR}/sauvegarde.py"
    executor.on("test", "-e", runtime, "-o", "-L", runtime)  # existe
    executor.on("grep", "-q", "--", RUNTIME_MARKER, runtime, rc=1)  # sans marqueur
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert runtime in outcome.messages[0]
    assert mutating(executor) == []


@pytest.mark.parametrize(
    "panne",
    [
        (
            "show_step_vide",
            ("systemctl", "show", "-p", SHOW_STEP, "--", "backup-verify.service"),
        ),
        (
            "show_unite_vide",
            ("systemctl", "show", "-p", SHOW_UNIT, "--", "sauvegarde-chain.timer"),
        ),
        ("uid_illisible", ("id", "-u")),
        ("existence_ambigue", ("test", "-e")),
    ],
    ids=lambda p: p[0],
)
def test_install_echec_ferme_si_sortie_de_sonde_inattendue(
    panne: tuple[str, tuple[str, ...]],
) -> None:
    chain = make_chain()
    executor = make_target(chain)
    executor.on(
        *panne[1],
        stdout="n'importe quoi\n",
        rc=2 if panne[0] == "existence_ambigue" else 0,
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert mutating(executor) == []


def test_install_refuse_expression_calendrier_invalide() -> None:
    chain = make_chain()
    executor = make_target(chain)
    executor.on("systemd-analyze", "calendar", rc=1)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "on_calendar" in outcome.messages[0]


def test_install_refuse_fichier_d_environnement_gotify_absent() -> None:
    chain = make_chain()
    executor = make_target(chain)
    executor.on("test", "-f", rc=1)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "/etc/linuxtools/chain.env" in outcome.messages[0]


# --- Gardes (ValueError) --------------------------------------------------------


def test_install_ssh_scope_user_refuse() -> None:
    chain = make_chain(scope="user")
    executor = make_target(chain, root=False)
    installer = ChainInstaller(
        chain, DeployTarget(host="nas"), NullLogger(), executor=executor
    )

    with pytest.raises(ValueError, match="SSH"):
        installer.install()


def test_install_scope_user_refuse_root() -> None:
    chain = make_chain(scope="user")
    executor = make_target(chain, root=True)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    with pytest.raises(ValueError, match="root"):
        installer.install()


def test_install_scope_systeme_refuse_hors_root() -> None:
    chain = make_chain()
    executor = make_target(chain, root=False)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    with pytest.raises(ValueError, match="root"):
        installer.install()


# --- Application ---------------------------------------------------------------

RUNTIME = f"{RUNTIME_DIR}/sauvegarde.py"
UNITS = (
    "sauvegarde-chain.timer",
    "sauvegarde-chain.service",
    "sauvegarde-chain-run.service",
)


def test_install_ecrit_runtime_unites_et_active_le_timer() -> None:
    chain = make_chain()
    executor = make_target(chain)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is True
    argvs = [c.argv for c in mutating(executor)]
    assert argvs == [
        ("mkdir", "-p", "--", ADMIN),
        ("mkdir", "-p", "--", RUNTIME_DIR),
        ("install", "-m", "644", "-T", "/dev/stdin", RUNTIME),
        *(("install", "-m", "644", "-T", "/dev/stdin", f"{ADMIN}/{u}") for u in UNITS),
        ("systemctl", "daemon-reload"),
        ("systemctl", "enable", "--now", "--", "sauvegarde-chain.timer"),
    ]
    stdins = {c.argv[-1]: c.stdin for c in mutating(executor) if c.argv[0] == "install"}
    assert (stdins[RUNTIME] or "").startswith(f"# {MARKER}")
    assert "def run_chain" in (stdins[RUNTIME] or "")
    expected = chain.units(RUNTIME)
    for unit in UNITS:
        assert stdins[f"{ADMIN}/{unit}"] == expected[unit]
        assert MARKER in (stdins[f"{ADMIN}/{unit}"] or "")


def test_install_ne_modifie_aucune_unite_d_etape() -> None:
    chain = make_chain()
    executor = make_target(chain)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    installer.install()

    for call in mutating(executor):
        assert not any("backup-" in arg for arg in call.argv)


def test_install_ssh_ecrit_par_stdin() -> None:
    chain = make_chain()
    executor = make_target(chain)
    installer = ChainInstaller(
        chain, DeployTarget(host="pve", user="root"), NullLogger(), executor=executor
    )

    outcome = installer.install()

    assert outcome.success is True
    writes = [c for c in mutating(executor) if c.argv[0] == "install"]
    assert len(writes) == 4
    for call in executor.calls:
        # le contenu des unités et du runtime ne transite jamais par argv
        assert not any("ExecStart" in arg or "[Unit]" in arg for arg in call.argv)
        assert not any("def run_chain" in arg for arg in call.argv)
    assert all(call.stdin for call in writes)
    assert all(call.stdin is None for call in executor.calls if call not in writes)


def test_install_timer_individuel_admin_supprime_paquet_desactive() -> None:
    chain = make_chain()
    pkg = "/usr/lib/systemd/system/apply-pkg.timer"
    executor = make_target(
        chain,
        steps={
            "backup-verify.service": step_props(
                triggered_by="backup-verify.timer sauvegarde-chain.timer notes.path"
            ),
            "backup-apply.service": step_props(
                triggered_by="apply-pkg.timer backup-verify.timer"
            ),
        },
        timers={
            "backup-verify.timer": f"{ADMIN}/backup-verify.timer",
            "apply-pkg.timer": pkg,
        },
    )
    logger = NullLogger()
    installer = ChainInstaller(chain, DeployTarget(), logger, executor=executor)

    outcome = installer.install()

    assert outcome.success is True
    argvs = [c.argv for c in mutating(executor)]
    assert (
        argvs.count(("systemctl", "disable", "--now", "--", "backup-verify.timer")) == 1
    )
    assert ("systemctl", "disable", "--now", "--", "apply-pkg.timer") in argvs
    assert ("rm", "-f", "--", f"{ADMIN}/backup-verify.timer") in argvs
    assert not any(a[:1] == ("rm",) and pkg in a for a in argvs)
    assert any("apply-pkg.timer" in m and "paquet" in m for m in outcome.messages)
    assert argvs[-1] == ("systemctl", "enable", "--now", "--", "sauvegarde-chain.timer")
    reload_ = ("systemctl", "daemon-reload")
    rm = ("rm", "-f", "--", f"{ADMIN}/backup-verify.timer")
    disable = ("systemctl", "disable", "--now", "--", "backup-verify.timer")
    first_write = next(i for i, a in enumerate(argvs) if a[:1] == ("install",))
    reloads = [i for i, a in enumerate(argvs) if a == reload_]
    # F03 : écriture -> reload -> timers individuels -> reload (rm) -> enable
    assert len(reloads) == 2
    assert first_write < reloads[0] < argvs.index(disable) < argvs.index(rm)
    assert argvs.index(rm) < reloads[1] < len(argvs) - 1


def test_install_sans_rm_ne_recharge_qu_une_fois() -> None:
    chain = make_chain()
    pkg = "/usr/lib/systemd/system/apply-pkg.timer"
    executor = make_target(
        chain,
        steps={"backup-verify.service": step_props(triggered_by="apply-pkg.timer")},
        timers={"apply-pkg.timer": pkg},
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    assert installer.install().success is True

    argvs = [c.argv for c in mutating(executor)]
    assert argvs.count(("systemctl", "daemon-reload")) == 1
    assert not any(a[:1] == ("rm",) for a in argvs)


def test_install_rejeu_apres_echec_partiel_tolere_un_timer_deja_supprime() -> None:
    """F03 : le fichier du timer a déjà été supprimé par un run interrompu."""
    chain = make_chain()
    stale = f"{ADMIN}/backup-verify.timer"
    executor = make_target(
        chain,
        steps={"backup-verify.service": step_props(triggered_by="backup-verify.timer")},
        timers={"backup-verify.timer": stale},
    )
    executor.on("systemctl", "disable", "--now", "--", "backup-verify.timer", rc=1)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is True
    argvs = [c.argv for c in mutating(executor)]
    assert ("rm", "-f", "--", stale) in argvs
    assert argvs[-1] == ("systemctl", "enable", "--now", "--", "sauvegarde-chain.timer")


def test_install_echec_de_desactivation_d_un_timer_dont_le_fichier_existe_refuse() -> (
    None
):
    """F16 : fichier présent + ``disable`` en échec : pas de rm, refus."""
    chain = make_chain()
    live = f"{ADMIN}/backup-verify.timer"
    executor = make_target(
        chain,
        steps={"backup-verify.service": step_props(triggered_by="backup-verify.timer")},
        timers={"backup-verify.timer": live},
    )
    executor.on("test", "-e", live, "-o", "-L", live)
    executor.on("systemctl", "disable", "--now", "--", "backup-verify.timer", rc=1)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "disable" in outcome.messages[0]
    assert not [c for c in mutating(executor) if c.argv[0] == "rm"]


def test_install_refuse_si_existence_du_fragment_du_timer_indeterminee() -> None:
    chain = make_chain()
    live = f"{ADMIN}/backup-verify.timer"
    executor = make_target(
        chain,
        steps={"backup-verify.service": step_props(triggered_by="backup-verify.timer")},
        timers={"backup-verify.timer": live},
    )
    executor.on("test", "-e", live, "-o", "-L", live, rc=2)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert live in outcome.messages[0]
    assert mutating(executor) == []


def test_install_echec_de_desactivation_d_un_timer_de_paquet_reste_bloquant() -> None:
    chain = make_chain()
    pkg = "/usr/lib/systemd/system/apply-pkg.timer"
    executor = make_target(
        chain,
        steps={"backup-verify.service": step_props(triggered_by="apply-pkg.timer")},
        timers={"apply-pkg.timer": pkg},
    )
    executor.on("systemctl", "disable", "--now", "--", "apply-pkg.timer", rc=1)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "disable" in outcome.messages[0]


@pytest.mark.parametrize(
    "fragment", ["", "/etc/systemd/system/../../usr/x.timer", "relatif.timer"]
)
def test_install_timer_hors_repertoire_admin_n_est_jamais_supprime(
    fragment: str,
) -> None:
    chain = make_chain()
    executor = make_target(
        chain,
        steps={"backup-verify.service": step_props(triggered_by="t.timer")},
        timers={"t.timer": fragment},
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is True
    assert ("systemctl", "disable", "--now", "--", "t.timer") in [
        c.argv for c in mutating(executor)
    ]
    assert not [c for c in mutating(executor) if c.argv[0] == "rm"]


@pytest.mark.parametrize("triggered", ["x@.timer", "a b$.timer"])
def test_install_refuse_timer_individuel_au_nom_inattendu(triggered: str) -> None:
    chain = make_chain()
    executor = make_target(
        chain, steps={"backup-verify.service": step_props(triggered_by=triggered)}
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert mutating(executor) == []


def test_install_echec_ferme_si_fragmentpath_du_timer_illisible() -> None:
    chain = make_chain()
    executor = make_target(
        chain, steps={"backup-verify.service": step_props(triggered_by="t.timer")}
    )
    executor.on(
        "systemctl", "show", "-p", "FragmentPath", "--", "t.timer", stdout="?\n"
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    assert installer.install().success is False
    assert mutating(executor) == []


@pytest.mark.parametrize(
    "verbe",
    [
        ("mkdir",),
        ("install",),
        ("systemctl", "daemon-reload"),
        ("systemctl", "enable"),
        ("rm",),
    ],
)
def test_install_echec_d_une_commande_modifiante_arrete_la_phase(
    verbe: tuple[str, ...],
) -> None:
    chain = make_chain()
    executor = make_target(
        chain,
        steps={"backup-verify.service": step_props(triggered_by="t.timer")},
        timers={"t.timer": f"{ADMIN}/t.timer"},
    )
    executor.on(*verbe, rc=1)
    logger = NullLogger()
    installer = ChainInstaller(chain, DeployTarget(), logger, executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert verbe[-1] in outcome.messages[0] or verbe[0] in outcome.messages[0]
    # un échec arrête la suite : jamais d'activation après un échec
    assert ("systemctl", "enable", "--now", "--", "sauvegarde-chain.timer") not in [
        c.argv for c in mutating(executor)
    ] or verbe == ("systemctl", "enable")


def test_install_echec_d_ecriture_ne_divulgue_pas_le_contenu() -> None:
    chain = make_chain()
    executor = make_target(chain)
    executor.on("install", rc=1)
    logger = NullLogger()
    installer = ChainInstaller(chain, DeployTarget(), logger, executor=executor)

    outcome = installer.install()

    texte = " ".join((*outcome.messages, *logger.lines))
    assert outcome.success is False
    assert "ExecStart" not in texte
    assert "[Unit]" not in texte


def test_install_scope_user_ecrit_sous_xdg_avec_systemctl_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    chain = make_chain(scope="user")
    executor = make_target(chain, root=False)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    unit_dir = f"{tmp_path}/config/systemd/user"
    runtime = f"{tmp_path}/data/linuxtools-chain/sauvegarde.py"
    assert outcome.success is True
    assert "Linger actif pour fred." in outcome.messages
    argvs = [c.argv for c in mutating(executor)]
    assert ("install", "-m", "644", "-T", "/dev/stdin", runtime) in argvs
    assert (
        "install",
        "-m",
        "644",
        "-T",
        "/dev/stdin",
        f"{unit_dir}/sauvegarde-chain.timer",
    ) in argvs
    assert argvs[-1] == (
        "systemctl",
        "--user",
        "enable",
        "--now",
        "--",
        "sauvegarde-chain.timer",
    )


@pytest.mark.parametrize("variable", ["XDG_CONFIG_HOME", "XDG_DATA_HOME"])
def test_install_refuse_chemin_hors_motif(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, variable: str
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv(variable, str(tmp_path / "a b$"))
    chain = make_chain(scope="user")
    executor = make_target(chain, root=False)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "chemin" in outcome.messages[0]
    assert mutating(executor) == []


def test_install_refuse_calendrier_qui_ressemble_a_une_option() -> None:
    chain = replace(make_chain(), on_calendar="--help")
    executor = make_target(chain)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert not [c for c in executor.calls if c.argv[0] == "systemd-analyze"]


def test_install_dry_run_n_ecrit_rien(capsys: pytest.CaptureFixture[str]) -> None:
    chain = make_chain()
    pkg_timers = {"t.timer": f"{ADMIN}/t.timer"}
    executor = make_target(
        chain,
        steps={"backup-verify.service": step_props(triggered_by="t.timer")},
        timers=pkg_timers,
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install(dry_run=True)

    out = capsys.readouterr().out
    assert outcome.success is True
    assert mutating(executor) == []
    assert executor.calls  # les sondes ont bien été jouées
    assert f"[DRY-RUN] Écriture dans {ADMIN}/sauvegarde-chain.timer" in out
    assert f"[DRY-RUN] Écriture dans {RUNTIME}" in out
    assert f"[DRY-RUN] Suppression de {ADMIN}/t.timer" in out
    assert (
        "[DRY-RUN] Commande : systemctl enable --now -- sauvegarde-chain.timer" in out
    )


def test_install_dry_run_montre_notify_success_sans_ecrire(
    capsys: pytest.CaptureFixture[str],
) -> None:
    chain = make_chain(notify_success=True)
    executor = make_target(chain)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install(dry_run=True)

    out = capsys.readouterr().out
    run_unit = next(
        bloc
        for bloc in out.split("[DRY-RUN]")
        if "sauvegarde-chain-run.service" in bloc
    )
    assert outcome.success is True
    assert mutating(executor) == []
    assert "--notify-success" in run_unit


def test_install_echec_ferme_si_lecture_du_runtime_impossible() -> None:
    chain = make_chain()
    executor = make_target(chain)
    runtime = f"{RUNTIME_DIR}/sauvegarde.py"
    executor.on("test", "-e", runtime, "-o", "-L", runtime)
    executor.on("grep", "-q", "--", RUNTIME_MARKER, runtime, rc=2)
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is False
    assert "lecture" in outcome.messages[0]
    assert mutating(executor) == []


def test_install_signale_un_declencheur_d_etape_non_timer_ignore() -> None:
    chain = make_chain()
    executor = make_target(
        chain,
        steps={
            "backup-verify.service": step_props(
                triggered_by="notes.path ecoute.socket"
            ),
        },
    )
    installer = ChainInstaller(chain, DeployTarget(), NullLogger(), executor=executor)

    outcome = installer.install()

    assert outcome.success is True
    assert [m for m in outcome.messages if "backup-verify.service" in m] == [
        (
            "backup-verify.service : déclencheur notes.path non pris en charge, "
            "conservé tel quel (pas un timer)"
        ),
        (
            "backup-verify.service : déclencheur ecoute.socket non pris en charge, "
            "conservé tel quel (pas un timer)"
        ),
    ]
    argvs = [c.argv for c in mutating(executor)]
    assert not any("notes.path" in a or "ecoute.socket" in a for v in argvs for a in v)
