"""Lecture des clés et accès système de ``gpgkeys.runtime`` (T1)."""

from __future__ import annotations

import os

from linuxtools.gpgkeys import runtime

PRIMARY = "A" * 40
SIGN = "B" * 40
ENCR = "C" * 40

# Sortie réelle de gpg 2.4.9, raccourcie : maître absente (#), sous-clés présentes.
COLONS = f"""\
sec:u:255:22:17C3A332971D3006:1798239730:::u:::cESC:::#::ed25519:::0:
fpr:::::::::{PRIMARY}:
grp:::::::::C988C5CDE983D71D0BF3375EB6B234427C718654:
uid:u::::1798239730::0EB0::Essai Zoé <e@x.fr>::::::::::0:
uid:u::::1798239730::1FC1::Seconde <s@x.fr>::::::::::0:
ssb:u:255:22:DD53D4429A3B513E:1798239730:1861311730:::::s:::+::ed25519::
fpr:::::::::{SIGN}:
ssb:u:255:18:DC5482B6F0BD84C8:1798239730:1861311730:::::e:::+::cv25519::
fpr:::::::::{ENCR}:
"""


def test_parse_keys_maitre_absente() -> None:
    (key,) = runtime.parse_keys(COLONS)

    assert (key.fingerprint, key.uid) == (PRIMARY, "Essai Zoé <e@x.fr>")
    assert (key.algorithm, key.expires, key.has_secret) == ("ed25519", None, False)
    assert key.subkeys == (
        runtime.Subkey(SIGN, "s", "ed25519", 1861311730, has_secret=True),
        runtime.Subkey(ENCR, "e", "cv25519", 1861311730, has_secret=True),
    )


def test_parse_keys_ignore_capacites_majuscules() -> None:
    (key,) = runtime.parse_keys(COLONS)

    # "cESC" : seul "c" est propre à la maître, les majuscules résument la clé.
    assert key.capabilities == "c"


def test_parse_keys_sortie_vide() -> None:
    assert runtime.parse_keys("") == []


def test_default_run_sans_shell() -> None:
    read_fd, write_fd = os.pipe()
    os.write(write_fd, b"par descripteur\n")
    os.close(write_fd)
    try:
        echo = runtime.default_run(["/usr/bin/echo", "$HOME;ls"], None, {}, ())
        cat = runtime.default_run(
            ["/usr/bin/cat", "-", f"/proc/self/fd/{read_fd}"],
            b"par stdin\n",
            {},
            (read_fd,),
        )
    finally:
        os.close(read_fd)

    assert (echo.returncode, echo.stdout) == (0, b"$HOME;ls\n")
    assert cat.stdout == b"par stdin\npar descripteur\n"
