"""Socle des clients d'API web et clients maison (extra ``http``)."""

try:
    # Sonde de la seule dépendance externe de l'extra : un import interne en
    # échec ne doit pas être présenté comme un extra manquant.
    import requests  # noqa: F401 - sonde de présence de l'extra
except ModuleNotFoundError as exc:
    msg = (
        f"Le module « {exc.name} » est absent : "
        "installer avec : pip install 'linuxtools[http]'"
    )
    raise ModuleNotFoundError(msg, name=exc.name) from exc
