"""Utilitaires de pagination pour les clients d'API.

Fournit trois itérateurs génériques :
- ``iter_offset_limit`` : API paginées par offset/limit (style Spotify :
  champ ``items`` + lien ``next``) ;
- ``iter_pages`` : API paginées par numéro de page (style DRF/Paperless :
  champ ``results`` + lien ``next``) ;
- ``iter_list_pages`` : API paginées par page renvoyant un tableau JSON nu
  (style Gitea/Forgejo : la réponse est directement la liste).
"""

from collections.abc import Callable, Iterator
from typing import Any


def iter_offset_limit(
    fetch_page: Callable[[int, int], dict[str, Any]],
    *,
    limit: int = 50,
    items_key: str = "items",
    next_key: str = "next",
) -> Iterator[dict[str, Any]]:
    """Itère sur tous les éléments d'une API paginée offset/limit.

    Args:
        fetch_page: Fonction (offset, limit) -> page JSON décodée.
        limit: Taille de page demandée.
        items_key: Clé contenant la liste d'éléments dans la page.
        next_key: Clé du lien de page suivante (None = dernière page).

    Yields:
        Chaque élément de chaque page, un à un.

    Raises:
        ValueError: Si limit est inférieur à 1.
    """
    if limit < 1:
        raise ValueError("limit doit être >= 1")
    offset = 0
    while True:
        page = fetch_page(offset, limit)
        items = page.get(items_key, [])
        yield from items
        # Une page vide termine toujours (évite une boucle infinie).
        if not items:
            return
        if next_key in page:
            # L'API expose un lien de page suivante : il fait foi.
            if page[next_key] is None:
                return
        elif len(items) < limit:
            # Repli pour les API sans lien 'next' : page non pleine = fin.
            return
        offset += limit


def iter_pages(
    fetch_page: Callable[[int], dict[str, Any]],
    *,
    results_key: str = "results",
    next_key: str = "next",
) -> Iterator[dict[str, Any]]:
    """Itère sur les éléments d'une API paginée par page (DRF).

    Args:
        fetch_page: Fonction (page) -> page JSON décodée (page >= 1).
        results_key: Clé contenant la liste d'éléments.
        next_key: Clé du lien de page suivante (None = dernière page).

    Yields:
        Chaque élément de chaque page, un à un.
    """
    page = 1
    while True:
        data = fetch_page(page)
        items = data.get(results_key, [])
        yield from items
        # Le lien 'next' (URL absolue DRF) sert de signal de fin ; une
        # page vide termine aussi (garde-fou contre une boucle infinie).
        if data.get(next_key) is None or not items:
            return
        page += 1


def iter_list_pages(
    fetch_page: Callable[[int, int], list[dict[str, Any]]],
    *,
    limit: int = 50,
) -> Iterator[dict[str, Any]]:
    """Itère sur une API paginée renvoyant un tableau JSON nu (Gitea).

    Args:
        fetch_page: Fonction (page, limit) -> liste d'éléments de la page
            (page >= 1).
        limit: Taille de page demandée.

    Yields:
        Chaque élément de chaque page, un à un.

    Raises:
        ValueError: Si limit est inférieur à 1.
    """
    if limit < 1:
        raise ValueError("limit doit être >= 1")
    page = 1
    while True:
        items = fetch_page(page, limit)
        yield from items
        # Page non pleine = dernière (couvre aussi la page vide : 0 < limit).
        if len(items) < limit:
            return
        page += 1
