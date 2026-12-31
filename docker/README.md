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

`app/data/nginx/nginx.conf` est un modèle : remplacer `<DATABASE_SERVER_IP>` par l'adresse du serveur
qui héberge CouchDB et MinIO. Ne pas écraser le fichier déjà configuré d'un serveur en service.

### Accès à CouchDB

`/couchdb/` ne laisse passer que ce qu'utilise l'application mobile 1.0.0 : la connexion et les bases
`facilitator_<n>`. Pour l'administration (Fauxton, réplication), copier `couchdb-admin.inc.example` vers
`couchdb-admin.inc` dans le même dossier, et remplacer `<SECRET>` par le résultat de `openssl rand -hex 24` et
`<DATABASE_SERVER_IP>` par l'adresse du serveur. Ce fichier ne doit jamais être commité.

Après toute modification : `docker compose exec nginx nginx -t`, puis `docker compose exec nginx nginx -s reload`.

Retour arrière : remettre le tag précédent et relancer les mêmes commandes.

Les fichiers statiques sont renouvelés à chaque démarrage. Seule exception, un retour à la v1.3.0 ou avant :
`docker compose exec dango-app python manage.py collectstatic --noinput --clear`.
