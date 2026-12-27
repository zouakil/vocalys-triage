# Vocalys : rapport de tests

Tests menés le 23 décembre 2026 sur des copies isolées de l'application : base et serveur FHIR jetables, IA simulée sauf mention contraire, patients fictifs. Les problèmes ci-dessous décrivent l'application **avant** correction. Les corrections ont été faites le 24 décembre 2026, puis tous les tests ont été rejoués.

Statut : **V** = reproduit deux fois, dont une vérification séparée. **T** = reproduit par le script de test uniquement.

## État après correction

Les points 1 à 29, 32 et 34 sont corrigés et vérifiés, sauf ces détails :

- **14.** Les seuils de l'enfant suivent la grille FRENCH. Les seuils ajoutés par le projet restent marqués « prototype », à valider par un clinicien.
- **16.** Au-delà de 4 transcriptions en même temps, la borne demande de réessayer ou d'écrire. Le bouton d'urgence n'est plus ralenti.

Restent ouverts :

- **30.** Les récits sont analysés un par un. Un cas grave décrit sans le bouton rouge attend son tour (42 s derrière dix analyses de 4 s). Le patient est visible dans la liste dès son arrivée.
- **31.** Une mauvaise langue choisie donne toujours une mauvaise transcription, sans avertissement.
- **33.** Corrigé, sauf les écrans de la borne, toujours en français.
- Un arrêt brutal pendant l'envoi peut laisser un fichier audio sans dossier dans `data/audio`. Aucun patient n'est perdu.

Ajout : un infirmier peut signer le retour à domicile d'un cas simple (niveau 4 ou 5, soins infirmiers, sans imagerie ni alerte, note obligatoire).

## Critique : un patient grave peut être mal classé

1. **Le choix de l'infirmière est remplacé par celui de l'IA (V).** Elle choisit 2 et « Déchocage », l'analyse se termine, le formulaire se réinitialise et « Valider » enregistre 4 et « Médecin ». Cause : `Console.tsx`, clé du composant `Decision`. Correction : ne jamais réinitialiser un formulaire commencé, et signaler la nouvelle proposition. Preuve : `robustness.mjs`, groupe « live update ».
2. **Un résultat grave de l'IA après le tri ne déclenche aucune alerte (V).** Patient validé 5, l'IA répond ensuite 1 : rien ne change à l'écran. Cause : `service.py`, `recompute`. Correction : alerter dès que la proposition devient plus urgente que lors de la décision.
3. **Une alerte peut être effacée par un enregistrement simultané (V).** L'infirmière voit 1, la base garde 4. Avec deux saisies simultanées : 11 fois sur 20. Une SpO₂ à 80 % saisie pendant la validation d'un niveau 4 ne déclenche aucune alerte : 20 fois sur 20. Correction : verrouiller le dossier pendant chaque modification.
4. **Un patient qui ne peut pas parler peut paraître peu urgent (V, IA réelle).** Sur un silence, Whisper invente « Sous-titrage ST' 501 » ; l'IA a alors donné 4. Quelques mots vides ont donné 5. Correction : sans contenu exploitable, « À évaluer manuellement », sans niveau.
5. **Fréquence respiratoire ou cardiaque à 0 mal traitée (V).** Adulte sans respiration : aucune règle. Enfant sans pouls : 3B. Correction : niveau 1.

## Élevé

6. **Dossier clôturé qui se rouvre (V)** si une autre action arrive au même instant : 20/20 avec le tri. Même correction que le point 3.
7. **Médicament confirmé deux fois (V)** par deux infirmiers au même instant : 20/20.
8. **Sortie dangereuse acceptée (V)** : retour à domicile d'un patient en alerte immédiate jamais trié, encore en route, ou avec un médicament non donné, sans avertissement.
9. **Analyse bloquée sur « en cours » (V)** après une réponse IA mal formée ou une coupure de la base : impossible à relancer sans redémarrage.
10. **Demande d'imagerie perdue (T)** si le serveur FHIR la refuse un instant : le médecin voit « demandé », la radiologie ne voit rien, et redemander est refusé.
11. **Demande urgente absente de la liste de radiologie (V)** quand 100 demandes plus récentes existent.
12. **Résultat d'imagerie arrivé après la sortie : personne n'est averti (T).**
13. **Grossesse et allergies déclarées ignorées (V pour la grossesse)** si le soignant répond « non » au moment de la demande.
14. **Constantes de l'enfant et du nourrisson (T)** : fréquence cardiaque extrême ou fièvre avant 3 mois non classées comme dans la grille FRENCH.
15. **Détérioration mal suivie (T)** : chaque mesure est jugée seule, un âge corrigé après le tri n'alerte pas, et un patient en alerte garde son ancien rang.
16. **Saturation par la borne publique (V)** : avec 50 envois audio simultanés, le bouton d'urgence met jusqu'à 10,7 s (0,2 s au repos).
17. **Borne abandonnée jamais remise à zéro (V)** : la personne suivante voit le nom, les allergies et le récit.
18. **Bouton d'urgence désactivé pendant un envoi lent (T).**
19. **Une demande d'imagerie avec une zone vide bloque toute la liste de radiologie (T)**, par l'API seulement.

## Moyen

20. Réponse du serveur perdue puis nouvel envoi : le patient est créé deux fois (T).
21. Double clic sur « Continuer » : le formulaire de la borne part sans relecture (T).
22. Double clic sur le micro : un micro reste ouvert après l'envoi (T).
23. Liste lente en charge : voir « Mesures ». Sous 5 changements par seconde, elle peut rester vide 10 s (T).
24. Caractère invisible (NUL) dans un texte : erreur 500, patient non enregistré (V).
25. Dossier audio indisponible : un patient avec enregistrement n'est pas créé (T).
26. Connexion : essais de mot de passe illimités, identifiants devinables au temps de réponse, déconnexion non appliquée côté serveur (T).
27. Texte en cours de saisie effacé par la modification d'un collègue ; « Annuler » ne vide pas le brouillon d'identité (T).
28. Deux médecins peuvent prendre le même patient, deux demandes d'imagerie identiques passent, un médecin désactivé peut recevoir un patient (T).
29. Un message FHIR toujours en erreur bloque tous les suivants (T).
30. Un cas grave décrit sans utiliser le bouton rouge attend son tour derrière les analyses en cours : 41 s derrière dix analyses de 4 s (T).
31. Mauvaise langue choisie : « strong pain in my chest » devient « un pain très fort dans mon corps » (T, IA réelle).
32. Niveau 1 accepté avec « Soins infirmiers », donc sans médecin ; pré-alerte refusée si la tension est à 0 (T).

## Faible

33. Page du mot de passe inaccessible sur téléphone, noms très longs qui débordent, recherche sensible aux accents, session expirée sans explication, focus clavier perdu, écrans de la borne en français quelle que soit la langue (T).
34. Documentation technique de l'API publique et en-têtes de sécurité absents, sans gravité tant que l'application reste sur ce PC (T).

## Ce qui a tenu

- Aucun patient enregistré n'a été perdu, même après un arrêt brutal pendant l'analyse.
- Chaque rôle ne voit que ce qui lui est permis ; l'administration n'accède à aucun dossier.
- Les règles ne font jamais baisser l'urgence : 20 000 combinaisons testées.
- IA réelle : 16 cas graves sur 16 classés 1 ou 2, douleur thoracique reconnue à l'écrit en 8 langues, tentative de manipulation sans effet.
- Whisper : anglais transcrit sans faute, même avec un bruit aussi fort que la voix.
- Parcours complets dans Chrome pour tous les rôles ; reprise correcte après redémarrage du serveur.

## Mesures

| Mesure | Avant | Après | Objectif |
|---|---|---|---|
| 50 arrivées en 1 min, 30 écrans : patients enregistrés | 50 / 50 | 50 / 50 | 50 |
| Même charge : ouverture de la liste, 95 % des cas | 2,4 s | 0,4 à 0,8 s | < 1 s |
| Même charge : bouton d'urgence, maximum | 0,4 s | 0,4 s | < 1 s |
| Saturation audio : bouton d'urgence, maximum | 10,7 s | 0,1 s | < 1 s |
| 15 min, 150 arrivées : patients enregistrés | 150 / 150 | 150 / 150, 0 erreur | 150 |
| 15 min : ouverture de la liste, 95 % des cas | 5,9 s | 0,1 s | < 1 s |
| 15 min : mémoire | 95 à 136 Mo | 95 à 136 Mo | stable |
| 15 min : rafraîchissement automatique des 30 écrans, 95 % des cas | 5,2 s | 1,1 s | < 1 s |

Le dernier objectif est manqué de peu : 1,1 s au lieu de 1 s, sur un PC qui faisait tourner d'autres programmes, dont l'application elle-même.

## Non testé

- Voix réelles en arabe, espagnol, portugais, italien, allemand et turc : aucune voix de synthèse installée.
- Test par des soignants et validation clinique des seuils.
- Accès depuis d'autres appareils et HTTPS.

## Rejouer les tests

Depuis `backend`, Docker étant ouvert :

```powershell
..\.venv\Scripts\python.exe -m stress.stack infra      # serveurs de test
..\.venv\Scripts\python.exe -m pytest                  # règles et API
..\.venv\Scripts\python.exe -m stress.races            # actions simultanées
..\.venv\Scripts\python.exe -m stress.abuse            # droits et abus
..\.venv\Scripts\python.exe -m stress.flood            # saturation de la borne
..\.venv\Scripts\python.exe -m stress.failures db      # pannes (groupes listés dans le fichier)
..\.venv\Scripts\python.exe -m stress.load             # charge
..\.venv\Scripts\python.exe -m stress.real_ai llm      # IA réelle, utilise le quota
```

Depuis `frontend` : `node e2e/journeys.mjs` et `node e2e/robustness.mjs`.
