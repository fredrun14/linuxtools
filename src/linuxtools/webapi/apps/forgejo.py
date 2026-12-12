"""Client de l'API Forgejo (forge git self-hosted, compat Gitea)."""

from collections.abc import Iterator
from logging import Logger
from pathlib import Path
from typing import Any, Self, cast

import requests

from linuxtools.credentials import CredentialManager
from linuxtools.webapi.core.auth import AuthStrategy, TokenAuth
from linuxtools.webapi.core.client import BaseApiClient
from linuxtools.webapi.core.exceptions import ApiError, NotFoundError
from linuxtools.webapi.core.pagination import iter_list_pages

_TAGS_FORME_INATTENDUE = "Réponse inattendue de Forgejo (tags)"


class _AnonymousAuth(AuthStrategy):
    """Stratégie sans authentification : aucun en-tête n'est envoyé."""

    def headers(self) -> dict[str, str]:
        """Retourne un dictionnaire vide (lecture anonyme).

        Returns:
            Un dictionnaire d'en-têtes vide.
        """
        return {}


class ForgejoClient(BaseApiClient):
    """Client de l'API Forgejo (forge git self-hosted, compat Gitea).

    Authentification par token Gitea (``Authorization: token ...``). Les
    secrets et l'URL sont résolus via linuxtools
    (env -> .env -> KeePassXC).
    """

    _SERVICE = "forgejo"
    # Taille de page demandée aux endpoints paginés.
    _PAGE_SIZE = 50

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        logger: Logger | None = None,
    ) -> None:
        """Initialise le client Forgejo.

        Args:
            base_url: URL racine de l'instance Forgejo.
            token: Jeton d'API Gitea/Forgejo.
            logger: Logger optionnel.
        """
        # Forgejo/Gitea attend le schéma "token" en minuscule.
        auth = TokenAuth(token, scheme="token")
        super().__init__(base_url, auth, logger=logger)

    @classmethod
    def from_credentials(
        cls,
        manager: CredentialManager,
        base_url: str | None = None,
        *,
        logger: Logger | None = None,
    ) -> "ForgejoClient":
        """Construit le client en résolvant token et URL via linuxtools.

        Args:
            manager: Gestionnaire de credentials linuxtools.
            base_url: URL explicite (prioritaire) ; sinon FORGEJO_URL.
            logger: Logger optionnel.

        Returns:
            Une instance de ForgejoClient prête à l'emploi.

        Raises:
            CredentialNotFoundError: Si FORGEJO_TOKEN ou FORGEJO_URL est
                absent.
        """
        token = manager.require("FORGEJO_TOKEN")
        url = base_url or manager.require("FORGEJO_URL")
        return cls(url, token, logger=logger)

    @classmethod
    def anonymous(
        cls,
        base_url: str,
        *,
        session: requests.Session | None = None,
        timeout: float = 10.0,
        max_retries: int = 1,
        logger: Logger | None = None,
    ) -> Self:
        """Construit un client sans jeton, pour la lecture publique.

        Les endpoints qui exigent des droits (``get_user``, ``iter_repos``...)
        répondent 401 et lèvent `AuthError`, comme avec un jeton à portée
        réduite. Les défauts conviennent à une lecture ponctuelle bornée :
        10 s par requête, une seule tentative.

        ``ForgejoClient.__init__`` (qui exige un jeton) est volontairement
        contourné : seul `BaseApiClient.__init__` est appelé. Une sous-classe
        qui étend ``__init__`` devra surcharger `anonymous`.

        Sans `session` injectée, la session créée ignore l'environnement
        (``trust_env = False``) : ni ``~/.netrc`` / ``$NETRC``, qui
        injecteraient un en-tête ``Authorization``, ni variables proxy
        (``HTTP(S)_PROXY``) ni bundle CA ambiant (``REQUESTS_CA_BUNDLE``).
        Derrière un proxy ou une CA privée, injecter sa propre session.

        Args:
            base_url: URL racine de l'instance Forgejo (constante de l'appelant).
            session: Session requests injectable (tests) ; utilisée telle
                quelle, ``trust_env`` n'est pas modifié.
            timeout: Délai maximal par requête, en secondes.
            max_retries: Nombre de tentatives (1 : aucune relance).
            logger: Logger optionnel.

        Returns:
            Un `ForgejoClient` sans en-tête `Authorization`.

        Raises:
            ValueError: Si `base_url` est vide (levée par `BaseApiClient`).
        """
        if session is None:
            session = requests.Session()
            session.trust_env = False
        client = cls.__new__(cls)
        # Contournement voulu de ForgejoClient.__init__ : il exige un jeton.
        BaseApiClient.__init__(
            client,
            base_url,
            _AnonymousAuth(),
            session=session,
            timeout=timeout,
            max_retries=max_retries,
            logger=logger,
        )
        return client

    def _iter_list(self, path: str) -> Iterator[dict[str, Any]]:
        """Itère sur un endpoint paginé renvoyant un tableau JSON nu.

        Args:
            path: Chemin de la ressource.

        Yields:
            Chaque élément, pagination suivie automatiquement.
        """

        def _page(page: int, limit: int) -> list[dict[str, Any]]:
            return cast(
                "list[dict[str, Any]]",
                self.get(path, params={"page": page, "limit": limit}),
            )

        return iter_list_pages(_page, limit=self._PAGE_SIZE)

    def get_version(self) -> dict[str, Any]:
        """Retourne la version du serveur (endpoint public)."""
        return cast("dict[str, Any]", self.get("/api/v1/version"))

    def get_user(self) -> dict[str, Any]:
        """Retourne l'utilisateur courant (propriétaire du token)."""
        return cast("dict[str, Any]", self.get("/api/v1/user"))

    def get_latest_release(
        self,
        owner: str,
        repo: str,
    ) -> dict[str, Any] | None:
        """Retourne la dernière release d'un dépôt, ou son dernier tag.

        Le dernier tag Git est renvoyé si aucune release n'est publiée.

        Args:
            owner: Propriétaire du dépôt.
            repo: Nom du dépôt.

        Returns:
            Le JSON de la release (clé "tag_name" notamment). Si le
            dépôt n'a aucune release publiée (404 Forgejo), retombe sur
            son tag le plus récemment créé et retourne un dict minimal
            {"tag_name": <nom_du_tag>}. None si le dépôt n'a ni release
            ni tag.
        """
        try:
            release = self.get(f"/api/v1/repos/{owner}/{repo}/releases/latest")
        except NotFoundError:
            tag_name = self._latest_tag_name(owner, repo)
            if tag_name is None:
                return None
            return {"tag_name": tag_name}
        return cast("dict[str, Any]", release)

    def get_latest_tag(self, owner: str, repo: str) -> str | None:
        """Retourne le nom du tag le plus récemment créé, ou None.

        Le tri (le plus récent en premier) est celui de l'API Forgejo. Le
        format de version n'est pas validé ici.

        Args:
            owner: Propriétaire du dépôt.
            repo: Nom du dépôt.

        Returns:
            Le nom du tag (ex. "v1.2.3"), ou None si le dépôt n'a aucun tag.

        Raises:
            NotFoundError: Si le dépôt est introuvable (404).
            ApiError: Si la réponse n'a pas la forme attendue.
        """
        tags = self.get(f"/api/v1/repos/{owner}/{repo}/tags", params={"limit": 1})
        # Message constant : aucune donnée de la réponse ne doit fuir.
        if not isinstance(tags, list):
            raise ApiError(_TAGS_FORME_INATTENDUE)
        if not tags:
            return None
        first = tags[0]
        if not isinstance(first, dict) or not isinstance(first.get("name"), str):
            raise ApiError(_TAGS_FORME_INATTENDUE)
        return cast("str", first["name"])

    def _latest_tag_name(self, owner: str, repo: str) -> str | None:
        """Retourne le nom du tag le plus récemment créé, ou None.

        Args:
            owner: Propriétaire du dépôt.
            repo: Nom du dépôt.

        Returns:
            Le nom du tag (ex. "v1.2.3"), ou None si le dépôt n'a
            aucun tag ou est introuvable. Le tri (le plus récent en
            premier) est celui de l'API Forgejo elle-même.
        """
        try:
            return self.get_latest_tag(owner, repo)
        except NotFoundError:
            return None

    def iter_repos(self) -> Iterator[dict[str, Any]]:
        """Itère sur les dépôts de l'utilisateur courant."""
        return self._iter_list("/api/v1/user/repos")

    def get_repos(self) -> list[dict[str, Any]]:
        """Retourne la liste complète des dépôts de l'utilisateur."""
        return list(self.iter_repos())

    def iter_issues(self, owner: str, repo: str) -> Iterator[dict[str, Any]]:
        """Itère sur les issues d'un dépôt.

        Args:
            owner: Propriétaire du dépôt.
            repo: Nom du dépôt.

        Yields:
            Chaque issue du dépôt.
        """
        return self._iter_list(f"/api/v1/repos/{owner}/{repo}/issues")

    def get_issues(self, owner: str, repo: str) -> list[dict[str, Any]]:
        """Retourne la liste complète des issues d'un dépôt.

        Args:
            owner: Propriétaire du dépôt.
            repo: Nom du dépôt.

        Returns:
            La liste des issues.
        """
        return list(self.iter_issues(owner, repo))

    def export_repos(self, destination: Path) -> Path:
        """Exporte les métadonnées des dépôts en JSON.

        Args:
            destination: Fichier JSON de sortie.

        Returns:
            Le chemin du fichier écrit.
        """
        return self.export_json(self.get_repos(), destination)
