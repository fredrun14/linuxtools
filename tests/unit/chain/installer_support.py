"""Cible simulée pour les tests de ``ChainInstaller`` : un ScriptedExecutor préréglé."""

from __future__ import annotations

from collections.abc import Sequence

from linuxtools.chain.spec import (
    Chain,
    ChainStep,
    DesktopChannel,
    GotifyChannel,
)
from linuxtools.commands.base import CommandResult
from linuxtools.logging.base import Logger
from tests.unit.scripted_executor import Call, ScriptedExecutor

SHOW_STEP = "LoadState,Type,RemainAfterExit,TriggeredBy"
# Ligne réelle de ``systemctl show -p ExecCondition`` (systemd 262, Fedora).
EXEC_CONDITION = (
    "ExecCondition={ path=/usr/bin/verify ; argv[]=/usr/bin/verify ; "
    "ignore_errors=no ; start_time=[n/a] ; stop_time=[n/a] ; pid=0 ; "
    "code=(null) ; status=0/0 }\n"
)
SHOW_UNIT = "FragmentPath,Description"
ADMIN = "/etc/systemd/system"
RUNTIME_DIR = "/usr/local/libexec/linuxtools-chain"


class NullLogger(Logger):
    """Logger muet qui garde les messages (les tests y cherchent les fuites)."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def log_info(self, message: str) -> None:
        self.lines.append(message)

    def log_warning(self, message: str) -> None:
        self.lines.append(message)

    def log_error(self, message: str) -> None:
        self.lines.append(message)

    def log_success(self, message: str) -> None:
        self.lines.append(message)


def make_chain(
    *,
    scope: str = "system",
    channel: GotifyChannel | DesktopChannel | None = None,
    steps: Sequence[ChainStep] | None = None,
    notify_success: bool = False,
) -> Chain:
    """Chaîne de test : deux étapes, la première porte ``nothing_to_do = true``."""
    return Chain(
        name="sauvegarde",
        scope=scope,
        on_calendar="*-*-* 03:00:00",
        persistent=True,
        policy="continue",
        channel=channel
        or (
            DesktopChannel()
            if scope == "user"
            else GotifyChannel(
                url="http://192.168.50.10:8080",
                token_env="GOTIFY_TOKEN",
                environment_file="/etc/linuxtools/chain.env",
            )
        ),
        steps=tuple(
            steps
            or (
                ChainStep("backup-verify.service", nothing_to_do=True),
                ChainStep("backup-apply.service"),
            )
        ),
        notify_success=notify_success,
    )


def step_props(
    *,
    load: str = "loaded",
    kind: str = "oneshot",
    remain: str = "no",
    triggered_by: str = "",
) -> str:
    """Sortie de ``systemctl show -p …`` pour une étape (format Clé=Valeur)."""
    return (
        f"LoadState={load}\nType={kind}\nRemainAfterExit={remain}\n"
        f"TriggeredBy={triggered_by}\n"
    )


def unit_props(fragment: str = "", description: str = "x") -> str:
    """Sortie de ``systemctl show -p FragmentPath,Description``."""
    return f"FragmentPath={fragment}\nDescription={description}\n"


def make_target(
    chain: Chain,
    *,
    root: bool = True,
    steps: dict[str, str] | None = None,
    conditions: dict[str, str] | None = None,
    condition_rc: dict[str, int] | None = None,
    timers: dict[str, str] | None = None,
) -> ScriptedExecutor:
    """Cible saine : tout répond « ok », aucune unité de chaîne n'existe.

    Args:
        chain: Chaîne installée.
        root: Réponse de ``id -u``.
        steps: Sortie ``show`` par unité d'étape (défaut : étape saine).
        conditions: Sortie de ``show -p ExecCondition`` par unité marquée
            ``nothing_to_do`` (défaut : une condition qui n'ignore pas les
            erreurs).
        condition_rc: Code de retour de cette sonde par unité (défaut : 0).
        timers: ``FragmentPath`` par timer individuel.
    """
    user = ["--user"] if chain.scope == "user" else []
    sysctl = ("systemctl", *user)
    executor = ScriptedExecutor()
    executor.on("id", "-u", stdout="0\n" if root else "1000\n")
    executor.on("systemd-analyze", "calendar")
    executor.on("test", "-f")
    executor.on("test", "-e", rc=1)
    for step in chain.steps:
        out = (steps or {}).get(step.unit, step_props())
        executor.on(*sysctl, "show", "-p", SHOW_STEP, "--", step.unit, stdout=out)
    for step in chain.steps:
        if step.nothing_to_do:
            executor.on(
                *sysctl,
                "show",
                "-p",
                "ExecCondition",
                "--",
                step.unit,
                stdout=(conditions or {}).get(step.unit, EXEC_CONDITION),
                rc=(condition_rc or {}).get(step.unit, 0),
            )
    for name in (f"{chain.name}-chain.timer", f"{chain.name}-chain.service"):
        executor.on(*sysctl, "show", "-p", SHOW_UNIT, "--", name, stdout=unit_props())
    executor.on(
        *sysctl,
        "show",
        "-p",
        SHOW_UNIT,
        "--",
        f"{chain.name}-chain-run.service",
        stdout=unit_props(),
    )
    for timer, fragment in (timers or {}).items():
        executor.on(
            *sysctl,
            "show",
            "-p",
            "FragmentPath",
            "--",
            timer,
            stdout=f"FragmentPath={fragment}\n",
        )
    for verb in ("mkdir", "install", "rm"):
        executor.on(verb)
    executor.on(*sysctl, "daemon-reload")
    executor.on(*sysctl, "enable")
    executor.on(*sysctl, "disable")
    executor.on("loginctl", "show-user", stdout="yes\n")
    executor.on("id", "-un", stdout="fred\n")
    return executor


def mutating(executor: ScriptedExecutor) -> list[Call]:
    """Appels qui ne sont pas des sondes (``probe=False``)."""
    return [c for c in executor.calls if not c.probe]


def result(stdout: str = "", rc: int = 0) -> CommandResult:
    """CommandResult minimal."""
    return CommandResult((), rc, stdout, "", rc == 0, 0.0)
