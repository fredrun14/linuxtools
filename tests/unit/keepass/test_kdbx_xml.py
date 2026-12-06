"""XML sûr du module keepass : `parse_xml` (littéraux autonomes)."""

import xml.etree.ElementTree as ET

import pytest

from linuxtools.keepass._kdbx import parse_xml
from linuxtools.keepass.exceptions import CorruptedDatabaseError

_BOMBE = (
    b'<?xml version="1.0"?><!DOCTYPE b [<!ENTITY a "aaaaaaaaaa">'
    b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
    b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]><b>&c;</b>'
)


def test_parse_xml_dtd_interne_refusee() -> None:
    donnees = b'<!DOCTYPE r [<!ENTITY x "y">]><r>&x;</r>'
    with pytest.raises(CorruptedDatabaseError):
        parse_xml(donnees)


def test_parse_xml_dtd_systeme_refusee() -> None:
    donnees = b'<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]><r>&x;</r>'
    with pytest.raises(CorruptedDatabaseError):
        parse_xml(donnees)


def test_parse_xml_bombe_entites_refusee() -> None:
    with pytest.raises(CorruptedDatabaseError):
        parse_xml(_BOMBE)


def test_parse_xml_conserve_les_commentaires() -> None:
    racine = parse_xml(b"<r><!-- note --><a>1</a></r>")

    assert racine.tag == "r"
    balise: object = racine[0].tag
    assert balise is ET.Comment
    assert racine[0].text == " note "
    assert racine[1].text == "1"
