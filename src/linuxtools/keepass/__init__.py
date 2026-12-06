"""Lecture et écriture des bases KeePass KDBX 4 (extra ``keepass``)."""

try:
    import argon2  # noqa: F401 - sonde de présence de l'extra
    import Cryptodome  # noqa: F401 - sonde de présence de l'extra
except ModuleNotFoundError as exc:
    msg = (
        f"Le module « {exc.name} » est absent : "
        "installer avec : pip install 'linuxtools[keepass]'"
    )
    raise ModuleNotFoundError(msg, name=exc.name) from exc

__all__: list[str] = []
