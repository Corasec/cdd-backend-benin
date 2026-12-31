## Construire et publier l'image

L'image est publique : elle ne doit contenir que du code suivi par git.
Chaque livraison a son propre tag ; `latest` n'est pas utilisé et un tag publié n'est jamais écrasé.

Depuis la racine du dépôt, avec `X.Y.Z` la version à livrer :

```bash
TAG=vX.Y.Z
BRANCHE=develop-v2
CONTEXTE=$(mktemp -d)

# Seuls les fichiers suivis par git entrent dans le contexte
git archive "$BRANCHE:src" | tar -x -C "$CONTEXTE"
docker build "$CONTEXTE" -t "cosobenin/cdd-app:$TAG"
```

Vérifier le contenu avant de publier (la commande ne doit rien afficher) :

```bash
docker run --rm --network none --entrypoint find "cosobenin/cdd-app:$TAG" /usr/appserver \
  \( -name '*.xls*' -o -name '*.csv' -o -name '*.sql*' -o -name '.env' \
     -o -name 'local_settings.py' -o -name '*.log' \)
```

Publier, après `docker login` avec le compte du projet :

```bash
docker push "cosobenin/cdd-app:$TAG"
```

## Déployer

Sur le serveur, indiquer le nouveau tag dans `docker-compose.yaml`, puis :

```bash
docker compose pull
docker compose up -d
docker compose logs --tail=100 dango-app
```

Le démarrage applique les migrations et renouvelle les fichiers statiques. Sauvegarder la base MySQL avant
`up` quand les notes de version annoncent des migrations. Si l'une d'elles échoue, le serveur démarre quand
même et le journal affiche `ATTENTION` ; le démarrage suivant essaie de nouveau.

`app/data/nginx/nginx.conf` est un modèle : remplacer `<DATABASE_SERVER_IP>` par l'adresse du serveur
qui héberge CouchDB et MinIO. Ne pas écraser le fichier déjà configuré d'un serveur en service.

### Copie du travail des agents dans MySQL

Le site lit MySQL ; l'application mobile 1.0.0 écrit dans CouchDB. Une commande copie ce qui a changé. La lancer une
première fois après la mise à jour :

```bash
docker compose exec dango-app python manage.py copy_couchdb
```

Puis l'ajouter au cron du serveur (`crontab -e`), toutes les 10 minutes, avec le dossier de `docker-compose.yaml` :

```
*/10 * * * * cd <DOSSIER> && docker compose exec -T dango-app python manage.py copy_couchdb > /dev/null 2>&1
```

Deux copies ne tournent jamais ensemble. Si la copie s'arrête, les pages du site l'indiquent après une heure. Retirer
cette ligne quand plus aucun téléphone n'utilise la 1.0.0.

### Accès du portail de développement local (LDP)

Le LDP lit les localités, le processus et le travail des agents à `/api/export/v1/`, en lecture seule. Créer une clé
avec `openssl rand -hex 32`, puis donner la même valeur aux deux serveurs : `EXPORT_API_KEY` dans le `.env` d'eDCC, et la
variable correspondante du LDP. Sans cette variable, ces adresses répondent 404.

### Accès à CouchDB

`/couchdb/` ne laisse passer que ce qu'utilise l'application mobile 1.0.0 : la connexion et les bases
`facilitator_<n>`. Pour l'administration (Fauxton, réplication), copier `couchdb-admin.inc.example` vers
`couchdb-admin.inc` dans le même dossier, et remplacer `<SECRET>` par le résultat de `openssl rand -hex 24` et
`<DATABASE_SERVER_IP>` par l'adresse du serveur. Ce fichier ne doit jamais être commité.

Après toute modification : `docker compose exec nginx nginx -t`, puis `docker compose exec nginx nginx -s reload`.

Retour arrière : remettre le tag précédent et relancer les mêmes commandes.

Les fichiers statiques sont renouvelés à chaque démarrage. Seule exception, un retour à la v1.3.0 ou avant :
`docker compose exec dango-app python manage.py collectstatic --noinput --clear`.

## Notes de version

### v1.6.0 (depuis la v1.5.1)

Aucune migration. Le cron ne change pas.

- API en lecture seule pour le LDP (« Accès du portail de développement local », plus haut). Variable facultative
  `EXPORT_API_KEY`, à ajouter dans `.env` **et** dans la liste `environment` de `docker-compose.yaml`.
- Les pages ne sont plus gardées par un serveur intermédiaire. `nginx.conf` : même règle pour CouchDB, à reporter sur les
  serveurs qui ne l'ont pas encore.
- Application mobile 1.0.0 : aucun changement attendu.

### v1.5.1 (depuis la v1.5.0)

Aucune migration, aucune variable à ajouter. Le cron ne change pas.

- Photos affichées en grand sur la page.
- Versions cachées : garder la plus récente pour toute la liste, après une page de contrôle.
- `nginx.conf` : `client_max_body_size 100M`. À reporter sur les serveurs qui ont encore 20M, sinon les grandes photos de
  l'application 1.0.0 sont refusées.

### v1.5.0 (depuis la v1.4.1)

**Trois migrations** : `fieldwork.0001` à `fieldwork.0003` (nouvelles tables seulement). Aucune variable à ajouter.
Sauvegarder la base MySQL avant la mise à jour. Un retour à la v1.4.1 ne demande pas de les défaire.

- Le site lit le travail des agents dans MySQL. **Après la mise à jour** : lancer une première copie, puis ajouter la ligne
  de cron (« Copie du travail des agents dans MySQL », plus haut). Avant cette copie, les pages sont vides et le disent.
- Nouvelle présentation, menu latéral masquable, miniatures des photos.
- Photos reçues réduites à 1 600 pixels avant d'être stockées.
- « À vérifier » : versions cachées des tâches reçues en deux versions.
- Comptes : actions sur plusieurs comptes. Pièces jointes visibles sur chaque tâche.
- Application mobile 1.0.0 : aucun changement attendu.

### v1.4.1 (depuis la v1.4.0)

- Migrations appliquées au démarrage, sans commande à lancer.
- Depuis la v1.3.0, passer directement à cette version : les notes de la v1.4.0 s'appliquent aussi.

### v1.4.0 (depuis la v1.3.0)

**Cinq migrations** : `authentication.0009`, `authentication.0010`, `dashboard.0001`, `dashboard.0002`,
`dashboard.0003`. Aucune variable à ajouter. Sauvegarder la base MySQL avant de les lancer.
Un retour à la v1.3.0 ne demande pas de les défaire.

- Tableau de bord refait : agents, diagnostics, évolution par zone, processus, page « À vérifier ».
- Rôles : administrateur ou consultation. **Un compte sans rôle n'a plus accès** : un superutilisateur
  lui en donne un depuis « Comptes ».
- Agents : création et modification complètes, import et export Excel, activité et inactivité.
- Entretien : commandes avec essai à blanc (compléter les tâches, corriger les formulaires, transférer ou
  corriger une localité, positions des localités...).
- Historique des modifications et page « Mon mot de passe ».
- Site entièrement en français et en anglais ; carte sans service externe.
- Statistiques limitées aux localités attribuées, beaucoup plus rapides.
- Application mobile 1.0.0 : aucun changement attendu.

Après la mise à jour : donner les rôles, puis Entretien → « Remplir les positions des localités ».
