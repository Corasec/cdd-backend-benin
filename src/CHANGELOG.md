# Changelog

List of features add to the project

## v1.6.0 - 2027-01-01

- API en lecture seule pour le portail de développement local : localités, processus, travail des agents. Variable
  facultative `EXPORT_API_KEY` ; sans elle, l'API est fermée.
- Les pages ne sont plus gardées par un serveur intermédiaire : une liste pouvait montrer un état ancien après une
  modification. Même règle pour CouchDB dans le modèle nginx (à reporter sur le serveur).

## v1.5.1 - 2026-12-31

- Photos : un clic les affiche en grand sur la page, avec la photo précédente et la suivante de la même tâche. Un clic
  sur la photo l'agrandit encore. Les PDF s'ouvrent toujours dans un onglet.
- Versions cachées : « Garder la version la plus récente » pour toute la liste, après une page de contrôle. Les tâches où
  la plus récente contient moins de réponses sont à part et ne sont pas cochées. Les choix déjà faits se retrouvent sous
  la liste, pour les revoir ou les annuler.
- Modèle nginx : envois acceptés jusqu'à 100 Mo, comme Django. L'application 1.0.0 envoie ses photos en taille réelle.

## v1.5.0 - 2026-12-31

- Nouvelle présentation de tout le site : couleurs plus douces, nom de chaque filtre affiché au-dessus, onglets,
  chiffres clés avec une icône, statistiques et carte en bleu.
- Menu latéral : un bouton le cache ou l'affiche, le choix est gardé d'une page à l'autre.
- Photos : miniatures dans la liste des tâches et dernière photo envoyée en haut de la fiche de l'agent. Un clic ouvre
  la photo d'origine, qui n'est pas modifiée.
- Entretien : « Copier le travail des agents dans MySQL », première étape de la sortie de CouchDB. Copie relançable, dans
  un seul sens, avec essai ; signale le travail reçu que le site ne montre pas.
  Nouvelles tables (`fieldwork`), créées au démarrage.
- Le site lit le travail des agents dans MySQL. **À faire au déploiement** : lancer une fois `copy_couchdb`, puis l'ajouter
  au cron (voir `docker/README.md`). L'heure de la dernière copie est affichée en bas des pages, avec une alerte après une
  heure. Un changement fait sur le site est visible tout de suite. L'application 1.0.0 utilise toujours CouchDB.
- Processus : un élément sur lequel des agents ont déjà travaillé ne peut plus être supprimé.
- « À vérifier » : liste « Versions cachées » des tâches reçues en deux versions. Une page les compare et garde le choix
  dans MySQL ; le choix s'annule, et un travail plus récent de l'agent passe toujours avant.
- Choix d'une localité : le niveau est affiché avec le nom, par exemple « OUENOU (arrondissement, N'DALI) ».
- Photos reçues des téléphones : réduites à 1 600 pixels en JPEG avant d'être stockées, avec leur date et leur position.
  Les PDF et les documents Word sont stockés tels quels, comme une photo qui ne peut pas être réduite.
- Comptes : plusieurs comptes peuvent être cochés pour leur donner le même rôle, retirer leur accès ou les supprimer,
  après une page de confirmation. Son propre compte est exclu, et les administrateurs principaux sont protégés.
- Tâches d'un agent : nombre de photos et de documents reçus affiché sur chaque tâche, filtres « Avec photos » et
  « Avec pièces jointes ». Une pièce qui n'est ni une photo ni un PDF a son propre lien.
- Chargement : une roue et un message pendant la lecture des données, une barre en haut de l'écran pendant un
  changement de page ou la préparation d'un fichier Excel.
- Fiche d'un agent sur téléphone : les pourcentages et les noms des mois ne se chevauchent plus.

## v1.4.1 - 2026-12-31

- Démarrage : les migrations sont appliquées automatiquement.

## v1.4.0 - 2026-12-31

- Diagnostics et liste des agents : chaque base CouchDB est lue une seule fois, puis gardée 5 minutes.
- Diagnostics : les statistiques ne dépendent plus de la carte ; un message la remplace si elle ne peut pas s'afficher.
- Fiche d'un agent, filtres, choix des localités et liste des tâches : lectures répétées supprimées.
- Seules les tâches des localités attribuées à l'agent sont comptées, y compris sur sa page.
- Diagnostics : les filtres par phase et par étape comptent tous les villages ; FC et SC sont affichés séparément.
- Diagnostics : le nombre de villages d'une zone est exact.
- Comptes de test (cases « test » ou « formation », noms contenant « test » ou « FC_ ») exclus de toutes les statistiques.
- Dernière activité d'un agent : dates comparées correctement.
- « Monter » et « Descendre » n'agissent que dans la même phase ou la même étape.
- Nouvelle page « Évolution par zone » : avancement du département au village, tâches de chaque localité et agent affecté ; localités sans agent ou avec plusieurs agents signalées.
- Code, gabarits et scripts inutilisés retirés ; une page de création de tâche déjà hors service aussi.
- Icône du site : dessin lisible dans un onglet, présente aussi pour les photos, les PDF et les pages d'erreur.
- Fichiers statiques entièrement renouvelés à chaque démarrage, et retirés du dépôt et de l'image.
- Projets, phases, étapes et tâches : pages regroupées dans un code commun. Actualiser la page après un
  enregistrement ne crée plus l'élément une deuxième fois, les erreurs de saisie sont affichées, un nouvel élément
  est toujours placé en dernier.
- Suppression : la page annonce ce qui sera supprimé avec l'élément, et rien ne reste dans CouchDB.
- Contrôle automatique (tests, qualité du code, migrations) à chaque envoi sur GitHub.
- **Cinq migrations à lancer** : `python manage.py migrate`.
- Activité d'un agent : tâches comptées au mois de leur fin, jours actifs (connexion, ouverture de l'application ou
  travail), graphiques des 12 derniers mois, dernière activité dans la liste des agents.
- `POST /authentication/app-opened/` : ouvertures de l'application, pour la prochaine version mobile.
- Création d'un agent : ses tâches sont créées avec lui. Modification : une localité ajoutée reçoit ses tâches ; rôle
  (si aucune tâche n'est commencée), mot de passe et activation modifiables.
- Import d'agents depuis un fichier Excel : modèle, vérification sans écriture, un mot de passe par agent créé ou le même
  pour tous.
- Rôle de consultation (groupe `Staff`) : lecture de tout le tableau de bord, aucune écriture. **Un compte sans rôle ne
  voit plus rien** : donner un rôle aux comptes existants dans la page Comptes.
- Page Comptes, pour les administrateurs : création, rôle, mot de passe, désactivation.
- Page Entretien, pour les administrateurs : compléter les tâches, vérifier les données, rouvrir les tâches sans pièce
  envoyée, créer et supprimer des comptes de formation. Essai sans écriture, puis confirmation ; une exécution à la
  fois ; journal.
- `sync_tasks()` et les autres fonctions lancées à la main sont retirées, ainsi que les unités géographiques, les CVD et
  l'application `administrativelevels`. `pandas` et `numpy` ne sont plus installés.
- Entretien : corriger les formulaires des tâches, transférer une localité, corriger une localité mal attribuée,
  remplir les positions des localités. « Rouvrir les tâches » ignore les pièces facultatives.
- Page « À vérifier » : agents sans activité, pièces restées sur le téléphone, localités sans agent ou à deux agents.
- Export Excel de la liste des agents, des diagnostics et de « À vérifier ».
- Carte des diagnostics sans service externe.
- Historique des modifications et page « Mon mot de passe ».
- Tableau de bord entièrement en français et en anglais, avec un nouveau style.
- Les liens des pièces jointes n'affichent plus l'adresse du stockage.

## v1.3.0 - 2026-12-29

- Django 5.2 (support long) et bibliothèques liées ; la déconnexion se fait par un bouton (requête POST).
- Python 3.12, bibliothèques à jour et outils de développement retirés : image trois fois plus légère.
- Fichiers statiques régénérés au démarrage du conteneur.
- Synchronisation des tâches : chaque fichier reste sous l'intitulé de sa pièce jointe, même si l'ordre du modèle change.
- Une pièce retirée du modèle est conservée chez l'agent si elle contient un fichier.
- Pièces jointes numérotées sans trou, et doublons vides créés par l'application mobile 1.0.0 supprimés.
- Retrait d'une ancienne correction qui vidait certaines réponses de formulaire.
- Les documents inchangés ne sont plus réécrits.
- Seules les adresses connues du site sont acceptées (variable facultative `ALLOWED_HOSTS` pour en ajouter).
- Cookies de connexion envoyés uniquement en HTTPS (`SECURE_COOKIES=False` pour un serveur sans HTTPS).
- Connexion web et mobile : après 10 échecs en 15 minutes, le compte est refusé jusqu'à la fin de cette période.
- Écriture CouchDB en échec : détail dans les journaux et message d'avertissement sur le tableau de bord.
- Erreurs du serveur visibles dans les journaux du conteneur.
- Un téléphone ou un courriel d'agent effacé sur le tableau de bord l'est aussi dans CouchDB.
- Suppression d'une tâche : le nombre de tâches de l'étape est exact dans CouchDB.
- La fiche d'un agent AC-SDCC s'affiche de nouveau.
- Commande `compare_couchdb` : liste les différences entre MySQL et CouchDB, sans rien modifier.

## v1.2.1 - 2026-12-29

- every dashboard page now requires a login; deleting and reordering require an administrator and a POST request
- proofs of work are read from the project storage only
- a file sent again by the mobile app is saved under another name instead of being refused
- CouchDB credentials are no longer written to the logs
- agent import functions receive the initial password as a parameter
- new test suite (`python3 manage.py test --settings=cdd.test_settings`)

- updated `sync_tasks()` method to reflet previous change
- added `manager_role` to `task` model. Need to match `role` field of model `facilitator` to be assign to the agent (changed `task` and `facilitaor` related form views and template accordingly )
- changed administrative level allocation to agent
- `facilitator` is now agent with different role. `facilitator` is now an `agent` `role`
- added `role` field to `facilitator` model
- updating `views` relatives to phases, activities and tasks
- updated `FacilitatorListTableView` for search filter
- updated `FacilitatorListView` to match new administrative level structure
- changed `Administrativelevel` model to reflet Benin condition