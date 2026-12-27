# Vocalys

*Le bon soin, au bon moment.*

Prototype de parcours aux urgences : arrivée, tri, soins, imagerie, sortie.

> **Patients fictifs uniquement. Ce n'est pas un dispositif médical.**

![Prototype de Vocalys : poste de tri et borne patient](docs/prototype.png)

## Lancer l'application

Première fois sur ce PC : voir d'abord [Installer](#installer-sur-un-autre-pc).

**Le plus simple :** double-cliquer sur `Vocalys.exe`, puis « Démarrer » ou « Arrêter ». Il ouvre Docker Desktop si besoin, lance les conteneurs et l'application, puis le navigateur. Il doit rester dans le dossier du projet. S'il manque, le créer avec `powershell -ExecutionPolicy Bypass -File .\launcher\build.ps1`.

Sans l'exe :

1. Ouvrir **Docker Desktop**.
2. Ouvrir PowerShell **dans le dossier du projet**, celui qui contient `start.ps1` (dans l'Explorateur : clic droit, « Ouvrir dans le Terminal »).
3. Lancer :

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Le navigateur s'ouvre sur http://127.0.0.1:8100. Attendre environ 30 secondes avant le premier enregistrement, le temps que les modèles se préparent.

| Besoin | Commande |
|---|---|
| Présentation : connexion en un clic avec les comptes de démonstration | `powershell -ExecutionPolicy Bypass -File .\start.ps1 -Demo` |
| Ajouter 5 patients fictifs (à chaque lancement avec cette option) | ajouter `-Patients` à la commande |
| Arrêter | `Ctrl+C`, puis `powershell -ExecutionPolicy Bypass -File .\stop.ps1` (les données sont conservées) |
| Repartir de zéro | `docker compose down -v` (**efface patients et comptes**), puis vider `data/audio` |

## Comptes de démonstration

Créés seulement si le premier lancement se fait avec `-Demo`. Mot de passe : `demo`. Avec `-Demo`, la page de connexion propose un accès en un clic, sauf pour `dr.benali`.

Sans `-Demo`, une base neuve ne contient qu'un compte `admin`, dont le mot de passe provisoire s'affiche dans la fenêtre PowerShell. Les comptes déjà créés ne changent pas : avant un usage sérieux, désactiver les comptes de démonstration ou changer leur mot de passe.

| Identifiant | Rôle | Accès |
|---|---|---|
| `ioa` | Infirmier de tri | Tous les dossiers, validation du tri, radiographies |
| `dr.martin`, `dr.benali` | Médecin | Tous les dossiers, prescriptions, tous les examens, sorties |
| `ide` | Infirmier de soins | Soins, médicaments, constantes |
| `as` | Aide-soignant | Accompagnement et confort |
| `ambulance` | Ambulancier | Pré-alertes et ses propres transports |
| `radio` | Radiologie | Demandes d'imagerie |
| `admin` | Administration | Comptes du personnel, sans accès aux dossiers |

La borne patient (http://127.0.0.1:8100/borne) ne demande pas de connexion : elle crée un dossier mais ne peut en lire aucun.

## Parcours d'un patient

1. **Arrivée.** À la borne : langue, identité, douleur, puis message vocal, fichier audio ou texte. En ambulance : pré-alerte avec constantes et heure d'arrivée.
2. **Transcription.** Le texte s'affiche sur la même page et peut être corrigé avant l'envoi.
3. **Proposition.** Le LLM et les règles proposent une priorité, une orientation et des examens.
4. **Décision.** Un soignant valide ou modifie, puis le patient est attribué à un médecin en service.
5. **Soins et imagerie.** Les demandes partent à l'équipe et à la radiologie, et le compte rendu revient dans le dossier.
6. **Sortie.** Signée par un médecin. Un infirmier peut renvoyer chez lui un cas simple : trié 4 ou 5, orienté « Soins infirmiers », sans imagerie ni alerte, avec une note sur les soins et conseils donnés.

## Règles de sécurité

- Le dossier est enregistré avant toute analyse IA. En cas d'échec : « À évaluer manuellement ».
- L'IA propose, un soignant décide. Choisir moins urgent que la proposition exige une justification. Une nouvelle proposition ne remplace jamais un choix commencé : elle est signalée.
- Sans parole exploitable (silence, bruit, mots vides), aucun niveau n'est proposé : « À évaluer manuellement ».
- Si l'état s'aggrave après le tri, le patient remonte dans la liste avec une alerte.
- La voix n'est analysée que si le patient parle lui-même. Elle peut relever l'urgence d'un niveau, jamais la baisser ni juger la sincérité.
- Radiographie : infirmier de tri ou médecin. Scanner, échographie et IRM : médecin. Les risques (grossesse, pacemaker, contraste…) sont demandés avant l'envoi.
- Désactiver un médecin réattribue ses patients aux médecins en service.
- Si le serveur FHIR est arrêté, les envois attendent et repartent ensuite. Une demande que la radiologie n'a pas reçue est signalée dans le dossier et peut être renvoyée.
- La borne s'efface après 90 secondes sans activité.
- Cinq mots de passe faux bloquent l'identifiant pendant une minute.

## Organisation du code

| Fichier | Rôle |
|---|---|
| `backend/app/main.py` | API et droits d'accès |
| `backend/app/triage.py` | Règles de priorité et sécurité de l'imagerie |
| `backend/app/ai.py` | Whisper, tension vocale, LLM (`agy`) |
| `backend/app/service.py` | File d'analyse, attribution, synchronisation |
| `backend/app/admin.py`, `auth.py` | Comptes du personnel et sessions |
| `backend/app/fhir.py` | Envois FHIR R4 et lecture des résultats |
| `backend/app/ris.py` | Radiologie simulée, qui ne connaît que FHIR |
| `backend/app/db.py` | Tables de la base |
| `frontend/src` | Interface React |

Technologies : React, TypeScript, Tailwind, FastAPI, PostgreSQL, HAPI FHIR, Whisper large-v3-turbo, WavLM.

## Installer sur un autre PC

Prérequis : Windows, Python 3.13, Node.js, Docker Desktop, le CLI `agy` connecté, et de préférence une carte NVIDIA.

```powershell
git clone https://github.com/zouakil/vocalys-triage.git
cd vocalys-triage
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
cd frontend; npm install; npm run build; cd ..
```

Les modèles d'IA et ffmpeg ne sont pas dans le dépôt, car ils sont trop lourds. Pour les télécharger dans le dossier du projet :

```powershell
.venv\Scripts\python.exe -c "import whisper; whisper.load_model('large-v3-turbo', device='cpu', download_root='models/whisper')"
.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download('Aniemore/wavlm-emotion-v1-crosslingual', local_dir='models/emotion')"
```

Ensuite :

1. Installer [ffmpeg](https://www.gyan.dev/ffmpeg/builds/) dans le `PATH`, ou copier `ffmpeg.exe` dans `tools\ffmpeg`.
2. Copier `.env.example` en `.env` et enlever le `#` devant `ASSETS_DIR=..`, pour utiliser le dossier du projet. Sans ce réglage, l'application cherche `models` et `tools` dans le dossier parent.

## Modifier et tester

Après un changement dans `frontend/src`, lancer `npm run build` dans `frontend`. Après un changement dans `backend`, redémarrer l'application.

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest
```

Les tests utilisent une base temporaire et une IA simulée. Les tests de charge, de pannes et d'abus sont décrits dans le [rapport de tests](docs/test-report.md).

## Limites connues

- L'hôpital (SIH) et la radiologie (RIS) sont simulés. L'échange FHIR est réel.
- Seule une partie de la [grille FRENCH de la SFMU](https://www.sfmu.org/upload/referentielsSFMU/2019%2012%2006%20FRENCH%20pour%20PDF%20A4%20V1.2%20site.pdf) est codée. Les règles marquées « prototype » et les délais cibles sont des choix du projet, à faire valider par un clinicien.
- La transcription, l'âge, le sexe et la douleur partent vers un LLM externe. L'audio et le champ « nom » restent sur le PC, mais un nom prononcé dans le message serait transmis.
- Les écrans de la borne sont en français, même si le patient choisit une autre langue. « Autre langue » laisse Whisper deviner et reste moins fiable.
- L'attribution automatique ne tient pas compte de la spécialité du médecin.
- L'application n'écoute que sur ce PC, sans HTTPS. Un accès depuis d'autres appareils demande une configuration en plus.
- Les récits sont analysés un par un. Un cas grave décrit sans appuyer sur le bouton rouge attend son tour.
