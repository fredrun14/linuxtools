"""Doubles de test du runtime de chaîne : un systemd simulé, sans processus réel."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field

from linuxtools.chain.runtime import SYSTEMCTL, Ctx

DEFAULT_PROPS = {
    "Type": "oneshot",
    "RemainAfterExit": "no",
    "Result": "success",
    "ActiveState": "inactive",
}

# Littéraux recopiés de systemd 262 (Fedora) : jamais importés du runtime, pour
# qu'une faute de frappe dans le runtime ne passe pas par construction.
JOURNALCTL_PATH = "/usr/bin/journalctl"
STARTING_ID = "7d4958e842da4a758f6c1cdc7b36dcc5"
SKIPPED_ID = "0e4284a0caca4bfc81c0bb6786972673"
JOB_DONE_ID = "39f53479d3a045ac8e11786248231fbf"
INVOCATION = "0b94d912e92c4744bf86741cb24c605d"
OTHER_INVOCATION = "5a3c0f1e2d4b4c6e8f9a0b1c2d3e4f50"
# Sortie réelle de ``journalctl --user -n 0 --show-cursor`` (entête exclu).
CURSOR = (
    "s=8cb925a3d8ca45ff8c67dd342ddc8e72;i=166ba5a;"
    "b=1f90812b7c1549fd90b29ed507153cfc;m=13276cb20b;t=66273ce90d798;"
    "x=6a62574ccc93582b"
)
CURSOR_OUTPUT = f"-- cursor: {CURSOR}\n"
# Champs communs de toute ligne ``-o json`` réelle (valeurs d'exemple).
_COMMON = {
    "__SEQNUM_ID": "8cb925a3d8ca45ff8c67dd342ddc8e72",
    "_BOOT_ID": "1f90812b7c1549fd90b29ed507153cfc",
    "__CURSOR": CURSOR,
    "__REALTIME_TIMESTAMP": "1797017139853924",
    "__MONOTONIC_TIMESTAMP": "19043543",
    "__SEQNUM": "23455565",
}


def journal_line(
    message_id: str, invocation: str, *, user: bool = False, **fields: str
) -> str:
    """Ligne JSON du journal, dans la forme réelle ``-o json --output-fields``."""
    key = "USER_INVOCATION_ID" if user else "INVOCATION_ID"
    entry = {**_COMMON, "MESSAGE_ID": message_id, **fields}
    if invocation:
        entry[key] = invocation
    return json.dumps(entry)


def skipped_lines(
    invocation: str = INVOCATION, *, user: bool = False
) -> tuple[str, ...]:
    """Journal réel d'un saut par ``ExecCondition=`` (1 à 254)."""
    return (
        journal_line(STARTING_ID, invocation, user=user),
        journal_line(SKIPPED_ID, invocation, user=user, UNIT_RESULT="exec-condition"),
        journal_line(JOB_DONE_ID, invocation, user=user, JOB_RESULT="done"),
    )


def finished_lines(
    invocation: str = INVOCATION, *, user: bool = False
) -> tuple[str, ...]:
    """Journal réel d'un succès franc (condition à 0)."""
    return (
        journal_line(STARTING_ID, invocation, user=user),
        journal_line(JOB_DONE_ID, invocation, user=user, JOB_RESULT="done"),
    )


@dataclass
class StartEffect:
    """Effet d'un ``systemctl start`` : code de retour, propriétés et journal.

    ``journal`` : lignes JSON écrites par le gestionnaire ; ``delay`` : nombre
    de lectures du journal qui ne les voient pas encore (écriture différée).
    """

    returncode: int = 0
    props: dict[str, str] = field(default_factory=dict)
    stdout: str = ""
    stderr: str = ""
    journal: tuple[str, ...] = ()
    delay: int = 0


class FakeSystemd:
    """Simule ``systemctl [--user] show|start`` et enregistre chaque argv."""

    def __init__(self) -> None:
        self.units: dict[str, dict[str, str]] = {}
        self.effects: dict[str, StartEffect] = {}
        self.calls: list[tuple[str, ...]] = []
        self.raw_show: dict[tuple[str, str], str] = {}
        self.cursor_result: tuple[int, str] = (0, CURSOR_OUTPUT)
        self.journal_returncode = 0
        self.journal_raw: str | None = None  # sortie imposée (JSON invalide...)
        self.sleeps: list[float] = []
        self._visible: list[str] = []
        self._delay = 0

    def add(
        self, unit: str, effect: StartEffect | None = None, **props: str
    ) -> FakeSystemd:
        """Déclare une unité (propriétés par défaut surchargées) et son effet."""
        self.units[unit] = {**DEFAULT_PROPS, **props}
        self.effects[unit] = effect or StartEffect()
        return self

    def journalctl_calls(self) -> list[tuple[str, ...]]:
        """Appels de ``journalctl``, dans l'ordre."""
        return [c for c in self.calls if c[0] == JOURNALCTL_PATH]

    def sleep(self, seconds: float) -> None:
        """Remplace ``time.sleep`` : enregistre la durée, ne dort pas."""
        self.sleeps.append(seconds)

    def _journalctl(self, call: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
        """Répond à ``journalctl`` : curseur, puis lignes JSON déjà écrites."""
        if "--show-cursor" in call:
            code, out = self.cursor_result
            return subprocess.CompletedProcess(call, code, out, "")
        if self._delay > 0:
            self._delay -= 1
            out = ""
        else:
            out = self.journal_raw or "".join(f"{line}\n" for line in self._visible)
        return subprocess.CompletedProcess(call, self.journal_returncode, out, "")

    def started(self) -> list[str]:
        """Unités démarrées, dans l'ordre."""
        return [c[-1] for c in self.calls if "start" in c]

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Répond à un argv ``systemctl``."""
        call = tuple(argv)
        self.calls.append(call)
        if call[0] == JOURNALCTL_PATH:
            return self._journalctl(call)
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
        self._visible = list(effect.journal)
        self._delay = effect.delay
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

    fake = systemd or FakeSystemd()
    return Ctx(
        run=fake,
        environ=environ or {},
        hostname=hostname,
        urlopen=no_http,
        sleep=fake.sleep,
        uid=1051,
    )
