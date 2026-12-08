"""Hiérarchie d'exceptions des clients d'API du homelab."""


class ApiError(Exception):
    """Erreur générique lors d'un appel à une API du homelab."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
    ) -> None:
        """Initialise l'erreur.

        Args:
            message: Message décrivant l'erreur.
            status_code: Code HTTP associé, si disponible.
        """
        super().__init__(message)
        self.status_code = status_code


class AuthError(ApiError):
    """Échec d'authentification (401 ou 403)."""


class NotFoundError(ApiError):
    """Ressource introuvable (404)."""


class RateLimitError(ApiError):
    """Quota dépassé (429) après épuisement des tentatives."""
