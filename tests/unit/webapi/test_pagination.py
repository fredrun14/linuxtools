"""Tests de l'itérateur de pagination offset/limit."""

from typing import Any

import pytest

from linuxtools.webapi.core.pagination import (
    iter_list_pages,
    iter_offset_limit,
    iter_pages,
)


def test_iter_offset_limit_parcourt_toutes_les_pages() -> None:
    """L'itérateur enchaîne les pages jusqu'à la dernière."""
    pages: dict[int, dict[str, Any]] = {
        0: {"items": [{"id": 1}, {"id": 2}], "next": "url"},
        2: {"items": [{"id": 3}], "next": None},
    }

    def fetch(offset: int, limit: int) -> dict[str, Any]:
        return pages[offset]

    assert list(iter_offset_limit(fetch, limit=2)) == [
        {"id": 1},
        {"id": 2},
        {"id": 3},
    ]


def test_iter_offset_limit_sarrete_si_next_none() -> None:
    """Une page pleine mais sans 'next' termine l'itération."""

    def fetch(offset: int, limit: int) -> dict[str, Any]:
        return {"items": [{"id": 1}, {"id": 2}], "next": None}

    assert list(iter_offset_limit(fetch, limit=2)) == [
        {"id": 1},
        {"id": 2},
    ]


def test_iter_offset_limit_sarrete_sur_page_vide() -> None:
    """Une page sans éléments termine l'itération (anti-boucle)."""

    def fetch(offset: int, limit: int) -> dict[str, Any]:
        return {"items": [], "next": "url"}

    assert list(iter_offset_limit(fetch, limit=2)) == []


def test_iter_offset_limit_repli_sans_cle_next() -> None:
    """Sans clé 'next', une page non pleine termine l'itération."""
    pages: dict[int, dict[str, Any]] = {
        0: {"items": [{"id": 1}, {"id": 2}]},
        2: {"items": [{"id": 3}]},
    }

    def fetch(offset: int, limit: int) -> dict[str, Any]:
        return pages[offset]

    assert list(iter_offset_limit(fetch, limit=2)) == [
        {"id": 1},
        {"id": 2},
        {"id": 3},
    ]


def test_iter_offset_limit_leve_valueerror_si_limit_invalide() -> None:
    """Une limite < 1 est refusée."""

    def fetch(offset: int, limit: int) -> dict[str, Any]:
        return {"items": []}

    with pytest.raises(ValueError, match="limit doit être"):
        list(iter_offset_limit(fetch, limit=0))


def test_iter_pages_parcourt_les_pages() -> None:
    """iter_pages enchaîne les pages jusqu'à next=None."""
    pages: dict[int, dict[str, Any]] = {
        1: {"results": [{"id": 1}, {"id": 2}], "next": "http://x/?page=2"},
        2: {"results": [{"id": 3}], "next": None},
    }

    def fetch(page: int) -> dict[str, Any]:
        return pages[page]

    assert list(iter_pages(fetch)) == [
        {"id": 1},
        {"id": 2},
        {"id": 3},
    ]


def test_iter_pages_sarrete_sur_resultats_vides() -> None:
    """Une page sans résultats termine l'itération (anti-boucle)."""

    def fetch(page: int) -> dict[str, Any]:
        return {"results": [], "next": "http://x/?page=2"}

    assert list(iter_pages(fetch)) == []


def test_iter_list_pages_parcourt_les_pages() -> None:
    """iter_list_pages enchaîne les pages tant qu'elles sont pleines."""
    pages: dict[int, list[dict[str, Any]]] = {
        1: [{"id": 1}, {"id": 2}],
        2: [{"id": 3}],
    }

    def fetch(page: int, limit: int) -> list[Any]:
        return pages[page]

    assert list(iter_list_pages(fetch, limit=2)) == [
        {"id": 1},
        {"id": 2},
        {"id": 3},
    ]


def test_iter_list_pages_sarrete_sur_page_courte() -> None:
    """Une page non pleine (< limit) termine l'itération."""

    def fetch(page: int, limit: int) -> list[Any]:
        return [{"id": 1}]

    assert list(iter_list_pages(fetch, limit=2)) == [{"id": 1}]


def test_iter_list_pages_leve_valueerror_si_limit_invalide() -> None:
    """Une limite < 1 est refusée."""

    def fetch(page: int, limit: int) -> list[Any]:
        return []

    with pytest.raises(ValueError, match="limit doit être"):
        list(iter_list_pages(fetch, limit=0))
