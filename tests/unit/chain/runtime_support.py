"""Doubles de test du runtime de chaîne : un systemd simulé, sans processus réel."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field

from linuxtools.chain.runtime import SYSTEMCTL, Ctx

DEFAULT_PROPS = {
    "Type": "oneshot",
    "RemainAfterExit": "no",
    "ExecMainStatus": "0",
    "ExecMainExitTimestampMonotonic": "100",
    "Result": "success",
    "ActiveState": "inactive",
}


@dataclass
class StartEffect:
    """Effet d'un ``systemctl start`` : code de retour et propriétés modifiées."""

    returncode: int = 0
    props: dict[str, str] = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""


class FakeSystemd:
    """Simule ``systemctl [--user] show|start`` et enregistre chaque argv."""

    def __init__(self) -> None:
        self.units: dict[str, dict[str, str]] = {}
        self.effects: dict[str, StartEffect] = {}
        self.calls: list[tuple[str, ...]] = []
        self.raw_show: dict[tuple[str, str], str] = {}

    def add(
        self, unit: str, effect: StartEffect | None = None, **props: str
    ) -> FakeSystemd:
        """Déclare une unité (propriétés par défaut surchargées) et son effet."""
        self.units[unit] = {**DEFAULT_PROPS, **props}
        self.effects[unit] = effect or StartEffect(
            props={"ExecMainExitTimestampMonotonic": "200"}
        )
        return self

    def started(self) -> list[str]:
        """Unités démarrées, dans l'ordre."""
        return [c[-1] for c in self.calls if "start" in c]

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Répond à un argv ``systemctl``."""
        call = tuple(argv)
        self.calls.append(call)
        words = [a for a in call[1:] if a != "--user"]
        verb, unit = words[0], call[-1]
        if call[0] != SYSTEMCTL or unit not in self.units:
            return subprocess.CompletedProcess(call, 1, "", "")
        if verb == "show":
            prop = words[2]
            value = self.raw_show.get((unit, prop), self.units[unit].get(prop, ""))
            return subprocess.CompletedProcess(call, 0, value + "\n", "")
        effect = self.effects[unit]
        self.units[unit].update(effect.props)
        return subprocess.CompletedProcess(
            call, effect.returncode, effect.stdout, effect.stderr
        )


def make_ctx(
    systemd: FakeSystemd | None = None,
    environ: dict[str, str] | None = None,
    hostname: str = "hote-test",
) -> Ctx:
    """Contexte de test : runner simulé, environnement et HTTP factices."""

    def no_http(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("aucune requête HTTP attendue")

    return Ctx(
        run=systemd or FakeSystemd(),
        environ=environ or {},
        hostname=hostname,
        urlopen=no_http,
    )
