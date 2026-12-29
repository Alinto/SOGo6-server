#!/usr/bin/env bash
# SOGo 6 Contact API - functional test script
#
# Usage:
#   ./test_api_contact.sh [OPTIONS] [base_url] [username] [password]
#
# Defaults: http://localhost:5000/api/user/v1   sogo-tests1@example.org   sogo

set -euo pipefail

usage() {
    cat <<EOF
Usage: $(basename "$0") [OPTIONS] [base_url] [username] [password]

Functional smoke tests for the SOGo 6 Contact REST API.

OPTIONS:
  -d          Delete mode: execute all DELETE operations at the end.
              Without this flag, DELETE steps are skipped so you can inspect
              the created data in the database.
  -i          Interactive mode: pause before each test section.
              Press SPACE to continue, Q to quit.
  -h, --help  Show this help message and exit.

POSITIONAL ARGUMENTS:
  base_url    API base URL  (default: http://localhost:5000/api/user/v1)
  username    Test account  (default: sogo-tests1@example.org)
  password    Password      (default: sogo)

The export and the shares of the address books need "contact" out of SOGO_D_FOLDER_DISABLE_EXPORT,
SOGO_D_FOLDER_DISABLE_SHARING and SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH, which the domains hold by default: it is
taken out of them through the admin API, as ADMIN_LOGIN with ADMIN_PASSWORD (default: admin, admin, of the
devcontainer), and the three lists given back when the run ends.

TEST COVERAGE:
   1  Authentication (login, token extraction)
   2  Address book CRUD (create, list, get, patch)
   3  Contact CRUD with sub-objects (create, flat get, field round-trip)
   4  Contact PATCH (partial update preserves other fields)
  4b  Contact inline photo (storage round-trip, type sniffing, SVG/HTML rejection)
   5  Full-text search
   6  Pagination (page/page_size + X-Pagination header)
   7  Sorting (sort_by + sort_order)
   8  Cross-book listing (GET /contacts spans all books)
   9  Error paths (unknown contact key, unknown address book)
  10  Recipient autocomplete (/contacts/autocomplete)
  11  Distribution lists (create, list, get, patch, error path)
  12  Conditional DELETE (only with -d): list, contact, then address book
  13  Sharing and ACL (cross-account, USER shares with LOGIN_2, LOGIN_3 without share):
        management by the owner, discovery and subscription, reading, creating, editing and
        deleting by right, the book itself kept to its owner, anyone, revocation, deletion
EOF
    exit 0
}

DEFAULT_BASE_URL="http://localhost:5000/api/user/v1"
DEFAULT_LOGIN="sogo-tests1@example.org"
DEFAULT_PASSWORD="sogo"

DO_DELETE=false
INTERACTIVE=false

for arg in "$@"; do
    [ "$arg" = "--help" ] && usage
done

while getopts "dih" opt; do
    case $opt in
        d) DO_DELETE=true ;;
        i) INTERACTIVE=true ;;
        h) usage ;;
        *) echo "Unknown option: -$OPTARG  (use -h for help)"; exit 1 ;;
    esac
done
shift $((OPTIND - 1))

BASE="${1:-$DEFAULT_BASE_URL}"
USER="${2:-$DEFAULT_LOGIN}"
PASS="${3:-$DEFAULT_PASSWORD}"

GREEN='\033[0;32m'; RED='\033[0;31m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m';  RESET='\033[0m'

PASS_COUNT=0; FAIL_COUNT=0

ok()   { echo -e "${GREEN}  [PASS]${RESET} $1"; PASS_COUNT=$((PASS_COUNT+1)); }
fail() { echo -e "${RED}  [FAIL]${RESET} $1"; FAIL_COUNT=$((FAIL_COUNT+1)); }
step() {
    echo -e "\n${CYAN}== $1 ==${RESET}"
    if $INTERACTIVE; then
        echo -e "${YELLOW}  Press SPACE to run this section, Q to quit...${RESET}"
        while IFS= read -r -s -n1 key; do
            if [[ "$key" == " " ]]; then break; fi
            if [[ "$key" == "q" || "$key" == "Q" ]]; then
                echo -e "\n${YELLOW}Interrupted.${RESET}"
                echo -e "  Results : ${GREEN}$PASS_COUNT passed${RESET}  ${RED}$FAIL_COUNT failed${RESET}"
                exit 0
            fi
        done
    fi
}
info() { echo -e "${YELLOW}  ->${RESET} $1"; }
skip() { echo -e "${YELLOW}  [SKIP]${RESET} $1 (run with -d to execute)"; }

TMPFILE=$(mktemp)
HDRFILE=$(mktemp)
trap 'rm -f "$TMPFILE" "$HDRFILE"' EXIT

req() {
    curl -s -D "$HDRFILE" -o "$TMPFILE" -w "%{http_code}" "$@"
}
body()    { cat "$TMPFILE"; }
extract() { body | jq -r "${1} // empty"; }

# Parse the X-Pagination response header (JSON) and return one of its fields.
pagination() {
    grep -i '^x-pagination:' "$HDRFILE" | head -1 \
        | sed -E 's/^[Xx]-[Pp]agination:[[:space:]]*//; s/\r$//' \
        | jq -r "${1} // empty"
}

check_code() {
    local label="$1" got="$2" want="$3"
    [ "$got" = "$want" ] && ok "$label (HTTP $got)" || fail "$label - expected HTTP $want, got $got"
}
check_error() {
    local label="$1"
    local code; code=$(body | jq -r '.error_code // empty')
    [ "$code" = "S000000" ] && ok "$label (S000000)" || fail "$label - error_code='$code'"
}
check_error_code() {
    local label="$1" want="$2"
    local code; code=$(body | jq -r '.error_code // empty')
    [ "$code" = "$want" ] && ok "$label ($want)" || fail "$label - expected '$want', got '$code'"
}
check_field() {
    local path="$1" want="$2"
    local got; got=$(body | jq -r "$path // empty")
    [ "$got" = "$want" ] && ok "$path = '$want'" || fail "$path - expected '$want', got '$got'"
}
check_not_empty() {
    local path="$1"
    local got; got=$(body | jq -r "$path // empty")
    [ -n "$got" ] && ok "$path is set ($got)" || fail "$path is empty"
}
check_count() {
    local label="$1" path="$2" want="$3"
    local got; got=$(body | jq -r "$path | length")
    [ "$got" = "$want" ] && ok "$label count=$want" || fail "$label - expected $want, got $got"
}
# Same as check_code, with several codes accepted: check_code_in <label> <got> <code>...
check_code_in() {
    local label="$1" got="$2" code
    shift 2
    for code in "$@"; do
        if [ "$got" = "$code" ]; then ok "$label (HTTP $got)"; return; fi
    done
    fail "$label - expected HTTP $*, got $got"
}
# Export runs as an Agent job: enqueue (202 + job_id), poll, download the result, then assert the
# Content-Type and a body marker ("@JSON@" = valid JSON). Requires a running worker.
check_export() {
    local label="$1" path="$2" accept="$3" ctype="$4" marker="$5"
    local code; code=$(req "$BASE$path" -H "$H_AUTH" -H "Accept: $accept")
    if [ "$code" != "202" ]; then fail "$label - enqueue HTTP $code"; return; fi
    local job_id; job_id=$(extract '.data.job_id')
    if [ -z "$job_id" ]; then fail "$label - no job_id"; return; fi
    local status; status=$(poll_job "$job_id")
    if [ "$status" != "success" ]; then fail "$label - job status='$status'"; return; fi
    local rfile; rfile=$(mktemp)
    code=$(curl -s -D "$HDRFILE" -o "$rfile" -w "%{http_code}" "$BASE/jobs/$job_id/result" -H "$H_AUTH")
    if [ "$code" != "200" ]; then fail "$label - result HTTP $code"; rm -f "$rfile"; return; fi
    if ! grep -iq "content-type:.*$ctype" "$HDRFILE"; then fail "$label - Content-Type not $ctype"; rm -f "$rfile"; return; fi
    if [ "$marker" = "@JSON@" ]; then
        jq -e . "$rfile" >/dev/null 2>&1 && ok "$label (async, valid JSON)" || fail "$label - invalid JSON"
    elif grep -q "$marker" "$rfile"; then ok "$label (async, $ctype)"; else fail "$label - missing '$marker'"; fi
    rm -f "$rfile"
}
# Map an export format token to its Accept header value.
accept_for() {
    case "$1" in
        vcard3) echo "text/vcard; version=3.0" ;;
        vcard4) echo "text/vcard; version=4.0" ;;
        ldif)   echo "text/ldif" ;;
        json)   echo "application/json" ;;
    esac
}
# Poll GET /jobs/<id> until terminal; echoes the final status (success/failure/canceled). Worker must run.
# Leaves the final job state in TMPFILE, so a caller can read .data.result right after.
poll_job() {
    local job_id="$1" status=""
    for _ in $(seq 1 60); do
        req "$BASE/jobs/$job_id" -H "$H_AUTH" >/dev/null
        status=$(extract '.data.status')
        { [ "$status" = "success" ] || [ "$status" = "failure" ] || [ "$status" = "canceled" ]; } && break
        sleep 1
    done
    echo "$status"
}
# Enqueue an export (Accept negotiates the format), poll, download the result document into $3.
# Returns non-zero (with a reason on stderr) on any failure.
export_to_file() {
    local path="$1" accept="$2" outfile="$3"
    local code; code=$(req "$BASE$path" -H "$H_AUTH" -H "Accept: $accept")
    [ "$code" = "202" ] || { echo "enqueue HTTP $code" >&2; return 1; }
    local job_id; job_id=$(extract '.data.job_id')
    [ -n "$job_id" ] || { echo "no job_id" >&2; return 1; }
    local status; status=$(poll_job "$job_id")
    [ "$status" = "success" ] || { echo "job status=$status" >&2; return 1; }
    code=$(curl -s -o "$outfile" -w "%{http_code}" "$BASE/jobs/$job_id/result" -H "$H_AUTH")
    [ "$code" = "200" ] || { echo "result HTTP $code" >&2; return 1; }
    return 0
}
# Enqueue an import (multipart upload), poll to a terminal state, echo the status.
# Leaves the final job state in TMPFILE so the caller can read .data.result counters.
import_and_wait() {
    local url="$1" file="$2"
    local code; code=$(req -X POST "$url" -H "$H_AUTH" -F "file=@$file")
    [ "$code" = "202" ] || { echo "enqueue:$code"; return; }
    local job_id; job_id=$(extract '.data.job_id')
    [ -n "$job_id" ] || { echo "nojob"; return; }
    poll_job "$job_id"
}
check_prefix() {
    local path="$1" want="$2"
    local got; got=$(body | jq -r "$path // empty")
    case "$got" in
        "$want"*) ok "$path starts with '$want'" ;;
        *) fail "$path - expected prefix '$want', got '${got:0:48}...'" ;;
    esac
}

if ! command -v jq &>/dev/null; then
    echo "jq is required (brew install jq)"; exit 1
fi

echo ""
echo -e "${CYAN}SOGo 6 Contact API - functional tests${RESET}"
echo -e "  Base URL : $BASE"
echo -e "  User     : $USER"
echo -e "  Deletes  : $(${DO_DELETE} && echo 'enabled (-d)' || echo 'disabled (omit -d to inspect DB)')"
echo -e "  Mode     : $(${INTERACTIVE} && echo 'interactive (-i)' || echo 'batch')"

# 1. LOGIN
step "1. Authentication"
info "Logs in and extracts the JWT token used by all subsequent requests."

CODE=$(req -X POST "$BASE/auth/login" \
    -H "Content-Type: application/json" \
    -d "{\"username\":\"$USER\",\"password\":\"$PASS\"}")
check_code "POST /auth/login" "$CODE" "200"

TOKEN=$(extract '.data.jwt_token')
if [ -z "$TOKEN" ]; then
    fail "Could not extract auth token"; echo "Response: $(body)"; exit 1
fi
ok "Token obtained"

H_AUTH="Authorization: Bearer $TOKEN"
H_JSON="Content-Type: application/json"

# The export of the address books, and their shares to users and to anyone, are refused while "contact" is in
# SOGO_D_FOLDER_DISABLE_EXPORT, SOGO_D_FOLDER_DISABLE_SHARING and SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH, which the
# domains hold by default. It is taken out of them through the admin API, as ADMIN_LOGIN with ADMIN_PASSWORD (default:
# admin, admin, of the devcontainer), and the three lists given back when the run ends.
ADMIN_BASE="${BASE%/user/v1}/admin/v1"
ADMIN_LOGIN="${ADMIN_LOGIN:-admin}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:-admin}"
MODULE_SETTINGS='["SOGO_D_FOLDER_DISABLE_EXPORT", "SOGO_D_FOLDER_DISABLE_SHARING", "SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH"]'
MODULE_SAVED=""

# Sets settings of USER_MODULE_SETTINGS through the admin API: in the own configuration of the domain of the user, else
# in the configuration every domain without one takes. Argument: the JSON object of the settings.
set_module_settings() {
    req -X PATCH "$MODULE_TARGET" -H "$H_ADMIN" -H "Content-Type: application/json" \
        -d "{\"settings\": {\"USER_MODULE_SETTINGS\": $1}}"
}

# Logs in to the admin API, the header of its token in H_ADMIN and the HTTP code in ADMIN_CODE: a token lasts 30
# minutes, which an interactive run can outlast.
admin_login() {
    ADMIN_CODE=$(req -X POST "$ADMIN_BASE/auth/login" -H "Content-Type: application/json" \
        -d "{\"username\":\"$ADMIN_LOGIN\",\"password\":\"$ADMIN_PASSWORD\"}")
    H_ADMIN="Authorization: Bearer $(extract '.data.jwt_token')"
}

# Gives the three lists back their values from before the run, with a new token of the admin API.
restore_module_settings() {
    admin_login
    [ -n "$MODULE_SAVED" ] && set_module_settings "$MODULE_SAVED" > /dev/null
    MODULE_SAVED=""
}

admin_login
check_code "POST admin /auth/login" "$ADMIN_CODE" "200"
MODULE_DOMAIN="${USER#*@}"
req "$ADMIN_BASE/config/domains/$MODULE_DOMAIN" -H "$H_ADMIN" > /dev/null
if [ "$(extract '.data.domain_name')" = "$MODULE_DOMAIN" ]; then
    MODULE_TARGET="$ADMIN_BASE/config/domains/$MODULE_DOMAIN"
    MODULE_PATH='.data.settings.USER_MODULE_SETTINGS'
else
    MODULE_TARGET="$ADMIN_BASE/config/domain-default"
    req "$MODULE_TARGET" -H "$H_ADMIN" > /dev/null
    MODULE_PATH='.data.USER_MODULE_SETTINGS'
fi
MODULE_SAVED=$(body | jq -c --argjson names "$MODULE_SETTINGS" \
    "($MODULE_PATH // {}) as \$s | reduce \$names[] as \$n ({}; .[\$n] = (\$s[\$n] // []))")
trap 'restore_module_settings; rm -f "$TMPFILE" "$HDRFILE"' EXIT
CODE=$(set_module_settings "$(jq -c 'map_values(. - ["contact"])' <<< "$MODULE_SAVED")")
check_code "PATCH admin domain: contact export and shares allowed (SOGO_D_FOLDER_DISABLE_*)" "$CODE" "200"

# 2. ADDRESS BOOK CRUD
step "2. Address book - create"
info "Creates a fresh address book that will hold all contacts created during this run."

CODE=$(req -X POST "$BASE/addressbooks" \
    -H "$H_JSON" -H "$H_AUTH" \
    -d '{"name": "Test Book", "description": "Created by functional test script"}')
check_code  "POST /addressbooks" "$CODE" "201"
check_error "POST /addressbooks error_code"
check_field ".data.name" "Test Book"
AB_KEY=$(extract '.data.key')
info "Address book key: $AB_KEY"

step "3. Address book - list"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH")
check_code  "GET /addressbooks" "$CODE" "200"
TOTAL=$(extract '.data.total_count')
info "Total address books: $TOTAL"
[ "$TOTAL" -ge 1 ] 2>/dev/null && ok "total_count >= 1" || fail "total_count=$TOTAL"

step "4. Address book - get + patch"
CODE=$(req "$BASE/addressbooks/$AB_KEY" -H "$H_AUTH")
check_code  "GET /addressbooks/$AB_KEY" "$CODE" "200"
check_field ".data.name" "Test Book"

CODE=$(req -X PATCH "$BASE/addressbooks/$AB_KEY" \
    -H "$H_JSON" -H "$H_AUTH" \
    -d '{"name": "Test Book (renamed)"}')
check_code  "PATCH /addressbooks/$AB_KEY" "$CODE" "200"
check_field ".data.name" "Test Book (renamed)"

# 3. CONTACT CRUD
step "5. Contact - create with sub-objects"
info "Creates a contact with emails, phones, addresses and a birthday. Verifies field round-trip."

CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" \
    -H "$H_JSON" -H "$H_AUTH" \
    -d '{
        "display_name": "John Doe",
        "first_name": "John",
        "last_name": "Doe",
        "organization": "Acme Corp",
        "job_title": "Engineer",
        "emails": [{"value": "john@acme.com", "types": ["work"], "pref": 1}],
        "phones": [{"number": "+33123456789", "types": ["cell"]}],
        "addresses": [{"street": "1 rue de Paris", "locality": "Paris", "postal_code": "75001", "country": "France", "types": ["home"]}],
        "categories": ["colleague"],
        "birthday": "1990-04-15"
    }')
check_code  "POST /addressbooks/$AB_KEY/contacts" "$CODE" "201"
check_error "POST contacts error_code"
check_field ".data.display_name" "John Doe"
check_field ".data.emails[0].value" "john@acme.com"
check_field ".data.phones[0].number" "+33123456789"
check_field ".data.addresses[0].locality" "Paris"
check_field ".data.birthday" "1990-04-15"
check_not_empty ".data.uid"
CT_KEY=$(extract '.data.key')
info "Contact key: $CT_KEY"

step "6. Contact - get by key (nested under address book)"
info "Fetches the contact via /addressbooks/<key>/contacts/<key>."
CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts/$CT_KEY" -H "$H_AUTH")
check_code  "GET /addressbooks/$AB_KEY/contacts/$CT_KEY" "$CODE" "200"
check_field ".data.display_name" "John Doe"
check_field ".data.organization" "Acme Corp"

# 4. CONTACT PATCH
step "7. Contact - patch (partial)"
info "Patches the note only; verifies the display name is preserved."
CODE=$(req -X PATCH "$BASE/addressbooks/$AB_KEY/contacts/$CT_KEY" \
    -H "$H_JSON" -H "$H_AUTH" \
    -d '{"note": "Met at conference"}')
check_code  "PATCH /addressbooks/$AB_KEY/contacts/$CT_KEY" "$CODE" "200"
check_field ".data.note" "Met at conference"
check_field ".data.display_name" "John Doe"
# A partial PATCH must not wipe fields it did not touch (regression: schema load_default).
check_field ".data.emails[0].value" "john@acme.com"
check_field ".data.phones[0].number" "+33123456789"

# Seed a few more contacts for search / pagination / sort
info "Seeding additional contacts (Alice Martin, Bob Acme, Zoe Last)."
for c in \
    '{"display_name":"Alice Martin","last_name":"Martin","organization":"Globex","emails":[{"value":"alice@globex.com"}]}' \
    '{"display_name":"Bob Acme","last_name":"Acme","organization":"Acme Corp"}' \
    '{"display_name":"Zoe Last","last_name":"Zzz"}' ; do
    req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" -d "$c" >/dev/null
done

# 4c. CONTACT PHOTOS (inline binary file storage)
step "7b. Contact - inline photo (storage, type sniffing, rejections)"
info "Stores a contact PHOTO as an inline data: URI; verifies it round-trips and that the stored"
info "type is sniffed from the bytes (not the declared label), and that unsafe values are rejected."

# A real 1x1 PNG (magic bytes 89 50 4E 47 ...), so the server sniffs it as image/png.
PNG_B64="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="

CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" \
    -d "{\"display_name\":\"Photo Holder\",\"last_name\":\"Holder\",\"photos\":[\"data:image/png;base64,$PNG_B64\"]}")
check_code   "POST contact with inline PNG photo" "$CODE" "201"
check_error  "photo contact error_code"
check_prefix ".data.photos[0]" "data:image/png;base64,"
PH_KEY=$(extract '.data.key')

info "The photo survives a fetch (resolved from storage back into a data: URI)."
CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts/$PH_KEY" -H "$H_AUTH")
check_code   "GET photo contact" "$CODE" "200"
check_prefix ".data.photos[0]" "data:image/png;base64,"

info "A mislabeled type (PNG bytes declared application/octet-stream) is re-typed from the content."
CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" \
    -d "{\"display_name\":\"Mislabeled Photo\",\"last_name\":\"Mislabeled\",\"photos\":[\"data:application/octet-stream;base64,$PNG_B64\"]}")
check_code   "POST contact with mislabeled photo type" "$CODE" "201"
check_prefix ".data.photos[0]" "data:image/png;base64,"

info "An SVG photo is rejected (script-bearing document, excluded from the allowlist)."
SVG_B64=$(printf '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>' | base64 | tr -d '\n')
CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" \
    -d "{\"display_name\":\"Bad SVG\",\"photos\":[\"data:image/svg+xml;base64,$SVG_B64\"]}")
check_code       "POST contact with SVG photo (rejected)" "$CODE" "415"
check_error_code "SVG photo error_code" "S000041"

info "A non-base64 data: URI (data:text/html) is rejected, never stored nor echoed back."
CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"display_name":"Bad HTML","photos":["data:text/html,<script>alert(1)</script>"]}')
check_code       "POST contact with non-image data: URI (rejected)" "$CODE" "415"
check_error_code "non-image photo error_code" "S000041"

info "An oversized photo (decoded > FILE_MAX_SIZE_KB) is rejected before storage."
BIG_PHOTO=$(mktemp); BIG_BODY=$(mktemp)
{ printf '\x89PNG\r\n\x1a\n'; head -c 2200000 /dev/zero; } | base64 | tr -d '\n' > "$BIG_PHOTO"
{ printf '{"display_name":"Big Photo","photos":["data:image/png;base64,'; cat "$BIG_PHOTO"; printf '"]}'; } > "$BIG_BODY"
CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" --data-binary "@$BIG_BODY")
check_code       "POST contact with oversized photo (rejected)" "$CODE" "413"
check_error_code "oversized photo error_code" "S000040"
rm -f "$BIG_PHOTO" "$BIG_BODY"

# 5. SEARCH
step "8. Contact - full-text search"
info "Searches for 'acme'; expects at least the two Acme Corp contacts."
CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts?search=acme" -H "$H_AUTH")
check_code "GET contacts?search=acme" "$CODE" "200"
FOUND=$(extract '.data.contacts | length')
info "Matches: $FOUND"
[ "$FOUND" -ge 2 ] 2>/dev/null && ok "search returned >= 2" || fail "search returned $FOUND"

# 6. PAGINATION
step "9. Contact - pagination (page_size=2)"
info "Requests the first page of size 2; checks the body holds 2 contacts and X-Pagination.total counts all."
CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts?page=1&page_size=2" -H "$H_AUTH")
check_code  "GET contacts?page=1&page_size=2" "$CODE" "200"
check_count "page body" ".data.contacts" "2"
PTOTAL=$(pagination '.total')
info "X-Pagination total: $PTOTAL"
[ "$PTOTAL" -ge 4 ] 2>/dev/null && ok "X-Pagination total >= 4" || fail "X-Pagination total=$PTOTAL"
req "$BASE/addressbooks/$AB_KEY/contacts?page=1&page_size=2&sort_by=display_name&sort_order=asc" -H "$H_AUTH" >/dev/null
P1=$(extract '.data.contacts[0].key')
req "$BASE/addressbooks/$AB_KEY/contacts?page=2&page_size=2&sort_by=display_name&sort_order=asc" -H "$H_AUTH" >/dev/null
P2=$(extract '.data.contacts[0].key')
[ -n "$P1" ] && [ -n "$P2" ] && [ "$P1" != "$P2" ] && ok "page 2 differs from page 1" || fail "page 2 ('$P2') == page 1 ('$P1')"

# 7. SORT
step "10. Contact - sort by last_name desc"
info "Sorts descending by last_name; expects 'Zzz' (Zoe Last) first."
CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts?sort_by=last_name&sort_order=desc&page_size=20" -H "$H_AUTH")
check_code "GET contacts?sort_by=last_name&sort_order=desc" "$CODE" "200"
FIRST=$(extract '.data.contacts[0].last_name')
info "First last_name: $FIRST"
[ "$FIRST" = "Zzz" ] && ok "desc sort puts Zzz first" || fail "expected Zzz first, got '$FIRST'"

CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts?sort_by=last_name&sort_order=asc&page_size=20" -H "$H_AUTH")
ASC_LAST=$(extract '.data.contacts[-1].last_name')
[ "$ASC_LAST" = "Zzz" ] && ok "asc sort puts Zzz last" || fail "expected Zzz last in asc, got '$ASC_LAST'"

# 8. CROSS-BOOK LISTING
step "11. Contact - cross-book listing (GET /contacts)"
info "Lists contacts across every address book; total should cover all seeded contacts."
CODE=$(req "$BASE/contacts?page_size=50" -H "$H_AUTH")
check_code "GET /contacts" "$CODE" "200"
ALL=$(extract '.data.contacts | length')
info "Contacts across all books: $ALL"
[ "$ALL" -ge 4 ] 2>/dev/null && ok "cross-book listing >= 4" || fail "cross-book listing=$ALL"

# 9. ERROR PATHS
step "12. Error paths"
info "Unknown contact key -> 404 S000703; unknown address book -> 404 S000701."
CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts/does-not-exist" -H "$H_AUTH")
check_code       "GET /addressbooks/$AB_KEY/contacts/does-not-exist" "$CODE" "404"
check_error_code "unknown contact error_code" "S000703"

CODE=$(req "$BASE/addressbooks/does-not-exist" -H "$H_AUTH")
check_code       "GET /addressbooks/does-not-exist" "$CODE" "404"
check_error_code "unknown address book error_code" "S000701"

# 10. AUTOCOMPLETE
step "13. Contact - recipient autocomplete"
info "Self-contained: a probe contact is created just before each query (robust to a clean DB)."
req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"display_name":"Zorglub Probe","emails":[{"value":"zorglub@probe.test"}]}' >/dev/null
CODE=$(req "$BASE/contacts/autocomplete?q=zorglub" -H "$H_AUTH")
check_code "GET /contacts/autocomplete?q=zorglub" "$CODE" "200"
SUGG=$(extract '.data.suggestions | length')
info "Suggestions: $SUGG"
[ "$SUGG" -ge 1 ] 2>/dev/null && ok "autocomplete returned >= 1 suggestion" || fail "autocomplete returned $SUGG"
check_not_empty ".data.suggestions[0].email"
check_not_empty ".data.suggestions[0].contact_key"
check_not_empty ".data.suggestions[0].address_book.key"
check_not_empty ".data.suggestions[0].address_book.name"

CODE=$(req "$BASE/contacts/autocomplete?q=a" -H "$H_AUTH")
check_code "GET /contacts/autocomplete?q=a (below min length)" "$CODE" "200"
SUGG=$(extract '.data.suggestions | length')
[ "$SUGG" = "0" ] && ok "too-short query returns 0 suggestions" || fail "expected 0, got $SUGG"

info "Interior email segment must be searchable (Postgres lexes a whole email as one token)."
req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"display_name":"Marie Curie","emails":[{"value":"marie.curie77@lab.test"}]}' >/dev/null
CODE=$(req "$BASE/contacts/autocomplete?q=curie77" -H "$H_AUTH")
check_code "GET /contacts/autocomplete?q=curie77 (interior email segment)" "$CODE" "200"
SUGG=$(extract '.data.suggestions | length')
[ "$SUGG" -ge 1 ] 2>/dev/null && ok "interior email segment matches" || fail "interior segment returned $SUGG"

# 11. DISTRIBUTION LISTS
step "14. Distribution list - create"
info "Creates a probe member, then a list referencing two contacts; checks member_count round-trip."
req -X POST "$BASE/addressbooks/$AB_KEY/contacts" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"display_name":"List Member Two","emails":[{"value":"member2@list.test"}]}' >/dev/null
LM2=$(extract '.data.key')

CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/lists" -H "$H_JSON" -H "$H_AUTH" \
    -d "{\"name\":\"Project Team\",\"description\":\"Functional test list\",\"members\":[\"$CT_KEY\",\"$LM2\"]}")
check_code  "POST /addressbooks/$AB_KEY/lists" "$CODE" "201"
check_error "POST lists error_code"
check_field ".data.name" "Project Team"
check_field ".data.member_count" "2"
check_not_empty ".data.key"
LIST_KEY=$(extract '.data.key')
info "List key: $LIST_KEY"

info "A list member must be a contact of the book: a bogus member key is rejected with S000714."
CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/lists" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"name":"Bad List","members":["does-not-exist"]}')
check_code       "POST lists with invalid member" "$CODE" "422"
check_error_code "invalid member error_code" "S000714"

step "15. Distribution list - collection + get by key"
CODE=$(req "$BASE/addressbooks/$AB_KEY/lists" -H "$H_AUTH")
check_code "GET /addressbooks/$AB_KEY/lists" "$CODE" "200"
LCOUNT=$(extract '.data.lists | length')
info "Lists in book: $LCOUNT"
[ "$LCOUNT" -ge 1 ] 2>/dev/null && ok "list collection >= 1" || fail "list collection=$LCOUNT"

CODE=$(req "$BASE/addressbooks/$AB_KEY/lists/$LIST_KEY" -H "$H_AUTH")
check_code  "GET /addressbooks/$AB_KEY/lists/$LIST_KEY" "$CODE" "200"
check_field ".data.member_count" "2"
check_count "members" ".data.members" "2"

info "A distribution list must surface in autocomplete with type=list, member_count and resolved members."
info "Assertions target this run's list ($LIST_KEY): autocomplete is transverse and may match other lists."
CODE=$(req "$BASE/contacts/autocomplete?q=Project" -H "$H_AUTH")
check_code "GET /contacts/autocomplete?q=Project" "$CODE" "200"
LSUG=$(body | jq -r --arg k "$LIST_KEY" '.data.suggestions[] | select(.type=="list" and .list_key==$k) | .member_count')
[ "$LSUG" = "2" ] && ok "list suggestion has member_count=2" || fail "list suggestion member_count='$LSUG'"
LMEM=$(body | jq -r --arg k "$LIST_KEY" '.data.suggestions[] | select(.type=="list" and .list_key==$k) | .members[0].email // empty')
[ -n "$LMEM" ] && ok "list members are resolved with an email ($LMEM)" || fail "list members not resolved"

step "15b. Distribution list - deleting a member contact drops it from the list"
info "Deletes member LM2; the list must lose it (member_count 2 -> 1) without an explicit list edit."
CODE=$(req -X DELETE "$BASE/addressbooks/$AB_KEY/contacts/$LM2" -H "$H_AUTH")
check_code "DELETE member contact $LM2" "$CODE" "200"
CODE=$(req "$BASE/addressbooks/$AB_KEY/lists/$LIST_KEY" -H "$H_AUTH")
check_code  "GET list after member deletion" "$CODE" "200"
check_field ".data.member_count" "1"

step "16. Distribution list - patch (rename + membership replacement)"
info "Renames the list and replaces its membership; then a name-only PATCH must keep that membership."
CODE=$(req -X PATCH "$BASE/addressbooks/$AB_KEY/lists/$LIST_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d "{\"name\":\"Core Team\",\"members\":[\"$CT_KEY\"]}")
check_code  "PATCH /addressbooks/$AB_KEY/lists/$LIST_KEY" "$CODE" "200"
check_field ".data.name" "Core Team"
check_field ".data.member_count" "1"

CODE=$(req -X PATCH "$BASE/addressbooks/$AB_KEY/lists/$LIST_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"name":"Final Team"}')
check_code  "PATCH list name only" "$CODE" "200"
check_field ".data.name" "Final Team"
check_field ".data.member_count" "1"  # a name-only PATCH must not wipe the membership

step "17. Distribution list - error path"
info "Unknown list key -> 404 S000710."
CODE=$(req "$BASE/addressbooks/$AB_KEY/lists/does-not-exist" -H "$H_AUTH")
check_code       "GET /addressbooks/$AB_KEY/lists/does-not-exist" "$CODE" "404"
check_error_code "unknown list error_code" "S000710"

# 12. EXPORT - all formats x all endpoints
step "18. Export - every format on book / contact / list endpoints"
info "Each of the 3 export endpoints x {vcard3, vcard4, ldif, json}; plus the group-card bundling and the 406 path."
for entry in "book:/addressbooks/$AB_KEY/export" \
             "contact:/addressbooks/$AB_KEY/contacts/$CT_KEY/export" \
             "list:/addressbooks/$AB_KEY/lists/$LIST_KEY/export"; do
    name="${entry%%:*}"; path="${entry#*:}"
    check_export "$name vCard 3.0" "$path" "$(accept_for vcard3)" "text/vcard"       "VERSION:3.0"
    check_export "$name vCard 4.0" "$path" "$(accept_for vcard4)" "text/vcard"       "VERSION:4.0"
    check_export "$name LDIF"      "$path" "$(accept_for ldif)"   "text/ldif"        "objectClass"
    check_export "$name JSON"      "$path" "$(accept_for json)"   "application/json" "@JSON@"
done
# Book export bundles the distribution list as a group card; unsupported Accept is 406 (synchronous, at enqueue).
GROUP_FILE=$(mktemp)
if export_to_file "/addressbooks/$AB_KEY/export" "text/vcard; version=3.0" "$GROUP_FILE"; then
    grep -q "X-ADDRESSBOOKSERVER-KIND:group" "$GROUP_FILE" && ok "book export bundles the list as a group card" \
        || fail "book export is missing the group card"
else
    fail "book export (group card) did not complete"
fi
rm -f "$GROUP_FILE"
CODE=$(req "$BASE/addressbooks/$AB_KEY/export" -H "$H_AUTH" -H "Accept: application/xml")
check_code "export with unsupported Accept -> 406" "$CODE" "406"
check_error_code "unsupported export format error_code" "S000715"

# 13. IMPORT - all formats
step "19. Import - book import (creates a book) for every format + per-entity upsert"
info "Import / export are async Agent jobs (202 + job_id): for each format, export the book, import it as a NEW book, read the counters from the job result, then drop it. Requires a running worker."
for fmt in vcard3 vcard4 ldif json; do
    EXPORT_FILE=$(mktemp)
    if ! export_to_file "/addressbooks/$AB_KEY/export" "$(accept_for $fmt)" "$EXPORT_FILE"; then
        fail "book export ($fmt) did not complete"; rm -f "$EXPORT_FILE"; continue
    fi
    STATUS=$(import_and_wait "$BASE/addressbooks/import?format=$fmt" "$EXPORT_FILE")
    if [ "$STATUS" != "success" ]; then fail "book import ($fmt) job status='$STATUS'"; rm -f "$EXPORT_FILE"; continue; fi
    ok "book import ($fmt) job completed"
    NEWK=$(extract '.data.result.addressbook_key'); INS=$(extract '.data.result.contacts_inserted')
    { [ -n "$INS" ] && [ "$INS" -ge 1 ]; } && ok "book import ($fmt) inserted $INS contacts" \
        || fail "book import ($fmt) inserted none ($INS)"
    [ -n "$NEWK" ] && req -X DELETE "$BASE/addressbooks/$NEWK" -H "$H_AUTH" >/dev/null   # drop the transient book
    rm -f "$EXPORT_FILE"
done
# Per-entity import + uid upsert idempotence: vCard contacts into a fresh book, then re-import = updates.
EXPORT_FILE=$(mktemp)
export_to_file "/addressbooks/$AB_KEY/export" "$(accept_for vcard3)" "$EXPORT_FILE" || fail "export (upsert target) did not complete"
STATUS=$(import_and_wait "$BASE/addressbooks/import?format=vcard3" "$EXPORT_FILE")
[ "$STATUS" = "success" ] && ok "POST /addressbooks/import (target for upsert) job completed" \
    || fail "import (upsert target) job status='$STATUS'"
IMP_KEY=$(extract '.data.result.addressbook_key')
STATUS=$(import_and_wait "$BASE/addressbooks/$IMP_KEY/contacts/import?format=vcard3" "$EXPORT_FILE")
[ "$STATUS" = "success" ] && ok "POST .../contacts/import (re-run -> upsert) job completed" \
    || fail "contacts/import (upsert) job status='$STATUS'"
UPD=$(extract '.data.result.contacts_updated'); INS2=$(extract '.data.result.contacts_inserted')
{ [ -n "$UPD" ] && [ "$UPD" -ge 1 ] && [ "$INS2" = "0" ]; } \
    && ok "contacts/import upserts by uid (updated=$UPD, inserted=0)" \
    || fail "contacts/import not idempotent (updated='$UPD' inserted='$INS2')"
rm -f "$EXPORT_FILE"
# JSON single-contact round-trip: export one contact as JSON, import it into the book (upsert by uid).
CT_JSON=$(mktemp)
export_to_file "/addressbooks/$AB_KEY/contacts/$CT_KEY/export" "application/json" "$CT_JSON" || fail "single-contact export did not complete"
STATUS=$(import_and_wait "$BASE/addressbooks/$IMP_KEY/contacts/import?format=json" "$CT_JSON")
[ "$STATUS" = "success" ] && ok "POST .../contacts/import (JSON single contact) job completed" \
    || fail "contacts/import (JSON single) job status='$STATUS'"
rm -f "$CT_JSON"
# LDIF list import into the book.
LST_LDIF=$(mktemp)
export_to_file "/addressbooks/$AB_KEY/lists/$LIST_KEY/export" "text/ldif" "$LST_LDIF" || fail "single-list export did not complete"
STATUS=$(import_and_wait "$BASE/addressbooks/$IMP_KEY/lists/import?format=ldif" "$LST_LDIF")
[ "$STATUS" = "success" ] && ok "POST .../lists/import (LDIF list) job completed" \
    || fail "lists/import (LDIF) job status='$STATUS'"
rm -f "$LST_LDIF"

step "19b. Import - error paths"
info "Rejects: missing file part, unknown ?format, unparseable document, oversized payload."

# Missing 'file' part in the multipart body -> 422 (the upload schema requires it).
CODE=$(req -X POST "$BASE/addressbooks/import?format=json" -H "$H_AUTH" -F "notfile=x")
check_code "POST /addressbooks/import (no file part) -> 422" "$CODE" "422"

# Unknown ?format -> 422 (query OneOf validation, before the body is read).
ANY_DOC=$(mktemp); echo '{"contacts":[],"lists":[]}' > "$ANY_DOC"
CODE=$(req -X POST "$BASE/addressbooks/import?format=xml" -H "$H_AUTH" -F "file=@$ANY_DOC")
check_code "POST /addressbooks/import (bad ?format) -> 422" "$CODE" "422"

# Unparseable document: parsing happens worker-side, so the upload is accepted (202) and the job then
# ends in 'failure'. JSON makes the failure deterministic.
BAD_DOC=$(mktemp); printf 'not json at all {{{' > "$BAD_DOC"
CODE=$(req -X POST "$BASE/addressbooks/import?format=json" -H "$H_AUTH" -F "file=@$BAD_DOC")
check_code "POST /addressbooks/import (corrupt json, enqueue) -> 202" "$CODE" "202"
BAD_IMP_JOB=$(extract '.data.job_id')
if [ -n "$BAD_IMP_JOB" ]; then
    STATUS=$(poll_job "$BAD_IMP_JOB")
    [ "$STATUS" = "failure" ] && ok "corrupt-json import job failed as expected" \
        || fail "corrupt-json import status='$STATUS' (expected failure)"
    BAD_IMP_ERR=$(extract '.data.error')
    [ -n "$BAD_IMP_ERR" ] && ok "failed import job exposes an error message" || fail "failed import job has no error message"
else
    fail "corrupt-json import returned no job_id"
fi

# Oversized payload (> IMPORT_MAX_BYTES / the WSGI cap) -> 413.
BIG_DOC=$(mktemp); head -c $((11 * 1024 * 1024)) /dev/zero > "$BIG_DOC"
CODE=$(req -X POST "$BASE/addressbooks/import?format=json" -H "$H_AUTH" -F "file=@$BIG_DOC")
check_code "POST /addressbooks/import (too large) -> 413" "$CODE" "413"
rm -f "$ANY_DOC" "$BAD_DOC" "$BIG_DOC"

step "19c. Distribution list - soft delete (always runs)"
info "A throwaway list is created then deleted; a subsequent fetch must 404 (soft delete)."
CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/lists" -H "$H_JSON" -H "$H_AUTH" -d '{"name":"Throwaway List"}')
check_code "POST throwaway list -> 201" "$CODE" "201"
TW_KEY=$(extract '.data.key')
CODE=$(req -X DELETE "$BASE/addressbooks/$AB_KEY/lists/$TW_KEY" -H "$H_AUTH")
check_code "DELETE throwaway list -> 200" "$CODE" "200"
CODE=$(req "$BASE/addressbooks/$AB_KEY/lists/$TW_KEY" -H "$H_AUTH")
check_code "GET deleted throwaway list -> 404" "$CODE" "404"

# 14. CONDITIONAL DELETE
step "N1. Edge - display_name is derived (or defaulted) when omitted"
info "vCard requires an FN. When display_name is omitted the server derives it from the name parts / organization / nickname, falling back to a default; it never persists an empty FN."

# Organization-only contact: FN is derived from the organization.
CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" \
    -H "$H_JSON" -H "$H_AUTH" \
    -d '{"organization": "Acme Inc"}')
check_code  "POST contact org-only (FN derived)" "$CODE" "201"
check_field ".data.display_name" "Acme Inc"

# No name parts at all: FN falls back to the default placeholder, still non-empty.
CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" \
    -H "$H_JSON" -H "$H_AUTH" \
    -d '{"emails": [{"value": "anon@example.com"}]}')
check_code  "POST contact with no name parts (FN defaulted)" "$CODE" "201"
check_field ".data.display_name" "Unnamed Contact"


step "N2. Negative/edge - multi-valued sub-objects round-trip every item, not just the first"
info "Two emails, two phones, two addresses: each item must survive the create, guarding against a silent truncation to [0]."

CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" \
    -H "$H_JSON" -H "$H_AUTH" \
    -d '{
        "display_name": "Multi Valued",
        "emails":    [{"value": "first@x.com", "types": ["work"]}, {"value": "second@x.com", "types": ["home"]}],
        "phones":    [{"number": "+33100000001", "types": ["work"]}, {"number": "+33100000002", "types": ["cell"]}],
        "addresses": [{"locality": "Paris"}, {"locality": "Lyon"}]
    }')
check_code  "POST contact multi-valued" "$CODE" "201"
check_count "contact emails"    ".data.emails"    "2"
check_count "contact phones"    ".data.phones"    "2"
check_count "contact addresses" ".data.addresses" "2"
check_field ".data.emails[1].value"       "second@x.com"
check_field ".data.phones[1].number"      "+33100000002"
check_field ".data.addresses[1].locality" "Lyon"
MULTI_KEY=$(extract '.data.key')
info "Multi-valued contact key: $MULTI_KEY"


step "N3. Negative - request validation and scoping errors"
info "Too-short search, missing book, wrong content-type and unknown keys must all be rejected with the right 4xx, never a 500 or a silent success."

CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts?search=a" -H "$H_AUTH")
check_code "GET contacts ?search=a (too short)" "$CODE" "422"

CODE=$(req -X POST "$BASE/addressbooks/does-not-exist/contacts" \
    -H "$H_JSON" -H "$H_AUTH" -d '{"display_name": "Orphan"}')
check_code       "POST contact in unknown book -> 404" "$CODE" "404"
check_error_code "POST contact in unknown book error_code" "S000701"

CODE=$(req -X POST "$BASE/addressbooks/does-not-exist/lists" \
    -H "$H_JSON" -H "$H_AUTH" -d '{"name": "Orphan List"}')
check_code "POST list in unknown book -> 404" "$CODE" "404"

CODE=$(req -X POST "$BASE/addressbooks/$AB_KEY/contacts" \
    -H "Content-Type: text/plain" -H "$H_AUTH" -d 'display_name=NotJson')
check_code       "POST contact with non-JSON content-type -> 400" "$CODE" "400"
check_error_code "POST contact non-JSON content-type error_code" "S000205"

CODE=$(req -X PATCH "$BASE/addressbooks/$AB_KEY/contacts/does-not-exist" \
    -H "$H_JSON" -H "$H_AUTH" -d '{"display_name": "x"}')
check_code "PATCH /contacts/unknown -> 404" "$CODE" "404"
CODE=$(req -X DELETE "$BASE/addressbooks/$AB_KEY/contacts/does-not-exist" -H "$H_AUTH")
check_code "DELETE /contacts/unknown -> 404" "$CODE" "404"
CODE=$(req -X PATCH "$BASE/addressbooks/$AB_KEY/lists/does-not-exist" \
    -H "$H_JSON" -H "$H_AUTH" -d '{"name": "x"}')
check_code "PATCH /lists/unknown -> 404" "$CODE" "404"
CODE=$(req -X DELETE "$BASE/addressbooks/$AB_KEY/lists/does-not-exist" -H "$H_AUTH")
check_code "DELETE /lists/unknown -> 404" "$CODE" "404"


# SHARING AND ACL
#
# USER owns the address book, LOGIN_2 is the user it is shared with, LOGIN_3 has no share of its own. A share gives
# four rights, each one on its own as the roles of SOGo 5: can_view reads the contacts and lists,
# can_create_objects creates them and can_erase_objects deletes them, with or without can_view, can_edit_objects
# writes them, along with can_view. The book itself, its description and its deletion stay its owner's; the user
# names it for itself only. The domain of USER must allow the address book shares to users
# and to anyone: "contact" left out of SOGO_D_FOLDER_DISABLE_SHARING and SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH.

LOGIN_2="sogo-tests2@example.org"
LOGIN_3="sogo-tests3@example.org"

# Replaces every share of an address book of USER by one for LOGIN_2 and prints the HTTP code:
# cacl_share <book> <can_view> <can_create> <can_edit> <can_erase> [subscribe]
cacl_share() {
    req -X PUT "$BASE/addressbooks/$1/share" -H "$H_JSON" -H "$H_AUTH" \
        -d "[{\"c_email\": \"$LOGIN_2\", \"uid\": \"$LOGIN_2\", \"user_class\": \"user\", \"subscribe\": ${6:-false},
              \"rights\": {\"can_view\": $2, \"can_create_objects\": $3, \"can_edit_objects\": $4,
                          \"can_erase_objects\": $5}}]"
}

# Creates a contact of USER in a book and prints its key: cacl_contact <book> <display name>
cacl_contact() {
    req -X POST "$BASE/addressbooks/$1/contacts" -H "$H_JSON" -H "$H_AUTH" \
        -d "{\"display_name\": \"$2\", \"emails\": [{\"value\": \"acl.contact@acl.test\"}]}" > /dev/null
    extract '.data.key'
}

# Sends a request as LOGIN_2 and checks its HTTP code: cacl_as_2 <label> <code> <method> <path> [JSON body]
cacl_as_2() {
    if [ -n "${5:-}" ]; then
        CODE=$(req -X "$3" "$BASE/$4" -H "$H_JSON" -H "$H_AUTH_2" -d "$5")
    else
        CODE=$(req -X "$3" "$BASE/$4" -H "$H_AUTH_2")
    fi
    check_code "$1" "$CODE" "$2"
}

# Number of address books of a key in the last address book listing: cacl_books <key>
cacl_books() { body | jq -r --arg k "$1" '[.data.addressbooks[]? | select(.key == $k)] | length'; }

# Number of contacts of a key in the last contact listing: cacl_contacts <key>
cacl_contacts() { body | jq -r --arg k "$1" '[.data.contacts[]? | select(.key == $k)] | length'; }


step "S1. Sharing - setup"
info "LOGIN_2 and LOGIN_3 sign in; USER creates the shared address book, a contact and a list holding it."

for CACL_LOGIN in 2 3; do
    [ "$CACL_LOGIN" = "2" ] && CACL_USER="$LOGIN_2" || CACL_USER="$LOGIN_3"
    CODE=$(req -X POST "$BASE/auth/login" -H "Content-Type: application/json" \
        -d "{\"username\":\"$CACL_USER\",\"password\":\"$DEFAULT_PASSWORD\"}")
    check_code "POST /auth/login (LOGIN_$CACL_LOGIN)" "$CODE" "200"
    [ -n "$(extract '.data.jwt_token')" ] || { fail "Could not extract the LOGIN_$CACL_LOGIN token"; exit 1; }
    [ "$CACL_LOGIN" = "2" ] && H_AUTH_2="Authorization: Bearer $(extract '.data.jwt_token')" \
        || H_AUTH_3="Authorization: Bearer $(extract '.data.jwt_token')"
done

CODE=$(req -X POST "$BASE/addressbooks" -H "$H_JSON" -H "$H_AUTH" -d '{"name": "ACL Book", "description": "ACL notes"}')
check_code "POST /addressbooks (ACL Book)" "$CODE" "201"
CACL_BOOK=$(extract '.data.key')
CACL_CT=$(cacl_contact "$CACL_BOOK" "ACL Contact")
CODE=$(req -X POST "$BASE/addressbooks/$CACL_BOOK/lists" -H "$H_JSON" -H "$H_AUTH" \
    -d "{\"name\": \"ACL List\", \"members\": [\"$CACL_CT\"]}")
check_code "POST /lists (ACL List)" "$CODE" "201"
CACL_LIST=$(extract '.data.key')
for CACL_KEY in "$CACL_BOOK" "$CACL_CT" "$CACL_LIST"; do
    [ -n "$CACL_KEY" ] || { fail "ACL setup: an object was not created"; exit 1; }
done
ok "ACL address book, contact and list created"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_AUTH")
[ "$(extract '.error_code')" = "S000000" ] \
    && ok "address book sharing enabled for the domain of USER" \
    || fail "address book sharing refused for the domain of USER ($(extract '.error_code')): the sharing steps cannot pass"


step "S2. Sharing - management by the owner"
info "USER lists, grants (PATCH), replaces (PUT: the users left out lose their share) and grants full rights (POST). Sharing with oneself is refused; LOGIN_2 manages no share of a book it does not own; LOGIN_3, without share, does not see it."

CODE=$(req "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_AUTH")
check_code "GET share of a new address book" "$CODE" "200"
check_count "shares of a new address book" ".data" "0"

CODE=$(req -X PATCH "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_JSON" -H "$H_AUTH" \
    -d "[{\"c_email\": \"$LOGIN_2\", \"uid\": \"$LOGIN_2\", \"user_class\": \"user\",
          \"rights\": {\"can_view\": true, \"can_create_objects\": false, \"can_edit_objects\": true,
                      \"can_erase_objects\": false}}]")
check_code "PATCH share (grant LOGIN_2)" "$CODE" "200"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_AUTH")
check_count "shares after the grant" ".data" "1"
check_field ".data[0].uid" "$LOGIN_2"
CACL_RIGHTS=$(body | jq -r '.data[0].rights | "\(.can_view) \(.can_create_objects) \(.can_edit_objects) \(.can_erase_objects)"')
[ "$CACL_RIGHTS" = "true false true false" ] && ok "rights granted as sent" || fail "rights granted: '$CACL_RIGHTS'"

CODE=$(req -X PATCH "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_JSON" -H "$H_AUTH" \
    -d "[{\"c_email\": \"$USER\", \"uid\": \"$USER\", \"user_class\": \"user\",
          \"rights\": {\"can_view\": true, \"can_create_objects\": false, \"can_edit_objects\": false,
                      \"can_erase_objects\": false}}]")
check_code "PATCH share with the owner itself" "$CODE" "400"
check_error_code "share with oneself" "S001102"

CACL_FULL_BODY="[{\"c_email\": \"$LOGIN_2\", \"uid\": \"$LOGIN_2\", \"user_class\": \"user\", \"rights\": {\"can_view\": true, \"can_create_objects\": true, \"can_edit_objects\": true, \"can_erase_objects\": true}}]"
cacl_as_2 "GET share as LOGIN_2 (not the owner)" "403" GET "addressbooks/$CACL_BOOK/share"
cacl_as_2 "PATCH share as LOGIN_2" "403" PATCH "addressbooks/$CACL_BOOK/share" "$CACL_FULL_BODY"
cacl_as_2 "PUT share as LOGIN_2" "403" PUT "addressbooks/$CACL_BOOK/share" "[]"
cacl_as_2 "POST share as LOGIN_2" "403" POST "addressbooks/$CACL_BOOK/share" "$CACL_FULL_BODY"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_AUTH_3")
check_code "GET share as LOGIN_3 (no share)" "$CODE" "404"

CODE=$(req -X PUT "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_JSON" -H "$H_AUTH" \
    -d "[{\"c_email\": \"$LOGIN_3\", \"uid\": \"$LOGIN_3\", \"user_class\": \"user\",
          \"rights\": {\"can_view\": true, \"can_create_objects\": false, \"can_edit_objects\": false,
                      \"can_erase_objects\": false}}]")
check_code "PUT share (LOGIN_3 only)" "$CODE" "200"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_AUTH")
check_count "shares after PUT" ".data" "1"
check_field ".data[0].uid" "$LOGIN_3"

CODE=$(req -X POST "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_JSON" -H "$H_AUTH" \
    -d "[{\"c_email\": \"$LOGIN_2\", \"uid\": \"$LOGIN_2\", \"user_class\": \"user\",
          \"rights\": {\"can_view\": false, \"can_create_objects\": false, \"can_edit_objects\": false,
                      \"can_erase_objects\": false}}]")
check_code "POST share (full rights to LOGIN_2)" "$CODE" "200"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_AUTH")
check_count "shares after POST (LOGIN_3 kept)" ".data" "2"
CACL_RIGHTS=$(body | jq -r --arg u "$LOGIN_2" '.data[]? | select(.uid == $u) | .rights | "\(.can_view) \(.can_create_objects) \(.can_edit_objects) \(.can_erase_objects)"')
[ "$CACL_RIGHTS" = "true true true true" ] && ok "POST grants every right" || fail "POST granted '$CACL_RIGHTS'"


step "S3. Sharing - discovery and subscription"
info "A book shared with LOGIN_2 is offered in /shared-addressbooks/<owner>, and in /addressbooks once LOGIN_2 subscribes to it (or when the share subscribes it). LOGIN_3, without share, neither finds it nor reaches its contacts."

CODE=$(cacl_share "$CACL_BOOK" true false false false)
check_code "share can_view, not subscribed" "$CODE" "200"
CODE=$(req "$BASE/shared-addressbooks/$USER" -H "$H_AUTH_2")
check_code "GET /shared-addressbooks/<owner> (LOGIN_2)" "$CODE" "200"
[ "$(cacl_books "$CACL_BOOK")" = "1" ] && ok "shared book offered to LOGIN_2" || fail "shared book not offered to LOGIN_2"
[ "$(body | jq -r --arg k "$CACL_BOOK" '.data.addressbooks[]? | select(.key == $k) | .subscribed')" = "false" ] \
    && ok "offered as not subscribed" || fail "offered as subscribed before subscribing"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH_2")
[ "$(cacl_books "$CACL_BOOK")" = "0" ] && ok "not listed in /addressbooks before subscribing" || fail "listed without a subscription"

CODE=$(req "$BASE/shared-addressbooks/$USER" -H "$H_AUTH_3")
[ "$(cacl_books "$CACL_BOOK")" = "0" ] && ok "not offered to LOGIN_3" || fail "offered to LOGIN_3 without share"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK" -H "$H_AUTH_3")
check_code "GET the book as LOGIN_3" "$CODE" "404"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_CT" -H "$H_AUTH_3")
check_code "GET a contact as LOGIN_3" "$CODE" "404"
CODE=$(req -X PUT "$BASE/shared-addressbooks/$CACL_BOOK" -H "$H_JSON" -H "$H_AUTH_3" -d '{"subscribe": 1}')
check_code_in "LOGIN_3 subscribes to a book not shared with it" "$CODE" "403" "404"

cacl_as_2 "LOGIN_2 subscribes" "200" PUT "shared-addressbooks/$CACL_BOOK" '{"subscribe": 1}'
check_field ".data.subscribed" "true"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH_2")
[ "$(cacl_books "$CACL_BOOK")" = "1" ] && ok "listed in /addressbooks once subscribed" || fail "not listed once subscribed"
cacl_as_2 "LOGIN_2 unsubscribes" "200" PUT "shared-addressbooks/$CACL_BOOK" '{"subscribe": 0}'
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH_2")
[ "$(cacl_books "$CACL_BOOK")" = "0" ] && ok "gone from /addressbooks once unsubscribed" || fail "still listed once unsubscribed"
CODE=$(cacl_share "$CACL_BOOK" true false false false true)
check_code "share subscribing LOGIN_2" "$CODE" "200"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH_2")
[ "$(cacl_books "$CACL_BOOK")" = "1" ] && ok "a share with subscribe lists the book at once" || fail "a share with subscribe did not subscribe"


step "S4. Sharing - reading"
info "can_view reads the contacts and lists of the book, alone or among every book; without it the book and its contacts stay out of reach, whatever the other rights."

CODE=$(cacl_share "$CACL_BOOK" true false false false true)
cacl_as_2 "list the contacts of the shared book" "200" GET "addressbooks/$CACL_BOOK/contacts"
[ "$(cacl_contacts "$CACL_CT")" = "1" ] && ok "contact listed with can_view" || fail "contact not listed with can_view"
cacl_as_2 "GET the contact by key" "200" GET "addressbooks/$CACL_BOOK/contacts/$CACL_CT"
check_field ".data.display_name" "ACL Contact"
cacl_as_2 "list the lists of the shared book" "200" GET "addressbooks/$CACL_BOOK/lists"
cacl_as_2 "GET the list by key" "200" GET "addressbooks/$CACL_BOOK/lists/$CACL_LIST"
check_field ".data.name" "ACL List"
cacl_as_2 "list every contact" "200" GET "contacts?search=ACL%20Contact&page_size=50"
[ "$(cacl_contacts "$CACL_CT")" = "1" ] && ok "contact of the subscribed book among every contact" || fail "contact of the subscribed book missing from /contacts"

CODE=$(cacl_share "$CACL_BOOK" false true true true true)
check_code "share without can_view (create, edit, erase)" "$CODE" "200"
CODE=$(req "$BASE/shared-addressbooks/$USER" -H "$H_AUTH_2")
[ "$(cacl_books "$CACL_BOOK")" = "0" ] && ok "a book without can_view is not offered" || fail "a book without can_view is offered"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts" -H "$H_AUTH_2")
check_code_in "list the contacts without can_view" "$CODE" "403" "404"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_CT" -H "$H_AUTH_2")
check_code_in "GET the contact without can_view" "$CODE" "403" "404"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/lists/$CACL_LIST" -H "$H_AUTH_2")
check_code_in "GET the list without can_view" "$CODE" "403" "404"
CODE=$(req "$BASE/contacts?search=ACL%20Contact&page_size=50" -H "$H_AUTH_2")
[ "$(cacl_contacts "$CACL_CT")" = "0" ] && ok "contact out of /contacts without can_view" || fail "contact in /contacts without can_view"


step "S5. Sharing - creating"
info "can_create_objects creates contacts and lists, with or without can_view."

CACL_NEW_CONTACT='{"display_name": "ACL New", "emails": [{"value": "acl.new@acl.test"}]}'
CODE=$(cacl_share "$CACL_BOOK" true false true true true)
cacl_as_2 "POST a contact without can_create_objects" "403" POST "addressbooks/$CACL_BOOK/contacts" "$CACL_NEW_CONTACT"
cacl_as_2 "POST a list without can_create_objects" "403" POST "addressbooks/$CACL_BOOK/lists" '{"name": "ACL New List"}'
CODE=$(cacl_share "$CACL_BOOK" true true false false true)
cacl_as_2 "POST a contact with can_create_objects" "201" POST "addressbooks/$CACL_BOOK/contacts" "$CACL_NEW_CONTACT"
cacl_as_2 "POST a list with can_create_objects" "201" POST "addressbooks/$CACL_BOOK/lists" '{"name": "ACL New List"}'
CODE=$(cacl_share "$CACL_BOOK" false true false false true)
cacl_as_2 "POST a contact with can_create_objects alone (no can_view)" "201" POST "addressbooks/$CACL_BOOK/contacts" "$CACL_NEW_CONTACT"


step "S6. Sharing - editing"
info "can_edit_objects writes the contacts and lists, along with can_view."

CODE=$(cacl_share "$CACL_BOOK" true true false true true)
cacl_as_2 "PATCH a contact without can_edit_objects" "403" PATCH "addressbooks/$CACL_BOOK/contacts/$CACL_CT" '{"display_name": "ACL Written"}'
cacl_as_2 "PATCH a list without can_edit_objects" "403" PATCH "addressbooks/$CACL_BOOK/lists/$CACL_LIST" '{"name": "ACL Written List"}'
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_CT" -H "$H_AUTH")
check_field ".data.display_name" "ACL Contact"
CODE=$(cacl_share "$CACL_BOOK" false false true false true)
cacl_as_2 "PATCH a contact with can_edit_objects, without can_view" "403" PATCH "addressbooks/$CACL_BOOK/contacts/$CACL_CT" '{"display_name": "ACL Written"}'
CODE=$(cacl_share "$CACL_BOOK" true false true false true)
cacl_as_2 "PATCH a contact with can_edit_objects" "200" PATCH "addressbooks/$CACL_BOOK/contacts/$CACL_CT" '{"display_name": "ACL Written"}'
cacl_as_2 "PATCH a list with can_edit_objects" "200" PATCH "addressbooks/$CACL_BOOK/lists/$CACL_LIST" '{"name": "ACL Written List"}'
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_CT" -H "$H_AUTH")
check_field ".data.display_name" "ACL Written"


step "S7. Sharing - deleting"
info "can_erase_objects deletes the contacts and lists, with or without can_view."

CACL_VICTIM=$(cacl_contact "$CACL_BOOK" "ACL Victim")
CODE=$(cacl_share "$CACL_BOOK" true true true false true)
cacl_as_2 "DELETE a contact without can_erase_objects" "403" DELETE "addressbooks/$CACL_BOOK/contacts/$CACL_VICTIM"
cacl_as_2 "DELETE a list without can_erase_objects" "403" DELETE "addressbooks/$CACL_BOOK/lists/$CACL_LIST"
CODE=$(cacl_share "$CACL_BOOK" false false false true true)
cacl_as_2 "DELETE a contact with can_erase_objects alone (no can_view)" "200" DELETE "addressbooks/$CACL_BOOK/contacts/$CACL_VICTIM"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_VICTIM" -H "$H_AUTH")
check_code "the contact is gone for USER" "$CODE" "404"
CACL_VICTIM=$(cacl_contact "$CACL_BOOK" "ACL Victim erased")
CODE=$(cacl_share "$CACL_BOOK" true false false true true)
cacl_as_2 "DELETE a contact with can_erase_objects" "200" DELETE "addressbooks/$CACL_BOOK/contacts/$CACL_VICTIM"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_VICTIM" -H "$H_AUTH")
check_code "the contact is gone for USER" "$CODE" "404"
cacl_as_2 "DELETE a list with can_erase_objects" "200" DELETE "addressbooks/$CACL_BOOK/lists/$CACL_LIST"


step "S8. Sharing - the address book itself"
info "LOGIN_2 names the shared book for itself only; its description and its deletion stay its owner's, whatever the rights."

CODE=$(cacl_share "$CACL_BOOK" true true true true true)
cacl_as_2 "rename the shared book (own name)" "200" PATCH "addressbooks/$CACL_BOOK" '{"name": "Book of USER"}'
check_field ".data.name" "Book of USER"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK" -H "$H_AUTH")
check_field ".data.name" "ACL Book"
cacl_as_2 "change the description of the shared book" "403" PATCH "addressbooks/$CACL_BOOK" '{"description": "taken"}'
CODE=$(req "$BASE/addressbooks/$CACL_BOOK" -H "$H_AUTH")
check_field ".data.description" "ACL notes"
cacl_as_2 "DELETE the book of USER as LOGIN_2" "403" DELETE "addressbooks/$CACL_BOOK"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK" -H "$H_AUTH")
check_code "the book still exists for USER" "$CODE" "200"


step "S9. Sharing - anyone in the domain"
info "A share to anyone reaches every user of the domain of USER (LOGIN_3 here)."

CODE=$(req -X PUT "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_JSON" -H "$H_AUTH" \
    -d "[{\"c_email\": \"$LOGIN_2\", \"uid\": \"$LOGIN_2\", \"user_class\": \"user\", \"subscribe\": true,
          \"rights\": {\"can_view\": true, \"can_create_objects\": false, \"can_edit_objects\": false,
                      \"can_erase_objects\": false}},
         {\"user_class\": \"anyone\",
          \"rights\": {\"can_view\": true, \"can_create_objects\": false, \"can_edit_objects\": false,
                      \"can_erase_objects\": false}}]")
check_code "PUT share (LOGIN_2 and anyone can_view)" "$CODE" "200"
CODE=$(req "$BASE/shared-addressbooks/$USER" -H "$H_AUTH_3")
[ "$(cacl_books "$CACL_BOOK")" = "1" ] && ok "offered to LOGIN_3 through anyone" || fail "not offered to LOGIN_3 through anyone"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_CT" -H "$H_AUTH_3")
check_code "LOGIN_3 reads the contact through anyone" "$CODE" "200"
CODE=$(req -X PATCH "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_CT" -H "$H_JSON" -H "$H_AUTH_3" -d '{"display_name": "ACL Taken"}')
check_code "LOGIN_3 edits through a view-only anyone" "$CODE" "403"


step "S10. Sharing - revocation"
info "Once its share is removed, LOGIN_2 reaches nothing of the book, and its subscription no longer lists it."

CODE=$(req -X PUT "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_JSON" -H "$H_AUTH" -d '[]')
check_code "PUT share (none left)" "$CODE" "200"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_AUTH")
check_count "shares after revocation" ".data" "0"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/contacts/$CACL_CT" -H "$H_AUTH_2")
check_code "GET a contact after revocation" "$CODE" "404"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK" -H "$H_AUTH_2")
check_code "GET the book after revocation" "$CODE" "404"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH_2")
[ "$(cacl_books "$CACL_BOOK")" = "0" ] && ok "gone from /addressbooks of LOGIN_2" || fail "still in /addressbooks of LOGIN_2"
CODE=$(req "$BASE/shared-addressbooks/$USER" -H "$H_AUTH_2")
[ "$(cacl_books "$CACL_BOOK")" = "0" ] && ok "gone from /shared-addressbooks/<owner> of LOGIN_2" || fail "still offered to LOGIN_2"


step "S11. Sharing - deleting a shared address book"
info "USER deletes a book shared with LOGIN_2 (subscribed) and with anyone: the shares and the subscription go with it."

CODE=$(req -X PUT "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_JSON" -H "$H_AUTH" \
    -d "[{\"c_email\": \"$LOGIN_2\", \"uid\": \"$LOGIN_2\", \"user_class\": \"user\", \"subscribe\": true,
          \"rights\": {\"can_view\": true, \"can_create_objects\": false, \"can_edit_objects\": false,
                      \"can_erase_objects\": false}},
         {\"user_class\": \"anyone\",
          \"rights\": {\"can_view\": true, \"can_create_objects\": false, \"can_edit_objects\": false,
                      \"can_erase_objects\": false}}]")
check_code "PUT share (LOGIN_2 subscribed, anyone)" "$CODE" "200"
CODE=$(req -X DELETE "$BASE/addressbooks/$CACL_BOOK" -H "$H_AUTH")
check_code "DELETE the shared book" "$CODE" "200"
check_error "DELETE the shared book error_code"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH_2")
[ "$(cacl_books "$CACL_BOOK")" = "0" ] && ok "gone from /addressbooks of LOGIN_2" || fail "still in /addressbooks of LOGIN_2"
CODE=$(req "$BASE/shared-addressbooks/$USER" -H "$H_AUTH_3")
[ "$(cacl_books "$CACL_BOOK")" = "0" ] && ok "no longer offered through anyone" || fail "still offered through anyone"
CODE=$(req "$BASE/addressbooks/$CACL_BOOK/share" -H "$H_AUTH")
check_code "GET share of the deleted book" "$CODE" "404"


step "20. Cleanup (DELETE)"
if $DO_DELETE; then
    CODE=$(req -X DELETE "$BASE/addressbooks/$AB_KEY/lists/$LIST_KEY" -H "$H_AUTH")
    check_code "DELETE /addressbooks/$AB_KEY/lists/$LIST_KEY" "$CODE" "200"
    CODE=$(req "$BASE/addressbooks/$AB_KEY/lists/$LIST_KEY" -H "$H_AUTH")
    check_code "GET deleted list -> 404" "$CODE" "404"
    CODE=$(req -X DELETE "$BASE/addressbooks/$AB_KEY/contacts/$CT_KEY" -H "$H_AUTH")
    check_code "DELETE /addressbooks/$AB_KEY/contacts/$CT_KEY" "$CODE" "200"
    CODE=$(req "$BASE/addressbooks/$AB_KEY/contacts/$CT_KEY" -H "$H_AUTH")
    check_code "GET deleted contact -> 404" "$CODE" "404"
    CODE=$(req -X DELETE "$BASE/addressbooks/$AB_KEY" -H "$H_AUTH")
    check_code "DELETE /addressbooks/$AB_KEY" "$CODE" "200"
    # Book is gone: any access scoped to it must 404 (cascade).
    CODE=$(req "$BASE/addressbooks/$AB_KEY/lists" -H "$H_AUTH")
    check_code "GET lists of deleted book -> 404" "$CODE" "404"
    CODE=$(req -X DELETE "$BASE/addressbooks/$IMP_KEY" -H "$H_AUTH")
    check_code "DELETE /addressbooks/$IMP_KEY (import target)" "$CODE" "200"
else
    skip "DELETE list/$LIST_KEY, contact/$CT_KEY, address book/$AB_KEY and import target/$IMP_KEY"
fi

echo ""
echo -e "${CYAN}=================================================${RESET}"
echo -e "  Results : ${GREEN}$PASS_COUNT passed${RESET}  ${RED}$FAIL_COUNT failed${RESET}"
echo -e "${CYAN}=================================================${RESET}"
[ "$FAIL_COUNT" -eq 0 ]
