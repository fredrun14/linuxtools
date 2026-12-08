"""Tests du lecteur de payload JSON partagé (`JsonPayload`)."""

from unittest.mock import Mock

import pytest

from linuxtools.webapi.core.exceptions import ApiError
from linuxtools.webapi.core.json_payload import JsonPayload
from tests.unit.webapi.helpers import ResponseFactory


class _TestError(ApiError):
    """Sous-classe d'ApiError dédiée aux tests (`error=` explicite)."""


# --- from_response ----------------------------------------------------


def test_from_response_leve_error_si_corps_non_json(
    make_response: ResponseFactory,
) -> None:
    """Un corps non-JSON lève `error`, pas ValueError brut."""
    response = make_response(200)
    response.json.side_effect = ValueError("Expecting value")

    with pytest.raises(_TestError) as exc_info:
        JsonPayload.from_response(response, label="Test", error=_TestError)
    assert exc_info.value.__cause__ is not None
    assert "non JSON" in str(exc_info.value)


def test_from_response_leve_error_si_payload_non_objet(
    make_response: ResponseFactory,
) -> None:
    """Un JSON valide mais non-objet lève `error`."""
    response = make_response(200, ["pas", "un", "objet"])

    with pytest.raises(_TestError) as exc_info:
        JsonPayload.from_response(response, label="Test", error=_TestError)
    assert "pas un objet" in str(exc_info.value)


def test_from_response_transmet_le_status_code(
    make_response: ResponseFactory,
) -> None:
    """Le status_code passé est joint à l'exception levée."""
    response = make_response(200, ["nope"])

    with pytest.raises(_TestError) as exc_info:
        JsonPayload.from_response(
            response, label="Test", error=_TestError, status_code=200
        )
    assert exc_info.value.status_code == 200


def test_from_response_retourne_jsonpayload_si_objet(
    make_response: ResponseFactory,
) -> None:
    """Un corps JSON objet retourne un JsonPayload exploitable."""
    response = make_response(200, {"clef": "valeur"})

    payload = JsonPayload.from_response(response, label="Test", error=_TestError)

    assert isinstance(payload, JsonPayload)
    assert payload.raw("clef") == "valeur"


# --- raw ----------------------------------------------------------------


def test_raw_retourne_none_si_absente() -> None:
    """raw() renvoie None pour une clé absente."""
    payload = JsonPayload({}, error=_TestError, label="Test")

    assert payload.raw("absent") is None


def test_raw_retourne_la_valeur_brute_non_typee() -> None:
    """raw() renvoie la valeur telle quelle, sans garde de type."""
    payload = JsonPayload({"clef": 123}, error=_TestError, label="Test")

    assert payload.raw("clef") == 123


# --- require_str ----------------------------------------------------------


def test_require_str_leve_error_si_absente() -> None:
    """require_str lève `error` si la clé est absente."""
    payload = JsonPayload({}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_str("clef")


def test_require_str_leve_error_si_non_str() -> None:
    """require_str lève `error` si la valeur n'est pas une str."""
    payload = JsonPayload({"clef": 42}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_str("clef")


def test_require_str_leve_error_si_vide() -> None:
    """require_str lève `error` si la str est vide."""
    payload = JsonPayload({"clef": ""}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_str("clef")


def test_require_str_retourne_la_valeur_si_valide() -> None:
    """require_str retourne la str si présente, non vide."""
    payload = JsonPayload({"clef": "valeur"}, error=_TestError, label="Test")

    assert payload.require_str("clef") == "valeur"


# --- optional_str ---------------------------------------------------------


def test_optional_str_retourne_none_si_absente() -> None:
    """optional_str retourne None si la clé est absente (pas une erreur)."""
    payload = JsonPayload({}, error=_TestError, label="Test")

    assert payload.optional_str("clef") is None


def test_optional_str_leve_error_si_presente_non_str() -> None:
    """optional_str lève `error` si présente mais invalide (F157)."""
    payload = JsonPayload({"clef": 9999}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.optional_str("clef")


def test_optional_str_leve_error_si_presente_vide() -> None:
    """optional_str lève `error` si présente mais vide."""
    payload = JsonPayload({"clef": ""}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.optional_str("clef")


def test_optional_str_retourne_la_valeur_si_valide() -> None:
    """optional_str retourne la str si présente et valide."""
    payload = JsonPayload({"clef": "valeur"}, error=_TestError, label="Test")

    assert payload.optional_str("clef") == "valeur"


# --- require_object --------------------------------------------------------


def test_require_object_leve_error_si_absent() -> None:
    """require_object lève `error` si la clé est absente."""
    payload = JsonPayload({}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_object("clef")


def test_require_object_leve_error_si_non_dict() -> None:
    """require_object lève `error` si la valeur n'est pas un objet."""
    payload = JsonPayload({"clef": "nope"}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_object("clef")


def test_require_object_retourne_sous_payload_partageant_error_et_label() -> None:
    """require_object retourne un JsonPayload avec même error/label."""
    payload = JsonPayload({"clef": {"sous_clef": "v"}}, error=_TestError, label="Test")

    sous_payload = payload.require_object("clef")

    assert isinstance(sous_payload, JsonPayload)
    assert sous_payload.raw("sous_clef") == "v"
    # même politique d'erreur/label que le parent, sans les exposer.
    with pytest.raises(_TestError):
        sous_payload.require_str("absente")


# --- require_bool -----------------------------------------------------------


def test_require_bool_leve_error_si_absente_sans_defaut() -> None:
    """require_bool lève `error` si absente et sans défaut (F170)."""
    payload = JsonPayload({}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_bool("clef")


def test_require_bool_retourne_le_defaut_si_absente() -> None:
    """require_bool retourne `default` si la clé est absente."""
    payload = JsonPayload({}, error=_TestError, label="Test")

    assert payload.require_bool("clef", default=False) is False


@pytest.mark.parametrize("valeur", ["false", 1, 0, {}, None, "true"])
def test_require_bool_leve_error_si_non_bool(valeur: object) -> None:
    """require_bool lève `error` si la valeur présente n'est pas un bool."""
    payload = JsonPayload({"clef": valeur}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_bool("clef")


@pytest.mark.parametrize("valeur", [True, False])
def test_require_bool_retourne_la_valeur_si_bool(valeur: bool) -> None:
    """require_bool retourne la valeur si présente et déjà un bool."""
    payload = JsonPayload({"clef": valeur}, error=_TestError, label="Test")

    assert payload.require_bool("clef") is valeur


# --- require_positive_float ------------------------------------------------


def test_require_positive_float_leve_error_si_absente_sans_defaut() -> None:
    """require_positive_float lève `error` si absente et sans défaut."""
    payload = JsonPayload({}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_positive_float("clef")


def test_require_positive_float_retourne_le_defaut_si_absente() -> None:
    """require_positive_float retourne `default` si la clé est absente."""
    payload = JsonPayload({}, error=_TestError, label="Test")

    assert payload.require_positive_float("clef", default=3600.0) == 3600.0


def test_require_positive_float_leve_error_si_non_convertible() -> None:
    """require_positive_float lève `error` si non convertible en float."""
    payload = JsonPayload({"clef": "pas un nombre"}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_positive_float("clef")


@pytest.mark.parametrize("valeur", ["nan", "inf", "-inf", -100, 0])
def test_require_positive_float_leve_error_si_non_finie_ou_non_positive(
    valeur: object,
) -> None:
    """require_positive_float rejette nan/inf/-inf/négatif/zéro."""
    payload = JsonPayload({"clef": valeur}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_positive_float("clef")


def test_require_positive_float_retourne_la_valeur_si_valide() -> None:
    """require_positive_float retourne la valeur convertie si valide."""
    payload = JsonPayload({"clef": "42.5"}, error=_TestError, label="Test")

    assert payload.require_positive_float("clef") == 42.5


@pytest.mark.parametrize("valeur", [True, False])
def test_require_positive_float_leve_error_si_bool(valeur: bool) -> None:
    """require_positive_float rejette `bool`, même convertible en float
    (F173) : `expires_in: true` ne doit pas être accepté comme 1.0
    seconde."""
    payload = JsonPayload({"clef": valeur}, error=_TestError, label="Test")

    with pytest.raises(_TestError):
        payload.require_positive_float("clef")


def test_from_response_est_appelable_sans_mock_explicite() -> None:
    """from_response fonctionne aussi avec un objet Mock nu (isolation)."""
    response = Mock()
    response.json.return_value = {"a": 1}

    payload = JsonPayload.from_response(response, label="Test", error=_TestError)

    assert payload.raw("a") == 1
