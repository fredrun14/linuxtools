"""Codec KDBX 4 : XML sûr, clé composite, lecture et écriture."""

import xml.etree.ElementTree as ET

from linuxtools.keepass.exceptions import CorruptedDatabaseError


class _RefusingTarget(ET.TreeBuilder):
    """Constructeur d'arbre qui refuse toute déclaration DOCTYPE."""

    def doctype(self, *_: str | None) -> None:
        """Refuse la DTD (entités internes, externes, bombes d'entités).

        Raises:
            CorruptedDatabaseError: toujours.
        """
        raise CorruptedDatabaseError("XML refusé : DTD non autorisée")


def parse_xml(data: bytes) -> ET.Element:
    """Analyse un XML non fiable : DTD refusée, commentaires conservés.

    Seul point d'entrée XML du module.

    Args:
        data: octets du document XML.

    Returns:
        L'élément racine, commentaires compris.

    Raises:
        CorruptedDatabaseError: le document déclare une DTD.
    """
    parser = ET.XMLParser(target=_RefusingTarget(insert_comments=True))  # noqa: S314  # nosec B314
    # B314 : la cible refuse tout DOCTYPE, donc aucune entité n'est définissable
    parser.feed(data)
    root: ET.Element = parser.close()
    return root
