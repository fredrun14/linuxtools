# Fixtures KeePass

Bases **factices** produites par KeePassXC (GUI et `keepassxc-cli` 2.8.0) ; aucun
fichier issu d'un projet amont. Mot de passe jetable `test` (bases avec mot de passe uniquement) ; les bases
`kdbx4_*_cle*.kdbx` n'ont **aucun mot de passe** : fichier-clé seul
(`keepassxc-cli --no-password -k fichier_cle_binaire.key`).

| Fichier | Format | Chiffrement / KDF | Identifiants |
|---|---|---|---|
| `kdbx4_aes_aeskdf_88m_mdp.kdbx` | KDBX 4.0 | AES-256 / AES-KDF, 88 235 296 tours | mot de passe |
| `kdbx4_chacha20_argon2d_cle.kdbx` | KDBX 4.0 | ChaCha20 / Argon2d (64 Mio, 10 passes, 4 voies) | fichier-clé seul |
| `kdbx4_riche_chacha20_argon2d_cle.kdbx` | KDBX 4.0 | idem | fichier-clé seul ; entrées `Web/site` (pièce jointe, historique, `{REF}`, mot de passe protégé) et `Web/autre` |
| `kdbx31_aes_aeskdf_mdp_cle.kdbx` | KDBX 3.1 | AES-256 / AES-KDF, 10 000 000 tours | mot de passe + fichier-clé |
| `fichier_cle_binaire.key` | 128 octets quelconques | (clé = SHA-256 du contenu) | |

Attention coûts : dériver `kdbx4_aes_aeskdf_88m_mdp.kdbx` ou la base KDBX 3.1 en
Python prend 10 à 90 s (AES-KDF) ; la KDBX 3.1 est refusée avant toute
dérivation (`test_load_fixture_kdbx31_refusee_avant_derivation`, seul usage de
cette base). Le test AES-256 + mot de passe de la CI utilise une base forgée
(`forge_kdbx4`), la base 88 M n'est lue que par le test `slow`. Argon2 : ~0,1 s.

Non couverts (inatteignables avec `keepassxc-cli`) : Argon2id, icône personnalisée,
tags, saisie automatique, KDBX 4.1, fichier-clé XML v2.
