#!/bin/sh
# Runs inside the nginx image at start: fill the API address and demo key into the pages.
set -e
for page in index try; do
  envsubst '${PUBLIC_API_URL} ${DEMO_WIDGET_KEY}' < /demo/$page.html.template > /usr/share/nginx/html/$page.html
done
cp /demo/try.js /demo/demo.css /usr/share/nginx/html/
