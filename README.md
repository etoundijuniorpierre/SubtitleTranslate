# Traducteur de sous-titres

Une application Windows pour traduire facilement des fichiers de sous-titres : on les dépose dans la fenêtre, on choisit la langue, on clique sur « Traduire ».

Elle accepte autant de fichiers que l'on veut, de n'importe quelle longueur, et place chaque traduction dans le dossier de sortie dès qu'elle est prête.

## Démarrer

Téléchargez [TraducteurSousTitres.exe](https://github.com/etoundijuniorpierre/SubtitleTranslate/releases/latest/download/TraducteurSousTitres.exe), puis ouvrez-le. À chaque lancement, il vérifie Python et les bibliothèques, puis installe ce qui manque avant d'ouvrir l'application. La première ouverture télécharge environ 100 Mo : une à deux minutes avec une bonne connexion, dix ou plus si elle est lente. Les suivantes prennent quelques secondes.

Il faut Windows 10 ou 11 en 64 bits, et rien d'autre. L'application installe son propre Python : celui du PC, absent, ancien ou placé n'importe où, n'est ni utilisé ni modifié.

Tout est installé dans `%LOCALAPPDATA%\TraducteurSousTitres`. Pour désinstaller, supprimez ce dossier et l'exécutable.

L'exécutable n'est pas signé : Windows peut afficher « Windows a protégé votre ordinateur ». Choisissez « Informations complémentaires », puis « Exécuter quand même ».

Ensuite :

1. Déposez des fichiers ou des dossiers dans la fenêtre, ou directement sur l'exécutable.
2. Choisissez la langue et le dossier de sortie.
3. Cliquez sur « Traduire ».

Un fichier est traduit à la fois par défaut. « Fichiers traduits en même temps » change ce nombre, y compris pendant la traduction. On peut aussi ajouter des fichiers en cours de route.

`Film.en.srt` devient `Film.fr.srt`. Un fichier existant n'est jamais écrasé : la nouvelle version s'appelle `Film (2).fr.srt`.

## Moteurs

| Moteur | Qualité | Coût |
| --- | --- | --- |
| Claude | Professionnelle : ton, tutoiement, expressions, cohérence sur tout le fichier | Clé API, facturée à l'usage par Anthropic |
| Google | Courante : les expressions sont souvent traduites mot à mot | Gratuit, sans clé |

Sans clé Claude, le moteur gratuit prend le relais automatiquement. Le moteur utilisé est affiché en bas de la fenêtre.

Claude lit d'abord tout le script pour en tirer une fiche (personnages, registre, vocabulaire), puis traduit les répliques par lots en parallèle. Le champ « Consignes et glossaire » lui impose vos choix. La clé API se crée sur [platform.claude.com](https://platform.claude.com) et reste dans le Gestionnaire d'identification de Windows.

Le moteur gratuit utilise l'accès public de Google Traduction, qui n'est pas officiel. Si Google ralentit les demandes, l'application patiente et reprend seule.

Dans les deux cas, le texte des sous-titres est envoyé au service choisi.

## Formats

Le format est reconnu d'après le contenu, pas seulement l'extension.

| Famille | Extensions |
| --- | --- |
| Courants | `.srt` `.vtt` `.webvtt` `.ass` `.ssa` `.sub` `.sbv` `.lrc` |
| Télévision et plateformes | `.ttml` `.ttml2` `.dfxp` `.itt` `.xml` `.stl` (EBU et Spruce) `.scc` |
| YouTube, Whisper, Bilibili | `.json` `.json3` `.srv1` `.srv2` `.srv3` `.tsv` |
| Anciens | `.smi` `.sami` `.usf` `.rt` `.psb` `.pjs` `.aqt` `.mpl` `.mpl2` `.tmp` `.txt` |

Seul le texte change : minutage, styles, positions et balises sont conservés. Les fichiers traduits sont en UTF-8.

À savoir :

- `.sup`, `.idx` et `.sub` VobSub contiennent des images, pas du texte. Il faut d'abord les convertir en SRT par OCR, par exemple avec Subtitle Edit.
- `.scc` est traduit en `.srt`. Un `.stl` EBU aussi, quand la langue cible n'existe pas dans son alphabet (japonais, chinois…).
- Dans les `.ass`, le karaoké syllabe par syllabe et les dessins restent tels quels.
- Quand on ajoute un dossier, les `.txt`, `.json`, `.xml`, `.tsv` et `.tmp` sont ignorés, car ils contiennent souvent autre chose. Ajoutez-les comme fichiers.

## Ligne de commande

```powershell
.venv\Scripts\python -m subtrans.cli film.srt "Saison 1" -o sortie -t fr -j 4
```

`-j` règle le nombre de fichiers traduits en même temps. `--help` liste les autres options.

## Développement

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e .[dev,build]
.venv\Scripts\python -m pytest
.venv\Scripts\python packaging\build.py
```

La dernière commande produit l'exécutable dans `dist`. Ajoutez `--upgrade` pour passer aux dernières versions des bibliothèques.

Pour publier une nouvelle version, changez le numéro dans `pyproject.toml` et `subtrans/__init__.py`, puis poussez une étiquette. GitHub teste le projet, construit l'exécutable et l'ajoute aux [versions publiées](https://github.com/etoundijuniorpierre/SubtitleTranslate/releases).

```powershell
git tag v1.0.1
git push origin v1.0.1
```

| Fichier | Rôle |
| --- | --- |
| `subtrans/formats.py`, `binary.py` | Lecture et réécriture des formats |
| `subtrans/markup.py`, `layout.py` | Balises, typographie, coupure des lignes |
| `subtrans/engines/` | Moteurs Claude et Google |
| `subtrans/pipeline.py`, `batch.py` | Traduction d'un fichier, file parallèle |
| `subtrans/gui.py`, `cli.py` | Interface et ligne de commande |
| `subtrans/credentials.py` | Clé API dans le Gestionnaire d'identification |
| `packaging/` | Exécutable et installation automatique |

L'exécutable embarque [uv](https://github.com/astral-sh/uv) (licences MIT et Apache 2.0), qui installe Python et les bibliothèques.
