"""``Ctx`` factice de ``gpgkeys`` : ni gpg ni keepassxc-cli ne sont lancés."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from linuxtools.gpgkeys import runtime


@dataclass(frozen=True)
class Call:
    """Lancement relevé par le faux ``run``."""

    argv: list[str]
    data: bytes | None
    env: dict[str, str]
    pass_fds: tuple[int, ...]


Reply = tuple[int, bytes]


@dataclass
class FakeSystem:
    """Faux accès système : relève les lancements et répond par ``reply``."""

    reply: Callable[[Call], Reply] = lambda _call: (0, b"")
    calls: list[Call] = field(default_factory=list)
    said: list[str] = field(default_factory=list)

    def run(
        self,
        argv: Sequence[str],
        data: bytes | None,
        env: Mapping[str, str],
        pass_fds: tuple[int, ...],
    ) -> subprocess.CompletedProcess[bytes]:
        call = Call(list(argv), data, dict(env), pass_fds)
        self.calls.append(call)
        code, stdout = self.reply(call)
        return subprocess.CompletedProcess(list(argv), code, stdout, b"DETAIL-STDERR")

    def ctx(self, root: Path) -> runtime.Ctx:
        return runtime.Ctx(
            run=self.run,
            ask=lambda _prompt: "",
            ask_secret=lambda _prompt: "",
            say=self.said.append,
            root=root,
            environ={"LANG": "C"},
        )


@pytest.fixture
def system() -> FakeSystem:
    return FakeSystem()
