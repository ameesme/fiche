#!/bin/sh
set -e
cd "$(dirname "$0")/.."
rm -rf dist/fiche && mkdir -p dist/fiche
cp -R Dockerfile etl server web homeassistant/*.md homeassistant/*.png dist/fiche/
# without an image Home Assistant builds the folder itself
grep -v '^image:' homeassistant/config.yaml > dist/fiche/config.yaml
echo "dist/fiche is ready to copy to /local_apps/fiche"
