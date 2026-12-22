#!/usr/bin/env bash
# SOGo 6 client configuration API - functional test script
#
# Usage:
#   ./test_api_clientconfig.sh [OPTIONS] [base_url] [username] [password] [server_url]
#
# Defaults: http://localhost:5000/api/user/v1   sogo-tests1@example.org   http://localhost:5000

set -euo pipefail

usage() {
    cat <<USAGE
Usage: $(basename "$0") [OPTIONS] [base_url] [username] [password] [server_url]

Functional smoke tests for the client configuration REST API (profiles, DAVx5 link) and for the discovery of the mail
servers the REST server answers at its root, server_url, out of the API (autoconfig, Autodiscover).

OPTIONS:
  -h, --help  Show this help message and exit.

The profiles, the link and the discovery need the public settings of the domain (SOGO_D_IMAP_SERVER_PUBLIC,
SOGO_D_SMTP_SERVER_PUBLIC, SOGO_D_DAV_URL_PUBLIC). Without them, the script checks that nothing is given and that
every path answers its error.
USAGE
    exit 0
}

DEFAULT_BASE_URL="http://localhost:5000/api/user/v1"
DEFAULT_LOGIN="sogo-tests1@example.org"
DEFAULT_PASSWORD="sogo"
DEFAULT_SERVER_URL="http://localhost:5000"

for arg in "$@"; do
    [ "$arg" = "--help" ] || [ "$arg" = "-h" ] && usage
done

BASE="${1:-$DEFAULT_BASE_URL}"
USER="${2:-$DEFAULT_LOGIN}"
PASS="${3:-$DEFAULT_PASSWORD}"
SERVER="${4:-$DEFAULT_SERVER_URL}"

GREEN='\033[0;32m'; RED='\033[0;31m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m';  RESET='\033[0m'
PASS_COUNT=0
FAIL_COUNT=0

ok()   { echo -e "${GREEN}  [PASS]${RESET} $1"; PASS_COUNT=$((PASS_COUNT+1)); }
fail() { echo -e "${RED}  [FAIL]${RESET} $1"; FAIL_COUNT=$((FAIL_COUNT+1)); }
step() { echo -e "\n${CYAN}== $1 ==${RESET}"; }
info() { echo -e "${YELLOW}  ->${RESET} $1"; }

TMPFILE=$(mktemp)
HDRFILE=$(mktemp)
trap 'rm -f "$TMPFILE" "$HDRFILE"' EXIT

req() { curl -s -D "$HDRFILE" -o "$TMPFILE" -w "%{http_code}" "$@"; }
body() { cat "$TMPFILE"; }
extract() { body | jq -r "${1} // empty"; }
header() { grep -i "^$1:" "$HDRFILE" | head -1 | sed -E 's/^[^:]+:[[:space:]]*//; s/\r$//'; }

check_code() {
    local label="$1" got="$2" want="$3"
    [ "$got" = "$want" ] && ok "$label (HTTP $got)" || fail "$label - expected HTTP $want, got $got"
}
check_error_code() {
    local label="$1" want="$2"
    local code; code=$(extract '.error_code')
    [ "$code" = "$want" ] && ok "$label ($want)" || fail "$label - expected '$want', got '$code'"
}

AUTODISCOVER_SCHEMA="http://schemas.microsoft.com/exchange/autodiscover/outlook/responseschema/2006a"
autodiscover_body() {
    echo "<Autodiscover xmlns='http://schemas.microsoft.com/exchange/autodiscover/outlook/requestschema/2006'><Request><EMailAddress>$1</EMailAddress><AcceptableResponseSchema>$AUTODISCOVER_SCHEMA</AcceptableResponseSchema></Request></Autodiscover>"
}

echo "SOGo 6 client configuration API - functional tests"
echo "  Base URL : $BASE"
echo "  Server   : $SERVER"
echo "  User     : $USER"

step "1. Authentication"
CODE=$(req -X POST "$BASE/auth/login" -H "Content-Type: application/json"     --data "{\"username\": \"$USER\", \"password\": \"$PASS\"}")
check_code "POST /auth/login" "$CODE" "200"
TOKEN=$(extract '.data.jwt_token')
[ -n "$TOKEN" ] && ok "Token obtained" || { fail "No token"; exit 1; }
H_AUTH="Authorization: Bearer $TOKEN"

step "2. Clients of the user"
CODE=$(req "$BASE/client-configs" -H "$H_AUTH")
CONFIGURED=false
if [ "$CODE" = "200" ]; then
    CONFIGURED=true
    ok "GET /client-configs (HTTP 200)"
    [ "$(extract '[.data.clients[].client] | join(",")' | cut -c1-9)" = "ios,macos" ]         && ok "ios and macos offered" || fail "ios and macos not offered"
    MAIL_GIVEN=$(extract '.data.manual.mail.imap.host')
    DAV_GIVEN=$(extract '.data.manual.caldav.url')
    LINK=$(extract '[.data.clients[] | select(.client == "davx5") | .link][0]')
    if [ -n "$DAV_GIVEN" ]; then
        [[ "$LINK" == davx5://* || "$LINK" == caldav://* ]] && ok "DAVx5 link ($LINK)" || fail "DAVx5 link missing"
    else
        [ -z "$LINK" ] && ok "No DAVx5 link without DAV" || fail "DAVx5 link without DAV"
    fi
else
    check_code "GET /client-configs without public settings" "$CODE" "404"
    check_error_code "Nothing to configure" "S001701"
    info "No public setting in this domain: the profiles and the discovery are checked as refused only."
fi

step "3. Profile downloads, used once"
for CLIENT in ios macos; do
    CODE=$(req -X POST "$BASE/client-configs/$CLIENT/download" -H "$H_AUTH" -H "Content-Type: application/json" --data '{}')
    if $CONFIGURED; then
        check_code "POST /client-configs/$CLIENT/download" "$CODE" "200"
        URL=$(extract '.data.url')
        [ "$(extract '.data.expires_in')" = "300" ] && ok "Link lasts 300 s" || fail "Link duration"
        CODE=$(req "$URL")
        check_code "GET the $CLIENT profile (public)" "$CODE" "200"
        [[ "$(header Content-Type)" == application/x-apple-aspen-config* ]] && ok "Profile media type" || fail "Profile media type"
        ACCOUNTS=$(python3 -I -c 'import plistlib,sys; print(len(plistlib.loads(open(sys.argv[1],"rb").read())["PayloadContent"]))' "$TMPFILE" 2>/dev/null || echo 0)
        [ "$ACCOUNTS" -ge 1 ] && ok "$CLIENT profile holds $ACCOUNTS accounts" || fail "$CLIENT profile unreadable"
        CODE=$(req "$URL")
        check_code "GET the $CLIENT profile again" "$CODE" "404"
        check_error_code "Download used once" "S001703"
    else
        check_code "POST /client-configs/$CLIENT/download without public settings" "$CODE" "404"
        check_error_code "Nothing to configure" "S001701"
    fi
done
CODE=$(req -X POST "$BASE/client-configs/davx5/download" -H "$H_AUTH" -H "Content-Type: application/json" --data '{}')
check_code "POST /client-configs/davx5/download" "$CODE" "400"
check_error_code "DAVx5 is not a file" "S001702"
CODE=$(req -X POST "$BASE/client-configs/android/download" -H "$H_AUTH" -H "Content-Type: application/json" --data '{}')
check_code "POST /client-configs/android/download" "$CODE" "404"
check_error_code "Unknown client" "S001700"
CODE=$(req "$BASE/client-configs/downloads/not-a-token")
check_code "GET an unknown download" "$CODE" "404"
check_error_code "Unknown download" "S001703"
CODE=$(req "$BASE/client-configs")
check_code "GET /client-configs without token" "$CODE" "401"

step "4. Discovery, out of the API (autoconfig, Autodiscover)"
WANT="404"
$CONFIGURED && [ -n "$MAIL_GIVEN" ] && WANT="200"
CODE=$(req "$SERVER/mail/config-v1.1.xml?emailaddress=$USER")
check_code "GET autoconfig of the domain" "$CODE" "$WANT"
if [ "$WANT" = "200" ]; then
    python3 -I -c 'import sys,xml.etree.ElementTree as E; r=E.parse(sys.argv[1]).getroot(); assert r.find("emailProvider/incomingServer/hostname").text' "$TMPFILE"         && ok "autoconfig names the IMAP server" || fail "autoconfig unreadable"
fi
CODE=$(req -X POST "$SERVER/autodiscover/autodiscover.xml" -H "Content-Type: text/xml" --data "$(autodiscover_body "$USER")")
check_code "POST Autodiscover of the domain" "$CODE" "$WANT"
CODE=$(req "$SERVER/.well-known/autoconfig/mail/config-v1.1.xml?emailaddress=nodomain")
check_code "autoconfig of an address without domain" "$CODE" "404"
CODE=$(req "$SERVER/mail/config-v1.1.xml")
check_code "autoconfig without address" "$CODE" "404"
CODE=$(req -X POST "$SERVER/Autodiscover/Autodiscover.xml" -H "Content-Type: text/xml" --data "not xml")
check_code "Autodiscover of a body that is not XML" "$CODE" "400"
CODE=$(req -X POST "$SERVER/autodiscover/autodiscover.xml" -H "Content-Type: text/xml"     --data "<!DOCTYPE a [<!ENTITY e 'x'>]><Autodiscover><Request><EMailAddress>&e;</EMailAddress></Request></Autodiscover>")
check_code "Autodiscover with a document type" "$CODE" "400"

echo -e "\n================================================="
echo -e "  Results : ${GREEN}$PASS_COUNT passed${RESET}  ${RED}$FAIL_COUNT failed${RESET}"
echo -e "================================================="
[ "$FAIL_COUNT" -eq 0 ]
