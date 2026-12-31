#!/bin/bash

show_help() {
    echo """
    Commands
    ---------------------------------------------------------
    bash          : run bash
    eval          : eval shell command
    django        : invoke django commands
    serve         : run web server as wsgi app
    test          : run all tests
  """
}

case "$1" in
  
    bash )
        bash
    ;;

    eval )
        eval "${@:2}"
    ;;

    django )
        python ./manage.py "${@:2}"
    ;;

    serve )
        # A failure does not stop the server: the mobile application must keep working.
        # The next start tries again
        python ./manage.py migrate --noinput \
        || echo "ATTENTION : migrations non appliquées, voir l'erreur ci-dessus"
        # nginx reads the static files in a volume, kept from one version to the next.
        # --clear: without it, the files of a more recent version would never be replaced
        python ./manage.py collectstatic --noinput --clear -v 0
        # in the background: the server does not wait for it
        python ./manage.py fill_positions \
        || echo "ATTENTION : positions des localités non remplies, voir l'erreur ci-dessus" &
        gunicorn cdd.wsgi:application \
        --bind 0.0.0.0:9000 \
        --workers 4 \
        --timeout 600
    ;;

    test )
      python ./manage.py test --settings=cdd.test_settings
    ;;

    * )
      show_help
    ;;

esac
