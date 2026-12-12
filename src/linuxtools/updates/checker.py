"""Vérification de mise à jour disponible via les releases Forgejo.

Fonction réutilisable par toute application CLI du homelab : compare sa
version installée à la dernière release publiée sur son dépôt Forgejo.
Ne déclenche jamais de mise à jour — informe seulement (même principe
que linuxtools.deploy.check_target_version).

`check_and_notify_update` compare au dernier **tag** (lecture anonyme
possible), journalise et notifie le bureau, sans jamais lever.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from http import HTTPStatus
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING

from linuxtools.notification.models import Notification, Urgency
from linuxtools.updates.version_compare import is_newer
from linuxtools.webapi.core.exceptions import ApiError

if TYPE_CHECKING:
    from linuxtools.logging.base import Logger
    from linuxtools.notification.base import Notifier
    from linuxtools.webapi.apps.forgejo import ForgejoClient

# Nom de distribution (PEP 508) : validé avant tout usage dans une sortie.
_PACKAGE_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")
# Tag accepté : chiffres ASCII uniquement (`[0-9]` et `fullmatch`, pas `\d`
# ni `^...$`, pour exclure les chiffres Unicode et le `\n` final).
_TAG_RE = re.compile(r"v?[0-9]{1,4}(?:\.[0-9]{1,4}){2}")

# Gabarits de notification par issue : (titre, message, urgence, icône).
# Une nouvelle issue = une nouvelle ligne, sans toucher à `_notifier`.
_GABARITS: dict[str, tuple[str, str, Urgency, str]] = {
    "nouvelle": (
        "{package} : nouvelle version",
        "Version {tag} disponible (installée : {courante}).",
        Urgency.NORMAL,
        "software-update-available",
    ),
    "a_jour": (
        "{package} à jour",
        "Version {courante} : aucune version plus récente.",
        Urgency.LOW,
        "",
    ),
    "impossible": (
        "{package} : vérification impossible",
        "Forgejo injoignable, aucun tag ou réponse inattendue (voir le journal).",
        Urgency.NORMAL,
        "dialog-warning",
    ),
}


@dataclass(frozen=True)
class UpdateCheckResult:
    """Résultat d'une vérification de mise à jour.

    Attributes:
        package: Nom du paquet vérifié (distribution installée).
        current_version: Version actuellement installée.
        latest_version: Dernière version publiée sur Forgejo, ou None
            si non déterminable (réseau, pas de release, format).
        update_available: True si une version plus récente existe.
            Toujours False si checked est False.
        checked: True si la comparaison a pu être menée à son terme.
        detail: Message explicatif (raison si checked=False, résumé
            lisible sinon) — jamais vide, toujours affichable tel quel.
    """

    package: str
    current_version: str
    latest_version: str | None
    update_available: bool
    checked: bool
    detail: str


def check_for_update(
    package: str,
    owner: str,
    repo: str,
    client: ForgejoClient,
    logger: Logger | None = None,
) -> UpdateCheckResult:
    """Compare la version installée à la dernière release Forgejo.

    Ne lève jamais d'exception pour un cas attendu (réseau injoignable,
    aucune release, format de version non reconnu, paquet non
    installé) — le résultat porte toujours l'information, la fonction
    ne fait jamais planter l'appelant.

    Args:
        package: Nom de distribution du paquet appelant (celui utilisé
            à l'installation, ex. "backup-py-manager" — pas
            nécessairement le nom du module importable).
        owner: Propriétaire du dépôt sur Forgejo.
        repo: Nom du dépôt sur Forgejo.
        client: Client Forgejo authentifié ou anonyme (construit par
            l'appelant, ex. via ForgejoClient.from_credentials(...) ou
            ForgejoClient.anonymous(...)).
        logger: Logger optionnel (linuxtools.logging.base.Logger) pour
            tracer les cas dégradés en warning.

    Returns:
        UpdateCheckResult toujours renseigné.
    """
    try:
        current_version = version(package)
    except PackageNotFoundError:
        return UpdateCheckResult(
            package=package,
            current_version="0.0.0+unknown",
            latest_version=None,
            update_available=False,
            checked=False,
            detail=f"paquet {package!r} non installé localement",
        )

    try:
        release = client.get_latest_release(owner, repo)
    except ApiError as exc:
        message = f"Forgejo {owner}/{repo} injoignable : {exc}"
        if logger:
            logger.log_warning(message)
        return UpdateCheckResult(
            package=package,
            current_version=current_version,
            latest_version=None,
            update_available=False,
            checked=False,
            detail=message,
        )

    if release is None:
        detail = f"aucune release publiée sur {owner}/{repo}"
        if logger:
            logger.log_warning(detail)
        return UpdateCheckResult(
            package=package,
            current_version=current_version,
            latest_version=None,
            update_available=False,
            checked=False,
            detail=detail,
        )

    latest_version = release.get("tag_name", "")

    comparison = is_newer(latest_version, current_version)
    if comparison is None:
        detail = (
            f"format de version non reconnu : "
            f"installé={current_version!r} "
            f"forgejo={latest_version!r}"
        )
        if logger:
            logger.log_warning(detail)
        return UpdateCheckResult(
            package=package,
            current_version=current_version,
            latest_version=latest_version,
            update_available=False,
            checked=False,
            detail=detail,
        )

    detail = (
        f"{package} {current_version} -> {latest_version} disponible"
        if comparison
        else f"{package} {current_version} déjà à jour"
    )
    if logger:
        logger.log_info(detail)
    return UpdateCheckResult(
        package=package,
        current_version=current_version,
        latest_version=latest_version,
        update_available=comparison,
        checked=True,
        detail=detail,
    )


def check_and_notify_update(  # noqa: PLR0913 — API publique, tous les paramètres nommés
    package: str,
    owner: str,
    repo: str,
    *,
    client: ForgejoClient,
    notifier: Notifier,
    logger: Logger,
) -> UpdateCheckResult:
    """Vérifie la version, journalise et notifie, sans jamais lever.

    Compare la version installée de `package` au dernier **tag** de
    `owner/repo` (lecture anonyme possible : `ForgejoClient.anonymous`).
    Trois issues, portées par `UpdateCheckResult` : nouvelle version
    (`checked` et `update_available`), déjà à jour (`checked`), vérification
    impossible (`not checked`). Une ligne de journal et une notification
    par appel. La durée est celle du client et du notifier injectés.

    Args:
        package: Nom de distribution installé (PEP 508).
        owner: Propriétaire du dépôt Forgejo.
        repo: Nom du dépôt Forgejo.
        client: Client Forgejo (anonyme ou non).
        notifier: Canal de notification (ex. `DesktopNotifier`).
        logger: Logger linuxtools.

    Returns:
        Le résultat, toujours renseigné.

    Raises:
        ValueError: Si `package` n'est pas un nom de distribution valide
            (erreur de programmation, jamais une donnée externe).
    """
    if _PACKAGE_RE.fullmatch(package) is None:
        raise ValueError("nom de paquet invalide")
    result = _resolve(package, owner, repo, client)
    _journaliser(result, logger)
    _notifier(result, notifier, logger)
    return result


def _impossible(
    package: str, current: str, latest: str | None, detail: str
) -> UpdateCheckResult:
    """Construit le résultat « vérification impossible »."""
    return UpdateCheckResult(
        package=package,
        current_version=current,
        latest_version=latest,
        update_available=False,
        checked=False,
        detail=detail,
    )


def _cause(exc: ApiError) -> str:
    """Traduit une `ApiError` en cause à texte fixe.

    Args:
        exc: Erreur levée par le client (son message n'est jamais repris).

    Returns:
        Le texte fixe de la cause : réseau, réponse inattendue (forme ou
        JSON invalide), accès refusé, dépôt introuvable ou autre statut.
    """
    status = exc.status_code
    if status is None:
        # Contrat de `_request` : échec réseau = ApiError sans status_code,
        # chaînée (`__cause__`) à la RequestException d'origine.
        if exc.__cause__ is not None:
            return "Forgejo injoignable (réseau)"
        return "réponse inattendue de Forgejo"
    if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        return f"accès refusé (HTTP {status})"
    if status == HTTPStatus.NOT_FOUND:
        return f"dépôt introuvable (HTTP {status})"
    if status < HTTPStatus.BAD_REQUEST:
        return "réponse inattendue de Forgejo"
    return f"Forgejo injoignable (HTTP {status})"


def _read_tag(client: ForgejoClient, owner: str, repo: str) -> tuple[str | None, str]:
    """Lit le dernier tag sans jamais lever.

    Args:
        client: Client Forgejo.
        owner: Propriétaire du dépôt Forgejo.
        repo: Nom du dépôt Forgejo.

    Returns:
        Le couple (tag, cause) ; `cause` est un texte fixe, utile seulement
        quand le tag est None (jamais de message d'exception ni de donnée
        brute).
    """
    try:
        return client.get_latest_tag(owner, repo), "aucun tag publié"
    except ApiError as exc:
        return None, _cause(exc)
    except Exception as exc:  # noqa: BLE001 — frontière : ne jamais lever
        return None, f"erreur inattendue ({type(exc).__name__})"


def _resolve(
    package: str, owner: str, repo: str, client: ForgejoClient
) -> UpdateCheckResult:
    """Classe la situation de version (ne lève jamais).

    Args:
        package: Nom de distribution validé.
        owner: Propriétaire du dépôt Forgejo.
        repo: Nom du dépôt Forgejo.
        client: Client Forgejo.

    Returns:
        Le résultat ; `detail` est toujours un texte fixe, sans donnée
        brute de la réponse ni message d'exception.
    """
    try:
        # `version` peut rendre None si les métadonnées sont corrompues.
        installee: str | None = version(package)
    except PackageNotFoundError:
        return _impossible(package, "0.0.0+unknown", None, "paquet non installé")
    except KeyError:
        # Python >= 3.14 : dist-info sans champ Version -> KeyError('Version').
        installee = None

    current = installee or "0.0.0+unknown"
    tag, cause = _read_tag(client, owner, repo)
    if tag is None:
        return _impossible(package, current, None, cause)
    if _TAG_RE.fullmatch(tag) is None:
        return _impossible(package, current, None, "version distante non reconnue")

    newer = is_newer(tag, installee) if installee else None
    if newer is None:
        return _impossible(package, current, tag, "version installée non reconnue")

    detail = (
        f"{package} {current} -> {tag} disponible"
        if newer
        else f"{package} {current} déjà à jour"
    )
    return UpdateCheckResult(
        package=package,
        current_version=current,
        latest_version=tag,
        update_available=newer,
        checked=True,
        detail=detail,
    )


def _issue(result: UpdateCheckResult) -> str:
    """Rend la clé de gabarit de l'issue.

    Args:
        result: Résultat de la vérification.

    Returns:
        "nouvelle", "a_jour" ou "impossible".
    """
    if not result.checked:
        return "impossible"
    return "nouvelle" if result.update_available else "a_jour"


def _journaliser(result: UpdateCheckResult, logger: Logger) -> None:
    """Écrit une ligne : info si `checked`, warning sinon.

    `detail` est toujours un texte fixe (jamais de message d'exception
    ni de champ brut de la réponse).

    Args:
        result: Résultat de la vérification.
        logger: Logger linuxtools.
    """
    if result.checked:
        logger.log_info(result.detail)
    else:
        logger.log_warning(result.detail)


def _notifier(result: UpdateCheckResult, notifier: Notifier, logger: Logger) -> None:
    """Envoie la notification de l'issue, en best-effort.

    Args:
        result: Résultat de la vérification.
        notifier: Canal de notification.
        logger: Logger linuxtools (avertissement si l'envoi échoue, quelle
            que soit l'exception du notifier).
    """
    titre, message, urgence, icone = _GABARITS[_issue(result)]
    valeurs = {
        "package": result.package,
        "tag": result.latest_version,
        "courante": result.current_version,
    }
    try:
        notifier.send(
            Notification(
                title=titre.format(**valeurs),
                message=message.format(**valeurs),
                urgency=urgence,
                icon=icone,
            )
        )
    except Exception as exc:  # noqa: BLE001 — frontière best-effort : ne jamais lever
        # Texte fixe : jamais le message de l'exception (peut être sensible).
        logger.log_warning(f"notification non envoyée ({type(exc).__name__})")


def format_update_notice(result: UpdateCheckResult) -> str | None:
    """Formate un message d'invite à la mise à jour, prêt à afficher.

    Args:
        result: Résultat d'un appel à check_for_update.

    Returns:
        Message à afficher (ex. sur stdout au démarrage d'une CLI) si
        une mise à jour est disponible, None sinon (y compris si
        checked est False — pas de bruit sur un échec de vérification).
    """
    if not result.checked or not result.update_available:
        return None

    return (
        f"Une nouvelle version de {result.package} est disponible : "
        f"{result.current_version} -> {result.latest_version}"
    )
