#!/usr/bin/env bash
# SOGo 6 DAV server - functional test script for the calendars
#
# Usage:
#   ./test_dav_calendar.sh [OPTIONS] [base_url] [dav_url] [username] [password]
#
# Defaults: http://localhost:5000/api/user/v1   http://localhost:5001   sogo-tests1@example.org   sogo

set -euo pipefail
trap '' PIPE

usage() {
    cat <<EOF
Usage: $(basename "$0") [OPTIONS] [base_url] [dav_url] [username] [password]

Functional tests for the calendars of the SOGo 6 DAV server.

The events are written with the REST API, then read in three ways, each one compared with the same
expected lines, written by hand from what the event means and not from what a reader answers:

  REST         the listing of the REST API, what the web interface shows
  DAV          the objects expanded by the DAV server (calendar-multiget with expand)
  Thunderbird  the objects synced by a real Thunderbird, which expands them by itself

OPTIONS:
  -d          Delete mode: delete the test calendar at the end.
              Without this flag, it is kept so you can inspect the created data.
  -i          Interactive mode: pause before each test section.
              Press SPACE to continue, Q to quit.
  -n          No Thunderbird: skip its readings and writings.
  -h, --help  Show this help message and exit.

POSITIONAL ARGUMENTS:
  base_url    API base URL  (default: http://localhost:5000/api/user/v1)
  dav_url     DAV server    (default: http://localhost:5001)
  username    Test account  (default: sogo-tests1@example.org)
  password    Password      (default: sogo)

Thunderbird is started headless on a temporary profile, removed at the end. Its checks are skipped when it is
not installed; THUNDERBIRD names its binary when it is not in a usual place.

TEST COVERAGE:
   1  Authentication (challenge, unknown login, alias of an account)
   2  Discovery (well-known URIs, principal, homes, root of SOGo 5)
   3  Methods of each resource (OPTIONS, refused and unknown methods)
   4  PROPFIND (Depth, properties found and missing, refused bodies)
   5  Calendar home and properties of a calendar
   6  Reports (announced by each resource, calendar-multiget, calendar-query, refused reports and ranges)
   7  Simple events: timed, in other time zones, all-day, one occurrence of everything REST accepts
   8  Content of a calendar object: properties, escaping, folding, reminders, tags, GET and HEAD
   9  Tasks
  10  Changes: what a client syncs after a change, a deletion and a creation
  11  Deletion over DAV: conditions of the request, an event, a series with a moved occurrence, a task
  12  Writing over DAV: creation and replacement of an event, guests, tasks, refused objects, the default calendar,
      the writes of Thunderbird, series over a change of time, the occurrences of a series and of an invitation
EOF
    exit 0
}

DEFAULT_BASE_URL="http://localhost:5000/api/user/v1"
DEFAULT_DAV_URL="http://localhost:5001"
DEFAULT_LOGIN="sogo-tests1@example.org"
DEFAULT_PASSWORD="sogo"

# Time zone of Thunderbird: the readings are in UTC, but for the dates of the all-day events, which must not depend
# on it.
TB_TIMEZONE="Europe/Paris"

DO_DELETE=false
INTERACTIVE=false
USE_THUNDERBIRD=true

# Handle --help before getopts (getopts does not support long options)
for arg in "$@"; do
    [ "$arg" = "--help" ] && usage
done

while getopts "dinh" opt; do
    case $opt in
        d) DO_DELETE=true ;;
        i) INTERACTIVE=true ;;
        n) USE_THUNDERBIRD=false ;;
        h) usage ;;
        *) echo "Unknown option: -$OPTARG  (use -h for help)"; exit 1 ;;
    esac
done
shift $((OPTIND - 1))

BASE="${1:-$DEFAULT_BASE_URL}"
DAV="${2:-$DEFAULT_DAV_URL}"
USER="${3:-$DEFAULT_LOGIN}"
PASS="${4:-$DEFAULT_PASSWORD}"

# Same fixed year as test_api_calendar.sh: June 1st is a Monday. A listing is limited to 45 days.
FIXTURE_YEAR=2037
if [ "$(date +%Y%m%d)" -ge "${FIXTURE_YEAR}0601" ]; then
    echo "Fixture dates expired: they are pinned to $FIXTURE_YEAR and the clock has reached that window."
    echo "Bump them to the next year whose calendar matches (2043)."
    exit 1
fi
FROM="${FIXTURE_YEAR}0601"
TO="${FIXTURE_YEAR}0716"

GREEN='\033[0;32m'; RED='\033[0;31m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m';  RESET='\033[0m'

PASS_COUNT=0; FAIL_COUNT=0; SKIP_COUNT=0

ok()   { printf "${GREEN}  [PASS]${RESET} %s\n" "$1"; PASS_COUNT=$((PASS_COUNT+1)); }
fail() { printf "${RED}  [FAIL]${RESET} %s\n" "$1"; FAIL_COUNT=$((FAIL_COUNT+1)); }
skip() { printf "${YELLOW}  [SKIP]${RESET} %s\n" "$1"; SKIP_COUNT=$((SKIP_COUNT+1)); }
info() { echo -e "${YELLOW}  ->${RESET} $1"; }

summary() {
    echo ""
    echo -e "${CYAN}==================================================${RESET}"
    echo -e "  Results : ${GREEN}$PASS_COUNT passed${RESET}  ${RED}$FAIL_COUNT failed${RESET}  ${YELLOW}$SKIP_COUNT skipped${RESET}"
    if ! $DO_DELETE; then
        echo -e "  ${YELLOW}(run with -d to also delete the test calendar)${RESET}"
    fi
    echo -e "${CYAN}==================================================${RESET}"
}

step() {
    echo -e "\n${CYAN}== $1 ==${RESET}"
    if $INTERACTIVE; then
        echo -e "${YELLOW}  Press SPACE to run this section, Q to quit...${RESET}"
        while IFS= read -r -s -n1 key; do
            if [[ "$key" == " " ]]; then break; fi
            if [[ "$key" == "q" || "$key" == "Q" ]]; then
                echo -e "\n${YELLOW}Interrupted.${RESET}"
                summary
                exit 0
            fi
        done
    fi
}

for tool in curl jq xmllint python3; do
    if ! command -v "$tool" &>/dev/null; then
        echo "$tool is required"; exit 1
    fi
done

WORKDIR=$(mktemp -d)
TMPFILE="$WORKDIR/body"
HDRFILE="$WORKDIR/headers"
TB_PID=""

cleanup() {
    if [ -n "$TB_PID" ]; then
        kill "$TB_PID" 2>/dev/null || true
        wait "$TB_PID" 2>/dev/null || true
    fi
    rm -f "$WORKDIR"/*
    rmdir "$WORKDIR"
}
trap cleanup EXIT

# -- REQUESTS ------------------------------------------------------------------

# Sends a request to the REST API, answers its HTTP code and keeps its body.
req() {
    curl -s -o "$TMPFILE" -w "%{http_code}" "$@"
}
body()    { cat "$TMPFILE"; }
extract() { body | jq -r "${1} // empty"; }

# Sends an authenticated request to the DAV server, answers its HTTP code and keeps its headers and its body.
# Arguments: method, path, arguments of curl.
dav() {
    local method="$1" path="$2"
    shift 2
    curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X "$method" -u "$USER:$PASS" "$@" "$DAV$path"
}

# Same as dav, with a PROPFIND. Arguments: path, depth, names of the properties with their prefix (D, C, CS, IC).
propfind() {
    local path="$1" depth="$2" names="" name
    shift 2
    for name in "$@"; do names="$names<$name/>"; done
    dav PROPFIND "$path" -H "Depth: $depth" -H "Content-Type: application/xml" \
        -d "<D:propfind $XMLNS><D:prop>$names</D:prop></D:propfind>"
}

# Same as dav, with a calendar-multiget. Arguments: path, expand element or empty, hrefs.
multiget() {
    local path="$1" expand="$2" hrefs="" href
    shift 2
    for href in "$@"; do hrefs="$hrefs<D:href>$href</D:href>"; done
    dav REPORT "$path" -H "Depth: 1" -H "Content-Type: application/xml" \
        -d "<C:calendar-multiget $XMLNS><D:prop><D:getetag/><C:calendar-data>$expand</C:calendar-data></D:prop>$hrefs</C:calendar-multiget>"
}

# Same as dav, with a PUT of the VCALENDAR holding some components. Arguments: path, lines of the components, arguments
# of curl.
put() {
    local path="$1" components="$2"
    shift 2
    printf 'BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Tests//EN\n%s\nEND:VCALENDAR\n' "$components" > "$WORKDIR/object.ics"
    put_file "$path" "$WORKDIR/object.ics" "$@"
}
put_file() {
    local path="$1" file="$2"
    shift 2
    dav PUT "$path" -H "Content-Type: text/calendar; charset=utf-8" --data-binary "@$file" "$@"
}

# Same as dav, with a calendar-query of the entity tags. Arguments: path, elements of the filter on VCALENDAR, other
# elements of the report.
query() {
    dav REPORT "$1" -H "Depth: 1" -H "Content-Type: application/xml" \
        -d "<C:calendar-query $XMLNS><D:prop><D:getetag/></D:prop><C:filter><C:comp-filter name=\"VCALENDAR\">$2</C:comp-filter></C:filter>${3:-}</C:calendar-query>"
}
# Same as dav, with a free-busy-query. Arguments: path, start and end of the range, Depth (1 when omitted).
free_busy() {
    dav REPORT "$1" -H "Depth: ${4:-1}" -H "Content-Type: application/xml" \
        -d "<C:free-busy-query $XMLNS><C:time-range start=\"$2\" end=\"$3\"/></C:free-busy-query>"
}
XMLNS='xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav" xmlns:CS="http://calendarserver.org/ns/" xmlns:IC="http://apple.com/ns/ical/"'

header() { grep -i "^$1:" "$HDRFILE" | tail -1 | sed -e 's/^[^:]*: *//' -e 's/\r$//' | tr -d '\r' || true; }
xpath()  { xmllint --xpath "$1" "$TMPFILE" 2>/dev/null || true; }

hrefs()  { xpath "//*[local-name()='response']/*[local-name()='href']/text()"; }

# Value of a property of a resource in a multistatus, its status. Arguments: href, name of the property.
prop()        { xpath "string(//*[local-name()='response'][*[local-name()='href']='$1']//*[local-name()='prop']/*[local-name()='$2'])"; }
prop_status() { xpath "string(//*[local-name()='response'][*[local-name()='href']='$1']/*[local-name()='propstat'][*[local-name()='prop']/*[local-name()='$2']]/*[local-name()='status'])"; }
# Names of the elements of a property. Arguments: href, name of the property.
prop_names()  { xpath "//*[local-name()='response'][*[local-name()='href']='$1']//*[local-name()='prop']/*[local-name()='$2']/*" | grep -oE "<[A-Za-z]+:[a-z-]+" | sed 's/<//' | tr '\n' ' ' | sed 's/ $//'; }

# -- CHECKS --------------------------------------------------------------------

check_code() {
    local label="$1" got="$2" want="$3"
    [ "$got" = "$want" ] && ok "$label (HTTP $got)" || fail "$label - expected HTTP $want, got $got"
}
check_equal() {
    local label="$1" got="$2" want="$3"
    [ "$got" = "$want" ] && ok "$label = '$want'" || fail "$label - expected '$want', got '$got'"
}
check_contains() {
    local label="$1" got="$2" want="$3"
    case "$got" in
        *"$want"*) ok "$label contains '$want'" ;;
        *) fail "$label - expected '$want' in '$got'" ;;
    esac
}
check_not_contains() {
    local label="$1" got="$2" unwanted="$3"
    case "$got" in
        *"$unwanted"*) fail "$label - unexpected '$unwanted' in '$got'" ;;
        *) ok "$label has no '$unwanted'" ;;
    esac
}
# Compares lines, whatever their order, and shows the ones that differ. Arguments: label, lines, expected lines.
check_lines() {
    local label="$1" got want
    got=$(printf '%s' "$2" | LC_ALL=C sort)
    want=$(printf '%s' "$3" | LC_ALL=C sort)
    if [ "$got" = "$want" ]; then
        ok "$label ($(printf '%s\n' "$want" | grep -c .) lines)"
        return
    fi
    fail "$label"
    diff <(printf '%s\n' "$want") <(printf '%s\n' "$got") | sed -n -e 's/^< /      expected  /p' -e 's/^> /      got       /p' || true
}

# -- READINGS ------------------------------------------------------------------
# Each one writes an event as "title|start|end": the dates in UTC, or the days of an all-day event, its end excluded.

# The REST listing. An all-day event may be stored with an end at the last minute of its last day.
rest_events() {
    local code
    code=$(req "$BASE/calendars/$CAL_KEY/events?start_date_time=$(iso "$FROM")&end_date_time=$(iso "$TO")" -H "$H_AUTH")
    [ "$code" = "200" ] || { echo "HTTP $code"; return; }
    body | jq -r '
        def day: .[0:10] | gsub("-"; "");
        def time: (.[0:19] | gsub("[-:]"; "")) + "Z";
        def end_day: (.[0:19] + "Z" | fromdateiso8601 | if . % 86400 == 86399 then . + 1 else . end | todateiso8601) | day;
        .data.events[] | [.title] + (if .all_day then [(.date_start | day), (.date_end | end_day)]
                                     else [(.date_start | time), (.date_end | time)] end) | join("|")'
}
iso() { echo "${1:0:4}-${1:4:2}-${1:6:2}T00:00:00Z"; }

# The objects of the calendar, expanded by the DAV server.
dav_events() {
    local code members
    code=$(propfind "$CAL_PATH" 1 D:getetag)
    [ "$code" = "207" ] || { echo "PROPFIND HTTP $code"; return; }
    members=$(hrefs | grep '\.ics$' || true)
    # shellcheck disable=SC2086 # one argument per href, none has a space
    code=$(multiget "$CAL_PATH" "<C:expand start=\"${FROM}T000000Z\" end=\"${TO}T000000Z\"/>" $members)
    [ "$code" = "207" ] || { echo "REPORT HTTP $code"; return; }
    calendar_data | ics_events
}
calendar_data() {
    xpath "//*[local-name()='calendar-data']/text()" | sed -e 's/&#13;//g' -e 's/&lt;/</g' -e 's/&gt;/>/g' -e 's/&amp;/\&/g'
}
# Reads a VCALENDAR and writes its lines unfolded (RFC 5545 section 3.1). Bytes, as a fold may cut a character.
unfold() {
    LC_ALL=C awk '
        { sub(/\r$/, "") }
        /^[ \t]/ { line = line substr($0, 2); next }
        NR > 1 { print line }
        { line = $0 }
        END { print line }'
}
ics_events() {
    unfold | LC_ALL=C awk '
        function value(line) { sub(/^[^:]*:/, "", line); return line }
        function text(line,    i, char, out) {
            for (i = 1; i <= length(line); i++) {
                char = substr(line, i, 1)
                if (char == "\\") { char = substr(line, ++i, 1); if (char ~ /[nN]/) char = "\\n" }
                out = out char
            }
            return out
        }
        { name = $0; sub(/[;:].*/, "", name) }
        $0 == "BEGIN:VEVENT" { depth = 1; title = start = end = ""; next }
        !depth { next }
        name == "BEGIN" { depth++; next }
        name == "END" { if (--depth == 0) print title "|" start "|" end; next }
        depth > 1 { next }
        name == "SUMMARY" { title = text(value($0)) }
        name == "DTSTART" { start = value($0) }
        name == "DTEND" { end = value($0) }'
}

# -- THUNDERBIRD ---------------------------------------------------------------

tb_start() {
    local status="" code=0
    $USE_THUNDERBIRD || { info "Thunderbird: not used (-n)"; return; }
    mkfifo "$WORKDIR/tb.in" "$WORKDIR/tb.out"
    DAV_USER="$USER" DAV_PASSWORD="$PASS" python3 "$(dirname "$0")/thunderbird.py" "$TB_TIMEZONE" \
        < "$WORKDIR/tb.in" > "$WORKDIR/tb.out" &
    TB_PID=$!
    exec 3> "$WORKDIR/tb.in" 4< "$WORKDIR/tb.out"
    if IFS= read -r -t 240 -u 4 status && [ "$status" = "OK 0" ]; then
        info "Thunderbird: started ($TB_TIMEZONE)"
        return
    fi
    # Only a Thunderbird that is not installed is skipped: one that does not start must not go unnoticed
    USE_THUNDERBIRD=false
    kill "$TB_PID" 2>/dev/null || true
    wait "$TB_PID" 2>/dev/null || code=$?
    TB_PID=""
    if [ "$code" = "3" ]; then
        info "Thunderbird: not installed, its readings are skipped"
    else
        fail "Thunderbird does not start - ${status:-no answer}"
    fi
}

# Runs a command of thunderbird.py and keeps its lines in TB_LINES, or fails with the error.
tb() {
    local status="" count line
    TB_LINES=""
    echo "$*" >&3 || true
    if ! IFS= read -r -t 120 -u 4 status; then
        TB_LINES="no answer from Thunderbird"
        return 1
    fi
    case "$status" in
        "OK "*) ;;
        *) TB_LINES="${status#ERROR }"; return 1 ;;
    esac
    for ((count = ${status#OK }; count > 0; count--)); do
        IFS= read -r -t 30 -u 4 line || return 1
        TB_LINES="$TB_LINES$line"$'\n'
    done
}

# Runs a command that only acts. Arguments: label, command.
tb_do() {
    local label="$1"
    shift
    $USE_THUNDERBIRD || { skip "$label"; return; }
    tb "$@" && ok "$label" || fail "$label - $TB_LINES"
}
# Compares the lines a command answers. Arguments: label, expected lines, command.
tb_check() {
    local label="$1" want="$2"
    shift 2
    $USE_THUNDERBIRD || { skip "$label"; return; }
    tb "$@" && check_lines "$label" "$TB_LINES" "$want" || fail "$label - $TB_LINES"
}
# Compares some of the lines a command answers, by their beginning. Arguments: label, expected lines, command.
tb_check_some() {
    local label="$1" want="$2" names
    shift 2
    $USE_THUNDERBIRD || { skip "$label"; return; }
    tb "$@" || { fail "$label - $TB_LINES"; return; }
    names=$(printf '%s\n' "$want" | sed -e 's/=.*/=/' -e 's/^/^/')
    check_lines "$label" "$(printf '%s' "$TB_LINES" | grep "$names" || true)" "$want"
}

# Reads the events of the calendar in the three ways. Arguments: label. Expected lines on the standard input.
check_events() {
    local label="$1" want
    want=$(cat)
    check_lines "$label - REST" "$(rest_events)" "$want"
    check_lines "$label - DAV" "$(dav_events)" "$want"
    tb_check "$label - Thunderbird" "$want" events "$DAV$CAL_PATH" "$FROM" "$TO"
}

# Creates an event, or a task, and keeps its key and its UID. Arguments: label, JSON body, "tasks" for a task.
create() {
    local label="$1" json="$2" kind="${3:-events}" code
    code=$(req -X POST "$BASE/calendars/$CAL_KEY/$kind" -H "$H_JSON" -H "$H_AUTH" -d "$json")
    check_code "POST /$kind $label" "$code" "201"
    EVT_KEY=$(extract '.data.key')
    EVT_UID=$(extract '.data.uid')
}

echo ""
echo -e "${CYAN}SOGo 6 DAV server - functional tests of the calendars${RESET}"
echo -e "  Base URL : $BASE"
echo -e "  DAV URL  : $DAV"
echo -e "  User     : $USER"
echo -e "  Deletes  : $(${DO_DELETE} && echo 'enabled (-d)' || echo 'disabled (omit -d to inspect DB)')"
echo -e "  Mode     : $(${INTERACTIVE} && echo 'interactive (-i)' || echo 'batch')"
tb_start

PRINCIPAL="/dav/$USER/"
HOME_PATH="/dav/$USER/Calendar/"

for url in "$BASE" "$DAV/dav/"; do
    if ! curl -s -o /dev/null "$url"; then
        echo "No server answers at $url"; exit 1
    fi
done

# -- 1. AUTHENTICATION ---------------------------------------------------------

step "1. REST login and test calendar"
info "The calendar holds every event created during this test run."

CODE=$(req -X POST "$BASE/auth/login" -H "Content-Type: application/json" \
    -d "{\"username\":\"$USER\",\"password\":\"$PASS\"}")
check_code "POST /auth/login" "$CODE" "200"
TOKEN=$(extract '.data.jwt_token')
if [ -z "$TOKEN" ]; then
    fail "Could not extract auth token"; echo "Response: $(body)"; exit 1
fi
H_AUTH="Authorization: Bearer $TOKEN"
H_JSON="Content-Type: application/json"

CODE=$(req -X POST "$BASE/calendars" -H "$H_JSON" -H "$H_AUTH" -d '{
        "name": "DAV tests & <checks>",
        "color": "#3B82F6",
        "description": "Created by the functional test script of the DAV server",
        "timezone": "Europe/Paris"
    }')
check_code "POST /calendars" "$CODE" "201"
CAL_KEY=$(extract '.data.key')
if [ -z "$CAL_KEY" ]; then
    fail "Could not create the test calendar"; echo "Response: $(body)"; exit 1
fi
CAL_PATH="$HOME_PATH$CAL_KEY/"
info "Calendar: $CAL_PATH"

step "2. Authentication - challenge"
info "Every request is authenticated, OPTIONS included. A refusal carries the challenge clients wait for."

CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND -H "Depth: 0" "$DAV/dav/")
check_code "PROPFIND without credentials" "$CODE" "401"
check_equal "WWW-Authenticate" "$(header WWW-Authenticate)" 'Basic realm="SOGo", charset="UTF-8"'
CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X OPTIONS "$DAV/dav/")
check_code "OPTIONS without credentials" "$CODE" "401"
CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND -H "Depth: 0" \
    -H "Authorization: Bearer abc" "$DAV/dav/")
check_code "PROPFIND with another scheme" "$CODE" "401"
CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND -H "Depth: 0" \
    -u "nobody-$$@example.org:wrong" "$DAV/dav/")
check_code "PROPFIND with an unknown login" "$CODE" "401"
CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND -H "Depth: 0" -u "$USER:" "$DAV/dav/")
check_code "PROPFIND with an empty password" "$CODE" "401"

step "3. Authentication - alias of an account"
info "A login <login>!<alias> signs in as the login and stays on its own tree (macOS Contacts)."

CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND -H "Depth: 0" -u "$USER!work:$PASS" \
    -d "<D:propfind $XMLNS><D:prop><D:current-user-principal/></D:prop></D:propfind>" "$DAV/dav/")
check_code "PROPFIND with an alias" "$CODE" "207"
check_equal "current-user-principal" "$(prop /dav/ current-user-principal)" "/dav/$USER!work/"
CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND -H "Depth: 0" -u "$USER!work:$PASS" "$DAV$PRINCIPAL")
check_code "PROPFIND of the tree without alias" "$CODE" "404"
CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND -H "Depth: 0" -u "$USER!:$PASS" "$DAV/dav/")
check_code "PROPFIND with an empty alias" "$CODE" "401"

# -- 2. DISCOVERY --------------------------------------------------------------

step "4. Discovery - from the well-known URI to the calendars"
info "The way of a client that only knows the host and the login (RFC 6764)."

for name in caldav carddav; do
    CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND "$DAV/.well-known/$name")
    check_code "/.well-known/$name" "$CODE" "301"
    check_contains "Location" "$(header Location)" "/dav/"
done
CODE=$(propfind /dav/ 0 D:current-user-principal D:resourcetype)
check_code "PROPFIND of the root" "$CODE" "207"
check_equal "current-user-principal" "$(prop /dav/ current-user-principal)" "$PRINCIPAL"
CODE=$(propfind "$PRINCIPAL" 0 D:displayname D:resourcetype C:calendar-home-set C:calendar-user-address-set)
check_code "PROPFIND of the principal" "$CODE" "207"
check_contains "resourcetype" "$(prop_names "$PRINCIPAL" resourcetype)" "D:principal"
check_equal "calendar-home-set" "$(prop "$PRINCIPAL" calendar-home-set)" "$HOME_PATH"
check_contains "calendar-user-address-set" "$(prop "$PRINCIPAL" calendar-user-address-set)" "mailto:"
CODE=$(propfind "$PRINCIPAL" 1 D:resourcetype)
check_code "PROPFIND of the members of the principal" "$CODE" "207"
check_contains "members" "$(hrefs)" "$HOME_PATH"

step "5. Discovery - root of SOGo 5"
info "The accounts set up on SOGo 5 keep their URLs: the paths of a response start with the root of its request."

CODE=$(propfind /SOGo/dav/ 0 D:current-user-principal)
check_code "PROPFIND of /SOGo/dav/" "$CODE" "207"
check_equal "current-user-principal" "$(prop /SOGo/dav/ current-user-principal)" "/SOGo/dav/$USER/"
CODE=$(propfind "/SOGo$HOME_PATH" 1 D:resourcetype)
check_code "PROPFIND of the home under /SOGo/dav/" "$CODE" "207"
check_contains "members" "$(hrefs)" "/SOGo$CAL_PATH"
check_contains "members" "$(hrefs)" "/SOGo${HOME_PATH}personal/"
check_equal "paths of another root" "$(hrefs | grep -vc '^/SOGo/dav/' || true)" "0"

# -- 3. METHODS ----------------------------------------------------------------

step "6. Methods - OPTIONS"
info "Allow lists the methods of the resource. The Apple clients need calendar-access to add an account."

for path in /dav/ "$PRINCIPAL" "$HOME_PATH"; do
    CODE=$(dav OPTIONS "$path")
    check_code "OPTIONS $path" "$CODE" "200"
    check_equal "Allow" "$(header Allow | tr -d ' ' | tr ',' '\n' | sort | tr '\n' ' ')" "ACL OPTIONS PROPFIND REPORT "
done
CODE=$(dav OPTIONS "$CAL_PATH")
check_code "OPTIONS of a calendar" "$CODE" "200"
check_equal "Allow" "$(header Allow | tr -d ' ' | tr ',' '\n' | sort | tr '\n' ' ')" "ACL OPTIONS PROPFIND REPORT "
check_equal "DAV" "$(header DAV)" "1, calendar-access"

step "7. Methods - refused and unknown"
info "Only PUT and DELETE write, on a calendar object: the other writing methods, and PUT and DELETE of a calendar, are answered 405 with Allow, ACL 403, an unknown one 501."

for method in PUT DELETE MKCALENDAR PROPPATCH MOVE COPY POST; do
    if [ "$method" != "PUT" ]; then
        CODE=$(dav "$method" "${CAL_PATH}new.ics" -d "")
        check_code "$method of an unknown object" "$CODE" "404"
    fi
    CODE=$(dav "$method" "$CAL_PATH" -d "")
    check_code "$method of a calendar" "$CODE" "405"
    check_contains "Allow" "$(header Allow)" "PROPFIND"
done
CODE=$(dav GET "$CAL_PATH")
check_code "GET of a calendar" "$CODE" "405"
CODE=$(dav ACL "$CAL_PATH" -d '<D:acl xmlns:D="DAV:"/>')
check_code "ACL of a calendar, rights never written over DAV" "$CODE" "403"
check_contains "privilege lacking" "$(body)" "<D:privilege><D:write-acl /></D:privilege>"
CODE=$(dav BREW "$CAL_PATH")
check_code "BREW of a calendar" "$CODE" "501"
CODE=$(dav REPORT "$HOME_PATH" -d "<C:calendar-multiget $XMLNS><D:prop/><D:href>${CAL_PATH}x.ics</D:href></C:calendar-multiget>")
check_code "REPORT calendar-multiget of the home" "$CODE" "403"
check_contains "condition" "$(body)" "supported-report"

# -- 4. PROPFIND ---------------------------------------------------------------

step "8. PROPFIND - depth"
info "infinity, which a request without Depth stands for, is refused: it would read every calendar."

for depth in infinity ""; do
    CODE=$(dav PROPFIND "$HOME_PATH" -H "Depth: $depth")
    check_code "PROPFIND with Depth '$depth'" "$CODE" "403"
    check_contains "condition" "$(body)" "propfind-finite-depth"
done
CODE=$(dav PROPFIND "$HOME_PATH" -H "Depth: 2")
check_code "PROPFIND with Depth 2" "$CODE" "400"
CODE=$(propfind "$HOME_PATH" 0 D:resourcetype)
check_code "PROPFIND with Depth 0" "$CODE" "207"
check_equal "responses" "$(hrefs)" "$HOME_PATH"

step "9. PROPFIND - properties"
info "The properties found and the missing ones are answered apart. An unknown property is not an error."

CODE=$(propfind "$CAL_PATH" 0 D:displayname D:unknown-property)
check_code "PROPFIND of a missing property" "$CODE" "207"
check_contains "status of displayname" "$(prop_status "$CAL_PATH" displayname)" " 200 "
check_contains "status of unknown-property" "$(prop_status "$CAL_PATH" unknown-property)" " 404 "
CODE=$(dav PROPFIND "$CAL_PATH" -H "Depth: 0")
check_code "PROPFIND without body (allprop)" "$CODE" "207"
check_equal "displayname" "$(prop "$CAL_PATH" displayname)" "DAV tests & <checks>"
check_equal "getctag (not defined by WebDAV)" "$(prop "$CAL_PATH" getctag)" ""
CODE=$(dav PROPFIND "$CAL_PATH" -H "Depth: 0" -d "<D:propfind $XMLNS><D:propname/></D:propfind>")
check_code "PROPFIND propname" "$CODE" "207"
check_equal "displayname (name only)" "$(prop "$CAL_PATH" displayname)" ""
check_contains "status of displayname" "$(prop_status "$CAL_PATH" displayname)" " 200 "

step "10. PROPFIND - refused bodies"
info "A malformed body or a document type is refused without being read further."

CODE=$(dav PROPFIND "$CAL_PATH" -H "Depth: 0" -d "<D:propfind xmlns:D='DAV:'><D:prop>")
check_code "PROPFIND with a malformed body" "$CODE" "400"
CODE=$(dav PROPFIND "$CAL_PATH" -H "Depth: 0" -d '<!DOCTYPE x [<!ENTITY a "b">]><D:propfind xmlns:D="DAV:"><D:allprop/></D:propfind>')
check_code "PROPFIND with a document type" "$CODE" "400"
CODE=$(dav PROPFIND "$CAL_PATH" -H "Depth: 0" -d "<D:other xmlns:D='DAV:'/>")
check_code "PROPFIND with another element" "$CODE" "400"

step "11. PROPFIND - unknown resources"
info "The other accounts are answered like a path that does not exist."

for path in /dav/nobody@example.org/ /dav/sogo-tests2@example.org/Calendar/personal/ "${HOME_PATH}unknown/" \
    "${CAL_PATH}unknown.ics" "${CAL_PATH}$CAL_KEY" "${PRINCIPAL}Other/"; do
    CODE=$(propfind "$path" 0 D:resourcetype)
    check_code "PROPFIND of $path" "$CODE" "404"
done

# -- 5. CALENDARS --------------------------------------------------------------

step "12. Calendars - home"
info "The default calendar is named personal, the other ones by their key."

CODE=$(propfind "$HOME_PATH" 1 D:resourcetype CS:getctag)
check_code "PROPFIND of the home" "$CODE" "207"
check_contains "members" "$(hrefs)" "$CAL_PATH"
check_contains "members" "$(hrefs)" "${HOME_PATH}personal/"
check_equal "resourcetype" "$(prop_names "$CAL_PATH" resourcetype)" "D:collection C:calendar"

step "13. Calendars - properties"
info "The properties clients show or need to sync. The objects are written, not the properties of the calendar."

CODE=$(propfind "$CAL_PATH" 0 D:displayname C:calendar-description IC:calendar-color CS:getctag \
    C:supported-calendar-component-set C:calendar-timezone D:current-user-privilege-set C:max-resource-size)
check_code "PROPFIND of the calendar" "$CODE" "207"
check_equal "displayname" "$(prop "$CAL_PATH" displayname)" "DAV tests & <checks>"
check_equal "calendar-description" "$(prop "$CAL_PATH" calendar-description)" "Created by the functional test script of the DAV server"
check_contains "calendar-color" "$(prop "$CAL_PATH" calendar-color | tr 'a-f' 'A-F')" "#3B82F6"
check_contains "components" "$(xpath "//*[local-name()='comp']/@name" | tr '\n' ' ')" 'name="VEVENT"'
check_contains "components" "$(xpath "//*[local-name()='comp']/@name" | tr '\n' ' ')" 'name="VTODO"'
check_contains "calendar-timezone" "$(prop "$CAL_PATH" calendar-timezone)" "TZID:Europe/Paris"
PRIVILEGES=$(prop_names "$CAL_PATH" current-user-privilege-set | tr ' ' '\n' | grep -v '^D:privilege$' | tr '\n' ' ')
check_equal "privileges" "$PRIVILEGES" "D:read C:read-free-busy D:write-content D:bind D:unbind "
check_equal "max-resource-size" "$(prop "$CAL_PATH" max-resource-size)" "1048576"
CTAG_EMPTY=$(prop "$CAL_PATH" getctag)
[ -n "$CTAG_EMPTY" ] && ok "getctag is set ($CTAG_EMPTY)" || fail "getctag is empty"

tb_check "Thunderbird subscribes to the empty calendar, which it can write" "read_only=false" open "$DAV$CAL_PATH"
tb_check "Thunderbird - empty calendar" "" events "$DAV$CAL_PATH" "$FROM" "$TO"

# -- 6. REPORTS ----------------------------------------------------------------

step "14. Reports - announced and refused"
info "calendar-multiget, calendar-query and free-busy-query are served on a calendar, expand-property on every resource. An href that names no object of the calendar gets its own 404."

CODE=$(propfind "$CAL_PATH" 0 D:supported-report-set)
check_code "PROPFIND of the reports of the calendar" "$CODE" "207"
check_equal "supported-report-set" "$(prop_names "$CAL_PATH" supported-report-set)" "D:supported-report D:report C:free-busy-query D:supported-report D:report C:calendar-multiget D:supported-report D:report C:calendar-query D:supported-report D:report D:expand-property"
CODE=$(propfind "$HOME_PATH" 0 D:supported-report-set)
check_equal "supported-report-set of the home" "$(prop_names "$HOME_PATH" supported-report-set)" "D:supported-report D:report D:expand-property"
CODE=$(dav REPORT "$PRINCIPAL" -H "Content-Type: application/xml" \
    -d "<D:expand-property $XMLNS><D:property name=\"calendar-home-set\" namespace=\"urn:ietf:params:xml:ns:caldav\"><D:property name=\"displayname\"/></D:property></D:expand-property>")
check_code "REPORT expand-property of the principal" "$CODE" "207"
check_equal "home expanded" "$(xpath "string(//*[local-name()='calendar-home-set']/*[local-name()='response']/*[local-name()='href'])")" "$HOME_PATH"
check_equal "its name" "$(xpath "string(//*[local-name()='calendar-home-set']//*[local-name()='displayname'])")" "Calendar"
CODE=$(dav REPORT "$PRINCIPAL" -H "Depth: 1" -d "<D:expand-property $XMLNS/>")
check_code "REPORT expand-property with Depth 1" "$CODE" "400"
CODE=$(dav REPORT "$CAL_PATH" -H "Depth: 1" -d "<D:sync-collection $XMLNS/>")
check_code "REPORT D:sync-collection" "$CODE" "403"
check_contains "condition" "$(body)" "supported-report"
CODE=$(free_busy "$CAL_PATH" 20370601T000000Z 20370602T000000Z)
check_code "REPORT free-busy-query of an empty calendar" "$CODE" "200"
check_equal "Content-Type" "$(header Content-Type)" "text/calendar; charset=utf-8"
check_equal "busy time" "$(grep -c '^FREEBUSY' "$TMPFILE" || true)" "0"
CODE=$(dav REPORT "$CAL_PATH" -H "Depth: 1" -d "<C:free-busy-query $XMLNS/>")
check_code "REPORT free-busy-query without time range" "$CODE" "400"
CODE=$(free_busy "$CAL_PATH" 20370601T000000Z 20370715T000000Z)
check_code "REPORT free-busy-query longer than the free busy time of the REST API" "$CODE" "400"
CODE=$(query "$CAL_PATH" "")
check_code "REPORT calendar-query of an empty calendar" "$CODE" "207"
check_equal "answers" "$(hrefs | grep -c . || true)" "0"
CODE=$(query "$CAL_PATH" '<C:comp-filter name="VEVENT"><C:prop-filter name="SUMMARY"/></C:comp-filter>')
check_code "REPORT calendar-query on a property" "$CODE" "403"
check_contains "condition" "$(body)" "supported-filter"
CODE=$(query "$CAL_PATH" '<C:time-range start="20370601T000000Z"/>')
check_code "REPORT calendar-query with a time range misplaced" "$CODE" "403"
check_contains "condition" "$(body)" "valid-filter"
CODE=$(query "$CAL_PATH" "" "<C:timezone>not a calendar</C:timezone>")
check_code "REPORT calendar-query with an invalid time zone" "$CODE" "403"
check_contains "condition" "$(body)" "valid-calendar-data"
CODE=$(multiget "$CAL_PATH" "" "${CAL_PATH}unknown.ics" "/dav/nobody@example.org/Calendar/personal/x.ics" "$CAL_PATH")
check_code "REPORT of unknown objects" "$CODE" "207"
check_equal "answers" "$(hrefs | grep -c .)" "3"
check_equal "answers not found" "$(xpath "//*[local-name()='response']/*[local-name()='status']/text()" | grep -c " 404 ")" "3"

# -- 7. SIMPLE EVENTS ----------------------------------------------------------

step "15. Simple events - creation"
info "One event for each kind of date the REST API accepts."

create "timed" '{"title": "Timed", "date_start": "2037-06-10T09:00:00Z", "date_end": "2037-06-10T10:00:00Z", "timezone": "Europe/Paris"}'
TIMED_KEY=$EVT_KEY; TIMED_UID=$EVT_UID
create "in New York" '{"title": "New York evening", "date_start": "2037-06-11T00:30:00Z", "date_end": "2037-06-11T01:30:00Z", "timezone": "America/New_York"}'
create "in Tokyo" '{"title": "Tokyo morning", "date_start": "2037-06-11T23:00:00Z", "date_end": "2037-06-12T00:30:00Z", "timezone": "Asia/Tokyo"}'
create "across midnight" '{"title": "Across midnight", "date_start": "2037-06-12T21:00:00Z", "date_end": "2037-06-13T02:00:00Z", "timezone": "Europe/Paris"}'
create "of 24 hours" '{"title": "24 hours", "date_start": "2037-06-15T08:00:00Z", "date_end": "2037-06-16T08:00:00Z", "timezone": "Europe/Paris"}'
create "with an offset" '{"title": "Offset", "date_start": "2037-06-17T09:00:00+02:00", "date_end": "2037-06-17T10:00:00+02:00", "timezone": "Europe/Paris"}'
create "with seconds" '{"title": "Seconds", "date_start": "2037-06-18T09:00:01Z", "date_end": "2037-06-18T09:59:59Z", "timezone": "Europe/Paris"}'
create "all-day, one day" '{"title": "Day", "date_start": "2037-06-20T00:00:00Z", "date_end": "2037-06-21T00:00:00Z", "all_day": true}'
DAY_UID=$EVT_UID
create "all-day, three days" '{"title": "Three days", "date_start": "2037-06-22T00:00:00Z", "date_end": "2037-06-25T00:00:00Z", "all_day": true}'
create "all-day, over the end of a month" '{"title": "Two months", "date_start": "2037-06-29T00:00:00Z", "date_end": "2037-07-03T00:00:00Z", "all_day": true}'
create "all-day, ending at the last second" '{"title": "Last second", "date_start": "2037-07-14T00:00:00Z", "date_end": "2037-07-14T23:59:59Z", "all_day": true}'
create "all-day, three days ending at the last second" '{"title": "Last second of three days", "date_start": "2037-06-25T00:00:00Z", "date_end": "2037-06-27T23:59:59Z", "all_day": true}'
create "all-day, ending when it starts" '{"title": "End equal to start", "date_start": "2037-07-10T00:00:00Z", "date_end": "2037-07-10T00:00:00Z", "all_day": true}'
create "all-day, in New York" '{"title": "New York day", "date_start": "2037-07-04T00:00:00Z", "date_end": "2037-07-05T00:00:00Z", "all_day": true, "timezone": "America/New_York"}'
create "with a special title" '{"title": "Comma, semicolon; backslash \\ quote \" & <tag>", "date_start": "2037-07-06T09:00:00Z", "date_end": "2037-07-06T10:00:00Z"}'
create "with accents" '{"title": "R\u00e9union d\u0027\u00e9t\u00e9 \u2615 \u65e5\u672c", "date_start": "2037-07-07T09:00:00Z", "date_end": "2037-07-07T10:00:00Z"}'
LONG_TITLE=$(printf 'Long title %.0s' $(seq 1 20))
create "with a long title" "{\"title\": \"$LONG_TITLE\u00e9\u00e9\u00e9\u00e9\u00e9\u00e9\u00e9\u00e9\u00e9\u00e9\", \"date_start\": \"2037-07-08T09:00:00Z\", \"date_end\": \"2037-07-08T10:00:00Z\"}"
LONG_KEY=$EVT_KEY; LONG_UID=$EVT_UID

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"

step "16. Simple events - the three readings"
info "The same expected lines for the REST listing, the DAV server and Thunderbird."

E_ACUTE=$'\xc3\xa9'
SIMPLE_EVENTS="Timed|20370610T090000Z|20370610T100000Z
New York evening|20370611T003000Z|20370611T013000Z
Tokyo morning|20370611T230000Z|20370612T003000Z
Across midnight|20370612T210000Z|20370613T020000Z
24 hours|20370615T080000Z|20370616T080000Z
Offset|20370617T070000Z|20370617T080000Z
Seconds|20370618T090001Z|20370618T095959Z
Day|20370620|20370621
Three days|20370622|20370625
Two months|20370629|20370703
Last second|20370714|20370715
Last second of three days|20370625|20370628
End equal to start|20370710|20370711
New York day|20370704|20370705
Comma, semicolon; backslash \\ quote \" & <tag>|20370706T090000Z|20370706T100000Z
R${E_ACUTE}union d'${E_ACUTE}t${E_ACUTE} "$'\xe2\x98\x95 \xe6\x97\xa5\xe6\x9c\xac'"|20370707T090000Z|20370707T100000Z
$LONG_TITLE$(printf "$E_ACUTE%.0s" 1 2 3 4 5 6 7 8 9 10)|20370708T090000Z|20370708T100000Z"
check_events "simple events" <<< "$SIMPLE_EVENTS"

step "17. Simple events - calendar-query"
info "The server selects the objects by type and by time range, in UTC as stored, whatever the time zone of the report. The end of the range is excluded. free-busy-query answers the busy time."

CODE=$(query "$CAL_PATH" '<C:comp-filter name="VEVENT"/>')
check_code "REPORT calendar-query of the events" "$CODE" "207"
check_equal "events" "$(hrefs | sort | tr '\n' ' ')" "$(propfind "$CAL_PATH" 1 D:getetag > /dev/null; hrefs | grep '\.ics$' | sort | tr '\n' ' ')"
CODE=$(query "$CAL_PATH" '<C:comp-filter name="VTODO"/>')
check_code "REPORT calendar-query of the tasks" "$CODE" "207"
check_equal "tasks" "$(hrefs | grep -c . || true)" "0"
CODE=$(dav REPORT "$CAL_PATH" -H "Content-Type: application/xml" \
    -d "<C:calendar-query $XMLNS><D:prop><D:getetag/></D:prop><C:filter><C:comp-filter name=\"VCALENDAR\"/></C:filter></C:calendar-query>")
check_code "REPORT calendar-query without Depth" "$CODE" "207"
check_equal "answers of the calendar alone" "$(hrefs | grep -c . || true)" "0"
CODE=$(free_busy "$CAL_PATH" 20370610T000000Z 20370611T000000Z)
check_code "REPORT free-busy-query of the day of the timed event" "$CODE" "200"
check_equal "busy time" "$(grep '^FREEBUSY' "$TMPFILE" | tr -d '\r')" "FREEBUSY;FBTYPE=BUSY;VALUE=PERIOD:20370610T090000Z/20370610T100000Z"
CODE=$(free_busy "$CAL_PATH" 20370610T000000Z 20370611T000000Z 0)
check_code "REPORT free-busy-query with Depth 0" "$CODE" "200"
check_equal "busy time of the calendar alone" "$(grep -c '^FREEBUSY' "$TMPFILE" || true)" "0"
CODE=$(free_busy "$CAL_PATH$TIMED_UID.ics" 20370610T000000Z 20370611T000000Z)
check_code "REPORT free-busy-query of an object" "$CODE" "403"

# Arguments: label, start and end of the range or empty, UID of the event, expected number of answers for it, and
# optionally the timezone element of the report.
in_range() {
    local bounds=""
    [ -n "$2" ] && bounds="start=\"$2\""
    [ -n "$3" ] && bounds="$bounds end=\"$3\""
    CODE=$(query "$CAL_PATH" "<C:comp-filter name=\"VEVENT\"><C:time-range $bounds/></C:comp-filter>" "${6:-}")
    check_code "REPORT calendar-query $1" "$CODE" "207"
    check_equal "answers of the event" "$(hrefs | grep -c "/$4.ics" || true)" "$5"
}
in_range "over the event"            20370610T093000Z 20370610T094500Z "$TIMED_UID" 1
in_range "ending when it starts"     20370610T080000Z 20370610T090000Z "$TIMED_UID" 0
in_range "starting when it ends"     20370610T100000Z 20370610T110000Z "$TIMED_UID" 0
in_range "without end"               20370610T093000Z ""               "$TIMED_UID" 1
in_range "without start"             ""               20370610T093000Z "$TIMED_UID" 1
in_range "over the all-day event"    20370620T100000Z 20370620T110000Z "$DAY_UID"   1
in_range "before it in UTC, in Paris" 20370619T230000Z 20370619T233000Z "$DAY_UID"   0 \
    "<C:timezone>$(printf 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VTIMEZONE\r\nTZID:Europe/Paris\r\nBEGIN:STANDARD\r\nDTSTART:19700101T000000\r\nTZOFFSETFROM:+0100\r\nTZOFFSETTO:+0100\r\nEND:STANDARD\r\nEND:VTIMEZONE\r\nEND:VCALENDAR\r\n')</C:timezone>"

step "18. Simple events - refused"
info "The ranges the DAV server refuses, and what the REST API refuses, which never reaches the clients."

CODE=$(multiget "$CAL_PATH" '<C:expand start="20370601T000000Z" end="20381231T000000Z"/>' "$CAL_PATH$TIMED_UID.ics")
check_code "REPORT with an expand longer than a listing" "$CODE" "400"
CODE=$(multiget "$CAL_PATH" '<C:expand start="20370602T000000Z" end="20370601T000000Z"/>' "$CAL_PATH$TIMED_UID.ics")
check_code "REPORT with an expand ending before its start" "$CODE" "400"

CODE=$(req -X POST "$BASE/calendars/$CAL_KEY/events" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"title": "Too long", "date_start": "2037-06-15T08:00:00Z", "date_end": "2037-06-16T08:00:01Z"}')
check_code "POST /events of more than 24 hours" "$CODE" "400"
CODE=$(req -X POST "$BASE/calendars/$CAL_KEY/events" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"title": "Too long day", "date_start": "2037-06-01T00:00:00Z", "date_end": "2037-06-16T00:00:00Z", "all_day": true}')
check_code "POST /events, all-day, of more than 14 days" "$CODE" "400"
check_lines "refused events - DAV" "$(dav_events | grep '^Too long' || true)" ""

# -- 8. CALENDAR OBJECTS -------------------------------------------------------

step "19. Calendar object - every property"
info "The properties of an event, as iCalendar writes them and as Thunderbird reads them."

create "full" '{
    "title": "Full, with everything",
    "description": "First line\nSecond line; with a semicolon",
    "location": "Room B, first floor",
    "date_start": "2037-06-02T14:00:00Z",
    "date_end": "2037-06-02T15:30:00Z",
    "timezone": "Europe/Paris",
    "status": "tentative",
    "visibility": "confidential",
    "show_as": "free",
    "url": "https://example.org/full",
    "categories": ["Work", "Meeting"],
    "reminders": [{"method": "popup", "minutes_before": 15}]
}'
FULL_UID=$EVT_UID
FULL_PATH="$CAL_PATH$FULL_UID.ics"

CODE=$(dav GET "$FULL_PATH")
check_code "GET of the object" "$CODE" "200"
cp "$TMPFILE" "$WORKDIR/object"
FULL=$(unfold < "$TMPFILE")
FULL_ETAG=$(header ETag)
check_equal "Content-Type" "$(header Content-Type)" "text/calendar; charset=utf-8"
check_equal "Content-Length" "$(header Content-Length)" "$(wc -c < "$TMPFILE" | tr -d ' ')"
for line in "BEGIN:VCALENDAR" "VERSION:2.0" "UID:$FULL_UID" "DTSTART;TZID=Europe/Paris:20370602T160000" \
    "DTEND;TZID=Europe/Paris:20370602T173000" "BEGIN:VTIMEZONE" "TZID:Europe/Paris" \
    "SUMMARY:Full\\, with everything" "DESCRIPTION:First line\\nSecond line\\; with a semicolon" \
    "LOCATION:Room B\\, first floor" "STATUS:TENTATIVE" "CLASS:CONFIDENTIAL" "TRANSP:TRANSPARENT" \
    "URL:https://example.org/full" "CATEGORIES:Work,Meeting" "BEGIN:VALARM" "ACTION:DISPLAY" "TRIGGER:-PT15M"; do
    if printf '%s\n' "$FULL" | grep -qxF -- "$line"; then ok "$line"; else fail "$line - not found in the object"; fi
done
check_equal "components" "$(printf '%s\n' "$FULL" | grep -c '^BEGIN:VEVENT')" "1"
check_not_contains "object" "$FULL" "METHOD:"

step "20. Calendar object - format"
info "Lines of 75 bytes at most, ended by CRLF (RFC 5545 section 3.1). An object is named after its UID, a \"/\" and a \"%\" escaped."

CODE=$(dav GET "$CAL_PATH$LONG_UID.ics")
check_code "GET of the object with a long title" "$CODE" "200"
check_equal "lines of more than 75 bytes" "$(LC_ALL=C grep -cE $'^[^\r]{76}' "$TMPFILE" || true)" "0"
check_equal "lines without CRLF" "$(LC_ALL=C grep -vc $'\r$' "$TMPFILE" || true)" "0"
create "with a slash and a percent in its UID" '{"title": "Slash", "uid": "a/b%c@example.org", "date_start": "2037-08-01T09:00:00Z", "date_end": "2037-08-01T10:00:00Z"}'
SLASH_PATH="${CAL_PATH}a%252Fb%2525c@example.org.ics"
CODE=$(propfind "$CAL_PATH" 1 D:getetag)
check_code "PROPFIND of the calendar" "$CODE" "207"
check_contains "members" "$(hrefs)" "$SLASH_PATH"
CODE=$(dav GET "$SLASH_PATH")
check_code "GET of the object with a slash and a percent in its UID" "$CODE" "200"
check_contains "object" "$(unfold < "$TMPFILE")" "UID:a/b%c@example.org"

step "21. Calendar object - tags"
info "The entity tag is the same everywhere, and the content does not change between two readings."

CODE=$(propfind "$FULL_PATH" 0 D:getetag D:getcontenttype D:getcontentlength D:supported-report-set)
check_code "PROPFIND of the object" "$CODE" "207"
check_equal "supported-report-set" "$(prop_names "$FULL_PATH" supported-report-set)" "D:supported-report D:report C:calendar-multiget D:supported-report D:report C:calendar-query D:supported-report D:report D:expand-property"
check_equal "getetag" "$(prop "$FULL_PATH" getetag)" "$FULL_ETAG"
check_equal "getcontentlength" "$(prop "$FULL_PATH" getcontentlength)" "$(wc -c < "$WORKDIR/object" | tr -d ' ')"
check_equal "getcontenttype" "$(prop "$FULL_PATH" getcontenttype)" "text/calendar; charset=utf-8"
CODE=$(multiget "$CAL_PATH" "" "$FULL_PATH")
check_code "REPORT of the object" "$CODE" "207"
check_equal "getetag" "$(prop "$FULL_PATH" getetag)" "$FULL_ETAG"
check_lines "calendar-data, same as GET" "$(calendar_data)" "$(tr -d '\r' < "$WORKDIR/object")"
CODE=$(dav GET "$FULL_PATH")
check_code "GET of the object again" "$CODE" "200"
cmp -s "$TMPFILE" "$WORKDIR/object" && ok "same content" || fail "the content changed between two readings"
check_equal "ETag" "$(header ETag)" "$FULL_ETAG"
CODE=$(curl -s -o /dev/null -D "$HDRFILE" -w "%{http_code}" -I -u "$USER:$PASS" "$DAV$FULL_PATH")
check_code "HEAD of the object" "$CODE" "200"
check_equal "ETag" "$(header ETag)" "$FULL_ETAG"
CODE=$(dav OPTIONS "$FULL_PATH")
check_equal "Allow" "$(header Allow | tr -d ' ' | tr ',' '\n' | sort | tr '\n' ' ')" "ACL DELETE GET HEAD OPTIONS PROPFIND PUT REPORT "

step "22. Calendar object - Thunderbird"
info "What a user sees in the event."

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
tb_check_some "properties of the event - Thunderbird" "title=Full, with everything
description=First line\\nSecond line; with a semicolon
location=Room B, first floor
url=https://example.org/full
class=CONFIDENTIAL
status=TENTATIVE
transp=TRANSPARENT
categories=Meeting,Work
alarms=DISPLAY -PT15M" details "$DAV$CAL_PATH" "Full, with everything"

# -- 9. TASKS ------------------------------------------------------------------

step "23. Tasks"
info "The tasks of the calendar, as VTODO in the objects and as Thunderbird lists them."

create "with a due date" '{"title": "Due", "date_start": "2037-06-10T08:00:00Z", "date_due": "2037-06-12T16:00:00Z", "status": "in_process", "percent_complete": 40}' tasks
DUE_KEY=$EVT_KEY; DUE_UID=$EVT_UID
create "without due date" '{"title": "No due date", "date_start": "2037-06-10T08:00:00Z"}' tasks
NO_DUE_UID=$EVT_UID
create "completed" '{"title": "Done", "date_start": "2037-06-10T08:00:00Z", "date_due": "2037-06-11T08:00:00Z", "status": "completed", "percent_complete": 100, "completed_at": "2037-06-10T18:00:00Z"}' tasks

CODE=$(dav GET "$CAL_PATH$DUE_UID.ics")
check_code "GET of the task" "$CODE" "200"
DUE=$(unfold < "$TMPFILE")
for line in "BEGIN:VTODO" "SUMMARY:Due" "DTSTART:20370610T080000Z" "DUE:20370612T160000Z" "PERCENT-COMPLETE:40" "STATUS:IN-PROCESS"; do
    if printf '%s\n' "$DUE" | grep -qxF -- "$line"; then ok "$line"; else fail "$line - not found in the task"; fi
done
CODE=$(dav GET "$CAL_PATH$NO_DUE_UID.ics")
check_code "GET of the task without due date" "$CODE" "200"
check_not_contains "task without due date" "$(unfold < "$TMPFILE")" "DUE"

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
tb_check "tasks - Thunderbird" "Due|20370610T080000Z|20370612T160000Z|IN-PROCESS|40
No due date|20370610T080000Z||NEEDS-ACTION|0
Done|20370610T080000Z|20370611T080000Z|COMPLETED|100" tasks "$DAV$CAL_PATH"
SIMPLE_EVENTS="$SIMPLE_EVENTS
Full, with everything|20370602T140000Z|20370602T153000Z"
check_events "events next to the tasks" <<< "$SIMPLE_EVENTS"

# -- 10. CHANGES ---------------------------------------------------------------

step "24. Changes - nothing changed"
info "A sync without change only reads the change tag of the calendar."

CODE=$(propfind "$CAL_PATH" 1 CS:getctag D:getetag)
check_code "PROPFIND of the calendar" "$CODE" "207"
CTAG_BEFORE=$(prop "$CAL_PATH" getctag)
TIMED_ETAG=$(prop "$CAL_PATH$TIMED_UID.ics" getetag)
DAY_ETAG=$(prop "$CAL_PATH$DAY_UID.ics" getetag)
[ "$CTAG_BEFORE" != "$CTAG_EMPTY" ] && ok "getctag changed since the calendar was empty" || fail "getctag did not change"
if $USE_THUNDERBIRD; then tb requests || true; fi
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
tb_check "requests of the sync - Thunderbird" "PROPFIND 207" requests

step "25. Changes - an event moved, another deleted, a third one created"
info "The change tag changes, and only the entity tag of the object changed does."

CODE=$(req -X PATCH "$BASE/events/$TIMED_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"title": "Timed, moved", "date_start": "2037-06-11T15:00:00Z", "date_end": "2037-06-11T16:00:00Z"}')
check_code "PATCH /events moved" "$CODE" "200"
CODE=$(req -X DELETE "$BASE/events/$LONG_KEY" -H "$H_AUTH")
check_code "DELETE /events" "$CODE" "200"
create "created after the first sync" '{"title": "Late", "date_start": "2037-06-19T09:00:00Z", "date_end": "2037-06-19T10:00:00Z"}'
LATE_KEY=$EVT_KEY; LATE_UID=$EVT_UID

CODE=$(propfind "$CAL_PATH" 1 CS:getctag D:getetag)
check_code "PROPFIND of the calendar" "$CODE" "207"
[ "$(prop "$CAL_PATH" getctag)" != "$CTAG_BEFORE" ] && ok "getctag changed" || fail "getctag did not change"
[ "$(prop "$CAL_PATH$TIMED_UID.ics" getetag)" != "$TIMED_ETAG" ] && ok "getetag of the moved event changed" || fail "getetag of the moved event did not change"
check_equal "getetag of another event" "$(prop "$CAL_PATH$DAY_UID.ics" getetag)" "$DAY_ETAG"
check_not_contains "members" "$(hrefs)" "$LONG_UID"
CODE=$(dav GET "$CAL_PATH$LONG_UID.ics")
check_code "GET of the deleted object" "$CODE" "404"

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
CHANGED_EVENTS="$(printf '%s\n' "$SIMPLE_EVENTS" | grep -v -e '^Timed|' -e '^Long title')
Timed, moved|20370611T150000Z|20370611T160000Z
Late|20370619T090000Z|20370619T100000Z"
check_events "events after the changes" <<< "$CHANGED_EVENTS"

# -- 11. DELETION --------------------------------------------------------------

step "26. Deletion - conditions of the request"
info "A client deletes only the version it read: an If-Match naming another entity tag, or If-None-Match: * on an object that exists, is answered 412 and deletes nothing."

LATE_PATH="$CAL_PATH$LATE_UID.ics"
CODE=$(dav GET "$LATE_PATH")
check_code "GET of the object" "$CODE" "200"
LATE_ETAG=$(header ETag)
CODE=$(dav DELETE "$LATE_PATH" -H 'If-Match: "another version"')
check_code "DELETE with If-Match of another version" "$CODE" "412"
CODE=$(dav DELETE "$LATE_PATH" -H "If-None-Match: *")
check_code "DELETE with If-None-Match: *" "$CODE" "412"
CODE=$(dav GET "$LATE_PATH")
check_code "GET of the object kept" "$CODE" "200"
check_equal "ETag" "$(header ETag)" "$LATE_ETAG"

CODE=$(propfind "$CAL_PATH" 0 CS:getctag)
check_code "PROPFIND of the calendar" "$CODE" "207"
CTAG_BEFORE=$(prop "$CAL_PATH" getctag)
CODE=$(dav DELETE "$LATE_PATH" -H "If-Match: $LATE_ETAG")
check_code "DELETE with If-Match of the version read" "$CODE" "204"
CODE=$(dav GET "$LATE_PATH")
check_code "GET of the deleted object" "$CODE" "404"
CODE=$(req "$BASE/events/$LATE_KEY" -H "$H_AUTH")
check_code "GET /events of the deleted object" "$CODE" "404"
CODE=$(dav DELETE "$LATE_PATH")
check_code "DELETE of the deleted object" "$CODE" "404"
CODE=$(propfind "$CAL_PATH" 1 CS:getctag D:getetag)
check_code "PROPFIND of the calendar" "$CODE" "207"
[ "$(prop "$CAL_PATH" getctag)" != "$CTAG_BEFORE" ] && ok "getctag changed" || fail "getctag did not change"
check_not_contains "members" "$(hrefs)" "$LATE_UID"
KEPT_EVENTS=$(printf '%s\n' "$CHANGED_EVENTS" | grep -v '^Late|')

step "27. Deletion - a series and a task"
info "The master of a series takes its moved occurrence along. A task is deleted as an event."

create "weekly series" '{"title": "Weekly", "date_start": "2037-06-01T07:00:00Z", "date_end": "2037-06-01T08:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "weekly", "count": 3, "interval": 1}}'
SERIES_KEY=$EVT_KEY; SERIES_UID=$EVT_UID
CODE=$(req -X PATCH "$BASE/events/$SERIES_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"title": "Weekly, moved", "recurrence_id": "2037-06-08T07:00:00Z", "date_start": "2037-06-09T07:00:00Z", "date_end": "2037-06-09T08:00:00Z"}')
check_code "PATCH /events one occurrence moved" "$CODE" "200"
MOVED_KEY=$(extract '.data.key')
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "series and its moved occurrence" <<< "$KEPT_EVENTS
Weekly|20370601T070000Z|20370601T080000Z
Weekly, moved|20370609T070000Z|20370609T080000Z
Weekly|20370615T070000Z|20370615T080000Z"

CODE=$(dav DELETE "$CAL_PATH$SERIES_UID.ics")
check_code "DELETE of the series" "$CODE" "204"
CODE=$(dav GET "$CAL_PATH$SERIES_UID.ics")
check_code "GET of the deleted series" "$CODE" "404"
CODE=$(req "$BASE/events/$SERIES_KEY" -H "$H_AUTH")
check_code "GET /events of the master" "$CODE" "404"
CODE=$(req "$BASE/events/$MOVED_KEY" -H "$H_AUTH")
check_code "GET /events of the moved occurrence" "$CODE" "404"

CODE=$(dav DELETE "$CAL_PATH$DUE_UID.ics")
check_code "DELETE of a task" "$CODE" "204"
CODE=$(req "$BASE/tasks/$DUE_KEY" -H "$H_AUTH")
check_code "GET /tasks of the deleted task" "$CODE" "404"

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "events after the deletions" <<< "$KEPT_EVENTS"
tb_check "tasks after the deletion - Thunderbird" "No due date|20370610T080000Z||NEEDS-ACTION|0
Done|20370610T080000Z|20370611T080000Z|COMPLETED|100" tasks "$DAV$CAL_PATH"

# -- 12. WRITING ---------------------------------------------------------------

step "28. Writing - events created"
info "The client names the object. A date without time zone is in the one of the calendar, Europe/Paris."

WRITTEN_PATH="${CAL_PATH}client-name.ics"
WRITTEN="BEGIN:VEVENT
UID:written-$CAL_KEY
DTSTAMP:20370601T000000Z
SUMMARY:Written
DTSTART:20370622T100000
DTEND:20370622T110000
END:VEVENT"
CODE=$(put "$WRITTEN_PATH" "$WRITTEN" -H "If-Match: *")
check_code "PUT of an unknown object with If-Match: *" "$CODE" "412"
CODE=$(put "$WRITTEN_PATH" "$WRITTEN" -H "If-None-Match: *")
check_code "PUT of a new object" "$CODE" "201"
check_equal "ETag, the object stored being another one" "$(header ETag)" ""
CODE=$(put "$WRITTEN_PATH" "$WRITTEN" -H "If-None-Match: *")
check_code "PUT with If-None-Match: * of an object that exists" "$CODE" "412"
CODE=$(put "${CAL_PATH}other-name.ics" "$WRITTEN")
check_code "PUT of the same UID under another name" "$CODE" "409"
check_contains "condition" "$(body)" "no-uid-conflict"
CODE=$(dav GET "$WRITTEN_PATH")
check_code "GET of the object" "$CODE" "200"
check_contains "object" "$(unfold < "$TMPFILE")" "DTSTART;TZID=Europe/Paris:20370622T100000"

CODE=$(put "${CAL_PATH}series.ics" "BEGIN:VEVENT
UID:series-$CAL_KEY
DTSTAMP:20370601T000000Z
SUMMARY:Evening
DTSTART;TZID=Europe/Paris:20370602T180000
DTEND;TZID=Europe/Paris:20370602T190000
RRULE:FREQ=WEEKLY;COUNT=3
EXDATE;TZID=Europe/Paris:20370609T180000
END:VEVENT")
check_code "PUT of a series" "$CODE" "201"
CODE=$(put "${CAL_PATH}day.ics" "BEGIN:VEVENT
UID:day-$CAL_KEY
DTSTAMP:20370601T000000Z
SUMMARY:Day off
DTSTART;VALUE=DATE:20370625
DTEND;VALUE=DATE:20370626
END:VEVENT")
check_code "PUT of an all-day event" "$CODE" "201"

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
OTHER_WRITTEN="$KEPT_EVENTS
Evening|20370602T160000Z|20370602T170000Z
Evening|20370616T160000Z|20370616T170000Z
Day off|20370625|20370626"
check_events "events created" <<< "$OTHER_WRITTEN
Written|20370622T080000Z|20370622T090000Z"

step "29. Writing - an event replaced"
info "A client replaces only the version it read. The answers of the guests are kept when the dates do not change."

CODE=$(dav GET "$WRITTEN_PATH")
check_code "GET of the object" "$CODE" "200"
WRITTEN_ETAG=$(header ETag)
sed -e 's/^SUMMARY:.*/SUMMARY:Renamed/' -e 's/20370622T110000/20370622T120000/' "$TMPFILE" > "$WORKDIR/renamed.ics"
CODE=$(put_file "$WRITTEN_PATH" "$WORKDIR/renamed.ics" -H 'If-Match: "another version"')
check_code "PUT with If-Match of another version" "$CODE" "412"
CODE=$(put_file "$WRITTEN_PATH" "$WORKDIR/renamed.ics" -H "If-Match: $WRITTEN_ETAG")
check_code "PUT with If-Match of the version read" "$CODE" "204"
CODE=$(put_file "$WRITTEN_PATH" "$WORKDIR/renamed.ics" -H "If-Match: $WRITTEN_ETAG")
check_code "PUT with If-Match of the version replaced" "$CODE" "412"
CODE=$(put "$WRITTEN_PATH" "${WRITTEN/written-/another-}")
check_code "PUT of another UID" "$CODE" "409"
check_contains "condition" "$(body)" "no-uid-conflict"

MEETING_PATH="${CAL_PATH}meeting.ics"
CODE=$(put "$MEETING_PATH" "BEGIN:VEVENT
UID:meeting-$CAL_KEY
DTSTAMP:20370601T000000Z
SUMMARY:Meeting
DTSTART;TZID=America/New_York:20370623T100000
DTEND;TZID=America/New_York:20370623T110000
RRULE:FREQ=DAILY;COUNT=2
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=ACCEPTED:mailto:guest@example.net
END:VEVENT")
check_code "PUT of a meeting" "$CODE" "201"
CODE=$(dav GET "$MEETING_PATH")
check_code "GET of the meeting" "$CODE" "200"
cp "$TMPFILE" "$WORKDIR/meeting.ics"
CODE=$(put_file "$MEETING_PATH" "$WORKDIR/meeting.ics")
check_code "PUT of the meeting as it was read" "$CODE" "204"
CODE=$(dav GET "$MEETING_PATH")
check_code "GET of the meeting" "$CODE" "200"
check_contains "answer of the guest" "$(unfold < "$TMPFILE" | grep '^ATTENDEE')" "PARTSTAT=ACCEPTED"

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
WRITTEN_EVENTS="$OTHER_WRITTEN
Renamed|20370622T080000Z|20370622T100000Z
Meeting|20370623T140000Z|20370623T150000Z
Meeting|20370624T140000Z|20370624T150000Z"
check_events "events replaced" <<< "$WRITTEN_EVENTS"

step "30. Writing - tasks"
info "A task without start nor due date starts at its creation. A due date alone is kept on its day."

CODE=$(put "${CAL_PATH}someday.ics" "BEGIN:VTODO
UID:someday-$CAL_KEY
DTSTAMP:20370601T000000Z
SUMMARY:Someday
END:VTODO")
check_code "PUT of a task without date" "$CODE" "201"
CODE=$(put "${CAL_PATH}rent.ics" "BEGIN:VTODO
UID:rent-$CAL_KEY
DTSTAMP:20370601T000000Z
SUMMARY:Rent
DUE;VALUE=DATE:20370612
END:VTODO")
check_code "PUT of a task due on a day" "$CODE" "201"
CODE=$(dav GET "${CAL_PATH}rent.ics")
check_code "GET of the task" "$CODE" "200"
check_contains "task" "$(unfold < "$TMPFILE")" "DUE;VALUE=DATE:20370612"
sed -e 's/^STATUS:.*/STATUS:COMPLETED/' "$TMPFILE" > "$WORKDIR/rent.ics"
CODE=$(put_file "${CAL_PATH}rent.ics" "$WORKDIR/rent.ics")
check_code "PUT of the task completed" "$CODE" "204"

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
tb_check "tasks written - Thunderbird" "No due date|20370610T080000Z||NEEDS-ACTION|0
Done|20370610T080000Z|20370611T080000Z|COMPLETED|100
Someday|20370601T000000Z||NEEDS-ACTION|0
Rent||20370612|COMPLETED|0" tasks "$DAV$CAL_PATH"

step "31. Writing - refused"
info "The body names the condition the object fails. Nothing is written."

CODE=$(dav PUT "${CAL_PATH}new.ics" -H "Content-Type: text/vcard" -d "BEGIN:VCARD")
check_code "PUT of a card" "$CODE" "403"
check_contains "condition" "$(body)" "supported-calendar-data"
CODE=$(dav PUT "${CAL_PATH}new.ics" -H "Content-Type: text/calendar" -d "not a calendar")
check_code "PUT of a text that is not iCalendar" "$CODE" "403"
check_contains "condition" "$(body)" "valid-calendar-data"
printf 'BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:a\nSUMMARY:\351\nEND:VEVENT\nEND:VCALENDAR\n' > "$WORKDIR/latin1.ics"
CODE=$(put_file "${CAL_PATH}new.ics" "$WORKDIR/latin1.ics")
check_code "PUT of a text that is not in UTF-8" "$CODE" "403"
check_contains "condition" "$(body)" "valid-calendar-data"
CODE=$(dav PUT "${CAL_PATH}new.ics" -H "Content-Type: text/calendar; charset=iso-8859-1" \
    --data-binary "@$WORKDIR/latin1.ics")
check_code "PUT in another charset" "$CODE" "403"
check_contains "condition" "$(body)" "supported-calendar-data"
printf 'BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:nul-%s\nDTSTAMP:20370601T000000Z\nSUMMARY:a\000b\nDTSTART:20370622T100000Z\nDTEND:20370622T110000Z\nEND:VEVENT\nEND:VCALENDAR\n' \
    "$CAL_KEY" > "$WORKDIR/control.ics"
CODE=$(put_file "${CAL_PATH}new.ics" "$WORKDIR/control.ics")
check_code "PUT of a control character" "$CODE" "403"
check_contains "condition" "$(body)" "valid-calendar-data"
{ printf 'BEGIN:VCALENDAR\n'; head -c 1048576 /dev/zero | tr '\0' 'a'; printf '\nEND:VCALENDAR\n'; } > "$WORKDIR/large.ics"
CODE=$(put_file "${CAL_PATH}new.ics" "$WORKDIR/large.ics")
check_code "PUT of more than 1 MiB" "$CODE" "403"
check_contains "condition" "$(body)" "max-resource-size"
CODE=$(put "${CAL_PATH}new.ics" "$WRITTEN
${WRITTEN/written-/another-}")
check_code "PUT of two UIDs" "$CODE" "403"
check_contains "condition" "$(body)" "valid-calendar-object-resource"
CODE=$(put "${CAL_PATH}new.ics" "${WRITTEN/DTSTAMP/RECURRENCE-ID:20370622T080000Z
DTSTAMP}")
check_code "PUT of an occurrence" "$CODE" "403"
REVERSED="${WRITTEN/written-/reversed-}"
CODE=$(put "${CAL_PATH}new.ics" "${REVERSED/20370622T110000/20370622T090000}")
check_code "PUT of an end before the start" "$CODE" "403"
check_contains "condition" "$(body)" "valid-calendar-data"
LONG="${WRITTEN/written-/long-}"
CODE=$(put "${CAL_PATH}new.ics" "${LONG/20370622T110000/20370624T110000}")
check_code "PUT of an event longer than the limit of the calendar module" "$CODE" "403"
check_contains "condition" "$(body)" "valid-calendar-data"
CODE=$(put "${HOME_PATH}unknown/new.ics" "$WRITTEN")
check_code "PUT in an unknown calendar" "$CODE" "409"
CODE=$(put "${CAL_PATH}new" "$WRITTEN")
check_code "PUT under a name without .ics" "$CODE" "404"

create "weekly series" '{"title": "Moved series", "date_start": "2037-06-04T07:00:00Z", "date_end": "2037-06-04T08:00:00Z", "recurrence_rule": {"frequency": "weekly", "count": 2, "interval": 1}}'
CODE=$(req -X PATCH "$BASE/events/$EVT_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"recurrence_id": "2037-06-11T07:00:00Z", "date_start": "2037-06-12T07:00:00Z", "date_end": "2037-06-12T08:00:00Z"}')
check_code "PATCH /events one occurrence moved" "$CODE" "200"
CODE=$(put "$CAL_PATH$EVT_UID.ics" "${WRITTEN/written-$CAL_KEY/$EVT_UID}")
check_code "PUT of the series without its moved occurrence nor its EXDATE" "$CODE" "403"
CODE=$(dav DELETE "$CAL_PATH$EVT_UID.ics")
check_code "DELETE of the series" "$CODE" "204"

INVITATION="BEGIN:VEVENT
UID:invitation-$CAL_KEY
DTSTAMP:20370601T000000Z
SUMMARY:Invitation
DTSTART:20370626T100000Z
DTEND:20370626T110000Z
ORGANIZER:mailto:organizer@example.net
ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:guest@example.net
ATTENDEE;PARTSTAT=ACCEPTED:mailto:$USER
END:VEVENT"
CODE=$(put "${CAL_PATH}invitation.ics" "$INVITATION")
check_code "PUT of an event organized by someone else" "$CODE" "201"
CODE=$(dav GET "${HOME_PATH}personal/invitation-$CAL_KEY.ics")
check_code "no copy of the invitation in the default calendar of the user, an attendee" "$CODE" "404"
CODE=$(put "${CAL_PATH}invitation.ics" "${INVITATION/SUMMARY:Invitation/SUMMARY:Changed}")
check_code "PUT of this event changed" "$CODE" "403"
check_contains "condition" "$(body)" "allowed-attendee-scheduling-object-change"
ANSWER="${INVITATION/ACCEPTED/DECLINED}"
ANSWER="${ANSWER/END:VEVENT/BEGIN:VALARM
ACTION:DISPLAY
TRIGGER:-PT5M
END:VALARM
END:VEVENT}"
CODE=$(put "${CAL_PATH}invitation.ics" "$ANSWER")
check_code "PUT of the answer and the reminder of the user to this event" "$CODE" "204"
CODE=$(dav GET "${CAL_PATH}invitation.ics")
check_contains "answer of the user" "$(body)" "PARTSTAT=DECLINED"
check_contains "reminder of the user" "$(body)" "TRIGGER:-PT5M"

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "events after the refusals" <<< "$WRITTEN_EVENTS
Invitation|20370626T100000Z|20370626T110000Z"

step "32. Writing - the default calendar"
info "It is named personal, under the DAV root as under the root of SOGo 5, where migrated clients write."

CODE=$(req "$BASE/calendars" -H "$H_AUTH")
check_code "GET /calendars" "$CODE" "200"
DEFAULT_KEY=$(extract '[.data.calendars[] | select(.is_default)][0].key')
PERSONAL_DAY="20370629"
for roots in "/dav/ /SOGo/dav/" "/SOGo/dav/ /dav/"; do
    read -r root other <<< "$roots"
    name="personal/${root//\//}-$CAL_KEY.ics"
    CODE=$(put "$root$USER/Calendar/$name" "BEGIN:VEVENT
UID:${root//\//}-$CAL_KEY
DTSTAMP:20370601T000000Z
SUMMARY:Personal under $root
DTSTART:${PERSONAL_DAY}T100000Z
DTEND:${PERSONAL_DAY}T110000Z
END:VEVENT" -H "If-None-Match: *")
    check_code "PUT in personal under $root" "$CODE" "201"
    CODE=$(dav GET "$other$USER/Calendar/$name")
    check_code "GET under $other" "$CODE" "200"
    check_contains "object" "$(unfold < "$TMPFILE")" "SUMMARY:Personal under $root"
    CODE=$(req "$BASE/calendars/$DEFAULT_KEY/events?start_date_time=$(iso "$PERSONAL_DAY")&end_date_time=$(iso 20370630)" \
        -H "$H_AUTH")
    check_code "GET /events of the default calendar" "$CODE" "200"
    check_contains "events" "$(extract '[.data.events[].title] | join(",")')" "Personal under $root"
    CODE=$(dav DELETE "$other$USER/Calendar/$name")
    check_code "DELETE under $other" "$CODE" "204"
    CODE=$(dav GET "$root$USER/Calendar/$name")
    check_code "GET of the deleted object under $root" "$CODE" "404"
done

step "33. Writing - Thunderbird"
info "Thunderbird writes in a calendar it shows writable: it creates, moves and deletes an event, and answers an invitation."

# Without Thunderbird nothing is written: the REST and DAV readings would wait for its events
if $USE_THUNDERBIRD; then
    TB_UID="thunderbird-$CAL_KEY"
    tb_check "Thunderbird creates an event" "PUT 201" \
        create "$DAV$CAL_PATH" "$TB_UID" 20370627T080000Z 20370627T090000Z "Created by Thunderbird"
    check_events "event created by Thunderbird" <<< "$WRITTEN_EVENTS
Invitation|20370626T100000Z|20370626T110000Z
Created by Thunderbird|20370627T080000Z|20370627T090000Z"
    tb_check "Thunderbird moves the event" "PUT 204" \
        modify "$DAV$CAL_PATH" "$TB_UID" 20370628T080000Z 20370628T093000Z "Moved by Thunderbird"
    check_events "event moved by Thunderbird" <<< "$WRITTEN_EVENTS
Invitation|20370626T100000Z|20370626T110000Z
Moved by Thunderbird|20370628T080000Z|20370628T093000Z"
    tb_check "Thunderbird deletes the event" "DELETE 204" delete "$DAV$CAL_PATH" "$TB_UID"
    check_events "event deleted by Thunderbird" <<< "$WRITTEN_EVENTS
Invitation|20370626T100000Z|20370626T110000Z"

    tb_check "Thunderbird answers the invitation" "PUT 204" \
        answer "$DAV$CAL_PATH" "invitation-$CAL_KEY" "$USER" TENTATIVE
    CODE=$(dav GET "${CAL_PATH}invitation.ics")
    check_code "GET of the invitation" "$CODE" "200"
    check_contains "answer of the user" "$(unfold < "$TMPFILE" | grep "mailto:$USER")" "PARTSTAT=TENTATIVE"
    check_contains "reminder of the user, kept" "$(body)" "TRIGGER:-PT5M"
else
    skip "writes of Thunderbird"
fi

step "34. Writing - series over a change of time"
info "A series is computed in the time zone of its start (RFC 5545 section 3.3.10): started in winter, it keeps its local time in summer, on the local day of BYDAY."

CODE=$(put "${CAL_PATH}monthly-paris.ics" "BEGIN:VEVENT
UID:monthly-paris-$CAL_KEY
DTSTAMP:20370101T000000Z
SUMMARY:Paris at 10:00
DTSTART;TZID=Europe/Paris:20370302T100000
DTEND;TZID=Europe/Paris:20370302T110000
RRULE:FREQ=MONTHLY;COUNT=5
END:VEVENT")
check_code "PUT of a series started in winter in Paris" "$CODE" "201"
CODE=$(put "${CAL_PATH}monday-new-york.ics" "BEGIN:VEVENT
UID:monday-new-york-$CAL_KEY
DTSTAMP:20370101T000000Z
SUMMARY:New York on Mondays at 21:00
DTSTART;TZID=America/New_York:20370105T210000
DTEND;TZID=America/New_York:20370105T220000
RRULE:FREQ=MONTHLY;BYDAY=1MO;COUNT=7
END:VEVENT")
check_code "PUT of a series on the first Monday evening in New York" "$CODE" "201"
CODE=$(dav GET "${CAL_PATH}monthly-paris.ics")
check_contains "series written in its time zone" "$(unfold < "$TMPFILE")" "DTSTART;TZID=Europe/Paris:20370302T100000"

tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "series over a change of time" <<< "$WRITTEN_EVENTS
Invitation|20370626T100000Z|20370626T110000Z
Paris at 10:00|20370602T080000Z|20370602T090000Z
Paris at 10:00|20370702T080000Z|20370702T090000Z
New York on Mondays at 21:00|20370602T010000Z|20370602T020000Z
New York on Mondays at 21:00|20370707T010000Z|20370707T020000Z"

for name in monthly-paris monday-new-york; do
    CODE=$(dav DELETE "${CAL_PATH}$name.ics")
    check_code "DELETE of $name" "$CODE" "204"
done

step "35. Writing - an occurrence of a series"
info "A series is written with its modified occurrences, as \"this occurrence\" of the REST API. Thunderbird moves one, and deletes another one, which leaves an EXDATE."

CODE=$(put "${CAL_PATH}weekly-occurrences.ics" "BEGIN:VEVENT
UID:weekly-occurrences-$CAL_KEY
DTSTAMP:20370101T000000Z
SUMMARY:Weekly
DTSTART;TZID=Europe/Paris:20370602T090000
DTEND;TZID=Europe/Paris:20370602T100000
RRULE:FREQ=WEEKLY;COUNT=3
END:VEVENT
BEGIN:VEVENT
UID:weekly-occurrences-$CAL_KEY
DTSTAMP:20370101T000000Z
RECURRENCE-ID;TZID=Europe/Paris:20370609T090000
SUMMARY:Weekly moved
DTSTART;TZID=Europe/Paris:20370609T110000
DTEND;TZID=Europe/Paris:20370609T120000
END:VEVENT")
check_code "PUT of a series with a modified occurrence" "$CODE" "201"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "series with a modified occurrence" <<< "$WRITTEN_EVENTS
Invitation|20370626T100000Z|20370626T110000Z
Weekly|20370602T070000Z|20370602T080000Z
Weekly moved|20370609T090000Z|20370609T100000Z
Weekly|20370616T070000Z|20370616T080000Z"

if $USE_THUNDERBIRD; then
    tb_check "Thunderbird moves the last occurrence" "PUT 204" \
        move_occurrence "$DAV$CAL_PATH" "weekly-occurrences-$CAL_KEY" 20370616T070000Z 20370616T120000Z 20370616T130000Z
    check_events "occurrence moved by Thunderbird" <<< "$WRITTEN_EVENTS
Invitation|20370626T100000Z|20370626T110000Z
Weekly|20370602T070000Z|20370602T080000Z
Weekly moved|20370609T090000Z|20370609T100000Z
Weekly|20370616T120000Z|20370616T130000Z"
    tb_check "Thunderbird deletes the occurrence moved before" "PUT 204" \
        delete_occurrence "$DAV$CAL_PATH" "weekly-occurrences-$CAL_KEY" 20370609T070000Z
    check_events "occurrence deleted by Thunderbird" <<< "$WRITTEN_EVENTS
Invitation|20370626T100000Z|20370626T110000Z
Weekly|20370602T070000Z|20370602T080000Z
Weekly|20370616T120000Z|20370616T130000Z"
else
    skip "occurrences written by Thunderbird"
fi
CODE=$(dav DELETE "${CAL_PATH}weekly-occurrences.ics")
check_code "DELETE of the series" "$CODE" "204"

step "36. Writing - the occurrences of an invitation"
info "An attendee answers one occurrence of a series, which becomes a component of its own, as \"this occurrence\" of the REST API. The rest belongs to the organizer."

INVITED_SERIES="BEGIN:VEVENT
UID:weekly-invitation-$CAL_KEY
DTSTAMP:20370101T000000Z
SUMMARY:Weekly invitation
DTSTART:20370603T090000Z
DTEND:20370603T100000Z
RRULE:FREQ=WEEKLY;COUNT=3
ORGANIZER:mailto:organizer@example.net
ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:$USER
END:VEVENT"
INVITED_OCCURRENCE="${INVITED_SERIES/RRULE:FREQ=WEEKLY;COUNT=3/RECURRENCE-ID:20370610T090000Z}"
INVITED_OCCURRENCE="${INVITED_OCCURRENCE//20370603T/20370610T}"
CODE=$(put "${CAL_PATH}weekly-invitation.ics" "$INVITED_SERIES")
check_code "PUT of a series organized by someone else" "$CODE" "201"
CODE=$(put "${CAL_PATH}weekly-invitation.ics" "$INVITED_SERIES
${INVITED_OCCURRENCE/NEEDS-ACTION/ACCEPTED}")
check_code "PUT of the answer of the user to the second occurrence" "$CODE" "204"
CODE=$(dav GET "${CAL_PATH}weekly-invitation.ics")
FULL=$(unfold < "$TMPFILE")
check_contains "occurrence answered" "$FULL" "RECURRENCE-ID"
check_contains "answer of the user to the occurrence" "$FULL" "PARTSTAT=ACCEPTED"
CODE=$(put "${CAL_PATH}weekly-invitation.ics" "$INVITED_SERIES
${INVITED_OCCURRENCE/SUMMARY:Weekly invitation/SUMMARY:Changed}")
check_code "PUT of an occurrence changed by the user" "$CODE" "403"
check_contains "condition" "$(body)" "allowed-attendee-scheduling-object-change"
NEW_INVITATION="$INVITED_SERIES
$INVITED_OCCURRENCE"
CODE=$(put "${CAL_PATH}new-invitation.ics" "${NEW_INVITATION//weekly-invitation-/new-invitation-}")
check_code "PUT of a new invitation with an occurrence" "$CODE" "403"
LAST_OCCURRENCE="${INVITED_OCCURRENCE//20370610T/20370617T}"
ANSWERED="$INVITED_SERIES
${INVITED_OCCURRENCE/NEEDS-ACTION/ACCEPTED}
${LAST_OCCURRENCE/NEEDS-ACTION/DECLINED}"
CODE=$(put "${CAL_PATH}weekly-invitation.ics" "$ANSWERED")
check_code "PUT of the answer of the user to the last occurrence" "$CODE" "204"
# The occurrence detached last keeps the EXDATE of its series in the database, which is not served
CODE=$(put "${CAL_PATH}weekly-invitation.ics" "$ANSWERED")
check_code "PUT of the same answers again" "$CODE" "204"
if $USE_THUNDERBIRD; then
    tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
    tb_check "Thunderbird changes the answer to the last occurrence" "PUT 204" \
        answer_occurrence "$DAV$CAL_PATH" "weekly-invitation-$CAL_KEY" 20370617T090000Z "$USER" TENTATIVE
    CODE=$(dav GET "${CAL_PATH}weekly-invitation.ics")
    check_contains "answer of Thunderbird to the occurrence" "$(unfold < "$TMPFILE")" "PARTSTAT=TENTATIVE"
else
    skip "occurrence of an invitation answered by Thunderbird"
fi
CODE=$(dav DELETE "${CAL_PATH}weekly-invitation.ics")
check_code "DELETE of the series" "$CODE" "204"

# -- END -----------------------------------------------------------------------

step "37. Delete - test calendar"
info "Skipped without -d."

if $DO_DELETE; then
    CODE=$(req -X DELETE "$BASE/calendars/$CAL_KEY" -H "$H_AUTH")
    check_code "DELETE /calendars/$CAL_KEY" "$CODE" "200"
    CODE=$(propfind "$CAL_PATH" 0 D:resourcetype)
    check_code "PROPFIND of the deleted calendar" "$CODE" "404"
else
    skip "DELETE calendar $CAL_KEY (run with -d to execute)"
fi

summary
[ "$FAIL_COUNT" -eq 0 ] && exit 0 || exit 1
