"""Certificats X.509 : contrôle, dépôt, enrôlement et renouvellement (extra ``pki``)."""

try:
    # Sonde de la seule dépendance externe de l'extra : un import interne en
    # échec ne doit pas être présenté comme un extra manquant.
    import cryptography  # noqa: F401 - sonde de présence de l'extra
except ModuleNotFoundError as exc:
    msg = (
        f"Le module « {exc.name} » est absent : l'extra « pki » est requis. "
        "Venv : pip install 'linuxtools[pki]' ; commande installée par "
        'uv tool : uv tool install "linuxtools[pki] @ '
        'git+https://git.ricfasohel.fr/fred/linuxtools.git@vX.Y.Z"'
    )
    raise ModuleNotFoundError(msg, name=exc.name) from exc

from linuxtools.pki.certificate import (
    Authority,
    Cause,
    Expected,
    Refusal,
    Usage,
    Verdict,
    check,
    fetch_presented,
)
from linuxtools.pki.client import (
    Outcome,
    PkiConfig,
    Status,
    enroll,
    load_config,
    renew,
)
from linuxtools.pki.deposit import Slot
from linuxtools.pki.exceptions import (
    AuthorityError,
    ConfigError,
    FetchError,
    PkiError,
    SlotBusyError,
    SlotError,
    StepError,
    TokenError,
)
from linuxtools.pki.step import Pair, StepCa, Token

__all__ = [
    "Authority",
    "AuthorityError",
    "Cause",
    "ConfigError",
    "Expected",
    "FetchError",
    "Outcome",
    "Pair",
    "PkiConfig",
    "PkiError",
    "Refusal",
    "Slot",
    "SlotBusyError",
    "SlotError",
    "Status",
    "StepCa",
    "StepError",
    "Token",
    "TokenError",
    "Usage",
    "Verdict",
    "check",
    "enroll",
    "fetch_presented",
    "load_config",
    "renew",
]
