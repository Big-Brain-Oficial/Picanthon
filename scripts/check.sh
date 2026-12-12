#!/bin/sh
# Comprobaciones de solo lectura. Uso: sh scripts/check.sh https://dominio [sha]
set -eu

url="${1:?Falta la URL}"
url="${url%/}"
sha="${2:-}"
fail=0

check() { # nombre, texto, patrón
    if printf '%s' "$2" | grep -Eiq "$3"; then
        echo "PASS  $1"
    else
        echo "FAIL  $1"
        fail=1
    fi
}

get() { curl -sS --max-time 20 "$@"; }

check "healthz responde" "$(get "$url/healthz")" '"status": "ok"'
if [ -n "$sha" ]; then
    check "versión $sha" "$(get "$url/healthz")" "\"version\": \"$(printf '%.12s' "$sha")"
fi

case "$url" in https://*)
    plain="http://${url#https://}"
    check "HTTP redirige a HTTPS" "$(get -I "$plain/admin/login/")" '^location: https://'
    ;;
esac

headers="$(get -D - -o /dev/null "$url/admin/login/")"
check "admin muestra login" "$headers" '^HTTP/[0-9.]+ 200'
check "CSP" "$headers" "^content-security-policy: .*default-src 'self'"
check "HSTS" "$headers" '^strict-transport-security: max-age=[1-9]'
check "frames bloqueados" "$headers" '^x-frame-options: DENY'
check "nosniff" "$headers" '^x-content-type-options: nosniff'
check "Permissions-Policy" "$headers" '^permissions-policy: .*camera=\(\)'
check "cookie CSRF Secure" "$headers" '^set-cookie: csrftoken=.*secure'

check "admin exige sesión" "$(get -I "$url/admin/")" '^location: /admin/login/'

missing="$(get -i "$url/ruta-inexistente-check")"
check "404 para ruta inexistente" "$missing" '^HTTP/[0-9.]+ 404'
if printf '%s' "$missing" | grep -Eiq 'traceback|URLconf|DEBUG = True'; then
    echo "FAIL  404 sin trazas"
    fail=1
else
    echo "PASS  404 sin trazas"
fi

exit "$fail"
