#!/usr/bin/env bash
# SOGo 6 DAV server - functional test script for the calendars and the address books
#
# Usage:
#   ./test_dav.sh [OPTIONS] [base_url] [dav_url] [username] [password] [other_username]
#
# Defaults: http://localhost:5000/api/user/v1   http://localhost:5001   sogo-tests1@example.org   sogo
#           sogo-tests2@example.org

set -euo pipefail
trap '' PIPE

usage() {
    cat <<EOF
Usage: $(basename "$0") [OPTIONS] [base_url] [dav_url] [username] [password] [other_username] [directory_only] [other_alias]
       [third_username]

Functional tests for the calendars and the address books of the SOGo 6 DAV server.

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
  -z ZONE     Time zone of Thunderbird (default: Europe/Paris, the one of the test calendar). The expected
              lines are in UTC: the whole run passes in any other zone, America/New_York for instance.
  -h, --help  Show this help message and exit.

POSITIONAL ARGUMENTS:
  base_url    API base URL  (default: http://localhost:5000/api/user/v1)
  dav_url     DAV server    (default: http://localhost:5001)
  username    Test account  (default: sogo-tests1@example.org)
  password    Password      (default: sogo)
  other_username  A second account, with the same password, which invites the user and is invited by it
                  (default: sogo-tests2@example.org)
  directory_only  An account of the user sources that never signed in, without calendar, which no test signs in
                  (free/busy; default: sogo-tests-super@example.org, of the LDAP of the devcontainer)
  other_alias     A secondary address of other_username, another value of the first mail field of US_MAIL
                  (free/busy; default: dude2@example.org, its second mail in the LDAP of the devcontainer, added by
                  ldapmodify through docker exec)
  third_username  A third account, with the same password, invited with the user (interoperability; default:
                  sogo-tests3@example.org)

Thunderbird is started headless on a temporary profile, removed at the end. Its checks are skipped when it is
not installed; THUNDERBIRD names its binary when it is not in a usual place.

The files of the invitation mails (F8) and the public busy time (61c) change settings of the domain of the user
through the admin API, as ADMIN_LOGIN with ADMIN_PASSWORD (default: admin, admin, of the devcontainer), given back at
the end.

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
  13  Series written over REST: the usual kinds of rule, one occurrence, the following ones, all of them, deletions
  14  Series written by Thunderbird and read over REST, time zones written over DAV
  15  Invitations between two users: organized over REST and answered over DAV and by Thunderbird, then the
      reverse; the iMIP mails, when the REST API serves the mailboxes
  16  Alarms: added and dismissed by Thunderbird, on an event and on an invitation; the VALARM of other clients
  17  Transparency: an invitation shown as free or busy by its attendee over DAV, by Thunderbird and over REST
  18  Occurrences declined by an attendee: excluded over DAV, deleted by Thunderbird, detached or not
  19  Calendars shared with the user: listed under their SOGo 5 name with the privileges of the share, read and
      written by class for their owner, own name of the user, not subscribed, revoked
  20  Free/busy: scheduling outbox and inbox, their privileges and reports, busy time requests as Thunderbird and
      Apple send them, what makes a person busy in its calendars and in the ones shared with it, preferences, range,
      REST, refused requests, the limit of attendees, invitations sent by the client, the attendee grid of Thunderbird,
      the Internet free/busy address of Outlook (freebusy.ifb)
  F   Files of the events (RFC 8607 managed attachments): announced with their limits, added, written in the object
      and downloaded over DAV and REST, refused requests and limits, sent back by a client with or without MANAGED-ID,
      copied, removed by a PUT without them, of an invitation, replaced and removed, of a series, in Thunderbird,
      in the invitation mails (attached, sent again, size limit and setting of the domain)
  P   New time proposed (iTIP COUNTER): proposed in its copy as Apple Calendar writes it, read by the organizer and
      mailed to it, withdrawn; to an organizer over DAV, read in its object with its schedule tag unchanged, kept when
      written back without it, declined and accepted over REST; one occurrence of a series proposed by Apple Calendar
  I   Interoperability, the writes of Apple Calendar, Outlook and Thunderbird met in use: the answers of the other
      attendees kept, the entity tag carrying the schedule tag, an invitation answered by its creation, an answer
      rewriting the time zone and the RSVP, an attendee dropped by Outlook, one CANCEL for the attendee taken off, an
      occurrence answered apart kept, a series moved with its occurrences, a series and its occurrence answered by
      Apple, the outbox, a link and an organizer written twice, the link shown as URL to Apple, the alarm Apple writes
      to have none, an alert after the start of an occurrence running
  C   Address books (CardDAV): discovery, a contact of Apple Contacts written and read in vCard 3.0 and 4.0 with its
      groups and labels, kept by the web interface, groups, refused writes, search, properties, shared address books,
      directories, the clients of Apple (single address book of macOS, alias), deletion
  K   Calendars and address books created, renamed and deleted by a client (MKCALENDAR, extended MKCOL, PROPPATCH,
      DELETE): read over DAV and REST, refused creations, the default calendar and address book neither deleted nor
      renamed, the ones shared with the user not deleted
EOF
    exit 0
}

DEFAULT_BASE_URL="http://localhost:5000/api/user/v1"
DEFAULT_DAV_URL="http://localhost:5001"
DEFAULT_LOGIN="sogo-tests1@example.org"
DEFAULT_PASSWORD="sogo"
DEFAULT_OTHER_LOGIN="sogo-tests2@example.org"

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

while getopts "dinhz:" opt; do
    case $opt in
        d) DO_DELETE=true ;;
        i) INTERACTIVE=true ;;
        n) USE_THUNDERBIRD=false ;;
        z) TB_TIMEZONE="$OPTARG" ;;
        h) usage ;;
        *) echo "Unknown option: -$OPTARG  (use -h for help)"; exit 1 ;;
    esac
done
shift $((OPTIND - 1))

BASE="${1:-$DEFAULT_BASE_URL}"
DAV="${2:-$DEFAULT_DAV_URL}"
USER="${3:-$DEFAULT_LOGIN}"
PASS="${4:-$DEFAULT_PASSWORD}"
OTHER="${5:-$DEFAULT_OTHER_LOGIN}"
DIRECTORY_ONLY="${6:-sogo-tests-super@example.org}"
OTHER_ALIAS="${7:-dude2@example.org}"
THIRD="${8:-sogo-tests3@example.org}"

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

# Whether step F8 or 61c changed the settings of the domain, given back at exit
DOMAIN_CHANGED=""
# The lists of USER_MODULE_SETTINGS step 1 changes to put the domain in test state, given back at exit
MODULE_SAVED=""
cleanup() {
    # The domain settings steps F8 and 61c change, given back whatever the outcome of the run
    [ -n "$DOMAIN_CHANGED" ] && restore_domain_settings
    [ -n "$MODULE_SAVED" ] && restore_module_settings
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
# Arguments of the readings: the first and the last day of the range, its end excluded, $FROM and $TO when omitted.
rest_events() {
    local from="${1:-$FROM}" to="${2:-$TO}" code
    code=$(req "$BASE/calendars/$CAL_KEY/events?start_date_time=$(iso "$from")&end_date_time=$(iso "$to")" -H "$H_AUTH")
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
    local from="${1:-$FROM}" to="${2:-$TO}" code members
    code=$(propfind "$CAL_PATH" 1 D:getetag)
    [ "$code" = "207" ] || { echo "PROPFIND HTTP $code"; return; }
    members=$(hrefs | grep '\.ics$' || true)
    # shellcheck disable=SC2086 # one argument per href, none has a space
    code=$(multiget "$CAL_PATH" "<C:expand start=\"${from}T000000Z\" end=\"${to}T000000Z\"/>" $members)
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

# Reads the events of the calendar in the three ways. Arguments: label, and the range of the readings. Expected lines
# on the standard input.
check_events() {
    local label="$1" from="${2:-$FROM}" to="${3:-$TO}" want
    want=$(cat)
    check_lines "$label - REST" "$(rest_events "$from" "$to")" "$want"
    check_lines "$label - DAV" "$(dav_events "$from" "$to")" "$want"
    tb_check "$label - Thunderbird" "$want" events "$DAV$CAL_PATH" "$from" "$to"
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

# The shares of the calendars and of the address books, to users and to anyone, and their export are refused while
# "calendar" and "contact" are in SOGO_D_FOLDER_DISABLE_SHARING, SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH and
# SOGO_D_FOLDER_DISABLE_EXPORT, which the domains hold by default. They are taken out of them through the admin API, as
# ADMIN_LOGIN with ADMIN_PASSWORD (default: admin, admin, of the devcontainer), and the three lists given back at exit.
ADMIN_BASE="${BASE%/user/v1}/admin/v1"
ADMIN_LOGIN="${ADMIN_LOGIN:-admin}"
ADMIN_PASSWORD="${ADMIN_PASSWORD:-admin}"
MODULE_SETTINGS='["SOGO_D_FOLDER_DISABLE_EXPORT", "SOGO_D_FOLDER_DISABLE_SHARING", "SOGO_D_FOLDER_DISABLE_SHARING_ANY_AUTH"]'

# Sets settings of USER_MODULE_SETTINGS through the admin API: in the own configuration of the domain of the user, else
# in the configuration every domain without one takes. Argument: the JSON object of the settings.
set_module_settings() {
    req -X PATCH "$MODULE_TARGET" -H "$H_MODULE_ADMIN" -H "Content-Type: application/json" \
        -d "{\"settings\": {\"USER_MODULE_SETTINGS\": $1}}"
}

# Logs in to the admin API, the header of its token in H_MODULE_ADMIN and the HTTP code in ADMIN_CODE: a token lasts 30
# minutes, which an interactive run can outlast.
admin_login() {
    ADMIN_CODE=$(req -X POST "$ADMIN_BASE/auth/login" -H "Content-Type: application/json" \
        -d "{\"username\":\"$ADMIN_LOGIN\",\"password\":\"$ADMIN_PASSWORD\"}")
    H_MODULE_ADMIN="Authorization: Bearer $(extract '.data.jwt_token')"
}

# Gives the three lists back their values from before the run, with a new token of the admin API.
restore_module_settings() {
    admin_login
    set_module_settings "$MODULE_SAVED" > /dev/null
    MODULE_SAVED=""
}

admin_login
check_code "POST admin /auth/login" "$ADMIN_CODE" "200"
MODULE_DOMAIN="${USER#*@}"
req "$ADMIN_BASE/config/domains/$MODULE_DOMAIN" -H "$H_MODULE_ADMIN" > /dev/null
if [ "$(extract '.data.domain_name')" = "$MODULE_DOMAIN" ]; then
    MODULE_TARGET="$ADMIN_BASE/config/domains/$MODULE_DOMAIN"
    MODULE_PATH='.data.settings.USER_MODULE_SETTINGS'
else
    MODULE_TARGET="$ADMIN_BASE/config/domain-default"
    req "$MODULE_TARGET" -H "$H_MODULE_ADMIN" > /dev/null
    MODULE_PATH='.data.USER_MODULE_SETTINGS'
fi
MODULE_SAVED=$(body | jq -c --argjson names "$MODULE_SETTINGS" \
    "($MODULE_PATH // {}) as \$s | reduce \$names[] as \$n ({}; .[\$n] = (\$s[\$n] // []))")
CODE=$(set_module_settings "$(jq -c 'map_values(. - ["calendar", "contact"])' <<< "$MODULE_SAVED")")
check_code "PATCH admin domain: calendar and contact shares and export allowed (SOGO_D_FOLDER_DISABLE_*)" "$CODE" "200"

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
info "Allow lists the methods of the resource. The Apple clients need calendar-access to add an account. The calendar resources announce that the server sends the iMIP messages of the writes (RFC 6638): the clients leave the scheduling to it."

for path in /dav/ "$PRINCIPAL" "$HOME_PATH"; do
    CODE=$(dav OPTIONS "$path")
    check_code "OPTIONS $path" "$CODE" "200"
    check_equal "Allow" "$(header Allow | tr -d ' ' | tr ',' '\n' | sort | tr '\n' ' ')" "ACL OPTIONS PROPFIND PROPPATCH REPORT "
    if [ "$path" = /dav/ ]; then
        check_equal "DAV" "$(header DAV)" "1, calendar-access, addressbook"
    else
        check_equal "DAV" "$(header DAV)" "1, calendar-access, addressbook, calendar-auto-schedule, calendar-managed-attachments, calendar-managed-attachments-no-recurrence"
    fi
done
CODE=$(dav OPTIONS "$CAL_PATH")
check_code "OPTIONS of a calendar" "$CODE" "200"
check_equal "Allow" "$(header Allow | tr -d ' ' | tr ',' '\n' | sort | tr '\n' ' ')" "ACL DELETE OPTIONS PROPFIND PROPPATCH REPORT "
check_equal "DAV" "$(header DAV)" "1, calendar-access, addressbook, calendar-auto-schedule, calendar-managed-attachments, calendar-managed-attachments-no-recurrence"

step "7. Methods - refused and unknown"
info "PUT writes a calendar object only, DELETE deletes an object, a calendar or an address book (section K), MKCALENDAR creates a calendar at a URL that has none, PROPPATCH writes the properties of a resource: the other writing methods, and PUT and MKCALENDAR of a calendar, are answered 405 with Allow, ACL 403, an unknown one 501. A resource refuses with 403 each property it does not write, and the others with 424: nothing is written (RFC 4918 section 9.2). Removing a property it does not have is not an error."

for method in PUT DELETE MKCALENDAR MOVE COPY POST; do
    if [ "$method" != "PUT" ] && [ "$method" != "MKCALENDAR" ]; then
        CODE=$(dav "$method" "${CAL_PATH}new.ics" -d "")
        check_code "$method of an unknown object" "$CODE" "404"
    fi
    if [ "$method" != "DELETE" ]; then
        CODE=$(dav "$method" "$CAL_PATH" -d "")
        check_code "$method of a calendar" "$CODE" "405"
        check_contains "Allow" "$(header Allow)" "PROPFIND"
    fi
done
PROPPATCH_BODY="<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>Mine</D:displayname></D:prop></D:set><D:remove><D:prop><IC:calendar-order/></D:prop></D:remove></D:propertyupdate>"
CODE=$(dav PROPPATCH "${CAL_PATH}new.ics" -d "$PROPPATCH_BODY")
check_code "PROPPATCH of an unknown object" "$CODE" "404"
CODE=$(dav PROPPATCH "$HOME_PATH" -d "")
check_code "PROPPATCH without body" "$CODE" "400"
CODE=$(dav PROPPATCH "$HOME_PATH" -d "$PROPPATCH_BODY")
check_code "PROPPATCH of the home" "$CODE" "207"
check_contains "displayname refused" "$(prop_status "$HOME_PATH" displayname)" "403"
check_contains "calendar-order, absent, not removed either" "$(prop_status "$HOME_PATH" calendar-order)" "424"
CODE=$(propfind "$HOME_PATH" 0 D:displayname)
check_not_contains "displayname not written" "$(prop "$HOME_PATH" displayname)" "Mine"
CODE=$(dav PROPPATCH "$HOME_PATH" -d "<D:propertyupdate $XMLNS><D:remove><D:prop><IC:calendar-order/></D:prop></D:remove></D:propertyupdate>")
check_code "PROPPATCH removing an absent property" "$CODE" "207"
check_contains "not an error" "$(prop_status "$HOME_PATH" calendar-order)" "200"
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
info "The properties clients show or need to sync. Its owner writes the objects and the properties of the calendar."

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
check_equal "privileges" "$PRIVILEGES" "D:read C:read-free-busy D:write D:write-properties D:write-content D:bind D:unbind "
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
    -d '{"title": "Too long", "date_start": "2037-06-15T08:00:00Z", "date_end": "2037-06-29T08:00:01Z"}')
check_code "POST /events of more than 14 days" "$CODE" "400"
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
check_equal "Allow" "$(header Allow | tr -d ' ' | tr ',' '\n' | sort | tr '\n' ' ')" "ACL DELETE GET HEAD OPTIONS POST PROPFIND PROPPATCH PUT REPORT "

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
info "A sync without change only reads the change tag of the calendar, and the scheduling inbox, empty, which Thunderbird polls once the principal gives it."

CODE=$(propfind "$CAL_PATH" 1 CS:getctag D:getetag)
check_code "PROPFIND of the calendar" "$CODE" "207"
CTAG_BEFORE=$(prop "$CAL_PATH" getctag)
TIMED_ETAG=$(prop "$CAL_PATH$TIMED_UID.ics" getetag)
DAY_ETAG=$(prop "$CAL_PATH$DAY_UID.ics" getetag)
[ "$CTAG_BEFORE" != "$CTAG_EMPTY" ] && ok "getctag changed since the calendar was empty" || fail "getctag did not change"
if $USE_THUNDERBIRD; then tb requests || true; fi
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
tb_check "requests of the sync - Thunderbird" "PROPFIND 207
PROPFIND 207" requests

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
CODE=$(put "${CAL_PATH}new.ics" "${LONG/20370622T110000/20370707T110000}")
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

# -- 13. SERIES WRITTEN OVER REST ----------------------------------------------

step "37. Series over REST - the usual kinds of rule"
info "The usual kinds of rule the REST API accepts, read in the three ways. A series is computed in the time zone of its event, Europe/Paris: its local time stays the same over the change of time of October 25."

W1_FROM=20371001; W1_TO=20371115
create "daily, three times" '{"title": "Daily", "date_start": "2037-10-01T08:00:00Z", "date_end": "2037-10-01T09:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "daily", "count": 3}}'
create "on Tuesdays and Thursdays" '{"title": "Tuesday and Thursday", "date_start": "2037-10-06T07:00:00Z", "date_end": "2037-10-06T08:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "weekly", "by_day": ["TU", "TH"], "count": 4}}'
create "monthly" '{"title": "Monthly", "date_start": "2037-10-05T07:00:00Z", "date_end": "2037-10-05T08:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "monthly", "count": 2}}'
MONTHLY_UID=$EVT_UID
create "on the second Tuesday of the month" '{"title": "Second Tuesday", "date_start": "2037-10-13T16:00:00Z", "date_end": "2037-10-13T17:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "monthly", "by_day": ["2TU"], "count": 2}}'
create "yearly, from the year before" '{"title": "Yearly", "date_start": "2036-10-20T12:00:00Z", "date_end": "2036-10-20T13:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "yearly", "count": 3}}'
create "weekly until a date" '{"title": "Until", "date_start": "2037-10-12T07:00:00Z", "date_end": "2037-10-12T08:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "weekly", "until": "2037-10-26T23:59:59Z"}}'
create "every other day" '{"title": "Every other day", "date_start": "2037-10-21T10:00:00Z", "date_end": "2037-10-21T11:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "daily", "interval": 2, "count": 3}}'
create "all-day, weekly" '{"title": "Weekly day", "date_start": "2037-10-02T00:00:00Z", "date_end": "2037-10-03T00:00:00Z", "all_day": true, "recurrence_rule": {"frequency": "weekly", "count": 3}}'
create "without end" '{"title": "Endless", "date_start": "2037-11-04T13:00:00Z", "date_end": "2037-11-04T14:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "weekly"}}'
ENDLESS_KEY=$EVT_KEY; ENDLESS_UID=$EVT_UID
create "with an occurrence cancelled" '{"title": "Cancelled once", "date_start": "2037-10-27T09:00:00Z", "date_end": "2037-10-27T10:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "daily", "count": 3}}'
CODE=$(req -X PATCH "$BASE/events/$EVT_KEY" -H "$H_JSON" -H "$H_AUTH" -d '{"recurrence_exceptions": ["2037-10-28T09:00:00Z"]}')
check_code "PATCH /events an occurrence cancelled" "$CODE" "200"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "series written over REST" "$W1_FROM" "$W1_TO" <<< "Daily|20371001T080000Z|20371001T090000Z
Daily|20371002T080000Z|20371002T090000Z
Daily|20371003T080000Z|20371003T090000Z
Tuesday and Thursday|20371006T070000Z|20371006T080000Z
Tuesday and Thursday|20371008T070000Z|20371008T080000Z
Tuesday and Thursday|20371013T070000Z|20371013T080000Z
Tuesday and Thursday|20371015T070000Z|20371015T080000Z
Monthly|20371005T070000Z|20371005T080000Z
Monthly|20371105T080000Z|20371105T090000Z
Second Tuesday|20371013T160000Z|20371013T170000Z
Second Tuesday|20371110T170000Z|20371110T180000Z
Yearly|20371020T120000Z|20371020T130000Z
Until|20371012T070000Z|20371012T080000Z
Until|20371019T070000Z|20371019T080000Z
Until|20371026T080000Z|20371026T090000Z
Every other day|20371021T100000Z|20371021T110000Z
Every other day|20371023T100000Z|20371023T110000Z
Every other day|20371025T110000Z|20371025T120000Z
Weekly day|20371002|20371003
Weekly day|20371009|20371010
Weekly day|20371016|20371017
Endless|20371104T130000Z|20371104T140000Z
Endless|20371111T130000Z|20371111T140000Z
Cancelled once|20371027T090000Z|20371027T100000Z
Cancelled once|20371029T090000Z|20371029T100000Z"
CODE=$(dav GET "$CAL_PATH$MONTHLY_UID.ics")
check_code "GET of the monthly series" "$CODE" "200"
check_contains "rule of the monthly series" "$(unfold < "$TMPFILE")" "RRULE:FREQ=MONTHLY;COUNT=2"
check_contains "time zone of the monthly series" "$(unfold < "$TMPFILE")" "DTSTART;TZID=Europe/Paris:20371005T090000"
CODE=$(dav GET "$CAL_PATH$ENDLESS_UID.ics")
check_code "GET of the series without end" "$CODE" "200"
check_contains "rule of the series without end" "$(unfold < "$TMPFILE" | grep '^RRULE')" "RRULE:FREQ=WEEKLY"
check_not_contains "rule of the series without end" "$(unfold < "$TMPFILE" | grep '^RRULE')" "COUNT"
CODE=$(dav DELETE "$CAL_PATH$ENDLESS_UID.ics")
check_code "DELETE of the series without end, created over REST" "$CODE" "204"
CODE=$(req "$BASE/events/$ENDLESS_KEY" -H "$H_AUTH")
check_code "GET /events of the deleted series" "$CODE" "404"

step "38. Series over REST - one occurrence, the following ones, all of them"
info "The three scopes of a change of a series in the REST API, read in the three ways after each change."

W2_FROM=20371116; W2_TO=20371231
create "weekly, five times" '{"title": "Weekly", "date_start": "2037-11-16T09:00:00Z", "date_end": "2037-11-16T10:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "weekly", "count": 5}}'
EDITED_KEY=$EVT_KEY; EDITED_UID=$EVT_UID
CODE=$(req -X PATCH "$BASE/events/$EDITED_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"recurrence_id": "2037-11-23T09:00:00Z", "title": "One occurrence renamed"}')
check_code "PATCH /events one occurrence renamed" "$CODE" "200"
CODE=$(req -X PATCH "$BASE/events/$EDITED_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"recurrence_id": "2037-11-30T09:00:00Z", "date_start": "2037-12-01T09:00:00Z", "date_end": "2037-12-01T10:00:00Z"}')
check_code "PATCH /events one occurrence moved" "$CODE" "200"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "one occurrence renamed, another one moved" "$W2_FROM" "$W2_TO" <<< "Weekly|20371116T090000Z|20371116T100000Z
One occurrence renamed|20371123T090000Z|20371123T100000Z
Weekly|20371201T090000Z|20371201T100000Z
Weekly|20371207T090000Z|20371207T100000Z
Weekly|20371214T090000Z|20371214T100000Z"
CODE=$(req -X PATCH "$BASE/events/$EDITED_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"title": "Weekly renamed", "date_start": "2037-11-16T10:00:00Z", "date_end": "2037-11-16T11:00:00Z"}')
check_code "PATCH /events all the occurrences one hour later" "$CODE" "200"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "all the occurrences one hour later" "$W2_FROM" "$W2_TO" <<< "Weekly renamed|20371116T100000Z|20371116T110000Z
One occurrence renamed|20371123T100000Z|20371123T110000Z
Weekly|20371201T100000Z|20371201T110000Z
Weekly renamed|20371207T100000Z|20371207T110000Z
Weekly renamed|20371214T100000Z|20371214T110000Z"
CODE=$(req -X PATCH "$BASE/events/$EDITED_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"recurrence_id": "2037-12-07T10:00:00Z", "recurrence_range": "THISANDFUTURE", "title": "The following ones"}')
check_code "PATCH /events this occurrence and the following ones" "$CODE" "200"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "the following occurrences renamed" "$W2_FROM" "$W2_TO" <<< "Weekly renamed|20371116T100000Z|20371116T110000Z
One occurrence renamed|20371123T100000Z|20371123T110000Z
Weekly|20371201T100000Z|20371201T110000Z
The following ones|20371207T100000Z|20371207T110000Z
The following ones|20371214T100000Z|20371214T110000Z"
CODE=$(dav GET "$CAL_PATH$EDITED_UID.ics")
check_code "GET of the series cut before the following ones" "$CODE" "200"
check_not_contains "series cut before the following ones" "$(unfold < "$TMPFILE")" "The following ones"

step "39. Series over REST - deletions"
info "An occurrence cancelled, a moved one deleted, the following ones deleted, then the series: the DAV server and Thunderbird follow."

W3_FROM=20370101; W3_TO=20370215
create "daily, five times" '{"title": "Daily", "date_start": "2037-01-05T09:00:00Z", "date_end": "2037-01-05T10:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "daily", "count": 5}}'
CUT_KEY=$EVT_KEY; CUT_UID=$EVT_UID
CODE=$(req -X PATCH "$BASE/events/$CUT_KEY" -H "$H_JSON" -H "$H_AUTH" -d '{"recurrence_exceptions": ["2037-01-06T09:00:00Z"]}')
check_code "PATCH /events an occurrence cancelled" "$CODE" "200"
CODE=$(req -X PATCH "$BASE/events/$CUT_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"recurrence_id": "2037-01-07T09:00:00Z", "title": "Detached"}')
check_code "PATCH /events one occurrence renamed" "$CODE" "200"
DETACHED_KEY=$(extract '.data.key')
CODE=$(req -X DELETE "$BASE/events/$DETACHED_KEY" -H "$H_AUTH")
check_code "DELETE /events of the renamed occurrence" "$CODE" "200"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "an occurrence cancelled, a renamed one deleted" "$W3_FROM" "$W3_TO" <<< "Daily|20370105T090000Z|20370105T100000Z
Daily|20370108T090000Z|20370108T100000Z
Daily|20370109T090000Z|20370109T100000Z"
CODE=$(dav GET "$CAL_PATH$CUT_UID.ics")
CUT_REVISION=$(unfold < "$TMPFILE" | sed -n 's/^SEQUENCE://p')
CODE=$(req -X PATCH "$BASE/events/$CUT_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"recurrence_id": "2037-01-09T09:00:00Z", "recurrence_range": "THISANDFUTURE"}')
check_code "PATCH /events the following occurrences deleted" "$CODE" "200"
CODE=$(dav GET "$CAL_PATH$CUT_UID.ics")
check_equal "series cut, a new revision" "$(unfold < "$TMPFILE" | sed -n 's/^SEQUENCE://p')" "$((${CUT_REVISION:-0} + 1))"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "the following occurrences deleted" "$W3_FROM" "$W3_TO" <<< "Daily|20370105T090000Z|20370105T100000Z
Daily|20370108T090000Z|20370108T100000Z"
CODE=$(req -X DELETE "$BASE/events/$CUT_KEY" -H "$H_AUTH")
check_code "DELETE /events of the series" "$CODE" "200"
CODE=$(dav GET "$CAL_PATH$CUT_UID.ics")
check_code "GET of the deleted series" "$CODE" "404"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "the series deleted" "$W3_FROM" "$W3_TO" <<< ""

# -- 14. THUNDERBIRD AND TIME ZONES --------------------------------------------

step "40. Series written by Thunderbird"
info "Thunderbird creates a series in Europe/Paris, renames, moves and deletes some of its occurrences, then moves a whole series of the REST API. The REST API reads the result. The change of time of March 29 keeps the local time."

W4_FROM=20370215; W4_TO=20370401
if $USE_THUNDERBIRD; then
    TB_SERIES="tb-series-$CAL_KEY"
    tb_check "Thunderbird creates a weekly series" "PUT 201" create_series "$DAV$CAL_PATH" "$TB_SERIES" \
        Europe/Paris:20370216T100000 Europe/Paris:20370216T110000 "FREQ=WEEKLY;COUNT=7" "Series of Thunderbird"
    check_events "series created by Thunderbird" "$W4_FROM" "$W4_TO" <<< "Series of Thunderbird|20370216T090000Z|20370216T100000Z
Series of Thunderbird|20370223T090000Z|20370223T100000Z
Series of Thunderbird|20370302T090000Z|20370302T100000Z
Series of Thunderbird|20370309T090000Z|20370309T100000Z
Series of Thunderbird|20370316T090000Z|20370316T100000Z
Series of Thunderbird|20370323T090000Z|20370323T100000Z
Series of Thunderbird|20370330T080000Z|20370330T090000Z"
    tb_check "Thunderbird renames an occurrence" "PUT 204" \
        retitle_occurrence "$DAV$CAL_PATH" "$TB_SERIES" 20370302T090000Z "Renamed by Thunderbird"
    tb_check "Thunderbird moves an occurrence" "PUT 204" \
        move_occurrence "$DAV$CAL_PATH" "$TB_SERIES" 20370309T090000Z 20370310T090000Z 20370310T100000Z
    tb_check "Thunderbird deletes an occurrence" "PUT 204" \
        delete_occurrence "$DAV$CAL_PATH" "$TB_SERIES" 20370316T090000Z
    check_events "occurrences changed by Thunderbird" "$W4_FROM" "$W4_TO" <<< "Series of Thunderbird|20370216T090000Z|20370216T100000Z
Series of Thunderbird|20370223T090000Z|20370223T100000Z
Renamed by Thunderbird|20370302T090000Z|20370302T100000Z
Series of Thunderbird|20370310T090000Z|20370310T100000Z
Series of Thunderbird|20370323T090000Z|20370323T100000Z
Series of Thunderbird|20370330T080000Z|20370330T090000Z"
    create "weekly, to be moved by Thunderbird" '{"title": "Series of REST", "date_start": "2037-02-17T09:00:00Z", "date_end": "2037-02-17T10:00:00Z", "timezone": "Europe/Paris", "recurrence_rule": {"frequency": "weekly", "count": 3}}'
    REST_SERIES_UID=$EVT_UID
    tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
    tb_check "Thunderbird moves the whole series" "PUT 204" \
        modify "$DAV$CAL_PATH" "$REST_SERIES_UID" 20370217T100000Z 20370217T110000Z "Moved by Thunderbird"
    check_events "series of REST moved by Thunderbird" "$W4_FROM" "$W4_TO" <<< "Series of Thunderbird|20370216T090000Z|20370216T100000Z
Series of Thunderbird|20370223T090000Z|20370223T100000Z
Renamed by Thunderbird|20370302T090000Z|20370302T100000Z
Series of Thunderbird|20370310T090000Z|20370310T100000Z
Series of Thunderbird|20370323T090000Z|20370323T100000Z
Series of Thunderbird|20370330T080000Z|20370330T090000Z
Moved by Thunderbird|20370217T100000Z|20370217T110000Z
Moved by Thunderbird|20370224T100000Z|20370224T110000Z
Moved by Thunderbird|20370303T100000Z|20370303T110000Z"
else
    skip "series written by Thunderbird"
fi

step "41. Time zones written over DAV"
info "Events written with the time zone of their client, read in UTC by the REST API and Thunderbird: summer time in New York and London, winter time in Sydney, a half-hour offset, a flight from one zone to another, a floating date in the zone of the calendar."

W5_FROM=20370401; W5_TO=20370516
# Writes an event with the dates its client gives. Arguments: name, title, value of DTSTART and of DTEND with their
# parameters, other lines of the component.
zoned() {
    local name="$1" title="$2" start="$3" end="$4" line component
    shift 4
    component="BEGIN:VEVENT
UID:tz-$name-$CAL_KEY
DTSTAMP:20370101T000000Z
SUMMARY:$title
DTSTART$start
DTEND$end"
    for line in "$@"; do
        component="$component
$line"
    done
    CODE=$(put "${CAL_PATH}tz-$name.ics" "$component
END:VEVENT")
    check_code "PUT of $title" "$CODE" "201"
}
zoned new-york "New York morning" ";TZID=America/New_York:20370406T090000" ";TZID=America/New_York:20370406T100000"
zoned tokyo "Tokyo morning" ";TZID=Asia/Tokyo:20370406T090000" ";TZID=Asia/Tokyo:20370406T100000"
zoned sydney "Sydney morning" ";TZID=Australia/Sydney:20370407T090000" ";TZID=Australia/Sydney:20370407T100000"
zoned london "London noon" ";TZID=Europe/London:20370408T120000" ";TZID=Europe/London:20370408T130000"
zoned kolkata "Kolkata morning" ";TZID=Asia/Kolkata:20370409T090000" ";TZID=Asia/Kolkata:20370409T100000"
zoned utc "In UTC" ":20370410T090000Z" ":20370410T100000Z"
zoned floating "Floating" ":20370411T090000" ":20370411T100000"
zoned flight "Overnight flight" ";TZID=America/New_York:20370412T220000" ";TZID=Asia/Tokyo:20370414T050000"
zoned day "Day in New York" ";VALUE=DATE:20370415" ";VALUE=DATE:20370416"
zoned series "New York series" ";TZID=America/New_York:20370426T090000" ";TZID=America/New_York:20370426T100000" \
    "RRULE:FREQ=WEEKLY;COUNT=3"
tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
check_events "events in their time zones" "$W5_FROM" "$W5_TO" <<< "New York morning|20370406T130000Z|20370406T140000Z
Tokyo morning|20370406T000000Z|20370406T010000Z
Sydney morning|20370406T230000Z|20370407T000000Z
London noon|20370408T110000Z|20370408T120000Z
Kolkata morning|20370409T033000Z|20370409T043000Z
In UTC|20370410T090000Z|20370410T100000Z
Floating|20370411T070000Z|20370411T080000Z
Overnight flight|20370413T020000Z|20370413T200000Z
Day in New York|20370415|20370416
New York series|20370426T130000Z|20370426T140000Z
New York series|20370503T130000Z|20370503T140000Z
New York series|20370510T130000Z|20370510T140000Z"
CODE=$(dav GET "${CAL_PATH}tz-new-york.ics")
check_code "GET of the event in New York" "$CODE" "200"
check_contains "start of the event in New York" "$(unfold < "$TMPFILE")" "DTSTART;TZID=America/New_York:20370406T090000"
check_contains "time zone of the event in New York" "$(unfold < "$TMPFILE")" "TZID:America/New_York"

# -- 15. INVITATIONS BETWEEN TWO USERS -----------------------------------------

step "42. Invitations - organized over REST, answered over DAV"
info "$OTHER invites the user from the REST API: the server writes a copy in the default calendar of the user, who answers it over DAV, as Apple Calendar writes it too (CUTYPE=UNKNOWN), and in Thunderbird. The organizer reads the answers, moves the event, cancels another one."

RUN="${CAL_KEY:0:8}"
PERSONAL="${HOME_PATH}personal/"
CODE=$(req -X POST "$BASE/auth/login" -H "$H_JSON" -d "{\"username\":\"$OTHER\",\"password\":\"$PASS\"}")
check_code "POST /auth/login of $OTHER" "$CODE" "200"
H_OTHER="Authorization: Bearer $(extract '.data.jwt_token')"
CODE=$(req "$BASE/calendars" -H "$H_OTHER")
check_code "GET /calendars of $OTHER" "$CODE" "200"
OTHER_CAL=$(extract '[.data.calendars[] | select(.is_default)][0].key')
# The answer of an attendee to an event of the organizer. Arguments: key of the event, address of the attendee.
status_of() {
    req "$BASE/events/$1" -H "$H_OTHER" > /dev/null
    extract "[.data.attendees[] | select(.email == \"$2\") | .status][0]"
}
# The organizer invites the user. Arguments: title, start, end, other fields of the JSON body.
invite() {
    CODE=$(req -X POST "$BASE/calendars/$OTHER_CAL/events" -H "$H_JSON" -H "$H_OTHER" -d "{\"title\": \"$1\", \"date_start\": \"$2\", \"date_end\": \"$3\", \"timezone\": \"Europe/Paris\", \"attendees\": [{\"email\": \"$USER\"}]${4:+, $4}}")
    check_code "POST /events $1, organized by $OTHER" "$CODE" "201"
    INVITED_KEY=$(extract '.data.key'); INVITED_UID=$(extract '.data.uid')
}

invite "Invited $RUN" "2037-08-20T08:00:00Z" "2037-08-20T09:00:00Z"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
check_code "GET of the copy in the default calendar" "$CODE" "200"
check_contains "organizer of the copy" "$(unfold < "$TMPFILE" | grep '^ORGANIZER')" "mailto:$OTHER"
check_contains "answer of the user in the copy" "$(unfold < "$TMPFILE" | grep "mailto:$USER")" "PARTSTAT=NEEDS-ACTION"
tb_do "Thunderbird subscribes to the default calendar" open "$DAV$PERSONAL"
tb_check_some "copy in Thunderbird" "organizer=mailto:$OTHER
attendees=mailto:$USER NEEDS-ACTION" details "$DAV$PERSONAL" "Invited $RUN"

CODE=$(dav GET "$COPY")
ETAG=$(header etag)
unfold < "$TMPFILE" | sed "/mailto:$USER/s/PARTSTAT=NEEDS-ACTION/PARTSTAT=ACCEPTED/" > "$WORKDIR/answer.ics"
CODE=$(put_file "$COPY" "$WORKDIR/answer.ics" -H "If-Match: $ETAG")
check_code "PUT of the answer of the user" "$CODE" "204"
check_equal "answer read by the organizer" "$(status_of "$INVITED_KEY" "$USER")" "accepted"
if $USE_THUNDERBIRD; then
    tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
    tb_check "Thunderbird answers the invitation" "PUT 204" answer "$DAV$PERSONAL" "$INVITED_UID" "$USER" TENTATIVE
    check_equal "answer of Thunderbird read by the organizer" "$(status_of "$INVITED_KEY" "$USER")" "tentative"
fi
sed "s/^SUMMARY:.*/SUMMARY:Changed by the attendee/" "$WORKDIR/answer.ics" > "$WORKDIR/changed.ics"
CODE=$(put_file "$COPY" "$WORKDIR/changed.ics")
check_code "PUT of the copy changed by the user" "$CODE" "403"
check_contains "condition" "$(body)" "allowed-attendee-scheduling-object-change"
# Apple Calendar answers with CUTYPE=UNKNOWN on the attendee: no change of the organizer, its User-Agent makes the
# server read it as Apple Calendar writes it
CODE=$(dav GET "$COPY")
unfold < "$TMPFILE" | awk -v user="$USER" '
    /^ATTENDEE/ && index($0, "mailto:" user) {
        print "ATTENDEE;CUTYPE=UNKNOWN;EMAIL=\"" user "\";PARTSTAT=DECLINED;ROLE=REQ-PARTICIPANT:mailto:" user
        next
    }
    { print }' > "$WORKDIR/answer-apple.ics"
CODE=$(put_file "$COPY" "$WORKDIR/answer-apple.ics" -H "If-Match: $(header etag)" \
    -A "macOS/27.2 (26B123) dataaccessd/1.0")
check_code "PUT of the answer as Apple Calendar writes it" "$CODE" "204"
check_equal "answer of Apple read by the organizer" "$(status_of "$INVITED_KEY" "$USER")" "declined"

CODE=$(req -X PATCH "$BASE/events/$INVITED_KEY" -H "$H_JSON" -H "$H_OTHER" \
    -d "{\"title\": \"Moved $RUN\", \"date_start\": \"2037-08-21T08:00:00Z\", \"date_end\": \"2037-08-21T09:00:00Z\"}")
check_code "PATCH /events moved by the organizer" "$CODE" "200"
CODE=$(dav GET "$COPY")
check_contains "copy moved" "$(unfold < "$TMPFILE" | grep '^DTSTART')" "20370821T100000"
check_contains "copy renamed" "$(unfold < "$TMPFILE" | grep '^SUMMARY')" "Moved $RUN"
check_contains "answer of the user asked again" "$(unfold < "$TMPFILE" | grep "mailto:$USER")" "PARTSTAT=NEEDS-ACTION"
tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
tb_check_some "copy moved in Thunderbird" "title=Moved $RUN
attendees=mailto:$USER NEEDS-ACTION" details "$DAV$PERSONAL" "Moved $RUN"
CODE=$(dav DELETE "$COPY")
check_code "DELETE of the copy by the user" "$CODE" "204"
CODE=$(req "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "GET /events of the event of the organizer, kept" "$CODE" "200"
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events by the organizer" "$CODE" "200"

invite "Cancelled $RUN" "2037-08-22T08:00:00Z" "2037-08-22T09:00:00Z"
CODE=$(dav GET "$PERSONAL$INVITED_UID.ics")
check_code "GET of the copy of an invitation" "$CODE" "200"
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events cancelled by the organizer" "$CODE" "200"
CODE=$(dav GET "$PERSONAL$INVITED_UID.ics")
check_code "GET of the copy of the cancelled invitation" "$CODE" "404"

invite "Invited series $RUN" "2037-08-24T08:00:00Z" "2037-08-24T09:00:00Z" '"recurrence_rule": {"frequency": "weekly", "count": 3}'
if $USE_THUNDERBIRD; then
    tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
    tb_check "Thunderbird answers the second occurrence" "PUT 204" \
        answer_occurrence "$DAV$PERSONAL" "$INVITED_UID" 20370831T080000Z "$USER" ACCEPTED
    CODE=$(req "$BASE/calendars/$OTHER_CAL/events?start_date_time=2037-08-24T00:00:00Z&end_date_time=2037-09-08T00:00:00Z" \
        -H "$H_OTHER")
    check_lines "answers read by the organizer, by occurrence" "$(body | jq -r --arg title "Invited series $RUN" \
        --arg user "$USER" '.data.events[] | select(.title == $title)
        | .date_start[0:16] + " " + ([.attendees[] | select(.email == $user) | .status][0])')" "2037-08-24T08:00 needs-action
2037-08-31T08:00 accepted
2037-09-07T08:00 needs-action"
else
    skip "an occurrence of an invitation answered by Thunderbird"
fi
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events of the series by the organizer" "$CODE" "200"
CODE=$(dav GET "$PERSONAL$INVITED_UID.ics")
check_code "GET of the copy of the deleted series" "$CODE" "404"

step "43. Invitations - organized over DAV, answered over REST"
info "The user invites $OTHER from a DAV client: the server writes the copy of $OTHER, who answers from the REST API. The organizer reads the answer, moves the event, then deletes it. An attendee the client schedules (SCHEDULE-AGENT=CLIENT) gets no copy."

ORGANIZED="BEGIN:VEVENT
UID:organized-$CAL_KEY
DTSTAMP:20370101T000000Z
SUMMARY:Organized $RUN
DTSTART:20370822T080000Z
DTEND:20370822T090000Z
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
END:VEVENT"
CODE=$(put "${CAL_PATH}organized.ics" "$ORGANIZED")
check_code "PUT of an event the user organizes" "$CODE" "201"
# The key of the copy of the attendee, found by its title.
copy_of() {
    req "$BASE/calendars/$OTHER_CAL/events?start_date_time=2037-08-20T00:00:00Z&end_date_time=2037-08-30T00:00:00Z" \
        -H "$H_OTHER" > /dev/null
    extract "[.data.events[] | select(.title == \"Organized $RUN\")][0].key"
}
OTHER_COPY=$(copy_of)
[ -n "$OTHER_COPY" ] && ok "copy of $OTHER listed" || fail "copy of $OTHER listed - no event 'Organized $RUN'"
CODE=$(req "$BASE/events/$OTHER_COPY" -H "$H_OTHER")
check_code "GET /events of the copy of $OTHER" "$CODE" "200"
check_equal "answer of $OTHER in the copy" "$(extract "[.data.attendees[] | select(.email == \"$OTHER\") | .status][0]")" "needs-action"
SEQUENCE=$(extract '.data.sequence')
CODE=$(req -X POST "$BASE/events/$OTHER_COPY/attendance" -H "$H_JSON" -H "$H_OTHER" \
    -d "{\"status\": \"accepted\", \"sequence\": ${SEQUENCE:-0}}")
check_code "POST /events/attendance of $OTHER" "$CODE" "200"
CODE=$(dav GET "${CAL_PATH}organized.ics")
ETAG=$(header etag)
check_contains "answer read by the organizer over DAV" "$(unfold < "$TMPFILE" | grep "mailto:$OTHER")" "PARTSTAT=ACCEPTED"
CODE=$(put "${CAL_PATH}organized.ics" "${ORGANIZED//20370822T/20370823T}" -H "If-Match: $ETAG")
check_code "PUT of the event moved by the organizer" "$CODE" "204"
CODE=$(req "$BASE/events/$OTHER_COPY" -H "$H_OTHER")
check_contains "copy of $OTHER moved" "$(extract '.data.date_start')" "2037-08-23T08:00"
CODE=$(dav DELETE "${CAL_PATH}organized.ics")
check_code "DELETE of the event by the organizer" "$CODE" "204"
CODE=$(req "$BASE/events/$OTHER_COPY" -H "$H_OTHER")
check_code "GET /events of the copy of the deleted event" "$CODE" "404"
# Outlook by CalDav Synchronizer sends its invitations itself, SCHEDULE-AGENT=CLIENT on the attendee: the server sends
# no mail but writes the copy of the local attendee, as SOGo 5 does (SCHEDULE_AGENT_DO_NOT_CREATE_EVENT False)
CLIENT_SCHEDULED="${ORGANIZED//organized-$CAL_KEY/client-$CAL_KEY}"
CLIENT_SCHEDULED="${CLIENT_SCHEDULED//Organized $RUN/Client $RUN}"
CLIENT_SCHEDULED="${CLIENT_SCHEDULED//ATTENDEE;PARTSTAT/ATTENDEE;SCHEDULE-AGENT=CLIENT;PARTSTAT}"
CODE=$(put "${CAL_PATH}client-scheduled.ics" "$CLIENT_SCHEDULED")
check_code "PUT of an event whose client schedules the attendee" "$CODE" "201"
req "$BASE/calendars/$OTHER_CAL/events?start_date_time=2037-08-20T00:00:00Z&end_date_time=2037-08-30T00:00:00Z" \
    -H "$H_OTHER" > /dev/null
check_equal "copy written for $OTHER" "$(extract "[.data.events[] | select(.title == \"Client $RUN\")] | length")" "1"
CODE=$(dav DELETE "${CAL_PATH}client-scheduled.ics")
check_code "DELETE of the event" "$CODE" "204"

step "44. iMIP - the mails of the invitations"
info "With a real mail server, the invitation, the answer and the cancellation reach the mailbox of their recipient, read with the REST API, for the writes of the REST API and of the DAV server. The harness of the DAV server has no mailbox: skipped there."

# Waits for a mail of this subject in the inbox of a user. Arguments: authorization header, subject.
mail_received() {
    local auth="$1" subject="$2" box code
    req "$BASE/mailboxes" -H "$auth" > /dev/null
    box=$(extract '.data[0].id')
    for _ in $(seq 1 20); do
        code=$(req "$BASE/mailboxes/$box/folders/INBOX/mails?sort_by=date&sort_order=desc&page_size=50" -H "$auth")
        if [ "$code" = "200" ] && body | jq -e --arg subject "$subject" 'any(.data[]; .subject == $subject)' > /dev/null; then
            return 0
        fi
        sleep 1
    done
    return 1
}
CODE=$(req "$BASE/mailboxes" -H "$H_AUTH")
if [ "$CODE" = "200" ]; then
    invite "Mailed $RUN" "2037-08-25T08:00:00Z" "2037-08-25T09:00:00Z"
    mail_received "$H_AUTH" "Invitation: Mailed $RUN" && ok "invitation received by the user" \
        || fail "invitation received by the user - no mail 'Invitation: Mailed $RUN'"
    req "$BASE/calendars/$DEFAULT_KEY/events?start_date_time=2037-08-25T00:00:00Z&end_date_time=2037-08-26T00:00:00Z" \
        -H "$H_AUTH" > /dev/null
    MY_COPY=$(extract "[.data.events[] | select(.title == \"Mailed $RUN\")][0].key")
    CODE=$(req -X POST "$BASE/events/$MY_COPY/attendance" -H "$H_JSON" -H "$H_AUTH" -d '{"status": "accepted", "sequence": 0}')
    check_code "POST /events/attendance of the user" "$CODE" "200"
    mail_received "$H_OTHER" "Re: Mailed $RUN" && ok "answer received by $OTHER" \
        || fail "answer received by $OTHER - no mail 'Re: Mailed $RUN'"
    CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
    check_code "DELETE /events cancelled by $OTHER" "$CODE" "200"
    mail_received "$H_AUTH" "Cancelled: Mailed $RUN" && ok "cancellation received by the user" \
        || fail "cancellation received by the user - no mail 'Cancelled: Mailed $RUN'"

    # The writes over DAV: the server sends their messages, as for the REST API
    MAILED="BEGIN:VEVENT
UID:mailed-$CAL_KEY
DTSTAMP:20370101T000000Z
SUMMARY:Mailed over DAV $RUN
DTSTART:20370826T080000Z
DTEND:20370826T090000Z
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
END:VEVENT"
    CODE=$(put "${CAL_PATH}mailed.ics" "$MAILED")
    check_code "PUT of an event the user organizes" "$CODE" "201"
    mail_received "$H_OTHER" "Invitation: Mailed over DAV $RUN" && ok "invitation of the DAV write received by $OTHER" \
        || fail "invitation of the DAV write received by $OTHER - no mail 'Invitation: Mailed over DAV $RUN'"
    CODE=$(put "${CAL_PATH}mailed.ics" "${MAILED/SUMMARY:Mailed over DAV/SUMMARY:Renamed over DAV}")
    check_code "PUT of the event renamed" "$CODE" "204"
    mail_received "$H_OTHER" "Invitation: Renamed over DAV $RUN" && ok "new revision received by $OTHER" \
        || fail "new revision received by $OTHER - no mail 'Invitation: Renamed over DAV $RUN'"
    CODE=$(dav DELETE "${CAL_PATH}mailed.ics")
    check_code "DELETE of the event" "$CODE" "204"
    mail_received "$H_OTHER" "Cancelled: Renamed over DAV $RUN" \
        && ok "cancellation of the DAV delete received by $OTHER" \
        || fail "cancellation of the DAV delete received by $OTHER - no mail 'Cancelled: Renamed over DAV $RUN'"

    invite "Answered over DAV $RUN" "2037-08-27T08:00:00Z" "2037-08-27T09:00:00Z"
    CODE=$(dav GET "$PERSONAL$INVITED_UID.ics")
    unfold < "$TMPFILE" | sed "/mailto:$USER/s/PARTSTAT=NEEDS-ACTION/PARTSTAT=ACCEPTED/" > "$WORKDIR/answer.ics"
    CODE=$(put_file "$PERSONAL$INVITED_UID.ics" "$WORKDIR/answer.ics")
    check_code "PUT of the answer of the user" "$CODE" "204"
    mail_received "$H_OTHER" "Re: Answered over DAV $RUN" && ok "answer of the DAV write received by $OTHER" \
        || fail "answer of the DAV write received by $OTHER - no mail 'Re: Answered over DAV $RUN'"
    CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
    check_code "DELETE /events by $OTHER" "$CODE" "200"

    invite "Declined over DAV $RUN" "2037-08-28T08:00:00Z" "2037-08-28T09:00:00Z"
    CODE=$(dav DELETE "$PERSONAL$INVITED_UID.ics")
    check_code "DELETE of the copy by the user" "$CODE" "204"
    mail_received "$H_OTHER" "Re: Declined over DAV $RUN" && ok "decline of the copy deleted received by $OTHER" \
        || fail "decline of the copy deleted received by $OTHER - no mail 'Re: Declined over DAV $RUN'"
    CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
    check_code "DELETE /events by $OTHER" "$CODE" "200"
else
    skip "iMIP mails: no mailbox served at $BASE (HTTP $CODE)"
fi

# -- 16. ALARMS ----------------------------------------------------------------

step "45. Alarms"
info "Thunderbird adds an alarm, which the REST API reads as a reminder, and dismisses it: the alarm stays dismissed, on an event the user organizes without a new revision for its attendees, and on an invitation. The properties a client writes in a VALARM, as Apple to remember an alarm dismissed, are kept."

create "with an attendee, to be reminded" "{\"title\": \"Reminded\", \"date_start\": \"2037-08-03T09:00:00Z\", \"date_end\": \"2037-08-03T10:00:00Z\", \"timezone\": \"Europe/Paris\", \"attendees\": [{\"email\": \"$OTHER\"}]}"
REMINDED_KEY=$EVT_KEY; REMINDED_UID=$EVT_UID
CODE=$(dav GET "$CAL_PATH$REMINDED_UID.ics")
REVISION=$(unfold < "$TMPFILE" | grep '^SEQUENCE' || true)
if $USE_THUNDERBIRD; then
    tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
    tb_check "Thunderbird adds an alarm" "PUT 204" add_alarm "$DAV$CAL_PATH" "$REMINDED_UID" -PT10M
    CODE=$(req "$BASE/events/$REMINDED_KEY" -H "$H_AUTH")
    check_equal "reminder read over REST" "$(extract '[.data.reminders[].minutes_before] | map(tostring) | join(",")')" "10"
    tb_check "Thunderbird dismisses the alarm" "PUT 204" acknowledge_alarm "$DAV$CAL_PATH" "$REMINDED_UID"
    CODE=$(dav GET "$CAL_PATH$REMINDED_UID.ics")
    check_contains "alarm dismissed, kept" "$(unfold < "$TMPFILE")" "X-MOZ-LASTACK"
    check_equal "no new revision for the attendees" "$(unfold < "$TMPFILE" | grep '^SEQUENCE' || true)" "$REVISION"
    invite "Reminded invitation $RUN" "2037-08-04T08:00:00Z" "2037-08-04T09:00:00Z"
    tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
    tb_check "Thunderbird dismisses the alarm of an invitation" "PUT 204" \
        acknowledge_alarm "$DAV$PERSONAL" "$INVITED_UID"
    CODE=$(dav GET "$PERSONAL$INVITED_UID.ics")
    check_contains "alarm of the invitation dismissed, kept" "$(unfold < "$TMPFILE")" "X-MOZ-LASTACK"
    CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
    check_code "DELETE /events of the invitation by $OTHER" "$CODE" "200"
else
    skip "alarms of Thunderbird"
fi
CODE=$(req -X DELETE "$BASE/events/$REMINDED_KEY" -H "$H_AUTH")
check_code "DELETE /events of the event with an attendee, to be reminded" "$CODE" "200"
CODE=$(put "${CAL_PATH}alarm-acknowledged.ics" "BEGIN:VEVENT
UID:alarm-acknowledged-$CAL_KEY
DTSTAMP:20370101T000000Z
SUMMARY:Alarm acknowledged
DTSTART:20370805T090000Z
DTEND:20370805T100000Z
BEGIN:VALARM
ACTION:DISPLAY
TRIGGER:-PT15M
DESCRIPTION:Reminder
UID:alarm-$CAL_KEY
ACKNOWLEDGED:20370805T084600Z
X-WR-ALARMUID:alarm-$CAL_KEY
END:VALARM
END:VEVENT")
check_code "PUT of an alarm dismissed by its client" "$CODE" "201"
CODE=$(dav GET "${CAL_PATH}alarm-acknowledged.ics")
ALARM=$(unfold < "$TMPFILE" | sed -n '/^BEGIN:VALARM/,/^END:VALARM/p')
check_contains "UID of the alarm" "$ALARM" "UID:alarm-$CAL_KEY"
check_contains "alarm dismissed" "$ALARM" "ACKNOWLEDGED:20370805T084600Z"
check_contains "X- property of the alarm" "$ALARM" "X-WR-ALARMUID:alarm-$CAL_KEY"

# -- 17. TRANSPARENCY ----------------------------------------------------------

step "46. Transparency"
info "The attendee of an invitation shows its time as free or busy (TRANSP, RFC 6638 section 3.2.2.1) over DAV, in Thunderbird and over REST. The organizer keeps its own, and moves the event without changing the one of the attendee."

invite "Transparent $RUN" "2037-08-06T08:00:00Z" "2037-08-06T09:00:00Z"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
ETAG=$(header etag)
unfold < "$TMPFILE" | sed "s/^TRANSP:OPAQUE/TRANSP:TRANSPARENT/" > "$WORKDIR/transparent.ics"
CODE=$(put_file "$COPY" "$WORKDIR/transparent.ics" -H "If-Match: $ETAG")
check_code "PUT of the copy shown as free by the user" "$CODE" "204"
CODE=$(req "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_equal "event of the organizer still shown as busy" "$(extract '.data.show_as')" "busy"
CODE=$(req -X PATCH "$BASE/events/$INVITED_KEY" -H "$H_JSON" -H "$H_OTHER" \
    -d '{"date_start": "2037-08-06T09:00:00Z", "date_end": "2037-08-06T10:00:00Z"}')
check_code "PATCH /events moved by the organizer" "$CODE" "200"
CODE=$(dav GET "$COPY")
check_contains "copy moved" "$(unfold < "$TMPFILE" | grep '^DTSTART')" "20370806T110000"
check_equal "copy still shown as free" "$(unfold < "$TMPFILE" | grep '^TRANSP')" "TRANSP:TRANSPARENT"
# A field of the copy of the user, read over REST. Argument: name of the field.
copy_field() {
    req "$BASE/calendars/$DEFAULT_KEY/events?start_date_time=$(iso 20370806)&end_date_time=$(iso 20370807)" \
        -H "$H_AUTH" > /dev/null
    extract "[.data.events[] | select(.title == \"Transparent $RUN\")][0].$1"
}
if $USE_THUNDERBIRD; then
    tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
    tb_check "Thunderbird shows the invitation as busy" "PUT 204" \
        transparency "$DAV$PERSONAL" "$INVITED_UID" OPAQUE
    check_equal "copy read over REST as busy" "$(copy_field show_as)" "busy"
else
    skip "transparency changed by Thunderbird"
fi
CODE=$(req -X PATCH "$BASE/events/$(copy_field key)" -H "$H_JSON" -H "$H_AUTH" -d '{"show_as": "free"}')
check_code "PATCH /events of the copy shown as free by the user" "$CODE" "200"
check_equal "copy read over REST as free" "$(copy_field show_as)" "free"
CODE=$(req "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_equal "event of the organizer still shown as busy" "$(extract '.data.show_as')" "busy"
tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
tb_check_some "copy shown as free in Thunderbird" "transp=TRANSPARENT" details "$DAV$PERSONAL" "Transparent $RUN"
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events of the invitation by $OTHER" "$CODE" "200"

# -- 18. OCCURRENCES DECLINED ---------------------------------------------------

step "47. Occurrences declined by an attendee"
info "The attendee of a series deletes some of its occurrences, as Thunderbird does: the slot excluded from the series, and the component of a detached occurrence removed. This declines the occurrence (RFC 6638 section 3.2.2.3), which stays in the copy of the attendee, declined, and which the organizer reads declined. A slot of no occurrence is refused."

invite "Declined series $RUN" "2037-09-14T08:00:00Z" "2037-09-14T09:00:00Z" '"recurrence_rule": {"frequency": "weekly", "count": 3}'
COPY="$PERSONAL$INVITED_UID.ics"
# The answers of the user to each occurrence, read by the organizer
answers_read() {
    req "$BASE/calendars/$OTHER_CAL/events?start_date_time=2037-09-14T00:00:00Z&end_date_time=2037-09-29T00:00:00Z" \
        -H "$H_OTHER" > /dev/null
    body | jq -r --arg title "Declined series $RUN" --arg user "$USER" '.data.events[] | select(.title == $title)
        | .date_start[0:10] + " " + ([.attendees[] | select(.email == $user) | .status][0])'
}
# PUT of the copy of the user with a slot added to its EXDATE. Argument: the slot, in UTC.
exclude() {
    CODE=$(dav GET "$COPY")
    unfold < "$TMPFILE" | awk -v line="EXDATE:$1" '{ print } /^RRULE/ { print line }' > "$WORKDIR/excluded.ics"
    CODE=$(put_file "$COPY" "$WORKDIR/excluded.ics")
}
exclude 20370914T090000Z
check_code "PUT of the copy excluding a slot of no occurrence" "$CODE" "403"
check_contains "condition" "$(body)" "allowed-attendee-scheduling-object-change"
exclude 20370914T080000Z
check_code "PUT of the copy excluding its first occurrence" "$CODE" "204"
check_lines "first occurrence declined, read by the organizer" "$(answers_read)" "2037-09-14 declined
2037-09-21 needs-action
2037-09-28 needs-action"
CODE=$(dav GET "$COPY")
check_contains "occurrence declined, kept in the copy" "$(unfold < "$TMPFILE" | grep '^RECURRENCE-ID')" "20370914T080000Z"
if $USE_THUNDERBIRD; then
    tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
    tb_check "Thunderbird deletes the second occurrence" "PUT 204" \
        delete_occurrence "$DAV$PERSONAL" "$INVITED_UID" 20370921T080000Z
    tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
    tb_check "Thunderbird accepts the third occurrence" "PUT 204" \
        answer_occurrence "$DAV$PERSONAL" "$INVITED_UID" 20370928T080000Z "$USER" ACCEPTED
    tb_do "Thunderbird syncs" sync "$DAV$PERSONAL"
    tb_check "Thunderbird deletes the third occurrence, detached" "PUT 204" \
        delete_occurrence "$DAV$PERSONAL" "$INVITED_UID" 20370928T080000Z
    check_lines "occurrences deleted by Thunderbird, read declined by the organizer" "$(answers_read)" "2037-09-14 declined
2037-09-21 declined
2037-09-28 declined"
else
    skip "occurrences deleted by Thunderbird"
fi
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events of the series by $OTHER" "$CODE" "200"

step "48. Properties of a calendar"
info "PROPPATCH writes the name, the color (without the alpha of Apple), the description, the time zone (an IANA one) and the transparency of a calendar, read by the REST API as well. All of them or none: a property refused gets its status, 403 or 409, the others 424."

CODE=$(dav PROPPATCH "$CAL_PATH" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>Renamed &amp; checked</D:displayname><IC:calendar-color>#FF2968FF</IC:calendar-color><C:calendar-description>Written over DAV</C:calendar-description><C:schedule-calendar-transp><C:transparent/></C:schedule-calendar-transp></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH of the calendar, as Apple sends it" "$CODE" "207"
check_contains "displayname" "$(prop_status "$CAL_PATH" displayname)" "200"
check_contains "calendar-color" "$(prop_status "$CAL_PATH" calendar-color)" "200"
CODE=$(propfind "$CAL_PATH" 0 D:displayname IC:calendar-color C:calendar-description C:schedule-calendar-transp)
check_equal "displayname" "$(prop "$CAL_PATH" displayname)" "Renamed & checked"
check_equal "calendar-color, without alpha" "$(prop "$CAL_PATH" calendar-color)" "#FF2968"
check_equal "calendar-description" "$(prop "$CAL_PATH" calendar-description)" "Written over DAV"
check_equal "schedule-calendar-transp" "$(prop_names "$CAL_PATH" schedule-calendar-transp)" "C:transparent"
CODE=$(req "$BASE/calendars/$CAL_KEY" -H "$H_AUTH")
check_code "GET /calendars of the calendar" "$CODE" "200"
check_equal "name over REST" "$(body | jq -r '.data.name')" "Renamed & checked"
check_equal "color over REST" "$(body | jq -r '.data.color')" "#FF2968"
check_equal "out of the free busy time over REST" "$(body | jq -r '.data.include_in_freebusy')" "false"

NEW_YORK="BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//SOGo//DAV tests//EN
BEGIN:VTIMEZONE
TZID:America/New_York
BEGIN:STANDARD
DTSTART:19701101T020000
TZOFFSETFROM:-0400
TZOFFSETTO:-0500
END:STANDARD
END:VTIMEZONE
END:VCALENDAR"
CODE=$(dav PROPPATCH "$CAL_PATH" -H "Content-Type: application/xml" --data-binary "<D:propertyupdate $XMLNS><D:set><D:prop><C:calendar-timezone>$NEW_YORK</C:calendar-timezone></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH of the time zone" "$CODE" "207"
check_contains "calendar-timezone" "$(prop_status "$CAL_PATH" calendar-timezone)" "200"
CODE=$(propfind "$CAL_PATH" 0 C:calendar-timezone)
check_contains "calendar-timezone" "$(prop "$CAL_PATH" calendar-timezone)" "TZID:America/New_York"
CODE=$(dav PROPPATCH "$CAL_PATH" -H "Content-Type: application/xml" --data-binary "<D:propertyupdate $XMLNS><D:set><D:prop><C:calendar-timezone>${NEW_YORK/America\/New_York/US-Eastern}</C:calendar-timezone></D:prop></D:set></D:propertyupdate>")
check_contains "a time zone that is not an IANA one" "$(prop_status "$CAL_PATH" calendar-timezone)" "409"

CODE=$(dav PROPPATCH "$CAL_PATH" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>Not written</D:displayname><IC:calendar-color>red</IC:calendar-color><IC:refreshrate>PT1H</IC:refreshrate></D:prop></D:set><D:remove><D:prop><CS:getctag/></D:prop></D:remove></D:propertyupdate>")
check_code "PROPPATCH with properties refused" "$CODE" "207"
check_contains "color that is not one" "$(prop_status "$CAL_PATH" calendar-color)" "409"
check_contains "refreshrate, not stored" "$(prop_status "$CAL_PATH" refreshrate)" "403"
check_contains "getctag, protected" "$(prop_status "$CAL_PATH" getctag)" "403"
check_contains "displayname, valid" "$(prop_status "$CAL_PATH" displayname)" "424"
CODE=$(dav PROPPATCH "$CAL_PATH" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:remove><D:prop><D:displayname/></D:prop></D:remove></D:propertyupdate>")
check_contains "the name, required, not removed" "$(prop_status "$CAL_PATH" displayname)" "403"
CODE=$(propfind "$CAL_PATH" 0 D:displayname)
check_equal "nothing written" "$(prop "$CAL_PATH" displayname)" "Renamed & checked"

CODE=$(dav PROPPATCH "$CAL_PATH" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:remove><D:prop><IC:calendar-color/><C:calendar-description/><C:calendar-timezone/><C:schedule-calendar-transp/><IC:calendar-order/></D:prop></D:remove></D:propertyupdate>")
check_code "PROPPATCH removing the properties" "$CODE" "207"
check_contains "calendar-order, absent, not an error" "$(prop_status "$CAL_PATH" calendar-order)" "200"
CODE=$(propfind "$CAL_PATH" 0 IC:calendar-color C:calendar-description C:calendar-timezone C:schedule-calendar-transp)
check_contains "no color" "$(prop_status "$CAL_PATH" calendar-color)" "404"
check_contains "no description" "$(prop_status "$CAL_PATH" calendar-description)" "404"
check_contains "time zone back to UTC" "$(prop "$CAL_PATH" calendar-timezone)" "TZID:UTC"
check_equal "opaque again" "$(prop_names "$CAL_PATH" schedule-calendar-transp)" "C:opaque"

# -- 19. SHARED CALENDARS ------------------------------------------------------

step "49. Shared calendars - listing and naming"
info "$OTHER shares a calendar with the user over REST, subscribing it: the home of the user lists it under the name SOGo 5 gives a subscribed folder, <owner escaped>_<key>, with the privileges the share gives."

SHARE_RUN="${CAL_KEY:0:8}"
CODE=$(req -X POST "$BASE/calendars" -H "$H_JSON" -H "$H_OTHER" -d "{\"name\": \"Shared $SHARE_RUN\"}")
check_code "POST /calendars of $OTHER" "$CODE" "201"
SHARE_KEY=$(extract '.data.key')
# The events of the owner, one per class shown: public modified by the user, private shown busy
share_event() {
    CODE=$(req -X POST "$BASE/calendars/$SHARE_KEY/events" -H "$H_JSON" -H "$H_OTHER" -d "{\"title\": \"$1 $SHARE_RUN\", \"description\": \"$1 notes\", \"location\": \"$1 room\", \"visibility\": \"$2\", \"date_start\": \"$3\", \"date_end\": \"$4\"}")
    check_code "POST /events $1 of $OTHER" "$CODE" "201"
}
share_event "Shared public" "public" "2037-10-01T10:00:00Z" "2037-10-01T11:00:00Z"
SHARE_PUBLIC_KEY=$(extract '.data.key'); SHARE_PUBLIC_UID=$(extract '.data.uid')
share_event "Shared private" "private" "2037-10-02T10:00:00Z" "2037-10-02T11:00:00Z"
SHARE_PRIVATE_UID=$(extract '.data.uid')
CODE=$(req -X PUT "$BASE/calendars/$SHARE_KEY/share" -H "$H_JSON" -H "$H_OTHER" -d "[{\"c_email\": \"$USER\", \"uid\": \"$USER\", \"user_class\": \"user\", \"subscribe\": true, \"rights\": {\"public\": \"modify\", \"confidential\": \"none\", \"private\": \"view-date-time\", \"can_create_objects\": true, \"can_erase_objects\": true}}]")
check_code "PUT /calendars/share by $OTHER, subscribing the user" "$CODE" "200"
OTHER_ESCAPED=$(printf '%s' "$OTHER" | sed -e 's/_/_U_/g' -e 's/\./_D_/g' -e 's/@/_A_/g')
SHARED_PATH="$HOME_PATH${OTHER_ESCAPED}_$SHARE_KEY/"
CODE=$(propfind "$HOME_PATH" 1 D:displayname)
check_code "PROPFIND of the home" "$CODE" "207"
check_contains "home" "$(hrefs)" "$SHARED_PATH"
check_equal "displayname of the shared calendar" "$(prop "$SHARED_PATH" displayname)" "Shared $SHARE_RUN"
CODE=$(propfind "$SHARED_PATH" 0 D:current-user-privilege-set)
check_code "PROPFIND of the shared calendar" "$CODE" "207"
PRIVILEGES=$(prop_names "$SHARED_PATH" current-user-privilege-set | tr ' ' '\n' | grep -v '^D:privilege$' | tr '\n' ' ')
check_equal "privileges given by the share" "$PRIVILEGES" "D:read C:read-free-busy D:write D:write-properties D:write-content D:bind D:unbind "


step "50. Shared calendars - reading and writing, by class"
info "The objects of the shared calendar are read and written for its owner: the private event shown busy is masked and never written over nor deleted; the public one is written; an event created is organized by the owner, and one the user would organize is refused."

CODE=$(dav GET "$SHARED_PATH$SHARE_PUBLIC_UID.ics")
check_code "GET of the public event" "$CODE" "200"
check_contains "public event" "$(body)" "SUMMARY:Shared public $SHARE_RUN"
check_contains "public event" "$(body)" "LOCATION:Shared public room"
CODE=$(dav GET "$SHARED_PATH$SHARE_PRIVATE_UID.ics")
check_code "GET of the private event" "$CODE" "200"
check_contains "private event, masked" "$(body)" "SUMMARY:Busy"
check_not_contains "private event, masked" "$(body)" "Shared private"
CODE=$(put "$SHARED_PATH$SHARE_PUBLIC_UID.ics" "BEGIN:VEVENT
UID:$SHARE_PUBLIC_UID
DTSTAMP:20370601T000000Z
SUMMARY:Written over DAV $SHARE_RUN
CLASS:PUBLIC
DTSTART:20371001T100000Z
DTEND:20371001T110000Z
END:VEVENT")
check_code "PUT over the public event" "$CODE" "204"
CODE=$(req "$BASE/events/$SHARE_PUBLIC_KEY" -H "$H_OTHER")
check_equal "title read by the owner" "$(extract '.data.title')" "Written over DAV $SHARE_RUN"
CODE=$(put "$SHARED_PATH$SHARE_PRIVATE_UID.ics" "BEGIN:VEVENT
UID:$SHARE_PRIVATE_UID
DTSTAMP:20370601T000000Z
SUMMARY:Busy
CLASS:PRIVATE
DTSTART:20371002T100000Z
DTEND:20371002T110000Z
END:VEVENT")
check_code "PUT over the private event shown busy" "$CODE" "403"
check_contains "condition" "$(body)" "need-privileges"
CODE=$(put "${SHARED_PATH}created-$SHARE_RUN.ics" "BEGIN:VEVENT
UID:shared-created-$SHARE_RUN
DTSTAMP:20370601T000000Z
SUMMARY:Created over DAV $SHARE_RUN
CLASS:PUBLIC
DTSTART:20371003T100000Z
DTEND:20371003T110000Z
END:VEVENT")
check_code "PUT of a new public event" "$CODE" "201"
CODE=$(req "$BASE/calendars/$SHARE_KEY/events?start_date_time=2037-10-03T00:00:00Z&end_date_time=2037-10-03T23:59:59Z" -H "$H_OTHER")
check_equal "organizer of the event created" "$(extract "[.data.events[] | select(.uid == \"shared-created-$SHARE_RUN\") | .organizer.email][0]")" "$OTHER"
CODE=$(put "${SHARED_PATH}organized-$SHARE_RUN.ics" "BEGIN:VEVENT
UID:shared-organized-$SHARE_RUN
DTSTAMP:20370601T000000Z
SUMMARY:Organized by the user $SHARE_RUN
CLASS:PUBLIC
DTSTART:20371004T100000Z
DTEND:20371004T110000Z
ORGANIZER:mailto:$USER
ATTENDEE:mailto:guest@example.org
END:VEVENT")
check_code "PUT of an event the user organizes in the calendar of $OTHER" "$CODE" "403"
check_contains "condition" "$(body)" "valid-organizer"
CODE=$(dav DELETE "$SHARED_PATH$SHARE_PRIVATE_UID.ics")
check_code "DELETE of the private event shown busy" "$CODE" "403"
CODE=$(dav DELETE "$SHARED_PATH$SHARE_PUBLIC_UID.ics")
check_code "DELETE of the public event" "$CODE" "204"


step "51. Shared calendars - own name, properties of the owner"
info "The user names the shared calendar for itself; its other properties stay its owner's: a property changing one is refused, and the others of the request are not written (RFC 4918 section 9.2)."

CODE=$(dav PROPPATCH "$SHARED_PATH" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>Team of the other</D:displayname></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH of the name" "$CODE" "207"
check_contains "displayname" "$(prop_status "$SHARED_PATH" displayname)" "200"
CODE=$(propfind "$SHARED_PATH" 0 D:displayname)
check_equal "own name of the user" "$(prop "$SHARED_PATH" displayname)" "Team of the other"
CODE=$(req "$BASE/calendars/$SHARE_KEY" -H "$H_OTHER")
check_equal "name kept by the owner" "$(extract '.data.name')" "Shared $SHARE_RUN"
CODE=$(dav PROPPATCH "$SHARED_PATH" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><IC:calendar-color>#000000</IC:calendar-color></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH of the color of the owner" "$CODE" "207"
check_contains "calendar-color, the owner's" "$(prop_status "$SHARED_PATH" calendar-color)" "403"
CODE=$(dav PROPPATCH "$SHARED_PATH" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>Not written</D:displayname><C:calendar-description>Taken</C:calendar-description></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH of the name and the description" "$CODE" "207"
check_contains "calendar-description, the owner's" "$(prop_status "$SHARED_PATH" calendar-description)" "403"
check_contains "displayname, not written" "$(prop_status "$SHARED_PATH" displayname)" "424"
CODE=$(propfind "$SHARED_PATH" 0 D:displayname)
check_equal "own name kept" "$(prop "$SHARED_PATH" displayname)" "Team of the other"


step "52. Shared calendars - not subscribed, revocation"
info "A calendar shared without subscription is not listed but found by its path; once its share is removed, the shared calendar is gone."

CODE=$(req -X POST "$BASE/calendars" -H "$H_JSON" -H "$H_OTHER" -d "{\"name\": \"Unlisted $SHARE_RUN\"}")
check_code "POST /calendars of $OTHER" "$CODE" "201"
UNLISTED_KEY=$(extract '.data.key')
CODE=$(req -X PUT "$BASE/calendars/$UNLISTED_KEY/share" -H "$H_JSON" -H "$H_OTHER" -d "[{\"c_email\": \"$USER\", \"uid\": \"$USER\", \"user_class\": \"user\", \"rights\": {\"public\": \"view-all\", \"confidential\": \"none\", \"private\": \"none\", \"can_create_objects\": false, \"can_erase_objects\": false}}]")
check_code "PUT /calendars/share by $OTHER, without subscription" "$CODE" "200"
UNLISTED_PATH="$HOME_PATH${OTHER_ESCAPED}_$UNLISTED_KEY/"
CODE=$(propfind "$HOME_PATH" 1 D:displayname)
check_not_contains "home" "$(hrefs)" "$UNLISTED_PATH"
CODE=$(propfind "$UNLISTED_PATH" 0 D:displayname D:current-user-privilege-set)
check_code "PROPFIND of the calendar not subscribed to" "$CODE" "207"
check_equal "displayname" "$(prop "$UNLISTED_PATH" displayname)" "Unlisted $SHARE_RUN"
PRIVILEGES=$(prop_names "$UNLISTED_PATH" current-user-privilege-set | tr ' ' '\n' | grep -v '^D:privilege$' | tr '\n' ' ')
check_equal "privileges, read only" "$PRIVILEGES" "D:read C:read-free-busy "
CODE=$(req -X PUT "$BASE/calendars/$SHARE_KEY/share" -H "$H_JSON" -H "$H_OTHER" -d "[]")
check_code "PUT /calendars/share by $OTHER, removing the share" "$CODE" "200"
CODE=$(propfind "$SHARED_PATH" 0 D:displayname)
check_code "PROPFIND of the shared calendar once revoked" "$CODE" "404"
CODE=$(propfind "$HOME_PATH" 1 D:displayname)
check_not_contains "home" "$(hrefs)" "$SHARED_PATH"
for SHARE_CAL in "$SHARE_KEY" "$UNLISTED_KEY"; do
    CODE=$(req -X DELETE "$BASE/calendars/$SHARE_CAL" -H "$H_OTHER")
    check_code "DELETE /calendars of $OTHER" "$CODE" "200"
done

# -- 20. FREE/BUSY -------------------------------------------------------------

step "53. Free/busy - scheduling collections"
info "The principal gives the scheduling outbox and inbox while the server sends the invitations of the user (RFC 6638 sections 2.1 and 2.2): Thunderbird asks the busy time of the attendees only then. They are found by the principal; the home lists the outbox, where the Apple clients look for it, not the inbox."

OUTBOX="${HOME_PATH}outbox/"
INBOX="${HOME_PATH}inbox/"
CODE=$(propfind "$PRINCIPAL" 0 C:schedule-outbox-URL C:schedule-inbox-URL C:calendar-user-address-set)
check_code "PROPFIND of the principal" "$CODE" "207"
check_equal "schedule-outbox-URL" "$(prop "$PRINCIPAL" schedule-outbox-URL)" "$OUTBOX"
check_equal "schedule-inbox-URL" "$(prop "$PRINCIPAL" schedule-inbox-URL)" "$INBOX"
check_contains "calendar-user-address-set" "$(prop "$PRINCIPAL" calendar-user-address-set)" "mailto:$USER"
# The other addresses of the user, its aliases, accepted as organizer
USER_ALIASES=$(xpath "//*[local-name()='calendar-user-address-set']/*[local-name()='href']/text()" | sed 's/^mailto://' | grep -vix "$USER" || true)
CODE=$(propfind "/SOGo/dav/$USER/" 0 C:schedule-outbox-URL C:schedule-inbox-URL)
check_code "PROPFIND of the principal under /SOGo/dav/" "$CODE" "207"
check_equal "schedule-outbox-URL under /SOGo/dav/" "$(prop "/SOGo/dav/$USER/" schedule-outbox-URL)" "/SOGo/dav/$USER/Calendar/outbox/"
check_equal "schedule-inbox-URL under /SOGo/dav/" "$(prop "/SOGo/dav/$USER/" schedule-inbox-URL)" "/SOGo/dav/$USER/Calendar/inbox/"
CODE=$(curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X PROPFIND -H "Depth: 0" -u "$USER!work:$PASS" \
    -H "Content-Type: application/xml" -d "<D:propfind $XMLNS><D:prop><C:schedule-outbox-URL/></D:prop></D:propfind>" "$DAV/dav/$USER!work/")
check_code "PROPFIND of the principal of an alias" "$CODE" "207"
check_equal "schedule-outbox-URL of an alias" "$(prop "/dav/$USER!work/" schedule-outbox-URL)" "/dav/$USER!work/Calendar/outbox/"
CODE=$(dav PROPFIND "$PRINCIPAL" -H "Depth: 0" -H "Content-Type: application/xml" -d "<D:propfind $XMLNS><D:allprop/></D:propfind>")
check_code "PROPFIND allprop of the principal" "$CODE" "207"
check_not_contains "allprop (RFC 6638 section 2.1.1)" "$(body)" "schedule-outbox-URL"
check_not_contains "allprop (RFC 6638 section 2.1.1)" "$(body)" "schedule-inbox-URL"

CODE=$(propfind "$OUTBOX" 0 D:resourcetype D:current-user-privilege-set)
check_code "PROPFIND of the outbox" "$CODE" "207"
check_equal "resourcetype of the outbox" "$(prop_names "$OUTBOX" resourcetype)" "D:collection C:schedule-outbox"
check_equal "privileges on the outbox" "$(xpath "//*[local-name()='current-user-privilege-set']/*[local-name()='privilege']/*" | grep -oE "<[A-Za-z]+:[a-z-]+" | sed 's/<//' | tr '\n' ' ' | sed 's/ $//')" "D:read C:schedule-send-freebusy"
# Privileges defined on a box, those of a privilege aggregated by another (RFC 3744 section 5.3, RFC 6638 sections 6 and 6.3)
supported_privileges() { xpath "//*[local-name()='supported-privilege-set']//*[local-name()='privilege']/*" | grep -oE "<[A-Za-z]+:[a-z-]+" | sed 's/<//' | tr '\n' ' ' | sed 's/ $//'; }
contained_privileges() { xpath "//*[local-name()='supported-privilege'][*[local-name()='privilege']/*[local-name()='$1']]/*[local-name()='supported-privilege']/*[local-name()='privilege']/*" | grep -oE "<[A-Za-z]+:[a-z-]+" | sed 's/<//' | tr '\n' ' ' | sed 's/ $//'; }
CODE=$(propfind "$OUTBOX" 0 D:supported-privilege-set C:max-attendees-per-instance)
check_code "PROPFIND of the privileges of the outbox" "$CODE" "207"
check_equal "supported-privilege-set of the outbox" "$(supported_privileges)" "D:read C:schedule-send C:schedule-send-invite C:schedule-send-reply C:schedule-send-freebusy"
check_equal "privileges aggregated by schedule-send" "$(contained_privileges schedule-send)" "C:schedule-send-invite C:schedule-send-reply C:schedule-send-freebusy"
check_equal "max-attendees-per-instance of the outbox (RFC 6638 section 2.1)" "$(prop "$OUTBOX" max-attendees-per-instance)" "100"
CODE=$(dav PROPFIND "$OUTBOX" -H "Depth: 0" -H "Content-Type: application/xml" -d "<D:propfind $XMLNS><D:allprop/></D:propfind>")
check_code "PROPFIND allprop of the outbox" "$CODE" "207"
check_not_contains "allprop (RFC 4791 section 5.2.9)" "$(body)" "max-attendees-per-instance"
CODE=$(propfind "$OUTBOX" 1 D:resourcetype)
check_code "PROPFIND Depth 1 of the outbox" "$CODE" "207"
check_equal "members of the outbox" "$(hrefs)" "$OUTBOX"
CODE=$(propfind "$INBOX" 0 D:resourcetype D:current-user-privilege-set)
check_code "PROPFIND of the inbox" "$CODE" "207"
check_equal "resourcetype of the inbox" "$(prop_names "$INBOX" resourcetype)" "D:collection C:schedule-inbox"
check_equal "privileges on the inbox" "$(xpath "//*[local-name()='current-user-privilege-set']/*[local-name()='privilege']/*" | grep -oE "<[A-Za-z]+:[a-z-]+" | sed 's/<//' | tr '\n' ' ' | sed 's/ $//')" "D:read"
CODE=$(propfind "$INBOX" 0 D:supported-privilege-set)
check_code "PROPFIND of the privileges of the inbox" "$CODE" "207"
check_equal "supported-privilege-set of the inbox" "$(supported_privileges)" "D:read C:schedule-deliver C:schedule-deliver-invite C:schedule-deliver-reply C:schedule-query-freebusy"
check_equal "privileges aggregated by schedule-deliver" "$(contained_privileges schedule-deliver)" "C:schedule-deliver-invite C:schedule-deliver-reply C:schedule-query-freebusy"
CODE=$(propfind "$INBOX" 1 D:resourcetype)
check_code "PROPFIND Depth 1 of the inbox" "$CODE" "207"
check_equal "members of the inbox" "$(hrefs)" "$INBOX"
CODE=$(propfind "$HOME_PATH" 1 D:resourcetype)
check_code "PROPFIND Depth 1 of the home" "$CODE" "207"
check_contains "home" "$(hrefs)" "$OUTBOX"
check_not_contains "home" "$(hrefs)" "$INBOX"
check_contains "home" "$(hrefs)" "$CAL_PATH"

step "54. Free/busy - methods of the scheduling collections"
info "The outbox serves POST, nothing else does, and both collections announce calendar-auto-schedule (RFC 6638 section 2). They have no content and no member written by PUT. The inbox, always empty, answers calendar-query and calendar-multiget with no object (RFC 6638 section 2.2)."

for path in "$OUTBOX" "$INBOX" "$CAL_PATH" "$HOME_PATH" "$PRINCIPAL"; do
    CODE=$(dav OPTIONS "$path")
    check_code "OPTIONS $path" "$CODE" "200"
    check_contains "DAV of $path" "$(header DAV)" "calendar-auto-schedule"
    if [ "$path" = "$OUTBOX" ]; then
        check_contains "Allow of the outbox" "$(header Allow)" "POST"
    else
        check_not_contains "Allow of $path" "$(header Allow)" "POST"
    fi
done
for method in GET PUT DELETE MKCOL; do
    for path in "$OUTBOX" "$INBOX"; do
        CODE=$(dav "$method" "$path" -H "Content-Type: text/calendar" --data-binary "BEGIN:VCALENDAR")
        check_code "$method $path" "$CODE" "405"
        check_contains "Allow of $path after $method" "$(header Allow)" "PROPFIND"
    done
done
for path in "${OUTBOX}x.ics" "${INBOX}x.ics"; do
    CODE=$(put "$path" "BEGIN:VEVENT
UID:fb-member-$CAL_KEY
DTSTART:20380306T080000Z
DTEND:20380306T090000Z
SUMMARY:Member
END:VEVENT")
    check_code "PUT $path" "$CODE" "409"
done
CODE=$(dav PROPPATCH "$OUTBOX" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>Out</D:displayname></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH of the outbox" "$CODE" "207"
check_contains "displayname of the outbox" "$(prop_status "$OUTBOX" displayname)" "403"
for path in "$PRINCIPAL" "$HOME_PATH" "$CAL_PATH" "$INBOX"; do
    CODE=$(dav POST "$path" -H "Content-Type: text/calendar" --data-binary "BEGIN:VCALENDAR")
    check_code "POST $path" "$CODE" "405"
done
CODE=$(dav POST "/dav/$OTHER/Calendar/outbox/" -H "Content-Type: text/calendar" --data-binary "BEGIN:VCALENDAR")
check_code "POST to the outbox of $OTHER" "$CODE" "404"
CODE=$(curl -s -o "$TMPFILE" -w "%{http_code}" -X POST -H "Content-Type: text/calendar" --data-binary "BEGIN:VCALENDAR" "$DAV$OUTBOX")
check_code "POST without credentials" "$CODE" "401"
CODE=$(propfind "$INBOX" 0 D:supported-report-set)
check_code "PROPFIND of the reports of the inbox" "$CODE" "207"
check_equal "supported-report-set of the inbox" "$(prop_names "$INBOX" supported-report-set)" "D:supported-report D:report C:calendar-multiget D:supported-report D:report C:calendar-query D:supported-report D:report D:expand-property"
CODE=$(query "$INBOX" "")
check_code "REPORT calendar-query of the inbox" "$CODE" "207"
check_equal "objects of the inbox" "$(hrefs | grep -c . || true)" "0"
CODE=$(query "$INBOX" '<C:comp-filter name="VEVENT"><C:time-range start="20380301T000000Z" end="20380401T000000Z"/></C:comp-filter>')
check_code "REPORT calendar-query of the inbox over a range" "$CODE" "207"
check_equal "objects of the inbox over a range" "$(hrefs | grep -c . || true)" "0"
CODE=$(multiget "$INBOX" "" "${INBOX}x.ics" "${INBOX}y.ics")
check_code "REPORT calendar-multiget of the inbox" "$CODE" "207"
check_equal "answers of the inbox" "$(hrefs | grep -c .)" "2"
check_equal "answers not found" "$(xpath "//*[local-name()='response']/*[local-name()='status']/text()" | grep -c " 404 ")" "2"
CODE=$(free_busy "$INBOX" 20380306T000000Z 20380307T000000Z)
check_code "REPORT free-busy-query of the inbox" "$CODE" "403"
check_contains "condition" "$(body)" "supported-report"
CODE=$(query "$OUTBOX" "")
check_code "REPORT calendar-query of the outbox" "$CODE" "403"
check_contains "condition" "$(body)" "supported-report"

# Answers of a busy time request in $TMPFILE, read by fb.py. Arguments: what to read (answers, periods, lines or
# overlap), the address of a recipient or a range.
cat > "$WORKDIR/fb.py" <<'PYEOF'
import sys
import xml.etree.ElementTree as ET

CALDAV, DAV = "{urn:ietf:params:xml:ns:caldav}", "{DAV:}"
mode, args = sys.argv[1], sys.argv[2:]
if mode == "overlap":
    # Periods "TYPE|start|end" on the standard input, overlapping the range of the arguments
    start, end = args
    print("yes" if any(line.split("|")[1] < end and line.split("|")[2] > start for line in sys.stdin if "|" in line) else "no")
    sys.exit(0)
try:
    root = ET.fromstring(sys.stdin.buffer.read())
except ET.ParseError:
    sys.exit(0)
for response in root.findall(CALDAV + "response"):
    href = response.findtext(f"{CALDAV}recipient/{DAV}href", "")
    status = response.findtext(CALDAV + "request-status", "")
    data = response.findtext(CALDAV + "calendar-data")
    if mode == "answers":
        print(f"{href}|{status}|{'data' if data else 'no data'}")
        continue
    if href != args[0] or data is None:
        continue
    for line in data.replace("\r\n", "\n").replace("\n ", "").split("\n"):
        name, _, value = line.partition(":")
        params = name.split(";")
        if mode == "periods" and params[0] == "FREEBUSY":
            fbtype = next((param[7:] for param in params[1:] if param.startswith("FBTYPE=")), "BUSY")
            for period in value.split(","):
                print(fbtype + "|" + period.replace("/", "|"))
        elif mode == "lines" and params[0] in ("METHOD", "DTSTART", "DTEND", "ORGANIZER", "ATTENDEE", "SUMMARY"):
            print(f"{params[0]}:{value}")
PYEOF
fb() { python3 "$WORKDIR/fb.py" "$@" < "$TMPFILE"; }
# Posts a busy time request to the outbox. Arguments: start, end, ORGANIZER value, ATTENDEE values; other curl
# arguments in FB_CURL.
FB_CURL=()
fb_post() {
    local start="$1" end="$2" organizer="$3" attendee lines=""
    shift 3
    for attendee in "$@"; do lines="${lines}ATTENDEE;PARTSTAT=NEEDS-ACTION;ROLE=REQ-PARTICIPANT:$attendee"$'\r\n'; done
    printf 'BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Tests//EN\r\nMETHOD:REQUEST\r\nBEGIN:VFREEBUSY\r\nUID:fb-%s\r\nDTSTAMP:20380101T000000Z\r\nDTSTART:%s\r\nDTEND:%s\r\nORGANIZER:%s\r\n%sEND:VFREEBUSY\r\nEND:VCALENDAR\r\n' \
        "$CAL_KEY" "$start" "$end" "$organizer" "$lines" > "$WORKDIR/fb.ics"
    dav POST "$OUTBOX" -H "Content-Type: text/calendar; charset=utf-8" --data-binary "@$WORKDIR/fb.ics" ${FB_CURL[@]+"${FB_CURL[@]}"}
}
# Posts a body to the outbox. Arguments: body, Content-Type (text/calendar when omitted).
fb_post_body() {
    printf '%s\n' "$1" | python3 -c 'import sys; sys.stdout.write(sys.stdin.read().replace("\n", "\r\n"))' > "$WORKDIR/fb.ics"
    dav POST "$OUTBOX" -H "Content-Type: ${2:-text/calendar; charset=utf-8}" --data-binary "@$WORKDIR/fb.ics"
}
# The busy time of an address over a range, compared with the expected periods "TYPE|start|end". A range already busy
# before the test on this server is skipped. Arguments: label, address, start, end, expected periods.
fb_check() {
    local label="$1" address="$2" start="$3" end="$4" want="$5" baseline="$WORKDIR/baseline-$2"
    if [ -f "$baseline" ] && [ "$(python3 "$WORKDIR/fb.py" overlap "$start" "$end" < "$baseline")" = "yes" ]; then
        skip "$label - the range is busy on this server before the test"
        return
    fi
    CODE=$(fb_post "$start" "$end" "mailto:$USER" "mailto:$address")
    check_code "POST busy time of $address, $label" "$CODE" "200"
    check_lines "$label" "$(fb periods "mailto:$address")" "$want"
}
FB_FROM=20380306T000000Z
FB_TO=20380401T000000Z

step "55. Free/busy - answer of the outbox"
info "Thunderbird asks one attendee per POST, Apple several: one answer per calendar user asked, once per address, in the order of the request, with its busy time (RFC 6638 section 5, appendix B.5). An address of no account of the user sources, an external one or one that is not a mailto is an invalid calendar user."

# The busy time of the two accounts before the events of the test, to skip the ranges already busy on this server
for address in "$USER" "$OTHER"; do
    CODE=$(fb_post "$FB_FROM" "$FB_TO" "mailto:$USER" "mailto:$address")
    check_code "POST busy time of $address before the test" "$CODE" "200"
    fb periods "mailto:$address" > "$WORKDIR/baseline-$address"
done
FB_RUN="${CAL_KEY:0:8}"
CODE=$(req -X POST "$BASE/calendars" -H "$H_JSON" -H "$H_AUTH" -d "{\"name\": \"Free busy $FB_RUN\", \"timezone\": \"Europe/Paris\"}")
check_code "POST /calendars of the busy time of the user" "$CODE" "201"
FB_KEY=$(extract '.data.key')
FB_PATH="$HOME_PATH$FB_KEY/"
# An event of a calendar. Arguments: label, key of the calendar, authorization header, start, end, other fields.
fb_event() {
    CODE=$(req -X POST "$BASE/calendars/$2/events" -H "$H_JSON" -H "$3" -d "{\"title\": \"$1 $FB_RUN\", \"date_start\": \"$4\", \"date_end\": \"$5\", \"timezone\": \"Europe/Paris\"${6:+, $6}}")
    check_code "POST /events $1" "$CODE" "201"
}
fb_event "Busy" "$FB_KEY" "$H_AUTH" "2038-03-06T08:07:00Z" "2038-03-06T08:49:00Z" '"show_as": "busy"'

CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$USER" "mailto:$USER")
check_code "POST busy time of the user, as Thunderbird" "$CODE" "200"
check_contains "Content-Type" "$(header Content-Type)" "application/xml"
check_equal "answers" "$(fb answers)" "mailto:$USER|2.0;Success|data"
check_lines "reply of the user" "$(fb lines "mailto:$USER")" "METHOD:REPLY
DTSTART:20380306T080000Z
DTEND:20380306T090000Z
ORGANIZER:mailto:$USER
ATTENDEE:mailto:$USER"
check_lines "busy time of the user" "$(fb periods "mailto:$USER")" "BUSY|20380306T080700Z|20380306T084900Z"
FB_CURL=(-H "Originator: mailto:$USER" -H "Recipient: mailto:$USER")
CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$USER" "mailto:$USER")
FB_CURL=()
check_code "POST with the Originator and Recipient headers of Thunderbird" "$CODE" "200"
check_lines "busy time with the headers" "$(fb periods "mailto:$USER")" "BUSY|20380306T080700Z|20380306T084900Z"

fb_event "Other busy" "$OTHER_CAL" "$H_OTHER" "2038-03-10T08:07:00Z" "2038-03-10T08:49:00Z"
FB_OTHER_KEY=$(extract '.data.key')
fb_check "event of $OTHER" "$OTHER" 20380310T080000Z 20380310T090000Z "BUSY|20380310T080700Z|20380310T084900Z"

UNKNOWN="nobody-$FB_RUN@$(printf '%s' "$USER" | sed 's/.*@//')"
CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$USER" "mailto:$USER" "mailto:$OTHER" "mailto:$UNKNOWN" "mailto:someone@example.net")
check_code "POST of four attendees, as Apple" "$CODE" "200"
check_equal "answers in order" "$(fb answers)" "mailto:$USER|2.0;Success|data
mailto:$OTHER|2.0;Success|data
mailto:$UNKNOWN|3.7;Invalid calendar user|no data
mailto:someone@example.net|3.7;Invalid calendar user|no data"
UPPER=$(printf '%s' "$OTHER" | tr '[:lower:]' '[:upper:]')
CODE=$(fb_post 20380310T080000Z 20380310T090000Z "mailto:$USER" "mailto:$OTHER" "mailto:$UPPER")
check_code "POST of an attendee twice" "$CODE" "200"
check_equal "one answer per address" "$(fb answers)" "mailto:$OTHER|2.0;Success|data"
CODE=$(fb_post 20380310T080000Z 20380310T090000Z "MAILTO:$USER" "MAILTO:$UPPER")
check_code "POST in capitals" "$CODE" "200"
check_equal "address in capitals" "$(fb answers)" "mailto:$UPPER|2.0;Success|data"
CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$USER" "urn:uuid:fb-$FB_RUN" "http://example.net/fb")
check_code "POST of addresses that are not mailto" "$CODE" "200"
check_equal "addresses that are not mailto" "$(fb answers)" "urn:uuid:fb-$FB_RUN|3.7;Invalid calendar user|no data
http://example.net/fb|3.7;Invalid calendar user|no data"
if [ -n "$DIRECTORY_ONLY" ]; then
    CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$USER" "mailto:$DIRECTORY_ONLY")
    check_code "POST of an account without calendar" "$CODE" "200"
    check_equal "account without calendar" "$(fb answers)" "mailto:$DIRECTORY_ONLY|3.7;Invalid calendar user|no data"
else
    skip "account of the user sources without calendar (give one as 6th argument)"
fi
if [ -n "$OTHER_ALIAS" ]; then
    CODE=$(fb_post 20380310T080000Z 20380310T090000Z "mailto:$USER" "mailto:$OTHER_ALIAS")
    check_code "POST of an alias of $OTHER" "$CODE" "200"
    info "KNOWN LIMIT: an alias in another field of US_MAIL than the first is not found"
    check_equal "alias of $OTHER" "$(fb answers)" "mailto:$OTHER_ALIAS|2.0;Success|data"
else
    skip "alias of $OTHER (give one as 7th argument)"
fi
if [ -n "$USER_ALIASES" ]; then
    CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$(printf '%s' "$USER_ALIASES" | head -1)" "mailto:$USER")
    check_code "POST organized by an alias of the user" "$CODE" "200"
else
    skip "organizer alias of the user (the account has none)"
fi
info "KNOWN LIMIT: X-CALENDARSERVER-MASK-UID of Apple is not read, the event being changed stays busy"

step "56. Free/busy - what makes the user busy"
info "In its own calendars: every event but the free and cancelled ones, a tentative one tentatively busy, an invitation it declined freeing its time, one it has not answered or answered tentatively tentatively busy. The private ones give no title."

fb_event "Free" "$FB_KEY" "$H_AUTH" "2038-03-06T09:07:00Z" "2038-03-06T09:49:00Z" '"show_as": "free"'
fb_event "Tentative" "$FB_KEY" "$H_AUTH" "2038-03-06T10:07:00Z" "2038-03-06T10:49:00Z" '"status": "tentative"'
fb_event "Cancelled" "$FB_KEY" "$H_AUTH" "2038-03-06T11:07:00Z" "2038-03-06T11:49:00Z" '"status": "cancelled"'
fb_event "Private" "$FB_KEY" "$H_AUTH" "2038-03-06T12:07:00Z" "2038-03-06T12:49:00Z" '"visibility": "private"'
CHAIR="chair-$FB_RUN@example.net"
for answer in "declined 13" "needs-action 14" "tentative 15" "accepted 16"; do
    fb_event "Invitation ${answer% *}" "$FB_KEY" "$H_AUTH" "2038-03-06T${answer#* }:07:00Z" "2038-03-06T${answer#* }:49:00Z" \
        "\"organizer\": {\"email\": \"$CHAIR\"}, \"attendees\": [{\"email\": \"$USER\", \"status\": \"${answer% *}\"}]"
done
fb_event "Boundary" "$FB_KEY" "$H_AUTH" "2038-03-06T17:30:00Z" "2038-03-06T18:30:00Z"
fb_event "All day" "$FB_KEY" "$H_AUTH" "2038-03-07T00:00:00+01:00" "2038-03-08T00:00:00+01:00" '"all_day": true'
fb_event "Last day" "$FB_KEY" "$H_AUTH" "2038-03-31T10:07:00Z" "2038-03-31T10:49:00Z"
fb_event "Deleted" "$FB_KEY" "$H_AUTH" "2038-03-06T20:07:00Z" "2038-03-06T20:49:00Z"
FB_DELETED_KEY=$(extract '.data.key')
CODE=$(req -X DELETE "$BASE/events/$FB_DELETED_KEY" -H "$H_AUTH")
check_code "DELETE /events of a deleted event" "$CODE" "200"
CODE=$(req -X POST "$BASE/calendars/$FB_KEY/tasks" -H "$H_JSON" -H "$H_AUTH" -d "{\"title\": \"Task $FB_RUN\", \"date_start\": \"2038-03-06T21:07:00Z\", \"date_due\": \"2038-03-06T21:49:00Z\"}")
check_code "POST /tasks" "$CODE" "201"
CODE=$(put "${FB_PATH}fb-series-$FB_RUN.ics" "BEGIN:VEVENT
UID:fb-series-$FB_RUN
DTSTART:20380309T070700Z
DTEND:20380309T074900Z
RRULE:FREQ=WEEKLY;COUNT=3
EXDATE:20380316T070700Z
SUMMARY:Series
END:VEVENT
BEGIN:VEVENT
UID:fb-series-$FB_RUN
RECURRENCE-ID:20380323T070700Z
DTSTART:20380323T080700Z
DTEND:20380323T084900Z
SUMMARY:Series moved
END:VEVENT")
check_code "PUT of a weekly series, an occurrence excluded and one moved" "$CODE" "201"

fb_check "busy" "$USER" 20380306T080000Z 20380306T090000Z "BUSY|20380306T080700Z|20380306T084900Z"
fb_check "free" "$USER" 20380306T090000Z 20380306T100000Z ""
fb_check "tentative" "$USER" 20380306T100000Z 20380306T110000Z "BUSY-TENTATIVE|20380306T100700Z|20380306T104900Z"
fb_check "cancelled" "$USER" 20380306T110000Z 20380306T120000Z ""
fb_check "private" "$USER" 20380306T120000Z 20380306T130000Z "BUSY|20380306T120700Z|20380306T124900Z"
check_not_contains "reply of a private event" "$(fb lines "mailto:$USER")" "SUMMARY"
check_not_contains "reply of a private event" "$(body)" "Private $FB_RUN"
fb_check "invitation declined" "$USER" 20380306T130000Z 20380306T140000Z ""
fb_check "invitation not answered" "$USER" 20380306T140000Z 20380306T150000Z "BUSY-TENTATIVE|20380306T140700Z|20380306T144900Z"
fb_check "invitation answered tentatively" "$USER" 20380306T150000Z 20380306T160000Z "BUSY-TENTATIVE|20380306T150700Z|20380306T154900Z"
fb_check "invitation accepted" "$USER" 20380306T160000Z 20380306T170000Z "BUSY|20380306T160700Z|20380306T164900Z"
fb_check "event across the range" "$USER" 20380306T174500Z 20380306T181500Z "BUSY|20380306T174500Z|20380306T181500Z"
fb_check "event out of the range" "$USER" 20380306T183000Z 20380306T190000Z ""
fb_check "deleted event" "$USER" 20380306T200000Z 20380306T210000Z ""
fb_check "task" "$USER" 20380306T210000Z 20380306T220000Z ""
fb_check "all-day event, from midnight to midnight in Paris" "$USER" 20380306T220000Z 20380308T000000Z "BUSY|20380306T230000Z|20380307T230000Z"
fb_check "occurrence of a series" "$USER" 20380309T070000Z 20380309T080000Z "BUSY|20380309T070700Z|20380309T074900Z"
fb_check "occurrence excluded" "$USER" 20380316T070000Z 20380316T080000Z ""
fb_check "occurrence moved, at its former time" "$USER" 20380323T070000Z 20380323T080000Z ""
fb_check "occurrence moved, at its new time" "$USER" 20380323T080000Z 20380323T090000Z "BUSY|20380323T080700Z|20380323T084900Z"

step "57. Free/busy - calendars shared with the user"
info "A calendar shared with the user, subscribed or not, with 'Show others when I'm busy' set by its owner, makes the user busy only for the events it organizes, accepted or answered tentatively. Its owner stays busy for all of them."

# A calendar of $OTHER shared with the user. Arguments: name, subscribe (true or false).
fb_share() {
    CODE=$(req -X POST "$BASE/calendars" -H "$H_JSON" -H "$H_OTHER" -d "{\"name\": \"$1 $FB_RUN\", \"timezone\": \"Europe/Paris\"}")
    check_code "POST /calendars $1 of $OTHER" "$CODE" "201"
    FB_SHARED=$(extract '.data.key')
    CODE=$(req -X PUT "$BASE/calendars/$FB_SHARED/share" -H "$H_JSON" -H "$H_OTHER" -d "[{\"c_email\": \"$USER\", \"uid\": \"$USER\", \"user_class\": \"user\", \"subscribe\": $2, \"rights\": {\"public\": \"view-date-time\", \"confidential\": \"view-date-time\", \"private\": \"view-date-time\", \"can_create_objects\": false, \"can_erase_objects\": false}}]")
    check_code "PUT /calendars/share $1 with the user" "$CODE" "200"
}
fb_share "Team" true
FB_TEAM="$FB_SHARED"
fb_share "Unlisted team" false
FB_UNLISTED="$FB_SHARED"
fb_event "Team without the user" "$FB_TEAM" "$H_OTHER" "2038-03-10T07:07:00Z" "2038-03-10T07:49:00Z"
for answer in "accepted 09" "tentative 10" "needs-action 11" "declined 12"; do
    fb_event "Team ${answer% *}" "$FB_TEAM" "$H_OTHER" "2038-03-10T${answer#* }:07:00Z" "2038-03-10T${answer#* }:49:00Z" \
        "\"organizer\": {\"email\": \"$CHAIR\"}, \"attendees\": [{\"email\": \"$USER\", \"status\": \"${answer% *}\"}, {\"email\": \"$OTHER\", \"status\": \"accepted\"}]"
done
fb_event "Team organized by the user" "$FB_TEAM" "$H_OTHER" "2038-03-10T13:07:00Z" "2038-03-10T13:49:00Z" \
    "\"organizer\": {\"email\": \"$USER\"}, \"attendees\": [{\"email\": \"$OTHER\", \"status\": \"accepted\"}]"
for calendar in "$FB_TEAM" "$FB_KEY"; do
    header_of=$([ "$calendar" = "$FB_KEY" ] && echo "$H_AUTH" || echo "$H_OTHER")
    fb_event "Team twice" "$calendar" "$header_of" "2038-03-10T14:07:00Z" "2038-03-10T14:49:00Z" \
        "\"organizer\": {\"email\": \"$CHAIR\"}, \"attendees\": [{\"email\": \"$USER\", \"status\": \"accepted\"}]"
done
fb_event "Unlisted accepted" "$FB_UNLISTED" "$H_OTHER" "2038-03-10T15:07:00Z" "2038-03-10T15:49:00Z" \
    "\"organizer\": {\"email\": \"$CHAIR\"}, \"attendees\": [{\"email\": \"$USER\", \"status\": \"accepted\"}]"

fb_check "shared event without the user" "$USER" 20380310T070000Z 20380310T080000Z ""
fb_check "shared event without the user, for its owner" "$OTHER" 20380310T070000Z 20380310T080000Z "BUSY|20380310T070700Z|20380310T074900Z"
fb_check "shared invitation accepted" "$USER" 20380310T090000Z 20380310T100000Z "BUSY|20380310T090700Z|20380310T094900Z"
fb_check "shared invitation answered tentatively" "$USER" 20380310T100000Z 20380310T110000Z "BUSY-TENTATIVE|20380310T100700Z|20380310T104900Z"
fb_check "shared invitation not answered" "$USER" 20380310T110000Z 20380310T120000Z ""
fb_check "shared invitation declined" "$USER" 20380310T120000Z 20380310T130000Z ""
fb_check "shared invitation declined, for its owner" "$OTHER" 20380310T120000Z 20380310T130000Z "BUSY|20380310T120700Z|20380310T124900Z"
fb_check "shared event organized by the user" "$USER" 20380310T130000Z 20380310T140000Z "BUSY|20380310T130700Z|20380310T134900Z"
fb_check "same meeting shared and in a calendar of the user" "$USER" 20380310T140000Z 20380310T150000Z "BUSY|20380310T140700Z|20380310T144900Z"
fb_check "calendar shared without subscription" "$USER" 20380310T150000Z 20380310T160000Z "BUSY|20380310T150700Z|20380310T154900Z"

CODE=$(req -X PATCH "$BASE/calendars/$FB_TEAM" -H "$H_JSON" -H "$H_OTHER" -d '{"include_in_freebusy": false}')
check_code "PATCH of the team calendar, not showing its owner busy" "$CODE" "200"
fb_check "shared calendar not showing its owner busy" "$USER" 20380310T090000Z 20380310T100000Z ""
fb_check "calendar not showing its owner busy, for its owner" "$OTHER" 20380310T070000Z 20380310T080000Z ""
CODE=$(req -X PATCH "$BASE/calendars/$FB_TEAM" -H "$H_JSON" -H "$H_OTHER" -d '{"include_in_freebusy": true}')
check_code "PATCH of the team calendar, showing its owner busy again" "$CODE" "200"
fb_check "shared calendar showing its owner busy again" "$USER" 20380310T090000Z 20380310T100000Z "BUSY|20380310T090700Z|20380310T094900Z"

CODE=$(req -X PATCH "$BASE/calendars/$FB_KEY" -H "$H_JSON" -H "$H_AUTH" -d '{"include_in_freebusy": false}')
check_code "PATCH of the calendar of the user, not showing it busy" "$CODE" "200"
fb_check "calendar not showing the user busy" "$USER" 20380306T080000Z 20380306T090000Z ""
CODE=$(req -X PATCH "$BASE/calendars/$FB_KEY" -H "$H_JSON" -H "$H_AUTH" -d '{"include_in_freebusy": true}')
check_code "PATCH of the calendar of the user, showing it busy again" "$CODE" "200"
for transp in transparent opaque; do
    CODE=$(dav PROPPATCH "$FB_PATH" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><C:schedule-calendar-transp><C:$transp/></C:schedule-calendar-transp></D:prop></D:set></D:propertyupdate>")
    check_code "PROPPATCH schedule-calendar-transp $transp" "$CODE" "207"
    want=""; [ "$transp" = "opaque" ] && want="BUSY|20380306T080700Z|20380306T084900Z"
    fb_check "calendar $transp over DAV" "$USER" 20380306T080000Z 20380306T090000Z "$want"
done

step "58. Free/busy - preferences, range and REST"
info "The working hours of a person are its own: out of them its time is unavailable when it asks so. A range over 30 days is answered over its first 30 days. The REST API gives the same busy time."

CODE=$(req "$BASE/preferences" -H "$H_OTHER")
check_code "GET /preferences of $OTHER" "$CODE" "200"
FB_OFF_HOURS=$(extract '.data.USER_CALENDAR_GENERAL.SOGO_U_BUSY_OFF_HOURS')
CODE=$(req -X PATCH "$BASE/preferences" -H "$H_JSON" -H "$H_OTHER" -d '{"settings": {"USER_CALENDAR_GENERAL": {"SOGO_U_BUSY_OFF_HOURS": true}}}')
check_code "PATCH /preferences of $OTHER, busy out of the working hours" "$CODE" "200"
fb_check "out of the working hours of $OTHER" "$OTHER" 20380310T010700Z 20380310T014900Z "BUSY-UNAVAILABLE|20380310T010700Z|20380310T014900Z"
CODE=$(req -X PATCH "$BASE/preferences" -H "$H_JSON" -H "$H_OTHER" -d "{\"settings\": {\"USER_CALENDAR_GENERAL\": {\"SOGO_U_BUSY_OFF_HOURS\": ${FB_OFF_HOURS:-false}}}}")
check_code "PATCH /preferences of $OTHER, restored" "$CODE" "200"
fb_check "out of the working hours of $OTHER, restored" "$OTHER" 20380310T010700Z 20380310T014900Z ""

CODE=$(fb_post 20380301T000000Z 20380331T000000Z "mailto:$USER" "mailto:$USER")
check_code "POST over 30 days" "$CODE" "200"
check_contains "range of 30 days" "$(fb lines "mailto:$USER")" "DTEND:20380331T000000Z"
CODE=$(fb_post 20380301T000000Z 20380402T000000Z "mailto:$USER" "mailto:$USER")
check_code "POST over 32 days" "$CODE" "200"
check_contains "range ending 30 days after its start" "$(fb lines "mailto:$USER")" "DTEND:20380331T000000Z"
check_not_contains "event of the 31st day" "$(fb periods "mailto:$USER")" "20380331T100700Z"
fb_check "event of the 31st day, asked alone" "$USER" 20380331T100000Z 20380331T110000Z "BUSY|20380331T100700Z|20380331T104900Z"

for range in "$USER 2038-03-06T10:00:00Z 2038-03-06T11:00:00Z" "$OTHER 2038-03-10T07:00:00Z 2038-03-10T08:00:00Z" "$USER 2038-03-10T09:00:00Z 2038-03-10T10:00:00Z"; do
    set -- $range
    CODE=$(req -X POST "$BASE/freebusy" -H "$H_JSON" -H "$H_AUTH" -d "{\"target_uids\": [\"$1\"], \"start\": \"$2\", \"end\": \"$3\"}")
    check_code "POST /freebusy of $1 from $2" "$CODE" "200"
    REST_PERIODS=$(body | jq -r --arg uid "$1" '.data.attendees[$uid].periods[] | "\(.type | if . == "busy" then "BUSY" elif . == "tentative" then "BUSY-TENTATIVE" else "BUSY-UNAVAILABLE" end)|\(.start)|\(.end)"')
    CODE=$(fb_post "$(printf '%s' "$2" | tr -d ':-')" "$(printf '%s' "$3" | tr -d ':-')" "mailto:$USER" "mailto:$1")
    check_code "POST busy time of $1 from $2" "$CODE" "200"
    check_lines "same busy time of $1 from $2 over REST and DAV" "$(fb periods "mailto:$1")" "$REST_PERIODS"
done

step "59. Free/busy - refused requests"
info "A body that is not an iCalendar refuses supported-calendar-data, a request that is not a VFREEBUSY REQUEST with an organizer, attendees and a range valid-scheduling-message, an organizer that is not an address of the user valid-organizer, more than 100 attendees max-attendees-per-instance, duplicates counted as the ATTENDEE properties are, before any of them is looked up (RFC 4791 section 5.2.9, RFC 6638 section 11.1). The REST API refuses more than 100 people as well."

CODE=$(fb_post_body '{"freebusy": true}' "application/json")
check_code "POST of JSON" "$CODE" "403"
check_contains "condition" "$(body)" "supported-calendar-data"
CODE=$(dav POST "$OUTBOX" --data-binary "BEGIN:VCALENDAR")
check_code "POST without Content-Type" "$CODE" "403"
CODE=$(fb_post_body "BEGIN:VCALENDAR" "text/calendar; charset=iso-8859-1")
check_code "POST in Latin-1" "$CODE" "403"
check_contains "condition" "$(body)" "supported-calendar-data"
python3 -c "import sys; sys.stdout.write('BEGIN:VCALENDAR\r\n' + 'X-FILL:' + 'x' * (1024 * 1024) + '\r\nEND:VCALENDAR\r\n')" > "$WORKDIR/big.ics"
CODE=$(dav POST "$OUTBOX" -H "Content-Type: text/calendar" --data-binary "@$WORKDIR/big.ics")
check_code "POST over the maximum size" "$CODE" "403"
check_contains "condition" "$(body)" "max-resource-size"
FB_HEAD="BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Tests//EN"
FB_RANGE="DTSTART:20380306T080000Z
DTEND:20380306T090000Z"
FB_PEOPLE="ORGANIZER:mailto:$USER
ATTENDEE:mailto:$OTHER"
for case in \
    "not an iCalendar|not a calendar" \
    "VEVENT REQUEST|$FB_HEAD
METHOD:REQUEST
BEGIN:VEVENT
UID:fb-$FB_RUN
$FB_RANGE
$FB_PEOPLE
END:VEVENT
END:VCALENDAR" \
    "without ATTENDEE|$FB_HEAD
METHOD:REQUEST
BEGIN:VFREEBUSY
$FB_RANGE
ORGANIZER:mailto:$USER
END:VFREEBUSY
END:VCALENDAR" \
    "without DTSTART|$FB_HEAD
METHOD:REQUEST
BEGIN:VFREEBUSY
DTEND:20380306T090000Z
$FB_PEOPLE
END:VFREEBUSY
END:VCALENDAR" \
    "without DTEND|$FB_HEAD
METHOD:REQUEST
BEGIN:VFREEBUSY
DTSTART:20380306T080000Z
$FB_PEOPLE
END:VFREEBUSY
END:VCALENDAR" \
    "DTEND before DTSTART|$FB_HEAD
METHOD:REQUEST
BEGIN:VFREEBUSY
DTSTART:20380306T090000Z
DTEND:20380306T080000Z
$FB_PEOPLE
END:VFREEBUSY
END:VCALENDAR" \
    "DTEND at DTSTART|$FB_HEAD
METHOD:REQUEST
BEGIN:VFREEBUSY
DTSTART:20380306T080000Z
DTEND:20380306T080000Z
$FB_PEOPLE
END:VFREEBUSY
END:VCALENDAR" \
    "without ORGANIZER|$FB_HEAD
METHOD:REQUEST
BEGIN:VFREEBUSY
$FB_RANGE
ATTENDEE:mailto:$OTHER
END:VFREEBUSY
END:VCALENDAR" \
    "without METHOD|$FB_HEAD
BEGIN:VFREEBUSY
$FB_RANGE
$FB_PEOPLE
END:VFREEBUSY
END:VCALENDAR" \
    "METHOD REPLY|$FB_HEAD
METHOD:REPLY
BEGIN:VFREEBUSY
$FB_RANGE
$FB_PEOPLE
END:VFREEBUSY
END:VCALENDAR"; do
    CODE=$(fb_post_body "${case#*|}")
    check_code "POST ${case%%|*}" "$CODE" "400"
    check_contains "condition of ${case%%|*}" "$(body)" "valid-scheduling-message"
done
CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$OTHER" "mailto:$USER")
check_code "POST organized by $OTHER" "$CODE" "403"
check_contains "condition" "$(body)" "valid-organizer"
# The user, then addresses of no account. Arguments: number of addresses.
fb_many() { printf 'mailto:%s\n' "$USER"; seq 2 "$1" | sed "s/^/mailto:fb-$FB_RUN-/; s/$/@example.net/"; }
FB_MANY=()
while IFS= read -r address; do FB_MANY+=("$address"); done < <(fb_many 99)
FB_MANY+=("MAILTO:$(printf '%s' "$USER" | tr '[:lower:]' '[:upper:]')")
CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$USER" "${FB_MANY[@]}")
check_code "POST of 100 attendees, the user twice" "$CODE" "200"
check_equal "answers to 100 attendees, once per address" "$(fb answers | grep -c .)" "99"
check_equal "invalid calendar users among 100 attendees" "$(fb answers | grep -c '3.7;Invalid calendar user')" "98"
FB_MANY+=("mailto:$USER")
CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$USER" "${FB_MANY[@]}")
check_code "POST of 101 attendees, duplicates counted" "$CODE" "403"
check_contains "condition" "$(body)" "max-attendees-per-instance"
CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$OTHER" "${FB_MANY[@]}")
check_code "POST of 101 attendees organized by $OTHER" "$CODE" "403"
check_contains "condition, before the organizer" "$(body)" "max-attendees-per-instance"
fb_uids() { seq 1 "$1" | sed "s/^/fb-$FB_RUN-/" | jq -R . | jq -sc .; }
fb_rest() { req -X POST "$BASE/freebusy" -H "$H_JSON" -H "$H_AUTH" -d "{\"target_uids\": $1, \"start\": \"2038-03-06T08:00:00Z\", \"end\": \"2038-03-06T09:00:00Z\"}"; }
# A uid without profile, unknown or never signed in, makes the whole request answer 404 (S000317)
CODE=$(fb_rest "$(for index in $(seq 1 100); do printf '%s\n' "$OTHER"; done | jq -R . | jq -sc .)")
check_code "POST /freebusy of one person 100 times" "$CODE" "200"
CODE=$(fb_rest "$(fb_uids 101)")
check_code "POST /freebusy of 101 people" "$CODE" "400"
check_equal "error of 101 people" "$(extract '.error_code')" "S000635"
CODE=$(fb_rest "$(for index in $(seq 1 101); do printf '%s\n' "$OTHER"; done | jq -R . | jq -sc .)")
check_code "POST /freebusy of one person 101 times" "$CODE" "400"
check_equal "error of one person 101 times" "$(extract '.error_code')" "S000635"

step "60. Free/busy - invitations sent by the client"
info "A user who lets its client send its invitations has no scheduling collection: its client could take the outbox for explicit scheduling and post them there."

CODE=$(req "$BASE/preferences" -H "$H_AUTH")
check_code "GET /preferences of the user" "$CODE" "200"
FB_CLIENT_INVITATIONS=$(extract '.data.USER_CALENDAR_GENERAL.SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV')
CODE=$(req -X PATCH "$BASE/preferences" -H "$H_JSON" -H "$H_AUTH" -d '{"settings": {"USER_CALENDAR_GENERAL": {"SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV": true}}}')
check_code "PATCH /preferences, invitations sent by the client" "$CODE" "200"
CODE=$(propfind "$PRINCIPAL" 0 C:schedule-outbox-URL C:schedule-inbox-URL)
check_code "PROPFIND of the principal" "$CODE" "207"
check_contains "schedule-outbox-URL" "$(prop_status "$PRINCIPAL" schedule-outbox-URL)" "404"
check_contains "schedule-inbox-URL" "$(prop_status "$PRINCIPAL" schedule-inbox-URL)" "404"
for path in "$OUTBOX" "$INBOX"; do
    CODE=$(propfind "$path" 0 D:resourcetype)
    check_code "PROPFIND of $path" "$CODE" "404"
done
CODE=$(fb_post 20380306T080000Z 20380306T090000Z "mailto:$USER" "mailto:$USER")
check_code "POST to the outbox" "$CODE" "404"
CODE=$(req -X PATCH "$BASE/preferences" -H "$H_JSON" -H "$H_AUTH" -d "{\"settings\": {\"USER_CALENDAR_GENERAL\": {\"SOGO_U_DO_NOT_SEND_INVIT_FROM_DAV\": ${FB_CLIENT_INVITATIONS:-false}}}}")
check_code "PATCH /preferences, restored" "$CODE" "200"
CODE=$(propfind "$OUTBOX" 0 D:resourcetype)
check_code "PROPFIND of the outbox, restored" "$CODE" "207"

step "61. Free/busy - Thunderbird"
info "Thunderbird asks the busy time of the attendees through its free/busy service, as its attendee grid: one POST per attendee to the outbox it read in the principal. An invalid calendar user gives it nothing, a range past 30 days unknown time after them."

if $USE_THUNDERBIRD; then
    tb requests > /dev/null || true
    tb_check_present() {
        local label="$1" want="$2" line missing=""
        shift 2
        tb "$@" || { fail "$label - $TB_LINES"; return; }
        while IFS= read -r line; do
            [ -n "$line" ] && ! printf '%s' "$TB_LINES" | grep -qxF "$line" && missing="$missing $line"
        done <<< "$want"
        [ -z "$missing" ] && ok "$label" || fail "$label - missing$missing in: $(printf '%s' "$TB_LINES" | tr '\n' ' ')"
    }
    tb_check_present "Thunderbird - busy time of the user" "BUSY|20380306T080700Z|20380306T084900Z
BUSY_TENTATIVE|20380306T100700Z|20380306T104900Z" freebusy "$DAV$CAL_PATH" "$USER" 20380306 20380307
    tb_check_present "Thunderbird - busy time of $OTHER" "BUSY|20380310T070700Z|20380310T074900Z" freebusy "$DAV$CAL_PATH" "$OTHER" 20380310 20380311
    tb_check "Thunderbird - invalid calendar user" "" freebusy "$DAV$CAL_PATH" "someone@example.net" 20380306 20380307
    tb_do "Thunderbird subscribes to the calendar of the busy time" open "$DAV$FB_PATH"
    tb_do "Thunderbird creates an event" create "$DAV$FB_PATH" "fb-thunderbird-$FB_RUN" 20380306T190700Z 20380306T194900Z "Thunderbird $FB_RUN"
    tb_check_present "Thunderbird - event it created" "BUSY|20380306T190700Z|20380306T194900Z" freebusy "$DAV$CAL_PATH" "$USER" 20380306 20380307
    tb_check_present "Thunderbird - range past 30 days" "UNKNOWN|20380331T000000Z|20380402T000000Z" freebusy "$DAV$CAL_PATH" "$USER" 20380301 20380402
    tb requests || true
    check_contains "Thunderbird asks through the outbox" "$TB_LINES" "POST 200"
    check_equal "Thunderbird posts nothing else" "$(printf '%s' "$TB_LINES" | grep '^POST' | grep -vc '^POST 200$' || true)" "0"
else
    skip "Thunderbird - busy time (-n)"
fi

step "61b. Free/busy - Internet free/busy address (freebusy.ifb)"
info "Outlook reads the busy time of each attendee at an address of its own (%NAME%@%SERVER%): GET
  <address>/freebusy.ifb under the DAV root, a VCALENDAR of one VFREEBUSY from the start of the day over 30 days, for
  any account of the server, kept out of the caches and served over plain HTTP. An unknown address is not found."

TOMORROW=$(date -u -v+1d +%Y-%m-%d 2>/dev/null || date -u -d tomorrow +%Y-%m-%d)
CODE=$(req -X POST "$BASE/calendars/$FB_TEAM/events" -H "$H_JSON" -H "$H_OTHER" \
    -d "{\"title\": \"Outlook busy $FB_RUN\", \"date_start\": \"${TOMORROW}T10:00:00Z\",
        \"date_end\": \"${TOMORROW}T11:00:00Z\"}")
check_code "POST /events of $OTHER tomorrow" "$CODE" "201"
CODE=$(dav GET "/dav/$OTHER/freebusy.ifb")
check_code "GET freebusy.ifb of $OTHER" "$CODE" "200"
check_contains "type of freebusy.ifb" "$(header Content-Type)" "text/calendar"
check_equal "freebusy.ifb kept out of the caches" "$(header Cache-Control)" "private, no-store"
FREEBUSY_IFB=$(unfold < "$TMPFILE")
check_contains "freebusy.ifb is a VFREEBUSY" "$FREEBUSY_IFB" "BEGIN:VFREEBUSY"
check_contains "busy time of $OTHER tomorrow" "$FREEBUSY_IFB" "${TOMORROW//-/}T100000Z"
CODE=$(dav GET "/dav/someone@example.net/freebusy.ifb")
check_code "GET freebusy.ifb of an unknown address" "$CODE" "404"
CODE=$(dav OPTIONS "/dav/$OTHER/freebusy.ifb")
check_code "OPTIONS freebusy.ifb" "$CODE" "200"
check_equal "freebusy.ifb over plain HTTP" "$(header DAV)" ""

# Cleanup of the free/busy steps
for calendar in "$FB_TEAM" "$FB_UNLISTED"; do
    CODE=$(req -X DELETE "$BASE/calendars/$calendar" -H "$H_OTHER")
    check_code "DELETE /calendars of $OTHER" "$CODE" "200"
done
CODE=$(req -X DELETE "$BASE/events/$FB_OTHER_KEY" -H "$H_OTHER")
check_code "DELETE /events of $OTHER" "$CODE" "200"
CODE=$(req -X DELETE "$BASE/calendars/$FB_KEY" -H "$H_AUTH")
check_code "DELETE /calendars of the busy time of the user" "$CODE" "200"

# -- END -----------------------------------------------------------------------

step "F1. Files - announced, with their limits"
info "The home of the calendars and the calendars announce the managed attachments (RFC 8607 section 3.2, step 6). A
  calendar gives the size and the number of files of an object, the home an empty server of the files: a client
  keeps the scheme and the host of the home (section 6). They are answered when asked by name only."

CODE=$(propfind "$CAL_PATH" 0 C:max-attachment-size C:max-attachments-per-resource)
check_code "PROPFIND of the limits of the files" "$CODE" "207"
check_equal "max-attachment-size" "$(prop "$CAL_PATH" max-attachment-size)" "10485760"
check_equal "max-attachments-per-resource" "$(prop "$CAL_PATH" max-attachments-per-resource)" "20"
CODE=$(propfind "$HOME_PATH" 0 C:managed-attachments-server-URL)
check_equal "managed-attachments-server-URL" "$(prop_status "$HOME_PATH" managed-attachments-server-URL)" "HTTP/1.1 200 OK"
CODE=$(dav PROPFIND "$CAL_PATH" -H "Depth: 0" -H "Content-Type: application/xml" -d "<D:propfind $XMLNS><D:allprop/></D:propfind>")
check_not_contains "allprop of a calendar" "$(body)" "max-attachment-size"


step "F2. Files - added, written in the object, downloaded"
info "A POST attachment-add stores the file of its body, named after its Content-Disposition: 201 with its key
  (Cal-Managed-ID) and the new entity tag of the object. The object writes it as an ATTACH with its MANAGED-ID,
  FILENAME, SIZE and FMTTYPE, at a URL under the object, which serves it as an attachment, never listed and with no
  DAV class. The REST API lists it with the event and serves the same bytes."

FILE_RUN="${CAL_KEY:0:8}"
FILE_OBJ="${CAL_PATH}files-$FILE_RUN.ics"
CODE=$(put "$FILE_OBJ" "BEGIN:VEVENT
UID:files-$FILE_RUN
DTSTAMP:20370901T080000Z
DTSTART:20370915T080000Z
DTEND:20370915T090000Z
SUMMARY:Files $FILE_RUN
END:VEVENT")
check_code "PUT of an event" "$CODE" "201"
CODE=$(dav GET "$FILE_OBJ")
FILE_ETAG=$(header ETag)
printf 'hello' > "$WORKDIR/file.txt"
CODE=$(dav POST "$FILE_OBJ?action=attachment-add" -H "Content-Type: text/plain" \
    -H "Content-Disposition: attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.txt" --data-binary "@$WORKDIR/file.txt")
check_code "POST attachment-add" "$CODE" "201"
FILE_KEY=$(header Cal-Managed-ID)
[ -n "$FILE_KEY" ] && ok "Cal-Managed-ID: $FILE_KEY" || fail "no Cal-Managed-ID"
[ -n "$(header ETag)" ] && [ "$(header ETag)" != "$FILE_ETAG" ] && ok "new entity tag of the object" \
    || fail "entity tag '$(header ETag)', before '$FILE_ETAG'"
CODE=$(dav GET "$FILE_OBJ")
check_code "GET of the object" "$CODE" "200"
FILE_ATTACH=$(unfold < "$TMPFILE" | grep '^ATTACH' || true)
check_contains "ATTACH" "$FILE_ATTACH" "MANAGED-ID=$FILE_KEY"
check_contains "ATTACH" "$FILE_ATTACH" "résumé.txt"
check_contains "ATTACH" "$FILE_ATTACH" "SIZE=5"
check_contains "ATTACH" "$FILE_ATTACH" "FMTTYPE=text/plain"
check_contains "ATTACH" "$FILE_ATTACH" ":$DAV$FILE_OBJ/$FILE_KEY"
CODE=$(dav GET "$FILE_OBJ/$FILE_KEY")
check_code "GET of the file" "$CODE" "200"
cmp -s "$TMPFILE" "$WORKDIR/file.txt" && ok "bytes of the file" || fail "bytes of the file: '$(body)'"
check_equal "Content-Type" "$(header Content-Type)" "text/plain"
check_equal "Content-Disposition" "$(header Content-Disposition)" "attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.txt"
check_equal "X-Content-Type-Options" "$(header X-Content-Type-Options)" "nosniff"
check_equal "Content-Security-Policy" "$(header Content-Security-Policy)" "sandbox"
check_equal "Cache-Control" "$(header Cache-Control)" "private, no-store"
check_equal "ETag of the file" "$(header ETag)" "\"$FILE_KEY\""
CODE=$(curl -s -o /dev/null -D "$HDRFILE" -w "%{http_code}" -I -u "$USER:$PASS" "$DAV$FILE_OBJ/$FILE_KEY")
check_code "HEAD of the file" "$CODE" "200"
CODE=$(dav OPTIONS "$FILE_OBJ/$FILE_KEY")
check_equal "Allow of the file" "$(header Allow | tr -d ' ' | tr ',' '\n' | sort | tr '\n' ' ')" "GET HEAD OPTIONS "
check_equal "no DAV class for a file" "$(header DAV)" ""
CODE=$(propfind "$CAL_PATH" 1 D:getetag)
check_not_contains "files never listed" "$(hrefs)" "$FILE_KEY"
CODE=$(req "$BASE/calendars/$CAL_KEY/events?start_date_time=$(iso 20370915)&end_date_time=$(iso 20370916)" -H "$H_AUTH")
FILE_EVENT_KEY=$(extract "[.data.events[] | select(.uid == \"files-$FILE_RUN\") | .key][0]")
CODE=$(req "$BASE/events/$FILE_EVENT_KEY" -H "$H_AUTH")
check_equal "file of the event over REST" "$(extract '[.data.files[] | .key + " " + .filename] | join(",")')" \
    "$FILE_KEY résumé.txt"
CODE=$(req "$BASE/events/$FILE_EVENT_KEY/files/$FILE_KEY" -H "$H_AUTH")
check_code "GET of the file over REST" "$CODE" "200"
cmp -s "$TMPFILE" "$WORKDIR/file.txt" && ok "bytes over REST" || fail "bytes over REST: '$(body)'"


step "F3. Files - refused requests"
info "A POST without action or with another one, with rid (no file of a single occurrence), with a managed-id it
  should not have or lacks, or of an unknown file: 403 naming the condition (RFC 8607 section 3.11). A stale If-Match:
  412. The URL of a file is only read: DELETE, PUT, PROPFIND and PROPPATCH 405. Another account does not reach it:
  404. A file over 10 MB, a 21st file of an object or a file of a task: 403 max-attachment-size,
  max-attachments-per-resource, valid-action. The files of an object deleted are gone."

FILE_UNKNOWN="0b8a7c1e-3f2d-4b6a-9c5e-1d2f3a4b5c6d"
for FILE_CASE in "|valid-action" "?action=attachment-move|valid-action" "?action=attachment-add&rid=M|valid-rid" \
    "?action=attachment-add&managed-id=$FILE_KEY|valid-managed-id" "?action=attachment-remove|valid-managed-id" \
    "?action=attachment-remove&managed-id=$FILE_UNKNOWN|valid-managed-id"; do
    CODE=$(dav POST "$FILE_OBJ${FILE_CASE%%|*}" -H "Content-Type: text/plain" --data-binary "@$WORKDIR/file.txt")
    check_code "POST $FILE_OBJ${FILE_CASE%%|*}" "$CODE" "403"
    check_contains "condition" "$(body)" "${FILE_CASE#*|}"
done
CODE=$(dav POST "$FILE_OBJ?action=attachment-add" -H "Content-Type: text/plain" -H 'If-Match: "stale"' \
    --data-binary "@$WORKDIR/file.txt")
check_code "POST with a stale If-Match" "$CODE" "412"
for FILE_METHOD in DELETE PUT; do
    CODE=$(dav "$FILE_METHOD" "$FILE_OBJ/$FILE_KEY" --data-binary "@$WORKDIR/file.txt")
    check_code "$FILE_METHOD of the file" "$CODE" "405"
done
CODE=$(propfind "$FILE_OBJ/$FILE_KEY" 0 D:getetag)
check_code "PROPFIND of the file" "$CODE" "405"
CODE=$(dav PROPPATCH "$FILE_OBJ/$FILE_KEY" -H "Content-Type: application/xml" \
    -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>File</D:displayname></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH of the file" "$CODE" "405"
CODE=$(dav GET "$FILE_OBJ/$FILE_UNKNOWN")
check_code "GET of an unknown file" "$CODE" "404"
CODE=$(curl -s -o "$TMPFILE" -w "%{http_code}" -u "$OTHER:$PASS" "$DAV$FILE_OBJ/$FILE_KEY")
check_code "GET of the file by $OTHER" "$CODE" "404"
head -c $((10 * 1024 * 1024 + 1)) /dev/zero > "$WORKDIR/large.bin"
CODE=$(dav POST "$FILE_OBJ?action=attachment-add" -H "Content-Type: text/plain" -H "Expect:" \
    --data-binary "@$WORKDIR/large.bin")
check_code "POST of a file over 10 MB" "$CODE" "403"
check_contains "condition" "$(body)" "max-attachment-size"
CODE=$(dav GET "$FILE_OBJ")
check_equal "files after the refusals" "$(unfold < "$TMPFILE" | grep -c '^ATTACH' || true)" "1"

FILE_LIMITS="${CAL_PATH}limits-$FILE_RUN.ics"
CODE=$(put "$FILE_LIMITS" "BEGIN:VEVENT
UID:limits-$FILE_RUN
DTSTAMP:20370901T080000Z
DTSTART:20370917T080000Z
DTEND:20370917T090000Z
SUMMARY:Limits $FILE_RUN
END:VEVENT")
check_code "PUT of an event for the limits" "$CODE" "201"
FILE_ADDED=0
for _ in $(seq 20); do
    CODE=$(dav POST "$FILE_LIMITS?action=attachment-add" -H "Content-Type: text/plain" --data-binary "@$WORKDIR/file.txt")
    [ "$CODE" = "201" ] && FILE_ADDED=$((FILE_ADDED + 1))
done
check_equal "files added up to the limit" "$FILE_ADDED" "20"
LIMITS_KEY=$(header Cal-Managed-ID)
CODE=$(dav POST "$FILE_LIMITS?action=attachment-add" -H "Content-Type: text/plain" --data-binary "@$WORKDIR/file.txt")
check_code "POST of a 21st file" "$CODE" "403"
check_contains "condition" "$(body)" "max-attachments-per-resource"
CODE=$(dav DELETE "$FILE_LIMITS")
check_code "DELETE of the object" "$CODE" "204"
CODE=$(dav GET "$FILE_LIMITS/$LIMITS_KEY")
check_code "the files of the object deleted are gone" "$CODE" "404"

CODE=$(put "${CAL_PATH}files-task-$FILE_RUN.ics" "BEGIN:VTODO
UID:files-task-$FILE_RUN
DTSTAMP:20370901T080000Z
SUMMARY:Task $FILE_RUN
END:VTODO")
check_code "PUT of a task" "$CODE" "201"
CODE=$(dav POST "${CAL_PATH}files-task-$FILE_RUN.ics?action=attachment-add" -H "Content-Type: text/plain" \
    --data-binary "@$WORKDIR/file.txt")
check_code "POST attachment-add on a task" "$CODE" "403"
check_contains "condition" "$(body)" "valid-action"


step "F4. Files - sent back, copied, of an invitation"
info "A client that writes the object back with the ATTACH it read, with or without its MANAGED-ID (Thunderbird keeps
  the URL), keeps the file and makes no link of it. A new object citing the file gets a copy under a new key, which a
  client removes by writing the object without it, as Apple and Thunderbird do; citing an unknown key: 403
  valid-managed-id-parameter. The attendee reads the file of its copy, never writes one: written without it, its copy
  removes nothing."

CODE=$(dav GET "$FILE_OBJ")
unfold < "$TMPFILE" > "$WORKDIR/sent-back.ics"
CODE=$(put_file "$FILE_OBJ" "$WORKDIR/sent-back.ics")
check_code "PUT of the object as read" "$CODE" "204"
sed -E 's/;MANAGED-ID=[^;:]*//' "$WORKDIR/sent-back.ics" > "$WORKDIR/lost-id.ics"
CODE=$(put_file "$FILE_OBJ" "$WORKDIR/lost-id.ics")
check_code "PUT of the object without MANAGED-ID" "$CODE" "204"
CODE=$(dav GET "$FILE_OBJ")
check_equal "ATTACH after both PUT" "$(unfold < "$TMPFILE" | grep '^ATTACH' | grep -c "MANAGED-ID=$FILE_KEY" || true)" "1"
check_equal "no link added" "$(unfold < "$TMPFILE" | grep -c '^ATTACH' || true)" "1"

sed -e "s/files-$FILE_RUN/copy-$FILE_RUN/g" "$WORKDIR/sent-back.ics" > "$WORKDIR/copy.ics"
CODE=$(put_file "${CAL_PATH}copy-$FILE_RUN.ics" "$WORKDIR/copy.ics")
check_code "PUT of a copy citing the file" "$CODE" "201"
CODE=$(dav GET "${CAL_PATH}copy-$FILE_RUN.ics")
COPY_KEY=$(unfold < "$TMPFILE" | grep '^ATTACH' | sed -nE 's/.*MANAGED-ID=([^;:]*).*/\1/p' || true)
[ -n "$COPY_KEY" ] && [ "$COPY_KEY" != "$FILE_KEY" ] && ok "the copy has its own file ($COPY_KEY)" \
    || fail "file of the copy '$COPY_KEY', of the original '$FILE_KEY'"
CODE=$(dav GET "${CAL_PATH}copy-$FILE_RUN.ics/$COPY_KEY")
cmp -s "$TMPFILE" "$WORKDIR/file.txt" && ok "bytes of the copy" || fail "bytes of the copy: '$(body)'"
grep -v '^ATTACH' "$WORKDIR/copy.ics" > "$WORKDIR/copy-without-file.ics"
CODE=$(put_file "${CAL_PATH}copy-$FILE_RUN.ics" "$WORKDIR/copy-without-file.ics")
check_code "PUT of the copy without its file" "$CODE" "204"
CODE=$(dav GET "${CAL_PATH}copy-$FILE_RUN.ics")
check_equal "file removed by the PUT" "$(unfold < "$TMPFILE" | grep -c '^ATTACH' || true)" "0"
CODE=$(dav GET "${CAL_PATH}copy-$FILE_RUN.ics/$COPY_KEY")
check_code "the file removed is gone" "$CODE" "404"
sed -e "s/files-$FILE_RUN/unknown-$FILE_RUN/g" -e "s/$FILE_KEY/$FILE_UNKNOWN/g" "$WORKDIR/sent-back.ics" > "$WORKDIR/unknown.ics"
CODE=$(put_file "${CAL_PATH}unknown-$FILE_RUN.ics" "$WORKDIR/unknown.ics")
check_code "PUT citing an unknown file" "$CODE" "403"
check_contains "condition" "$(body)" "valid-managed-id-parameter"

invite "Files invited $RUN" "2037-09-16T08:00:00Z" "2037-09-16T09:00:00Z"
FILE_COPY="$PERSONAL$INVITED_UID.ics"
printf 'agenda' > "$WORKDIR/agenda.txt"
CODE=$(req -X POST "$BASE/events/$INVITED_KEY/files" -H "$H_OTHER" -F "file=@$WORKDIR/agenda.txt;filename=agenda.txt;type=text/plain")
check_code "$OTHER adds a file over REST" "$CODE" "201"
INVITED_FILE=$(extract '.data.key')
CODE=$(dav GET "$FILE_COPY")
check_contains "ATTACH of the copy" "$(unfold < "$TMPFILE" | grep '^ATTACH' || true)" "MANAGED-ID=$INVITED_FILE"
check_contains "ATTACH of the copy" "$(unfold < "$TMPFILE" | grep '^ATTACH' || true)" ":$DAV$FILE_COPY/$INVITED_FILE"
CODE=$(dav GET "$FILE_COPY/$INVITED_FILE")
check_code "the attendee downloads the file of its copy" "$CODE" "200"
cmp -s "$TMPFILE" "$WORKDIR/agenda.txt" && ok "bytes of the file of the copy" || fail "bytes: '$(body)'"
CODE=$(dav POST "$FILE_COPY?action=attachment-add" -H "Content-Type: text/plain" --data-binary "@$WORKDIR/file.txt")
check_code "the attendee adds a file" "$CODE" "403"
check_contains "condition" "$(body)" "need-privileges"
CODE=$(dav GET "$FILE_COPY")
unfold < "$TMPFILE" | grep -v '^ATTACH' > "$WORKDIR/invited-without-file.ics"
CODE=$(put_file "$FILE_COPY" "$WORKDIR/invited-without-file.ics")
check_code "PUT of the copy without the file, by the attendee" "$CODE" "204"
CODE=$(dav GET "$FILE_COPY/$INVITED_FILE")
check_code "the attendee removes nothing" "$CODE" "200"
CODE=$(req "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_equal "file of the organizer" "$(extract '[.data.files[].key] | join(",")')" "$INVITED_FILE"


step "F5. Files - replaced, removed"
info "attachment-update stores the new file under a new key (Cal-Managed-ID), the former one is gone; attachment-remove
  answers 204 without key; removing it again names an unknown file."

printf 'bye' > "$WORKDIR/bye.txt"
CODE=$(dav POST "$FILE_OBJ?action=attachment-update&managed-id=$FILE_KEY" -H "Content-Type: text/plain" \
    -H 'Content-Disposition: attachment; filename="bye.txt"' --data-binary "@$WORKDIR/bye.txt")
check_code "POST attachment-update" "$CODE" "200"
FILE_KEY_2=$(header Cal-Managed-ID)
[ -n "$FILE_KEY_2" ] && [ "$FILE_KEY_2" != "$FILE_KEY" ] && ok "new key $FILE_KEY_2" || fail "key '$FILE_KEY_2'"
CODE=$(dav GET "$FILE_OBJ/$FILE_KEY")
check_code "the former file is gone" "$CODE" "404"
CODE=$(dav GET "$FILE_OBJ/$FILE_KEY_2")
cmp -s "$TMPFILE" "$WORKDIR/bye.txt" && ok "bytes of the new file" || fail "bytes: '$(body)'"
CODE=$(dav POST "$FILE_OBJ?action=attachment-remove&managed-id=$FILE_KEY_2" -H "Content-Length: 0")
check_code "POST attachment-remove" "$CODE" "204"
check_equal "no Cal-Managed-ID" "$(header Cal-Managed-ID)" ""
CODE=$(dav GET "$FILE_OBJ")
check_equal "no ATTACH left" "$(unfold < "$TMPFILE" | grep -c '^ATTACH' || true)" "0"
CODE=$(dav POST "$FILE_OBJ?action=attachment-remove&managed-id=$FILE_KEY_2" -H "Content-Length: 0")
check_code "POST attachment-remove again" "$CODE" "403"
check_contains "condition" "$(body)" "valid-managed-id"
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE of the invitation of $OTHER" "$CODE" "200"


step "F6. Files - of a series"
info "A file belongs to the series, whose occurrences take it: every instance expanded cites it under the object. An
  occurrence written without it keeps it; the series written without it removes it, even still cited by an
  occurrence."

FILE_SERIES="${CAL_PATH}files-series-$FILE_RUN.ics"
CODE=$(put "$FILE_SERIES" "BEGIN:VEVENT
UID:files-series-$FILE_RUN
DTSTAMP:20370901T080000Z
DTSTART:20370920T080000Z
DTEND:20370920T090000Z
RRULE:FREQ=DAILY;COUNT=3
SUMMARY:Series $FILE_RUN
END:VEVENT")
check_code "PUT of a series" "$CODE" "201"
CODE=$(dav POST "$FILE_SERIES?action=attachment-add" -H "Content-Type: text/plain" --data-binary "@$WORKDIR/file.txt")
check_code "POST attachment-add on the series" "$CODE" "201"
SERIES_KEY=$(header Cal-Managed-ID)
CODE=$(multiget "$CAL_PATH" '<C:expand start="20370920T000000Z" end="20370923T000000Z"/>' "$FILE_SERIES")
check_equal "every instance cites the file" \
    "$(calendar_data | unfold | grep '^ATTACH' | grep -c ":$DAV$FILE_SERIES/$SERIES_KEY" || true)" "3"
CODE=$(dav GET "$FILE_SERIES")
unfold < "$TMPFILE" | awk -v uid="files-series-$FILE_RUN" '
    /^END:VCALENDAR/ { print "BEGIN:VEVENT"; print "UID:" uid; print "DTSTAMP:20370901T080000Z"
        print "RECURRENCE-ID:20370921T080000Z"; print "DTSTART:20370921T100000Z"; print "DTEND:20370921T110000Z"
        print "SUMMARY:Moved"; print "END:VEVENT" }
    { print }' > "$WORKDIR/series-moved.ics"
CODE=$(put_file "$FILE_SERIES" "$WORKDIR/series-moved.ics")
check_code "PUT of an occurrence moved without the file" "$CODE" "204"
CODE=$(dav GET "$FILE_SERIES")
check_equal "file kept, taken by the occurrence" \
    "$(unfold < "$TMPFILE" | grep '^ATTACH' | grep -c "MANAGED-ID=$SERIES_KEY" || true)" "2"
CODE=$(dav GET "$FILE_SERIES/$SERIES_KEY")
check_code "the file of the series" "$CODE" "200"
CODE=$(dav GET "$FILE_SERIES")
unfold < "$TMPFILE" | awk '
    /^BEGIN:VEVENT/ { inside = 1; count = 0; series = 1 }
    inside {
        lines[++count] = $0
        if (/^RECURRENCE-ID/) series = 0
        if (/^END:VEVENT/) {
            for (i = 1; i <= count; i++) if (!(series && lines[i] ~ /^ATTACH/)) print lines[i]
            inside = 0
        }
        next
    }
    { print }' > "$WORKDIR/series-without-file.ics"
CODE=$(put_file "$FILE_SERIES" "$WORKDIR/series-without-file.ics")
check_code "PUT of the series without the file, the occurrence citing it" "$CODE" "204"
CODE=$(dav GET "$FILE_SERIES")
check_equal "file removed by the series" "$(unfold < "$TMPFILE" | grep -c '^ATTACH' || true)" "0"
CODE=$(dav GET "$FILE_SERIES/$SERIES_KEY")
check_code "the file removed with the series is gone" "$CODE" "404"


step "F7. Files - in Thunderbird"
info "Thunderbird shows a file as a link to its URL, with its MANAGED-ID. It keeps it when it changes the event, and
  removes it by writing the event without it. Removed from one occurrence of a series only, the file stays: it
  belongs to the series."

if $USE_THUNDERBIRD; then
    FILE_TB="${CAL_PATH}files-tb-$FILE_RUN.ics"
    CODE=$(put "$FILE_TB" "BEGIN:VEVENT
UID:files-tb-$FILE_RUN
DTSTAMP:20370901T080000Z
DTSTART:20370918T080000Z
DTEND:20370918T090000Z
SUMMARY:Thunderbird files $FILE_RUN
END:VEVENT")
    check_code "PUT of an event" "$CODE" "201"
    CODE=$(dav POST "$FILE_TB?action=attachment-add" -H "Content-Type: text/plain" --data-binary "@$WORKDIR/file.txt")
    check_code "POST attachment-add" "$CODE" "201"
    TB_FILE_KEY=$(header Cal-Managed-ID)
    tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
    tb_check "file shown by Thunderbird" "$DAV$FILE_TB/$TB_FILE_KEY|$TB_FILE_KEY" \
        attachments "$DAV$CAL_PATH" "files-tb-$FILE_RUN"
    tb_check "Thunderbird changes the event" "PUT 204" \
        modify "$DAV$CAL_PATH" "files-tb-$FILE_RUN" 20370918T100000Z 20370918T110000Z "Moved $FILE_RUN"
    CODE=$(dav GET "$FILE_TB")
    check_equal "file kept by Thunderbird" \
        "$(unfold < "$TMPFILE" | grep '^ATTACH' | grep -c "MANAGED-ID=$TB_FILE_KEY" || true)" "1"
    tb_check "Thunderbird removes the file" "PUT 204" remove_attachments "$DAV$CAL_PATH" "files-tb-$FILE_RUN"
    CODE=$(dav GET "$FILE_TB/$TB_FILE_KEY")
    check_code "the file removed by Thunderbird is gone" "$CODE" "404"

    FILE_TB_SERIES="${CAL_PATH}files-tb-series-$FILE_RUN.ics"
    CODE=$(put "$FILE_TB_SERIES" "BEGIN:VEVENT
UID:files-tb-series-$FILE_RUN
DTSTAMP:20370901T080000Z
DTSTART:20370925T080000Z
DTEND:20370925T090000Z
RRULE:FREQ=DAILY;COUNT=3
SUMMARY:Thunderbird series $FILE_RUN
END:VEVENT")
    check_code "PUT of a series" "$CODE" "201"
    CODE=$(dav POST "$FILE_TB_SERIES?action=attachment-add" -H "Content-Type: text/plain" \
        --data-binary "@$WORKDIR/file.txt")
    check_code "POST attachment-add on the series" "$CODE" "201"
    TB_SERIES_KEY=$(header Cal-Managed-ID)
    tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
    tb_check "Thunderbird removes the file of one occurrence" "PUT 204" \
        remove_occurrence_attachments "$DAV$CAL_PATH" "files-tb-series-$FILE_RUN" 20370926T080000Z
    CODE=$(dav GET "$FILE_TB_SERIES/$TB_SERIES_KEY")
    check_code "the file of the series is kept" "$CODE" "200"
    tb_do "Thunderbird syncs" sync "$DAV$CAL_PATH"
    tb_check "Thunderbird removes the file of the series" "PUT 204" \
        remove_attachments "$DAV$CAL_PATH" "files-tb-series-$FILE_RUN"
    CODE=$(dav GET "$FILE_TB_SERIES/$TB_SERIES_KEY")
    check_code "the file removed with the series is gone" "$CODE" "404"
else
    skip "files in Thunderbird"
fi


step "F8. Files - in the invitation mails"
info "The invitation carries the files of the event as attachments of its mail, cited by cid: in its iCalendar, and
  goes again with all of them when one is added or removed. The domain limits their size and can turn them off
  (SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB, SOGO_D_CALENDAR_INVITATION_FILES_ENABLED), the invitation still
  going again, without them; changed here through the admin API and given back at the end. Needs a mailbox for
  $OTHER, read with the REST API."

DOMAIN="${USER#*@}"

# Changes the settings of the files of the invitations through the admin API: of the own configuration of the domain
# of the user, else of the configuration every domain without one takes. A domain created for the run would take the
# defaults of the schema for the settings it is not given (its mail and user sources among them): never done here.
# Argument: the JSON of the settings.
set_domain_settings() {
    req -X PATCH "$DOMAIN_TARGET" -H "$H_ADMIN" -H "Content-Type: application/json" \
        -d "{\"settings\": {\"CALENDAR_CONTACT_SETTINGS\": $1}}"
}

# Gives back the two settings their values from before the run.
restore_domain_settings() {
    set_domain_settings "$DOMAIN_SAVED" > /dev/null
    DOMAIN_CHANGED=""
}

# Counts the mails of this subject in the inbox of a user. Arguments: authorization header, subject.
mail_count() {
    local auth="$1" subject="$2" box
    req "$BASE/mailboxes" -H "$auth" > /dev/null
    box=$(extract '.data[0].id')
    req "$BASE/mailboxes/$box/folders/INBOX/mails?sort_by=date&sort_order=desc&page_size=100" -H "$auth" > /dev/null
    body | jq --arg subject "$subject" '[.data[]? | select(.subject == $subject)] | length'
}

# Waits for more than <count> mails of this subject, then prints the names of the files of the newest one, "none"
# without file, "no mail" when it does not arrive, and keeps its text in newest.txt. Arguments: authorization header,
# subject, count before.
newest_mail_files() {
    local auth="$1" subject="$2" before="$3" box uid mails
    req "$BASE/mailboxes" -H "$auth" > /dev/null
    box=$(extract '.data[0].id')
    for _ in $(seq 1 20); do
        req "$BASE/mailboxes/$box/folders/INBOX/mails?sort_by=date&sort_order=desc&page_size=100" -H "$auth" > /dev/null
        mails=$(body | jq -c --arg subject "$subject" '[.data[]? | select(.subject == $subject)]')
        if [ "$(jq 'length' <<< "$mails")" -gt "$before" ]; then
            uid=$(jq -r 'max_by(.uid | tonumber) | .uid' <<< "$mails")
            req "$BASE/mailboxes/$box/folders/INBOX/mails/$uid" -H "$auth" > /dev/null
            body | jq -r '[.data.contents[]? | select(.contentType == "text/plain") | .content] | join("")' \
                > "$WORKDIR/newest.txt"
            body | jq -r '[.data.attachments[]? | select(.contentType != "text/calendar") | .filename] | if length == 0 then "none" else join(",") end'
            return 0
        fi
        sleep 1
    done
    echo "no mail"
}

CODE=$(req "$BASE/mailboxes" -H "$H_OTHER")
if [ "$CODE" = "200" ]; then
    CODE=$(req -X POST "$ADMIN_BASE/auth/login" -H "Content-Type: application/json" \
        -d "{\"username\":\"$ADMIN_LOGIN\",\"password\":\"$ADMIN_PASSWORD\"}")
    check_code "POST admin /auth/login" "$CODE" "200"
    H_ADMIN="Authorization: Bearer $(extract '.data.jwt_token')"
    req "$ADMIN_BASE/config/domains/$DOMAIN" -H "$H_ADMIN" > /dev/null
    if [ "$(extract '.data.domain_name')" = "$DOMAIN" ]; then
        DOMAIN_TARGET="$ADMIN_BASE/config/domains/$DOMAIN"
        SETTINGS_PATH='.data.settings.CALENDAR_CONTACT_SETTINGS'
    else
        DOMAIN_TARGET="$ADMIN_BASE/config/domain-default"
        req "$DOMAIN_TARGET" -H "$H_ADMIN" > /dev/null
        SETTINGS_PATH='.data.CALENDAR_CONTACT_SETTINGS'
    fi
    DOMAIN_SAVED=$(body | jq -c "$SETTINGS_PATH | {
        SOGO_D_CALENDAR_INVITATION_FILES_ENABLED: (if has(\"SOGO_D_CALENDAR_INVITATION_FILES_ENABLED\")
            then .SOGO_D_CALENDAR_INVITATION_FILES_ENABLED else null end),
        SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB: (if has(\"SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB\")
            then .SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB else null end)}")

    SUBJECT="Invitation: Files mailed $RUN"
    MAILED_OBJ="${CAL_PATH}files-mailed-$RUN.ics"
    COUNT=$(mail_count "$H_OTHER" "$SUBJECT")
    CODE=$(put "$MAILED_OBJ" "BEGIN:VEVENT
UID:files-mailed-$RUN
DTSTAMP:20370901T080000Z
DTSTART:20370916T080000Z
DTEND:20370916T090000Z
SUMMARY:Files mailed $RUN
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
END:VEVENT")
    check_code "PUT of an invitation to $OTHER" "$CODE" "201"
    check_equal "files of the invitation" "$(newest_mail_files "$H_OTHER" "$SUBJECT" "$COUNT")" "none"

    printf 'hello' > "$WORKDIR/note.txt"
    COUNT=$(mail_count "$H_OTHER" "$SUBJECT")
    CODE=$(dav POST "$MAILED_OBJ?action=attachment-add" -H "Content-Type: text/plain" \
        -H "Content-Disposition: attachment; filename=note.txt" --data-binary "@$WORKDIR/note.txt")
    check_code "POST attachment-add" "$CODE" "201"
    NOTE_KEY=$(header Cal-Managed-ID)
    check_equal "files of the invitation sent again" "$(newest_mail_files "$H_OTHER" "$SUBJECT" "$COUNT")" "note.txt"

    COUNT=$(mail_count "$H_OTHER" "$SUBJECT")
    CODE=$(dav POST "$MAILED_OBJ?action=attachment-remove&managed-id=$NOTE_KEY")
    check_code "POST attachment-remove" "$CODE" "204"
    check_equal "files of the invitation sent again after the removal" \
        "$(newest_mail_files "$H_OTHER" "$SUBJECT" "$COUNT")" "none"

    DOMAIN_CHANGED=true
    CODE=$(set_domain_settings '{"SOGO_D_CALENDAR_INVITATION_FILES_SIZE_LIMIT_MB": 1}')
    check_code "PATCH admin domain: size limit of 1 MB" "$CODE" "200"
    head -c 1572864 /dev/zero | tr '\0' 'x' > "$WORKDIR/big.txt"
    COUNT=$(mail_count "$H_OTHER" "$SUBJECT")
    CODE=$(dav POST "$MAILED_OBJ?action=attachment-add" -H "Content-Type: text/plain" \
        -H "Content-Disposition: attachment; filename=big.txt" --data-binary "@$WORKDIR/big.txt")
    check_code "POST attachment-add of 1.5 MB" "$CODE" "201"
    BIG_KEY=$(header Cal-Managed-ID)
    check_equal "files of the invitation beyond the limit" "$(newest_mail_files "$H_OTHER" "$SUBJECT" "$COUNT")" "none"
    check_contains "text of the invitation beyond the limit" "$(cat "$WORKDIR/newest.txt")" \
        "Not attached: big.txt (1.5 MB)"

    CODE=$(set_domain_settings '{"SOGO_D_CALENDAR_INVITATION_FILES_ENABLED": false}')
    check_code "PATCH admin domain: files of the invitations off" "$CODE" "200"
    COUNT=$(mail_count "$H_OTHER" "$SUBJECT")
    CODE=$(dav POST "$MAILED_OBJ?action=attachment-add" -H "Content-Type: text/plain" \
        -H "Content-Disposition: attachment; filename=note.txt" --data-binary "@$WORKDIR/note.txt")
    check_code "POST attachment-add, files off" "$CODE" "201"
    check_equal "invitation sent again without its files, files off" \
        "$(newest_mail_files "$H_OTHER" "$SUBJECT" "$COUNT")" "none"
    restore_domain_settings

    CODE=$(dav DELETE "$MAILED_OBJ")
    check_code "DELETE of the invitation" "$CODE" "204"
else
    skip "files in the invitation mails: no mailbox served at $BASE (HTTP $CODE)"
fi


step "61c. Free/busy - public Internet free/busy address (freebusy.ifb)"
info "Outlook reads the busy time without signing in at public/<address>/freebusy.ifb, served only when the domain of
  the address opens it (SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE, changed here through the admin API and given back at the
  end), else not found as an unknown address. GET and HEAD only: nothing else is reached without credentials."

# Sends a request to the DAV server without credentials. Arguments: method, path.
anonymous() {
    curl -s -o "$TMPFILE" -D "$HDRFILE" -w "%{http_code}" -X "$1" "$DAV$2"
}

PUBLIC_IFB="/dav/public/$USER/freebusy.ifb"
CODE=$(req -X POST "$ADMIN_BASE/auth/login" -H "Content-Type: application/json" \
    -d "{\"username\":\"$ADMIN_LOGIN\",\"password\":\"$ADMIN_PASSWORD\"}")
check_code "POST admin /auth/login" "$CODE" "200"
H_ADMIN="Authorization: Bearer $(extract '.data.jwt_token')"
req "$ADMIN_BASE/config/domains/$DOMAIN" -H "$H_ADMIN" > /dev/null
if [ "$(extract '.data.domain_name')" = "$DOMAIN" ]; then
    DOMAIN_TARGET="$ADMIN_BASE/config/domains/$DOMAIN"
    SETTINGS_PATH='.data.settings.CALENDAR_CONTACT_SETTINGS'
else
    DOMAIN_TARGET="$ADMIN_BASE/config/domain-default"
    req "$DOMAIN_TARGET" -H "$H_ADMIN" > /dev/null
    SETTINGS_PATH='.data.CALENDAR_CONTACT_SETTINGS'
fi
DOMAIN_SAVED=$(body | jq -c "$SETTINGS_PATH | {
    SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE: (if has(\"SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE\")
        then .SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE else null end)}")

DOMAIN_CHANGED=true
CODE=$(set_domain_settings '{"SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE": false}')
check_code "PATCH admin domain: public access closed" "$CODE" "200"
CODE=$(anonymous GET "$PUBLIC_IFB")
check_code "GET public freebusy.ifb, domain closed" "$CODE" "404"
check_equal "no challenge on the public path" "$(header WWW-Authenticate)" ""

CODE=$(set_domain_settings '{"SOGO_D_CALDAV_PUBLIC_ACCESS_ENABLE": true}')
check_code "PATCH admin domain: public access open" "$CODE" "200"
CODE=$(anonymous GET "$PUBLIC_IFB")
check_code "GET public freebusy.ifb of $USER" "$CODE" "200"
check_contains "type of the public freebusy.ifb" "$(header Content-Type)" "text/calendar"
check_equal "public freebusy.ifb kept out of the caches" "$(header Cache-Control)" "private, no-store"
check_contains "public freebusy.ifb is a VFREEBUSY" "$(unfold < "$TMPFILE")" "BEGIN:VFREEBUSY"
check_contains "public freebusy.ifb names the account" "$(unfold < "$TMPFILE")" "ORGANIZER:mailto:$USER"
CODE=$(curl -s -o /dev/null -D "$HDRFILE" -w "%{http_code}" -I "$DAV$PUBLIC_IFB")
check_code "HEAD public freebusy.ifb" "$CODE" "200"
CODE=$(anonymous GET "/dav/public/someone@$DOMAIN/freebusy.ifb")
check_code "GET public freebusy.ifb of an unknown address" "$CODE" "404"
CODE=$(anonymous PUT "$PUBLIC_IFB")
check_code "PUT public freebusy.ifb" "$CODE" "405"
check_equal "methods of the public path" "$(header Allow)" "GET, HEAD"
CODE=$(anonymous PROPFIND "/dav/public/$USER/Calendar/")
check_code "PROPFIND of a calendar home on the public path" "$CODE" "404"
restore_domain_settings


step "P1. New time proposed - by Apple Calendar, read by the organizer over REST"
info "$OTHER invites the user over REST; the user proposes another time in its copy, as Apple Calendar writes it (TO-ALL-PROPOSED-NEW-TIME, TENTATIVE). The organizer reads the proposal and receives the COUNTER; withdrawn, it is gone."

# The answer and the start proposed of an attendee, read over REST: "<status> <proposed_date_start>". Arguments: key of
# the event, authorization header, address of the attendee.
proposal_read() {
    req "$BASE/events/$1" -H "$2" > /dev/null
    body | jq -r --arg m "$3" '[.data.attendees[] | select(.email == $m)][0] | "\(.status) \(.proposed_date_start // "none")"'
}
# The copy just read, answered as Apple Calendar writes it, with the start it proposes (none when empty). Argument: start
# in UTC, as iCalendar writes it.
apple_answer() {
    unfold < "$TMPFILE" | awk -v user="$USER" -v proposal="$1" '
        /^ATTENDEE/ && index($0, "mailto:" user) {
            line = "ATTENDEE;CUTYPE=UNKNOWN;EMAIL=\"" user "\";PARTSTAT=TENTATIVE;ROLE=REQ-PARTICIPANT"
            if (proposal != "") line = line ";TO-ALL-PROPOSED-NEW-TIME=\"DTSTART:" proposal ";STATUS:;\""
            print line ":mailto:" user
            next
        }
        { print }'
}
APPLE_UA="macOS/27.2 (26B123) dataaccessd/1.0"

invite "Proposed $RUN" "2036-05-12T08:00:00Z" "2036-05-12T09:00:00Z"
PROPOSED_KEY="$INVITED_KEY"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
apple_answer 20360512T100000Z > "$WORKDIR/proposed.ics"
CODE=$(put_file "$COPY" "$WORKDIR/proposed.ics" -H "If-Schedule-Tag-Match: $(header schedule-tag)" -A "$APPLE_UA")
check_code "PUT of the copy with a new time, as Apple Calendar writes it" "$CODE" "204"
check_equal "proposal read by the organizer" "$(proposal_read "$PROPOSED_KEY" "$H_OTHER" "$USER")" \
    "tentative 2036-05-12T10:00:00.000Z"
CODE=$(dav GET "$COPY")
check_contains "proposal written back in the copy" "$(unfold < "$TMPFILE" | grep "mailto:$USER")" \
    'TO-ALL-PROPOSED-NEW-TIME="DTSTART:20360512T100000Z;STATUS:;"'
CODE=$(req "$BASE/mailboxes" -H "$H_OTHER")
if [ "$CODE" = "200" ]; then
    mail_received "$H_OTHER" "New time proposed: Proposed $RUN" && ok "COUNTER received by $OTHER" \
        || fail "COUNTER received by $OTHER - no mail 'New time proposed: Proposed $RUN'"
else
    skip "the COUNTER mailed to $OTHER (no mailbox)"
fi
CODE=$(dav GET "$COPY")
apple_answer "" > "$WORKDIR/withdrawn.ics"
CODE=$(put_file "$COPY" "$WORKDIR/withdrawn.ics" -H "If-Schedule-Tag-Match: $(header schedule-tag)" -A "$APPLE_UA")
check_code "PUT of the copy without the new time" "$CODE" "204"
check_equal "proposal withdrawn for the organizer" "$(proposal_read "$PROPOSED_KEY" "$H_OTHER" "$USER")" "tentative none"
CODE=$(req -X DELETE "$BASE/events/$PROPOSED_KEY" -H "$H_OTHER")
check_code "DELETE /events by the organizer" "$CODE" "200"


step "P2. New time proposed - to an organizer over DAV"
info "The user organizes over DAV, $OTHER proposes over REST: the organizer reads the proposal in its object, its schedule tag unchanged; written back without it, as Outlook writes, it stays. Declined then accepted over REST: gone, then the object moved, its answer asked again."

PROPOSAL_ORG="BEGIN:VEVENT
UID:proposal-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:Proposal $RUN
DTSTART:20360513T080000Z
DTEND:20360513T090000Z
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
END:VEVENT"
CODE=$(put "${CAL_PATH}proposal.ics" "$PROPOSAL_ORG")
check_code "PUT of an event the user organizes" "$CODE" "201"
CODE=$(dav GET "${CAL_PATH}proposal.ics")
TAG=$(header schedule-tag)
req "$BASE/calendars/$OTHER_CAL/events?start_date_time=2036-05-13T00:00:00Z&end_date_time=2036-05-14T00:00:00Z" \
    -H "$H_OTHER" > /dev/null
PROPOSAL_COPY=$(extract "[.data.events[] | select(.title == \"Proposal $RUN\")][0].key")
[ -n "$PROPOSAL_COPY" ] && ok "copy of $OTHER listed" || fail "copy of $OTHER listed - no event 'Proposal $RUN'"
req "$BASE/calendars/$CAL_KEY/events?start_date_time=2036-05-13T00:00:00Z&end_date_time=2036-05-14T00:00:00Z" \
    -H "$H_AUTH" > /dev/null
PROPOSAL_KEY=$(extract "[.data.events[] | select(.title == \"Proposal $RUN\")][0].key")
# $OTHER proposes a start over REST. Argument: start in UTC.
propose() {
    CODE=$(req -X POST "$BASE/events/$PROPOSAL_COPY/proposal" -H "$H_JSON" -H "$H_OTHER" \
        -d "{\"date_start\": \"$1\", \"sequence\": 0}")
    check_code "POST /proposal of $OTHER, $1" "$CODE" "200"
}

propose "2036-05-13T10:00:00Z"
CODE=$(dav GET "${CAL_PATH}proposal.ics")
check_contains "proposal read by the organizer over DAV" "$(unfold < "$TMPFILE" | grep "mailto:$OTHER")" \
    'TO-ALL-PROPOSED-NEW-TIME="DTSTART:20360513T100000Z;STATUS:;"'
check_equal "schedule tag of the organizer unchanged" "$(header schedule-tag)" "$TAG"
CODE=$(put "${CAL_PATH}proposal.ics" "$PROPOSAL_ORG" -H "If-Schedule-Tag-Match: $TAG")
check_code "PUT of the object without the proposal, on the schedule tag read before it" "$CODE" "204"
check_equal "proposal kept" "$(proposal_read "$PROPOSAL_KEY" "$H_AUTH" "$OTHER")" "needs-action 2036-05-13T10:00:00.000Z"

CODE=$(req -X POST "$BASE/events/$PROPOSAL_KEY/proposal/decline" -H "$H_JSON" -H "$H_AUTH" -d "{\"attendee\": \"$OTHER\"}")
check_code "POST /proposal/decline by the organizer" "$CODE" "200"
CODE=$(dav GET "${CAL_PATH}proposal.ics")
check_not_contains "proposal gone from the object" "$(unfold < "$TMPFILE" | grep "mailto:$OTHER")" "TO-ALL-PROPOSED-NEW-TIME"

propose "2036-05-13T11:00:00Z"
CODE=$(req -X POST "$BASE/events/$PROPOSAL_KEY/proposal/accept" -H "$H_JSON" -H "$H_AUTH" -d "{\"attendee\": \"$OTHER\"}")
check_code "POST /proposal/accept by the organizer" "$CODE" "200"
CODE=$(req "$BASE/events/$PROPOSAL_KEY" -H "$H_AUTH")
check_contains "event moved to the time proposed" "$(extract '.data.date_start')" "2036-05-13T11:00"
check_equal "new revision" "$(extract '.data.sequence')" "1"
CODE=$(dav GET "${CAL_PATH}proposal.ics")
check_contains "answer of $OTHER asked again in the object" "$(unfold < "$TMPFILE" | grep "mailto:$OTHER")" "PARTSTAT=NEEDS-ACTION"
check_not_contains "no proposal left in the object" "$(unfold < "$TMPFILE" | grep "mailto:$OTHER")" "TO-ALL-PROPOSED-NEW-TIME"
CODE=$(req "$BASE/events/$PROPOSAL_COPY" -H "$H_OTHER")
check_contains "copy of $OTHER moved" "$(extract '.data.date_start')" "2036-05-13T11:00"
CODE=$(dav DELETE "${CAL_PATH}proposal.ics")
check_code "DELETE of the event" "$CODE" "204"


step "P3. New time proposed - one occurrence, by Apple Calendar"
info "Apple Calendar proposes a time for one occurrence of a series by adding it to the copy (RECURRENCE-ID) with TO-ALL-PROPOSED-NEW-TIME: the organizer reads the proposal on that occurrence only."

invite "Proposed series $RUN" "2036-06-02T08:00:00Z" "2036-06-02T09:00:00Z" '"recurrence_rule": {"frequency": "weekly", "count": 3}'
PROPOSED_SERIES_KEY="$INVITED_KEY"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
check_code "GET of the copy of the series" "$CODE" "200"
TAG=$(header schedule-tag)
# The copy with the second occurrence added, as Apple Calendar writes it: the series moved to the slot, without its rule,
# the answer of the user and the time it proposes
unfold < "$TMPFILE" | awk -v user="$USER" '
    /^END:VCALENDAR/ { next }
    { print }
    /^BEGIN:VEVENT/ { inside = 1 }
    inside && !/^(BEGIN:VEVENT|END:VEVENT|RRULE|DTSTART|DTEND|ATTENDEE|RECURRENCE-ID)/ { kept = kept $0 "\n" }
    inside && /^ATTENDEE/ && !index($0, "mailto:" user) { kept = kept $0 "\n" }
    /^END:VEVENT/ { inside = 0 }
    END {
        printf "BEGIN:VEVENT\nRECURRENCE-ID:20360609T080000Z\nDTSTART:20360609T080000Z\nDTEND:20360609T090000Z\n%s", kept
        print "ATTENDEE;CUTYPE=UNKNOWN;EMAIL=\"" user "\";PARTSTAT=TENTATIVE;ROLE=REQ-PARTICIPANT;TO-ALL-PROPOSED-NEW-TIME=\"DTSTART:20360609T100000Z;STATUS:;\":mailto:" user
        print "END:VEVENT"
        print "END:VCALENDAR"
    }' > "$WORKDIR/occurrence-proposed.ics"
CODE=$(put_file "$COPY" "$WORKDIR/occurrence-proposed.ics" -H "If-Schedule-Tag-Match: $TAG" -A "$APPLE_UA")
check_code "PUT of the copy with a new time for the second occurrence" "$CODE" "204"
CODE=$(req "$BASE/calendars/$OTHER_CAL/events?start_date_time=2036-06-01T00:00:00Z&end_date_time=2036-06-20T00:00:00Z" \
    -H "$H_OTHER")
check_lines "proposals read by the organizer, by occurrence" "$(body | jq -r --arg title "Proposed series $RUN" \
    --arg user "$USER" '.data.events[] | select(.title == $title)
    | .date_start[0:16] + " " + ([.attendees[] | select(.email == $user) | .proposed_date_start // "none"][0])')" \
    "2036-06-02T08:00 none
2036-06-09T08:00 2036-06-09T10:00:00.000Z
2036-06-16T08:00 none"
CODE=$(req -X DELETE "$BASE/events/$PROPOSED_SERIES_KEY" -H "$H_OTHER")
check_code "DELETE /events of the series by the organizer" "$CODE" "200"


# -- I. INTEROPERABILITY RUN (APPLE CALENDAR, OUTLOOK, THUNDERBIRD) ----------------

TB_UA="Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:153.0) Gecko/20100101 Thunderbird/153.9.0"
OUTLOOK_UA="CalDavSynchronizer/4.4.0"
CODE=$(req -X POST "$BASE/auth/login" -H "$H_JSON" -d "{\"username\":\"$THIRD\",\"password\":\"$PASS\"}")
check_code "POST /auth/login of $THIRD" "$CODE" "200"
H_THIRD="Authorization: Bearer $(extract '.data.jwt_token')"
CODE=$(req "$BASE/calendars" -H "$H_THIRD")
THIRD_CAL=$(extract '[.data.calendars[] | select(.is_default)][0].key')
# The key of an event of a calendar, by its title. Arguments: authorization header, calendar key, title, range start
# and end (45 days at most).
event_key() {
    req "$BASE/calendars/$2/events?start_date_time=$4&end_date_time=$5" -H "$1" > /dev/null
    extract "[.data.events[] | select(.title == \"$3\")][0].key"
}
# Answers an event over REST and prints the HTTP code. Arguments: authorization header, key, status, RECURRENCE-ID.
answer_as() {
    local sequence
    req "$BASE/events/$2" -H "$1" > /dev/null
    sequence=$(extract '.data.sequence')
    req -X POST "$BASE/events/$2/attendance" -H "$H_JSON" -H "$1" \
        -d "{\"status\": \"$3\", \"sequence\": ${sequence:-0}${4:+, \"recurrence_id\": \"$4\"}}"
}
# $OTHER invites the user and $THIRD. Arguments: title, start, end.
invite_two() {
    CODE=$(req -X POST "$BASE/calendars/$OTHER_CAL/events" -H "$H_JSON" -H "$H_OTHER" -d "{\"title\": \"$1\", \"date_start\": \"$2\", \"date_end\": \"$3\", \"timezone\": \"Europe/Paris\", \"attendees\": [{\"email\": \"$USER\"}, {\"email\": \"$THIRD\"}]}")
    check_code "POST /events $1, organized by $OTHER for the user and $THIRD" "$CODE" "201"
    INVITED_KEY=$(extract '.data.key'); INVITED_UID=$(extract '.data.uid')
}
# The answer of an attendee in the object just read over DAV, by component: one PARTSTAT per line. Argument: address.
partstats() {
    unfold < "$TMPFILE" | grep "^ATTENDEE.*mailto:$1" | sed -e 's/.*PARTSTAT=\([A-Z-]*\).*/\1/'
}


step "I1. Interop - the answers of the other attendees, kept on the copy of an attendee"
info "The client of the user writes its copy read before $THIRD answered, its own answer changed and without condition, as Thunderbird writes after a 412: the answer of $THIRD stays (RFC 6638 section 3.2.10.1), the one of the user is taken."

invite_two "Two attendees $RUN" "2036-09-01T08:00:00Z" "2036-09-01T09:00:00Z"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
check_code "GET of the copy of the user" "$CODE" "200"
unfold < "$TMPFILE" | sed "/mailto:$USER/s/PARTSTAT=NEEDS-ACTION/PARTSTAT=ACCEPTED/" > "$WORKDIR/stale.ics"
THIRD_COPY=$(event_key "$H_THIRD" "$THIRD_CAL" "Two attendees $RUN" 2036-08-25T00:00:00Z 2036-09-08T00:00:00Z)
check_code "POST /events/attendance of $THIRD" "$(answer_as "$H_THIRD" "$THIRD_COPY" accepted)" "200"
CODE=$(put_file "$COPY" "$WORKDIR/stale.ics")
check_code "PUT of the copy read before the answer of $THIRD" "$CODE" "204"
check_equal "answer of the user read by the organizer" "$(status_of "$INVITED_KEY" "$USER")" "accepted"
check_equal "answer of $THIRD kept" "$(status_of "$INVITED_KEY" "$THIRD")" "accepted"
CODE=$(dav GET "$COPY")
check_equal "answer of $THIRD in the copy of the user" "$(partstats "$THIRD")" "ACCEPTED"


step "I2. Interop - the entity tag of a scheduling object carries its schedule tag"
info "Outlook writes on the entity tag it read: an answer of an attendee changes it, never the schedule tag it starts with. An If-Match naming a version of the same schedule is read as an If-Schedule-Tag-Match, the answers applied since kept; another schedule is refused (412)."

TAGGED="BEGIN:VEVENT
UID:tagged-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:Tagged $RUN
DTSTART:20360902T080000Z
DTEND:20360902T090000Z
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
END:VEVENT"
CODE=$(put "${CAL_PATH}tagged.ics" "$TAGGED")
check_code "PUT of an event the user organizes" "$CODE" "201"
CODE=$(dav GET "${CAL_PATH}tagged.ics")
ETAG=$(header etag); SCHEDULE_TAG=$(header schedule-tag)
case "$ETAG" in
    "${SCHEDULE_TAG%\"}-"*) ok "entity tag starting with the schedule tag" ;;
    *) fail "entity tag starting with the schedule tag - $ETAG, schedule tag $SCHEDULE_TAG" ;;
esac
OTHER_COPY=$(event_key "$H_OTHER" "$OTHER_CAL" "Tagged $RUN" 2036-08-25T00:00:00Z 2036-09-08T00:00:00Z)
check_code "POST /events/attendance of $OTHER" "$(answer_as "$H_OTHER" "$OTHER_COPY" accepted)" "200"
CODE=$(dav GET "${CAL_PATH}tagged.ics")
check_equal "schedule tag unchanged by the answer" "$(header schedule-tag)" "$SCHEDULE_TAG"
[ "$(header etag)" != "$ETAG" ] && ok "entity tag changed by the answer" || fail "entity tag changed by the answer"
CODE=$(put "${CAL_PATH}tagged.ics" "${TAGGED/SUMMARY:Tagged/SUMMARY:Retagged}" -H "If-Match: $ETAG")
check_code "PUT on the entity tag read before the answer" "$CODE" "204"
CODE=$(dav GET "${CAL_PATH}tagged.ics")
check_contains "title written" "$(unfold < "$TMPFILE" | grep '^SUMMARY')" "Retagged $RUN"
check_equal "answer of $OTHER kept" "$(partstats "$OTHER")" "ACCEPTED"
CODE=$(put "${CAL_PATH}tagged.ics" "$TAGGED" -H 'If-Match: "0000-0000"')
check_code "PUT on the entity tag of another schedule" "$CODE" "412"
CODE=$(dav DELETE "${CAL_PATH}tagged.ics")
check_code "DELETE of the event" "$CODE" "204"


step "I3. Interop - Thunderbird answering an invitation by creating its copy"
info "Thunderbird answering the invitation of a mail it has not synchronized creates the event (If-None-Match: *), which the server already delivered: for Thunderbird alone, the creation answers it; another client gets the 412 of RFC 4791 section 5.3.2."

invite "Created answer $RUN" "2036-09-03T08:00:00Z" "2036-09-03T09:00:00Z"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
unfold < "$TMPFILE" | sed "/mailto:$USER/s/PARTSTAT=NEEDS-ACTION/PARTSTAT=TENTATIVE/" > "$WORKDIR/created.ics"
CODE=$(put_file "$COPY" "$WORKDIR/created.ics" -H "If-None-Match: *")
check_code "PUT If-None-Match: * of another client" "$CODE" "412"
CODE=$(put_file "$COPY" "$WORKDIR/created.ics" -H "If-None-Match: *" -A "$TB_UA")
check_code "PUT If-None-Match: * of Thunderbird" "$CODE" "204"
check_equal "answer read by the organizer" "$(status_of "$INVITED_KEY" "$USER")" "tentative"
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events by the organizer" "$CODE" "200"


step "I4. Interop - an answer whose client rewrites the time zone and the RSVP"
info "Thunderbird answering from a mail writes the dates in another time zone and the RSVP of the mail: the same instants and an RSVP are no change of the organizer, the answer is taken."

invite "Rewritten $RUN" "2036-09-04T08:00:00Z" "2036-09-04T09:00:00Z"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
check_contains "dates of the copy in the time zone of the event" "$(unfold < "$TMPFILE" | grep '^DTSTART')" "TZID=Europe/Paris"
unfold < "$TMPFILE" | sed -e 's/^DTSTART;.*/DTSTART:20360904T080000Z/' -e 's/^DTEND;.*/DTEND:20360904T090000Z/' \
    -e "/mailto:$USER/s/;RSVP=[A-Z]*//" -e "/mailto:$USER/s/PARTSTAT=NEEDS-ACTION/PARTSTAT=ACCEPTED;RSVP=FALSE/" \
    > "$WORKDIR/rewritten.ics"
CODE=$(put_file "$COPY" "$WORKDIR/rewritten.ics" -A "$TB_UA")
check_code "PUT of the answer in UTC, its RSVP rewritten" "$CODE" "204"
check_equal "answer read by the organizer" "$(status_of "$INVITED_KEY" "$USER")" "accepted"
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events by the organizer" "$CODE" "200"


step "I5. Interop - Outlook dropping an attendee of its copy"
info "CalDav Synchronizer writes back the copy of an attendee without the attendees Outlook dropped: they are given back, the answer is taken, nothing is refused."

invite_two "Dropped $RUN" "2036-09-05T08:00:00Z" "2036-09-05T09:00:00Z"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
unfold < "$TMPFILE" | grep -v "^ATTENDEE.*mailto:$THIRD" \
    | sed "/mailto:$USER/s/PARTSTAT=NEEDS-ACTION/PARTSTAT=ACCEPTED/" > "$WORKDIR/dropped.ics"
CODE=$(put_file "$COPY" "$WORKDIR/dropped.ics" -A "$OUTLOOK_UA")
check_code "PUT of the copy without $THIRD, as Outlook writes it" "$CODE" "204"
check_equal "answer read by the organizer" "$(status_of "$INVITED_KEY" "$USER")" "accepted"
check_equal "$THIRD still invited by the organizer" "$(status_of "$INVITED_KEY" "$THIRD")" "needs-action"
CODE=$(dav GET "$COPY")
check_equal "$THIRD still in the copy" "$(partstats "$THIRD")" "NEEDS-ACTION"
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events by the organizer" "$CODE" "200"
CODE=$(req -X DELETE "$BASE/events/$(event_key "$H_OTHER" "$OTHER_CAL" "Two attendees $RUN" 2036-08-25T00:00:00Z 2036-09-08T00:00:00Z)" -H "$H_OTHER")
check_code "DELETE /events of I1 by the organizer" "$CODE" "200"


step "I6. Interop - the attendees taken off a series and its occurrence"
info "The organizer takes $THIRD off a series and its detached occurrence: its copy is removed and it gets one CANCEL holding both components (RFC 6638 section 3.2.1.2), $OTHER none."

REMOVED_SERIES="BEGIN:VEVENT
UID:removed-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:Taken off $RUN
DTSTART:20360907T080000Z
DTEND:20360907T090000Z
RRULE:FREQ=WEEKLY;COUNT=3
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$THIRD
END:VEVENT
BEGIN:VEVENT
UID:removed-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:Taken off $RUN
RECURRENCE-ID:20360914T080000Z
DTSTART:20360915T080000Z
DTEND:20360915T090000Z
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$THIRD
END:VEVENT"
CODE=$(put "${CAL_PATH}taken-off.ics" "$REMOVED_SERIES")
check_code "PUT of a series with a detached occurrence, for $OTHER and $THIRD" "$CODE" "201"
[ -n "$(event_key "$H_THIRD" "$THIRD_CAL" "Taken off $RUN" 2036-09-01T00:00:00Z 2036-10-01T00:00:00Z)" ] \
    && ok "copy of $THIRD written" || fail "copy of $THIRD written"
CODE=$(req "$BASE/mailboxes" -H "$H_THIRD")
MAILBOXES="$CODE"
[ "$MAILBOXES" = "200" ] && CANCELS_BEFORE=$(mail_count "$H_THIRD" "Cancelled: Taken off $RUN")
CODE=$(put "${CAL_PATH}taken-off.ics" "$(printf '%s\n' "$REMOVED_SERIES" | grep -v "mailto:$THIRD")")
check_code "PUT of the series and its occurrence without $THIRD" "$CODE" "204"
check_equal "copy of $THIRD removed" \
    "$(event_key "$H_THIRD" "$THIRD_CAL" "Taken off $RUN" 2036-09-01T00:00:00Z 2036-10-01T00:00:00Z)" ""
[ -n "$(event_key "$H_OTHER" "$OTHER_CAL" "Taken off $RUN" 2036-09-01T00:00:00Z 2036-10-01T00:00:00Z)" ] \
    && ok "copy of $OTHER kept" || fail "copy of $OTHER kept"
if [ "$MAILBOXES" = "200" ]; then
    mail_received "$H_THIRD" "Cancelled: Taken off $RUN" && ok "CANCEL received by $THIRD" \
        || fail "CANCEL received by $THIRD - no mail 'Cancelled: Taken off $RUN'"
    sleep 2
    check_equal "one CANCEL for the series and its occurrence" \
        "$(( $(mail_count "$H_THIRD" "Cancelled: Taken off $RUN") - CANCELS_BEFORE ))" "1"
    check_equal "no CANCEL for $OTHER" "$(mail_count "$H_OTHER" "Cancelled: Taken off $RUN")" "0"
else
    skip "the CANCEL mailed to $THIRD (no mailbox)"
fi
CODE=$(dav DELETE "${CAL_PATH}taken-off.ics")
check_code "DELETE of the series" "$CODE" "204"


step "I7. Interop - an occurrence answered apart, kept from a client that has not read it"
info "$OTHER answers one occurrence of a series of the user: the server detaches it for its answer alone. The client of the user, which has not read it, writes the series back without it and without EXDATE: the occurrence stays, its answer with it."

APART="BEGIN:VEVENT
UID:apart-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:Answered apart $RUN
DTSTART:20360921T080000Z
DTEND:20360921T090000Z
RRULE:FREQ=WEEKLY;COUNT=3
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
END:VEVENT"
CODE=$(put "${CAL_PATH}apart.ics" "$APART")
check_code "PUT of a series the user organizes" "$CODE" "201"
OTHER_COPY=$(event_key "$H_OTHER" "$OTHER_CAL" "Answered apart $RUN" 2036-09-15T00:00:00Z 2036-10-15T00:00:00Z)
check_code "POST /events/attendance of $OTHER to the second occurrence" \
    "$(answer_as "$H_OTHER" "$OTHER_COPY" accepted 2036-09-28T08:00:00Z)" "200"
CODE=$(put "${CAL_PATH}apart.ics" "$APART")
check_code "PUT of the series read before the answer" "$CODE" "204"
CODE=$(dav GET "${CAL_PATH}apart.ics")
check_contains "occurrence answered apart kept" "$(unfold < "$TMPFILE" | grep '^RECURRENCE-ID')" "20360928T080000Z"
check_equal "answers of $OTHER, by component" "$(partstats "$OTHER" | tr '\n' ' ')" "NEEDS-ACTION ACCEPTED "
CODE=$(dav DELETE "${CAL_PATH}apart.ics")
check_code "DELETE of the series" "$CODE" "204"


step "I8. Interop - a series moved with its detached occurrences"
info "Thunderbird moves a series an hour later, its detached occurrences written as read and named at their slots moved as much. The occurrence moved apart keeps its time and its answer; the one detached for an answer alone, sent at the time it had, follows the series, its answer asked again with the ones of the series."

MOVED_SERIES="BEGIN:VEVENT
UID:moved-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:Moved series $RUN
DTSTART:20361005T080000Z
DTEND:20361005T090000Z
RRULE:FREQ=WEEKLY;COUNT=4
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
END:VEVENT
BEGIN:VEVENT
UID:moved-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:Moved series $RUN
RECURRENCE-ID:20361012T080000Z
DTSTART:20361013T080000Z
DTEND:20361013T090000Z
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
END:VEVENT"
CODE=$(put "${CAL_PATH}moved-series.ics" "$MOVED_SERIES")
check_code "PUT of a series with an occurrence moved apart" "$CODE" "201"
OTHER_COPY=$(event_key "$H_OTHER" "$OTHER_CAL" "Moved series $RUN" 2036-10-01T00:00:00Z 2036-11-01T00:00:00Z)
check_code "POST /events/attendance of $OTHER to the series" "$(answer_as "$H_OTHER" "$OTHER_COPY" accepted)" "200"
check_code "POST /events/attendance of $OTHER declining the third occurrence" \
    "$(answer_as "$H_OTHER" "$OTHER_COPY" declined 2036-10-19T08:00:00Z)" "200"
CODE=$(dav GET "${CAL_PATH}moved-series.ics")
check_equal "answers of $OTHER, by component" "$(partstats "$OTHER" | tr '\n' ' ')" "ACCEPTED ACCEPTED DECLINED "
# Thunderbird moves the series an hour later: the occurrences written as read, at their slots moved as much
unfold < "$TMPFILE" | sed -e 's/^DTSTART:20361005T080000Z/DTSTART:20361005T090000Z/' \
    -e 's/^DTEND:20361005T090000Z/DTEND:20361005T100000Z/' -e '/^RECURRENCE-ID/s/T080000Z/T090000Z/' \
    > "$WORKDIR/moved-series.ics"
CODE=$(put_file "${CAL_PATH}moved-series.ics" "$WORKDIR/moved-series.ics" -A "$TB_UA")
check_code "PUT of the series an hour later, its occurrences renamed" "$CODE" "204"
req "$BASE/calendars/$OTHER_CAL/events?start_date_time=2036-10-01T00:00:00Z&end_date_time=2036-11-01T00:00:00Z" \
    -H "$H_OTHER" > /dev/null
check_lines "occurrences and answers read by $OTHER" "$(body | jq -r --arg title "Moved series $RUN" \
    --arg user "$OTHER" '.data.events[] | select(.title == $title)
    | .date_start[0:16] + " " + ([.attendees[] | select(.email == $user) | .status][0])')" "2036-10-05T09:00 needs-action
2036-10-13T08:00 accepted
2036-10-19T09:00 needs-action
2036-10-26T09:00 needs-action"
CODE=$(dav DELETE "${CAL_PATH}moved-series.ics")
check_code "DELETE of the series" "$CODE" "204"


step "I9. Interop - Apple Calendar answering a series with an occurrence moved"
info "Apple Calendar accepts a series whose occurrence the organizer moved, its answer written in every component, each with the DTSTAMP of its answer: no change of the organizer, the series and its occurrence accepted."

invite "Apple series $RUN" "2036-11-02T08:00:00Z" "2036-11-02T09:00:00Z" '"recurrence_rule": {"frequency": "weekly", "count": 3}'
SERIES_KEY="$INVITED_KEY"
CODE=$(req -X PATCH "$BASE/events/$SERIES_KEY" -H "$H_JSON" -H "$H_OTHER" \
    -d '{"recurrence_id": "2036-11-09T08:00:00Z", "date_start": "2036-11-10T08:00:00Z", "date_end": "2036-11-10T09:00:00Z"}')
check_code "PATCH /events of the second occurrence, moved by the organizer" "$CODE" "200"
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY")
check_equal "components of the copy" "$(unfold < "$TMPFILE" | grep -c '^BEGIN:VEVENT')" "2"
unfold < "$TMPFILE" | sed -e "/mailto:$USER/s/PARTSTAT=[A-Z-]*/PARTSTAT=ACCEPTED/" \
    -e 's/^DTSTAMP:.*/DTSTAMP:20361001T120000Z/' > "$WORKDIR/apple-series.ics"
CODE=$(put_file "$COPY" "$WORKDIR/apple-series.ics" -H "If-Schedule-Tag-Match: $(header schedule-tag)" -A "$APPLE_UA")
check_code "PUT of the series and its occurrence accepted" "$CODE" "204"
req "$BASE/calendars/$OTHER_CAL/events?start_date_time=2036-11-01T00:00:00Z&end_date_time=2036-11-20T00:00:00Z" \
    -H "$H_OTHER" > /dev/null
check_lines "answers read by the organizer, by occurrence" "$(body | jq -r --arg title "Apple series $RUN" \
    --arg user "$USER" '.data.events[] | select(.title == $title)
    | .date_start[0:16] + " " + ([.attendees[] | select(.email == $user) | .status][0])')" "2036-11-02T08:00 accepted
2036-11-10T08:00 accepted
2036-11-16T08:00 accepted"
CODE=$(req -X DELETE "$BASE/events/$SERIES_KEY" -H "$H_OTHER")
check_code "DELETE /events of the series by the organizer" "$CODE" "200"


step "I10. Interop - the scheduling outbox, found by Apple Calendar"
info "Apple Calendar asks the busy time of the attendees only to an outbox listed in the home (step 53) which receives VFREEBUSY."

CODE=$(propfind "${HOME_PATH}outbox/" 0 C:supported-calendar-component-set)
check_code "PROPFIND of the components of the outbox" "$CODE" "207"
check_equal "components received by the outbox" \
    "$(xpath "//*[local-name()='supported-calendar-component-set']/*[local-name()='comp']/@name" | tr -d ' ')" \
    'name="VFREEBUSY"'


step "I11. Interop - a link and an organizer written twice"
info "Thunderbird attaches a web page as an ATTACH and writes the ORGANIZER of an event a second time when it invites someone: the object is taken, its organizer read once, and the link written back as received, a URI never escaped (RFC 5545 section 3.3.13)."

LINK="https://example.org/maps/@45.71,4.76,4018m/data=!3m1?entry=ttu&g_ep=Eg%3D%3D"
LINKED="BEGIN:VEVENT
UID:linked-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:Linked $RUN
DTSTART:20361116T080000Z
DTEND:20361116T090000Z
ORGANIZER:mailto:$USER
ORGANIZER:mailto:$USER
ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:$OTHER
ATTACH:$LINK
END:VEVENT"
CODE=$(put "${CAL_PATH}linked.ics" "$LINKED" -A "$TB_UA")
check_code "PUT of an event with its organizer twice and a link" "$CODE" "201"
CODE=$(dav GET "${CAL_PATH}linked.ics")
check_equal "organizer read once" "$(unfold < "$TMPFILE" | grep -c '^ORGANIZER')" "1"
check_equal "link written back unescaped" "$(unfold < "$TMPFILE" | grep '^ATTACH' | sed 's/^ATTACH[^:]*://')" "$LINK"


step "I12. Interop - the link of an event shown to Apple Calendar as its URL"
info "Apple Calendar shows an ATTACH as a file to download and a link in the URL of an event only: it reads the link as the URL, the other clients as an ATTACH. The URL it writes back is the link: its answer changes nothing of the organizer."

CODE=$(dav GET "${CAL_PATH}linked.ics" -A "$APPLE_UA")
check_equal "link read by Apple Calendar as the URL" "$(unfold < "$TMPFILE" | grep -E '^(URL|ATTACH)')" "URL:$LINK"
CODE=$(dav DELETE "${CAL_PATH}linked.ics")
check_code "DELETE of the event" "$CODE" "204"
invite "Apple link $RUN" "2036-11-17T08:00:00Z" "2036-11-17T09:00:00Z" '"attachments": [{"url": "https://example.org/agenda"}]'
COPY="$PERSONAL$INVITED_UID.ics"
CODE=$(dav GET "$COPY" -A "$APPLE_UA")
check_equal "link of the invitation read by Apple Calendar" "$(unfold < "$TMPFILE" | grep -E '^(URL|ATTACH)')" \
    "URL:https://example.org/agenda"
apple_answer "" > "$WORKDIR/apple-link.ics"
CODE=$(put_file "$COPY" "$WORKDIR/apple-link.ics" -H "If-Schedule-Tag-Match: $(header schedule-tag)" -A "$APPLE_UA")
check_code "PUT of the answer of Apple Calendar, the link as the URL" "$CODE" "204"
CODE=$(req "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_equal "link kept by the organizer" "$(extract '.data.attachments[0].url')" "https://example.org/agenda"
check_equal "no URL for the organizer" "$(extract '.data.url')" ""
check_equal "answer read by the organizer" "$(status_of "$INVITED_KEY" "$USER")" "tentative"
CODE=$(req -X DELETE "$BASE/events/$INVITED_KEY" -H "$H_OTHER")
check_code "DELETE /events by the organizer" "$CODE" "200"


step "I13. Interop - the alarm Apple Calendar writes to have none"
info "Apple Calendar writes an alarm never shown (ACTION:NONE, in 1976) when its default alarm is off: the REST API serves no reminder for it, and keeps it when it writes the reminders of the event."

NONE_ALARM="BEGIN:VEVENT
UID:none-alarm-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:No alarm $RUN
DTSTART:20361118T080000Z
DTEND:20361118T090000Z
BEGIN:VALARM
ACTION:NONE
TRIGGER;VALUE=DATE-TIME:19760401T005545Z
END:VALARM
END:VEVENT"
CODE=$(put "${CAL_PATH}none-alarm.ics" "$NONE_ALARM" -A "$APPLE_UA")
check_code "PUT of an event with the alarm of Apple Calendar" "$CODE" "201"
NONE_KEY=$(event_key "$H_AUTH" "$CAL_KEY" "No alarm $RUN" 2036-11-15T00:00:00Z 2036-11-20T00:00:00Z)
CODE=$(req "$BASE/events/$NONE_KEY" -H "$H_AUTH")
check_equal "no reminder served by the REST API" "$(body | jq -c '.data.reminders')" "[]"
CODE=$(req -X PATCH "$BASE/events/$NONE_KEY" -H "$H_JSON" -H "$H_AUTH" \
    -d '{"reminders": [{"method": "popup", "minutes_before": 10}]}')
check_code "PATCH /events of its reminders" "$CODE" "200"
check_equal "reminder written, served alone" "$(body | jq -c '[.data.reminders[] | .method]')" '["popup"]'
CODE=$(dav GET "${CAL_PATH}none-alarm.ics")
check_lines "alarms of the object" "$(unfold < "$TMPFILE" | grep -E '^(ACTION|TRIGGER)')" "ACTION:DISPLAY
TRIGGER:-PT10M
ACTION:NONE
TRIGGER;VALUE=DATE-TIME:19760401T005545Z"
CODE=$(dav DELETE "${CAL_PATH}none-alarm.ics")
check_code "DELETE of the event" "$CODE" "204"


step "I14. Interop - an alert after the start of an occurrence running"
info "Apple Calendar writes an alert after the start of an event (TRIGGER:PT15M): the occurrence of a series started weeks ago, running now, is reminded until its end, its alert gone off five minutes ago."

AFTER_START=$(python3 -c 'import datetime as d; n = d.datetime.now(d.timezone.utc).replace(second=0, microsecond=0) - d.timedelta(minutes=20, days=14); print(n.strftime("%Y%m%dT%H%M%SZ"), (n + d.timedelta(minutes=30)).strftime("%Y%m%dT%H%M%SZ"))')
AFTER="BEGIN:VEVENT
UID:after-start-$CAL_KEY
DTSTAMP:20360101T000000Z
SUMMARY:After the start $RUN
DTSTART:${AFTER_START% *}
DTEND:${AFTER_START#* }
RRULE:FREQ=WEEKLY;COUNT=5
BEGIN:VALARM
ACTION:DISPLAY
DESCRIPTION:After the start
TRIGGER:PT15M
END:VALARM
END:VEVENT"
CODE=$(put "${CAL_PATH}after-start.ics" "$AFTER" -A "$APPLE_UA")
check_code "PUT of a series started two weeks ago, its alert after the start" "$CODE" "201"
CODE=$(req "$BASE/reminders?method=popup" -H "$H_AUTH")
check_code "GET /reminders?method=popup" "$CODE" "200"
check_equal "occurrence running reminded" \
    "$(body | jq -r --arg title "After the start $RUN" '[.data.reminders[] | select(.title == $title)] | length')" "1"
CODE=$(dav DELETE "${CAL_PATH}after-start.ics")
check_code "DELETE of the series" "$CODE" "204"


# -- C. ADDRESS BOOKS (CARDDAV) ------------------------------------------------

XMLNS_CR='xmlns:D="DAV:" xmlns:CR="urn:ietf:params:xml:ns:carddav" xmlns:CS="http://calendarserver.org/ns/"'
CONTACTS_PATH="${PRINCIPAL}Contacts/"
# Same as dav, with a vCard PUT. Arguments: path, vCard, arguments of curl.
put_vcard() {
    local path="$1" vcard="$2"
    shift 2
    printf '%s' "$vcard" > "$WORKDIR/object.vcf"
    dav PUT "$path" -H "Content-Type: text/vcard; charset=utf-8" --data-binary "@$WORKDIR/object.vcf" "$@"
}
# Same as dav, with an addressbook-multiget of the vCards. Arguments: path, version, hrefs.
card_multiget() {
    local path="$1" version="$2" hrefs="" href
    shift 2
    for href in "$@"; do hrefs="$hrefs<D:href>$href</D:href>"; done
    dav REPORT "$path" -H "Depth: 1" -H "Content-Type: application/xml" \
        -d "<CR:addressbook-multiget $XMLNS_CR><D:prop><D:getetag/><CR:address-data version=\"$version\"/></D:prop>$hrefs</CR:addressbook-multiget>"
}
# Same as dav, with an addressbook-query. Arguments: path, elements of the filter, other elements of the report.
card_query() {
    dav REPORT "$1" -H "Depth: 1" -H "Content-Type: application/xml" \
        -d "<CR:addressbook-query $XMLNS_CR><D:prop><D:getetag/><CR:address-data/></D:prop><CR:filter test=\"anyof\">$2</CR:filter>${3:-}</CR:addressbook-query>"
}
# Name SOGo 5 gives a folder of another user it is subscribed to (asCSSIdentifier), as the path names it
sogo5_name() { printf '%s' "$1" | sed -e 's/_/_U_/g' -e 's/\./_D_/g' -e 's/@/_A_/g'; }


step "C1. Address books - discovery"
info "The server announces CardDAV, the principal its home of address books, which lists the default one under \"personal\" as SOGo 5, with its change tag, the vCard it reads and the privileges of the owner; the home has the privileges of the default address book, which Contacts of macOS reads when the account is added."

CODE=$(dav OPTIONS "$CONTACTS_PATH")
check_code "OPTIONS of the home of the address books" "$CODE" "200"
check_contains "DAV header" "$(header DAV)" "addressbook"
CODE=$(dav PROPFIND "$PRINCIPAL" -H "Depth: 0" -H "Content-Type: application/xml" \
    -d "<D:propfind $XMLNS_CR><D:prop><CR:addressbook-home-set/><CR:directory-gateway/></D:prop></D:propfind>")
check_code "PROPFIND of the principal" "$CODE" "207"
check_equal "addressbook-home-set" "$(xpath "string(//*[local-name()='addressbook-home-set']/*[local-name()='href'])")" \
    "$CONTACTS_PATH"
DIRECTORIES=$(xpath "//*[local-name()='directory-gateway']/*[local-name()='href']/text()")
CODE=$(dav PROPFIND "$CONTACTS_PATH" -H "Depth: 1" -H "Content-Type: application/xml" \
    -d "<D:propfind $XMLNS_CR><D:prop><D:resourcetype/><CS:getctag/><CR:supported-address-data/><D:current-user-privilege-set/></D:prop></D:propfind>")
check_code "PROPFIND Depth 1 of the home of the address books" "$CODE" "207"
check_contains "address books of the home" "$(hrefs)" "${CONTACTS_PATH}personal/"
check_contains "personal is an address book" "$(xpath "//*[local-name()='response'][*[local-name()='href']='${CONTACTS_PATH}personal/']//*[local-name()='resourcetype']")" "addressbook"
check_contains "vCard read" "$(xpath "//*[local-name()='response'][*[local-name()='href']='${CONTACTS_PATH}personal/']//*[local-name()='supported-address-data']")" 'version="4.0"'
check_contains "privileges of the owner" "$(xpath "//*[local-name()='response'][*[local-name()='href']='${CONTACTS_PATH}personal/']//*[local-name()='current-user-privilege-set']")" "bind"
check_contains "privileges of the home, the ones of the default address book" "$(xpath "//*[local-name()='response'][*[local-name()='href']='${CONTACTS_PATH}']//*[local-name()='current-user-privilege-set']")" "bind"


step "C2. Address books - a contact written by Apple Contacts"
info "A contact of Apple Contacts is created in an address book of the user, read back in vCard 3.0 by GET and in vCard 4.0 by addressbook-multiget, its groups (item1) and its labels kept; replaced on the entity tag read; its labels kept when the web interface edits it; its photo served, its entity tag the same in a listing, which reads no photo, and changed by another photo."

CODE=$(req -X POST "$BASE/addressbooks" -H "Content-Type: application/json" -H "$H_AUTH" \
    -d "{\"name\": \"DAV book $RUN\"}")
check_code "POST /addressbooks (DAV book)" "$CODE" "201"
CARD_BOOK_KEY=$(extract '.data.key')
CARD_BOOK="${CONTACTS_PATH}${CARD_BOOK_KEY}/"
CARD_UID="carddav-$RUN"
CARD="${CARD_BOOK}${CARD_UID}.vcf"
APPLE_CARD="BEGIN:VCARD
VERSION:3.0
PRODID:-//Apple Inc.//macOS 15.1//EN
N:Martin;Alice;;;
FN:Alice Martin
item1.EMAIL;type=INTERNET;type=pref:alice-$RUN@example.org
item1.X-ABLabel:_\$!<Other>!\$_
item2.TEL:+33 6 12 34 56 78
item2.X-ABLabel:Club
X-ABUID:$CARD_UID:ABPerson
UID:$CARD_UID
END:VCARD
"
propfind "$CARD_BOOK" 0 "CS:getctag" >/dev/null
CTAG_BEFORE=$(prop "$CARD_BOOK" getctag)
CODE=$(put_vcard "$CARD" "$APPLE_CARD" -H "If-None-Match: *")
check_code "PUT of a new contact" "$CODE" "201"
CODE=$(dav GET "$CARD")
check_code "GET of the contact" "$CODE" "200"
ETAG=$(header ETag)
check_contains "vCard 3.0" "$(body)" "VERSION:3.0"
check_contains "group of the address" "$(body)" "item1.EMAIL"
check_contains "label of the address" "$(body)" "item1.X-ABLABEL:_\$!<Other>!\$_"
check_contains "property of Apple kept" "$(body)" "X-ABUID:$CARD_UID:ABPerson"
propfind "$CARD_BOOK" 0 "CS:getctag" >/dev/null
[ "$(prop "$CARD_BOOK" getctag)" != "$CTAG_BEFORE" ] && ok "change tag changed by the creation" \
    || fail "change tag unchanged by the creation"
CODE=$(card_multiget "$CARD_BOOK" "4.0" "$CARD" "${CARD_BOOK}unknown.vcf")
check_code "addressbook-multiget in vCard 4.0" "$CODE" "207"
check_contains "vCard 4.0" "$(xpath "string(//*[local-name()='address-data'])")" "VERSION:4.0"
check_contains "unknown contact" "$(prop_status "${CARD_BOOK}unknown.vcf" getetag)$(xpath "string(//*[local-name()='response'][*[local-name()='href']='${CARD_BOOK}unknown.vcf']/*[local-name()='status'])")" "404"
CODE=$(put_vcard "$CARD" "${APPLE_CARD/FN:Alice Martin/FN:Alice M.}" -H 'If-Match: "stale"')
check_code "PUT on an entity tag no longer the one stored" "$CODE" "412"
CODE=$(put_vcard "$CARD" "${APPLE_CARD/FN:Alice Martin/FN:Alice M.}" -H "If-Match: $ETAG")
check_code "PUT on the entity tag read" "$CODE" "204"
CODE=$(req "$BASE/addressbooks/$CARD_BOOK_KEY/contacts" -H "$H_AUTH")
CARD_KEY=$(body | jq -r --arg uid "$CARD_UID" '[.data.contacts[]? // .data[]? | select(.uid == $uid)][0].key // empty')
check_equal "name read over REST" "$(body | jq -r --arg uid "$CARD_UID" '[.data.contacts[]? // .data[]? | select(.uid == $uid)][0].display_name // empty')" "Alice M."
CODE=$(req "$BASE/addressbooks/$CARD_BOOK_KEY/contacts/$CARD_KEY" -H "$H_AUTH")
EMAILS=$(body | jq -c '.data.emails')
CODE=$(req -X PATCH "$BASE/addressbooks/$CARD_BOOK_KEY/contacts/$CARD_KEY" -H "Content-Type: application/json" \
    -H "$H_AUTH" -d "{\"note\": \"Edited in the web interface\", \"emails\": $EMAILS}")
check_code "PATCH of the contact over REST, the addresses sent back as read" "$CODE" "200"
CODE=$(dav GET "$CARD")
check_contains "group of the address kept by the web interface" "$(body)" "item1.EMAIL"
check_contains "note written by the web interface" "$(body)" "Edited in the web interface"
PHOTO_1="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
PHOTO_2="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
CODE=$(put_vcard "$CARD" "${APPLE_CARD/END:VCARD/PHOTO;ENCODING=b;TYPE=PNG:$PHOTO_1
END:VCARD}" -H "If-Match: $(header ETag)")
check_code "PUT of a photo" "$CODE" "204"
CODE=$(dav GET "$CARD")
PHOTO_ETAG=$(header ETag)
check_contains "photo served" "$(unfold < "$TMPFILE")" "PHOTO;ENCODING=b;TYPE=PNG:$PHOTO_1"
propfind "$CARD_BOOK" 1 "D:getetag" >/dev/null
check_equal "entity tag of the listing" "$(prop "$CARD" getetag)" "$PHOTO_ETAG"
CODE=$(put_vcard "$CARD" "${APPLE_CARD/END:VCARD/PHOTO;ENCODING=b;TYPE=PNG:$PHOTO_2
END:VCARD}" -H "If-Match: $PHOTO_ETAG")
check_code "PUT of another photo" "$CODE" "204"
CODE=$(dav GET "$CARD")
check_contains "other photo served" "$(unfold < "$TMPFILE")" "PHOTO;ENCODING=b;TYPE=PNG:$PHOTO_2"
[ "$(header ETag)" != "$PHOTO_ETAG" ] && ok "entity tag changed by the photo" || fail "entity tag unchanged by the photo"


step "C3. Address books - groups"
info "A vCard group is a distribution list of the address book, its members the contacts of the address book it names by UID; a contact never turns into a group."

GROUP="${CARD_BOOK}group-$RUN.vcf"
CODE=$(put_vcard "$GROUP" "BEGIN:VCARD
VERSION:3.0
FN:Team $RUN
X-ADDRESSBOOKSERVER-KIND:group
X-ADDRESSBOOKSERVER-MEMBER:urn:uuid:$CARD_UID
X-ADDRESSBOOKSERVER-MEMBER:mailto:nobody@example.org
UID:group-$RUN
END:VCARD
")
check_code "PUT of a group" "$CODE" "201"
CODE=$(req "$BASE/addressbooks/$CARD_BOOK_KEY/lists" -H "$H_AUTH")
check_equal "members of the list over REST" \
    "$(body | jq -r --arg key "$CARD_KEY" '[.data.lists[]? // .data[]? | select(.name | startswith("Team"))][0].members | map(select(. == $key)) | length')" "1"
CODE=$(dav GET "$GROUP")
check_contains "group in vCard 3.0" "$(body)" "X-ADDRESSBOOKSERVER-MEMBER:urn:uuid:$CARD_UID"
CODE=$(card_multiget "$CARD_BOOK" "4.0" "$GROUP")
check_contains "group in vCard 4.0" "$(xpath "string(//*[local-name()='address-data'])")" "KIND:group"
CODE=$(put_vcard "$CARD" "${APPLE_CARD/VERSION:3.0/VERSION:3.0
X-ADDRESSBOOKSERVER-KIND:group}")
check_code "PUT turning a contact into a group" "$CODE" "403"
check_contains "condition" "$(body)" "valid-address-data"


step "C4. Address books - refused writes"
info "A UID already in the address book, another type than vCard, several vCards, a name without .vcf and a path below an object are refused."

CODE=$(put_vcard "${CARD_BOOK}other-$RUN.vcf" "$APPLE_CARD")
check_code "PUT of a UID already in the address book" "$CODE" "409"
check_contains "condition" "$(body)" "no-uid-conflict"
CODE=$(dav PUT "${CARD_BOOK}vlist-$RUN.vcf" -H "Content-Type: text/x-vlist" --data-binary "@$WORKDIR/object.vcf")
check_code "PUT of a list of SOGo 5 (text/x-vlist)" "$CODE" "403"
check_contains "condition" "$(body)" "supported-address-data"
CODE=$(put_vcard "${CARD_BOOK}two-$RUN.vcf" "${APPLE_CARD//$CARD_UID/two-$RUN}${APPLE_CARD//$CARD_UID/three-$RUN}")
check_code "PUT of two vCards" "$CODE" "403"
check_contains "condition" "$(body)" "valid-address-data"
CODE=$(put_vcard "${CARD_BOOK}noext-$RUN" "${APPLE_CARD//$CARD_UID/noext-$RUN}")
check_code "PUT of a name without .vcf" "$CODE" "404"
CODE=$(put_vcard "${CARD}/below.vcf" "${APPLE_CARD//$CARD_UID/below-$RUN}")
check_code "PUT below an object" "$CODE" "409"


step "C5. Address books - search"
info "addressbook-query selects the contacts by their properties, as Apple Contacts and Thunderbird search, refuses an unknown collation and answers 507 past its limit."

CODE=$(card_query "$CARD_BOOK" "<CR:prop-filter name=\"FN\"><CR:text-match>alice m</CR:text-match></CR:prop-filter><CR:prop-filter name=\"EMAIL\"><CR:text-match>alice-$RUN</CR:text-match></CR:prop-filter>")
check_code "addressbook-query on the name or the address" "$CODE" "207"
check_equal "contacts found" "$(hrefs)" "$CARD"
CODE=$(card_query "$CARD_BOOK" "<CR:prop-filter name=\"item2.TEL\"><CR:param-filter name=\"TYPE\"><CR:is-not-defined/></CR:param-filter></CR:prop-filter>")
check_equal "contact found by the group of its number" "$(hrefs)" "$CARD"
CODE=$(card_query "$CARD_BOOK" "<CR:prop-filter name=\"FN\"><CR:text-match collation=\"i;klingon\">a</CR:text-match></CR:prop-filter>")
check_code "unknown collation" "$CODE" "403"
check_contains "condition" "$(body)" "supported-collation"
CODE=$(card_query "$CARD_BOOK" "" "<CR:limit><CR:nresults>1</CR:nresults></CR:limit>")
check_contains "past its limit" "$(xpath "string(//*[local-name()='response'][*[local-name()='href']='$CARD_BOOK']/*[local-name()='status'])")" "507"


step "C6. Address books - properties"
info "The owner writes the name and the description of an address book (PROPPATCH), and removes its description."

CODE=$(dav PROPPATCH "$CARD_BOOK" -H "Content-Type: application/xml" \
    -d "<D:propertyupdate $XMLNS_CR><D:set><D:prop><D:displayname>DAV book renamed</D:displayname><CR:addressbook-description>Written over DAV</CR:addressbook-description></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH of the name and the description" "$CODE" "207"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH")
check_equal "name read over REST" "$(body | jq -r --arg key "$CARD_BOOK_KEY" '[.data.addressbooks[]? // .data[]? | select(.key == $key)][0].name // empty')" "DAV book renamed"
CODE=$(dav PROPPATCH "$CARD_BOOK" -H "Content-Type: application/xml" \
    -d "<D:propertyupdate $XMLNS_CR><D:remove><D:prop><CR:addressbook-description/></D:prop></D:remove></D:propertyupdate>")
check_code "PROPPATCH removing the description" "$CODE" "207"


step "C7. Address books - shared with the user"
info "$OTHER shares an address book with the user: listed in the home of the user under its SOGo 5 name once subscribed, read only with the right to view, written with the right to edit."

CODE=$(req -X POST "$BASE/addressbooks" -H "Content-Type: application/json" -H "$H_OTHER" \
    -d "{\"name\": \"Shared book $RUN\"}")
check_code "POST /addressbooks of $OTHER" "$CODE" "201"
SHARED_KEY=$(extract '.data.key')
CODE=$(req -X POST "$BASE/addressbooks/$SHARED_KEY/contacts" -H "Content-Type: application/json" -H "$H_OTHER" \
    -d "{\"display_name\": \"Shared contact $RUN\", \"first_name\": \"Shared\"}")
check_code "POST of a contact of $OTHER" "$CODE" "201"
SHARED_UID=$(extract '.data.uid')
share_book() {
    req -X PUT "$BASE/addressbooks/$SHARED_KEY/share" -H "Content-Type: application/json" -H "$H_OTHER" \
        -d "[{\"c_email\": \"$USER\", \"uid\": \"$USER\", \"user_class\": \"user\", \"subscribe\": true,
              \"rights\": {\"can_view\": true, \"can_create_objects\": false, \"can_edit_objects\": $1, \"can_erase_objects\": false}}]"
}
CODE=$(share_book false)
check_code "share to view, subscribed" "$CODE" "200"
SHARED_BOOK="${CONTACTS_PATH}$(sogo5_name "$OTHER")_${SHARED_KEY}/"
CODE=$(propfind "$CONTACTS_PATH" 1 "D:current-user-privilege-set")
check_contains "shared address book listed under its SOGo 5 name" "$(hrefs)" "$SHARED_BOOK"
check_not_contains "privileges to view" "$(xpath "//*[local-name()='response'][*[local-name()='href']='$SHARED_BOOK']//*[local-name()='current-user-privilege-set']")" "write-content"
SHARED_CARD="${SHARED_BOOK}${SHARED_UID}.vcf"
CODE=$(dav GET "$SHARED_CARD")
check_code "GET of a contact shared" "$CODE" "200"
CODE=$(put_vcard "$SHARED_CARD" "$(body | sed 's/^FN:.*/FN:Written by the user/')")
check_code "PUT with the right to view" "$CODE" "403"
check_contains "condition" "$(body)" "need-privileges"
CODE=$(share_book true)
check_code "share to edit" "$CODE" "200"
CODE=$(dav GET "$SHARED_CARD")
CODE=$(put_vcard "$SHARED_CARD" "$(body | sed 's/^FN:.*/FN:Written by the user/')")
check_code "PUT with the right to edit" "$CODE" "204"
CODE=$(req -X DELETE "$BASE/addressbooks/$SHARED_KEY" -H "$H_OTHER")
check_code "DELETE of the address book of $OTHER" "$CODE" "200"


step "C8. Address books - directory"
info "A directory of the domain is an address book read only, named by its source as SOGo 5 named it: searched by addressbook-query, never written."

if [ -z "$DIRECTORIES" ]; then
    skip "no directory in the domain (US_IS_ADDRESSBOOK)"
else
    # $OTHER is an entry of one of the directories of the domain at least
    FOUND=""
    for DIRECTORY in $DIRECTORIES; do
        CODE=$(card_query "$DIRECTORY" "<CR:prop-filter name=\"EMAIL\"><CR:text-match>${OTHER%%@*}</CR:text-match></CR:prop-filter>")
        check_code "addressbook-query on the directory $DIRECTORY" "$CODE" "207"
        case "$(xpath "string(//*[local-name()='address-data'])")" in *"$OTHER"*) FOUND="$DIRECTORY" ;; esac
    done
    [ -n "$FOUND" ] && ok "entry of $OTHER found in $FOUND" || fail "entry of $OTHER found in no directory"
    CODE=$(put_vcard "${DIRECTORY}dav-$RUN.vcf" "${APPLE_CARD//$CARD_UID/dav-$RUN}")
    check_code "PUT in a directory" "$CODE" "403"
fi


step "C9. Address books - clients of Apple"
info "Contacts of macOS reads a single address book per account: the default one, or the one of the alias of its login; Contacts of iOS searches the directories rather than listing them, and writes a birthday without year in 1604, which only the clients of Apple read back in that form."

CODE=$(dav PROPFIND "$CONTACTS_PATH" -H "Depth: 1" -H "Content-Type: application/xml" \
    -A "macOS/15.1 (24B83) AddressBookCore/2706" -d "<D:propfind $XMLNS><D:prop><D:displayname/></D:prop></D:propfind>")
check_lines "home of Contacts of macOS" "$(hrefs)" "$CONTACTS_PATH
${CONTACTS_PATH}personal/"
ALIAS_HOME="/dav/$USER!$CARD_BOOK_KEY/Contacts/"
CODE=$(curl -s -o "$TMPFILE" -w "%{http_code}" -X PROPFIND -u "$USER!$CARD_BOOK_KEY:$PASS" -H "Depth: 1" \
    -A "macOS/15.1 (24B83) AddressBookCore/2706" -H "Content-Type: application/xml" \
    -d "<D:propfind $XMLNS><D:prop><D:displayname/></D:prop></D:propfind>" "$DAV$ALIAS_HOME")
check_code "PROPFIND of the home with the alias of the address book" "$CODE" "207"
check_lines "home of the alias" "$(hrefs)" "$ALIAS_HOME
${ALIAS_HOME}${CARD_BOOK_KEY}/"
CODE=$(dav PROPFIND "$CONTACTS_PATH" -H "Depth: 1" -H "Content-Type: application/xml" \
    -A "iOS/18.4 (22E240) dataaccessd/1.0" -d "<D:propfind $XMLNS><D:prop><D:displayname/></D:prop></D:propfind>")
for DIRECTORY in $DIRECTORIES; do check_not_contains "home of Contacts of iOS" "$(hrefs)" "$DIRECTORY"; done
BIRTHDAY_CARD="${CARD_BOOK}birthday-$RUN.vcf"
CODE=$(put_vcard "$BIRTHDAY_CARD" "BEGIN:VCARD
VERSION:3.0
PRODID:-//Apple Inc.//iOS 18.4//EN
N:Durand;Paul;;;
FN:Paul Durand
BDAY;X-APPLE-OMIT-YEAR=1604:1604-03-15
item1.IMPP;X-SERVICE-TYPE=Skype;type=pref:skype:paul-$RUN
item1.X-ABLabel:_\$!<Other>!\$_
UID:birthday-$RUN
END:VCARD
" -H "If-None-Match: *" -A "iOS/18.4 (22E240) dataaccessd/1.0")
check_code "PUT of a birthday without year by Contacts of iOS" "$CODE" "201"
CODE=$(dav GET "$BIRTHDAY_CARD" -A "iOS/18.4 (22E240) dataaccessd/1.0")
check_contains "birthday without year read by Contacts of iOS" "$(body)" "BDAY;X-APPLE-OMIT-YEAR=1604:1604-03-15"
check_contains "messaging service read by Contacts of iOS" "$(body)" "item1.IMPP;X-SERVICE-TYPE=Skype;"
CODE=$(dav GET "$BIRTHDAY_CARD")
check_contains "birthday without year read by another client" "$(body)" "BDAY:--03-15"
CODE=$(req "$BASE/addressbooks/$CARD_BOOK_KEY/contacts" -H "$H_AUTH")
check_equal "birthday without year read over REST" "$(body | jq -r --arg uid "birthday-$RUN" '[.data.contacts[]? // .data[]? | select(.uid == $uid)][0].birthday // empty')" "--03-15"


step "C10. Address books - deletion"
info "A contact and a group are deleted, then the address book over REST."

CODE=$(dav DELETE "$GROUP")
check_code "DELETE of the group" "$CODE" "204"
CODE=$(dav DELETE "$CARD" -H 'If-Match: "stale"')
check_code "DELETE on an entity tag no longer the one stored" "$CODE" "412"
CODE=$(dav DELETE "$CARD")
check_code "DELETE of the contact" "$CODE" "204"
CODE=$(dav GET "$CARD")
check_code "GET of the contact deleted" "$CODE" "404"
CODE=$(req -X DELETE "$BASE/addressbooks/$CARD_BOOK_KEY" -H "$H_AUTH")
check_code "DELETE of the address book over REST" "$CODE" "200"


# -- K. CALENDARS AND ADDRESS BOOKS CREATED, RENAMED, DELETED BY A CLIENT -------

# Name a client gives to the collection it creates, the last segment of its URL: a UUID, upper-case as Apple Calendar
# writes it, lower-case as DAVx5 does.
new_key() { python3 -c 'import uuid; print(uuid.uuid4())'; }
MKCOL_BOOK="<D:resourcetype><D:collection/><CR:addressbook/></D:resourcetype>"

step "K1. Collections - a calendar created by Apple Calendar"
info "MKCALENDAR creates a calendar under the name of its URL, kept as its key, with the properties of its body, read over DAV and REST: the components it names are accepted without being kept, a calendar holding events and tasks. It holds objects, is renamed by PROPPATCH, then deleted with them. A MKCALENDAR without body names the calendar as its key; an extended MKCOL creates one as well."

K_CAL_KEY=$(new_key | tr 'a-z' 'A-Z')
K_CAL="${HOME_PATH}${K_CAL_KEY}/"
CODE=$(dav MKCALENDAR "$K_CAL" -H "Content-Type: application/xml" -A "macOS/15.1 (24B83) CalendarAgent/1000" --data-binary "<C:mkcalendar $XMLNS><D:set><D:prop><D:displayname>DAV calendar $RUN</D:displayname><IC:calendar-color>#63DA38FF</IC:calendar-color><IC:calendar-order>7</IC:calendar-order><C:supported-calendar-component-set><C:comp name=\"VEVENT\"/></C:supported-calendar-component-set><C:calendar-timezone>$NEW_YORK</C:calendar-timezone></D:prop></D:set></C:mkcalendar>")
check_code "MKCALENDAR of Apple Calendar" "$CODE" "201"
check_equal "Cache-Control" "$(header Cache-Control)" "no-cache"
CODE=$(propfind "$HOME_PATH" 1 D:displayname)
check_contains "listed in the home" "$(hrefs)" "$K_CAL"
CODE=$(propfind "$K_CAL" 0 D:resourcetype D:displayname IC:calendar-color C:calendar-timezone C:supported-calendar-component-set)
check_code "PROPFIND of the calendar created" "$CODE" "207"
check_contains "resourcetype" "$(prop_names "$K_CAL" resourcetype)" "C:calendar"
check_equal "displayname" "$(prop "$K_CAL" displayname)" "DAV calendar $RUN"
check_equal "calendar-color" "$(prop "$K_CAL" calendar-color)" "#63DA38"
check_contains "calendar-timezone" "$(prop "$K_CAL" calendar-timezone)" "TZID:America/New_York"
check_contains "events and tasks, the components named not kept" "$(xpath "//*[local-name()='supported-calendar-component-set']")" 'name="VTODO"'
CODE=$(req "$BASE/calendars/$K_CAL_KEY" -H "$H_AUTH")
check_code "GET /calendars of the calendar created over DAV" "$CODE" "200"
check_equal "name over REST" "$(extract '.data.name')" "DAV calendar $RUN"
check_equal "time zone over REST" "$(extract '.data.timezone')" "America/New_York"
CODE=$(dav MKCALENDAR "$K_CAL" -d "")
check_code "MKCALENDAR of a calendar that exists" "$CODE" "405"
check_contains "Allow" "$(header Allow)" "DELETE"
CODE=$(put "${K_CAL}k-$RUN.ics" "BEGIN:VEVENT
UID:k-$RUN
DTSTAMP:20380401T000000Z
DTSTART:20380401T080000Z
DTEND:20380401T090000Z
SUMMARY:In a calendar of a client
END:VEVENT" -H "If-None-Match: *")
check_code "PUT of an event in the calendar created" "$CODE" "201"
CODE=$(dav PROPPATCH "$K_CAL" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>DAV calendar renamed</D:displayname></D:prop></D:set></D:propertyupdate>")
check_contains "renamed" "$(prop_status "$K_CAL" displayname)" "200"
CODE=$(req "$BASE/calendars/$K_CAL_KEY" -H "$H_AUTH")
check_equal "new name over REST" "$(extract '.data.name')" "DAV calendar renamed"
K_BARE_KEY=$(new_key)
CODE=$(dav MKCALENDAR "${HOME_PATH}${K_BARE_KEY}/" -d "")
check_code "MKCALENDAR without body" "$CODE" "201"
CODE=$(propfind "${HOME_PATH}${K_BARE_KEY}/" 0 D:displayname)
check_equal "named as its key" "$(prop "${HOME_PATH}${K_BARE_KEY}/" displayname)" "$K_BARE_KEY"
K_MKCOL_KEY=$(new_key)
CODE=$(dav MKCOL "${HOME_PATH}${K_MKCOL_KEY}/" -H "Content-Type: application/xml" -d "<D:mkcol $XMLNS><D:set><D:prop><D:resourcetype><D:collection/><C:calendar/></D:resourcetype><D:displayname>By MKCOL $RUN</D:displayname></D:prop></D:set></D:mkcol>")
check_code "extended MKCOL of a calendar" "$CODE" "201"
CODE=$(dav DELETE "$K_CAL" -H 'If-Match: "stale"')
check_code "DELETE of a calendar with If-Match, which has no entity tag" "$CODE" "412"
for path in "$K_CAL" "${HOME_PATH}${K_BARE_KEY}/" "${HOME_PATH}${K_MKCOL_KEY}/"; do
    CODE=$(dav DELETE "$path")
    check_code "DELETE of $path" "$CODE" "204"
done
CODE=$(propfind "$K_CAL" 0 D:displayname)
check_code "PROPFIND of the calendar deleted" "$CODE" "404"
CODE=$(dav GET "${K_CAL}k-$RUN.ics")
check_code "GET of its event" "$CODE" "404"
CODE=$(req "$BASE/calendars/$K_CAL_KEY" -H "$H_AUTH")
check_code "GET /calendars of the calendar deleted over DAV" "$CODE" "404"
CODE=$(propfind "$HOME_PATH" 1 D:displayname)
check_not_contains "no longer in the home" "$(hrefs)" "$K_CAL"


step "K2. Collections - creations refused"
info "A calendar is created in the home of the calendars only, under letters, digits and \"-\" (403, calendar-collection-location-ok), below a parent that exists (409); a property refused leaves it uncreated (207, its status and 424 for the others); MKCOL of another type is refused (403, valid-resourcetype); a body that is not the element of the method is answered 400, one that is not XML 415."

for path in "${HOME_PATH}My%20calendar/" "${HOME_PATH}with_underscore/" "${CAL_PATH}inner/" "${CAL_PATH}new.ics" "${CONTACTS_PATH}$(new_key)/"; do
    CODE=$(dav MKCALENDAR "$path" -d "")
    check_code "MKCALENDAR $path" "$CODE" "403"
    check_contains "condition" "$(body)" "calendar-collection-location-ok"
done
CODE=$(dav MKCALENDAR "${HOME_PATH}no-parent-$RUN/inner/" -d "")
check_code "MKCALENDAR below an unknown parent" "$CODE" "409"
K_REFUSED="${HOME_PATH}$(new_key)/"
CODE=$(dav MKCALENDAR "$K_REFUSED" -H "Content-Type: application/xml" -d "<C:mkcalendar $XMLNS><D:set><D:prop><D:displayname>Never created</D:displayname><IC:calendar-color>red</IC:calendar-color></D:prop></D:set></C:mkcalendar>")
check_code "MKCALENDAR with a value refused" "$CODE" "207"
check_contains "calendar-color refused" "$(prop_status "$K_REFUSED" calendar-color)" "409"
check_contains "displayname, valid" "$(prop_status "$K_REFUSED" displayname)" "424"
CODE=$(propfind "$K_REFUSED" 0 D:displayname)
check_code "nothing created" "$CODE" "404"
CODE=$(dav MKCOL "${HOME_PATH}$(new_key)/" -d "")
check_code "MKCOL of a plain collection" "$CODE" "403"
check_contains "condition" "$(body)" "valid-resourcetype"
CODE=$(dav MKCALENDAR "${HOME_PATH}$(new_key)/" -H "Content-Type: application/xml" -d "<D:mkcol $XMLNS/>")
check_code "MKCALENDAR with the body of MKCOL" "$CODE" "400"
CODE=$(dav MKCALENDAR "${HOME_PATH}$(new_key)/" -H "Content-Type: text/calendar" -d "BEGIN:VCALENDAR")
check_code "MKCALENDAR with a body that is not XML" "$CODE" "415"


step "K3. Collections - an address book created by DAVx5"
info "An extended MKCOL creates an address book under the name of its URL, with its name and its description, read over DAV and REST; it holds contacts, is renamed, then deleted with them. MKCOL without the type of an address book, or with a property refused, creates nothing (403, mkcol-response); a directory is never deleted."

K_BOOK_KEY=$(new_key)
K_BOOK="${CONTACTS_PATH}${K_BOOK_KEY}/"
CODE=$(dav MKCOL "$K_BOOK" -H "Content-Type: application/xml" -A "DAVx5/4.4.5-ose (2024/12/01; dav4jvm; okhttp/4.12.0) Android/14" -d "<D:mkcol $XMLNS_CR><D:set><D:prop>$MKCOL_BOOK<D:displayname>DAV book K $RUN</D:displayname><CR:addressbook-description>Created by a client</CR:addressbook-description></D:prop></D:set></D:mkcol>")
check_code "MKCOL of DAVx5" "$CODE" "201"
CODE=$(propfind "$K_BOOK" 0 D:resourcetype D:displayname)
check_code "PROPFIND of the address book created" "$CODE" "207"
check_contains "resourcetype" "$(prop_names "$K_BOOK" resourcetype)" "CR:addressbook"
check_equal "displayname" "$(prop "$K_BOOK" displayname)" "DAV book K $RUN"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH")
check_equal "name over REST" "$(body | jq -r --arg key "$K_BOOK_KEY" '[.data.addressbooks[]? // .data[]? | select(.key == $key)][0].name // empty')" "DAV book K $RUN"
CODE=$(dav MKCOL "$K_BOOK" -d "")
check_code "MKCOL of an address book that exists" "$CODE" "405"
CODE=$(put_vcard "${K_BOOK}k-$RUN.vcf" "BEGIN:VCARD
VERSION:3.0
N:Client;Created;;;
FN:Created by a client
UID:k-$RUN
END:VCARD
" -H "If-None-Match: *")
check_code "PUT of a contact in the address book created" "$CODE" "201"
CODE=$(dav PROPPATCH "$K_BOOK" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS_CR><D:set><D:prop><D:displayname>DAV book K renamed</D:displayname></D:prop></D:set></D:propertyupdate>")
check_contains "renamed" "$(prop_status "$K_BOOK" displayname)" "200"
CODE=$(dav MKCOL "${CONTACTS_PATH}$(new_key)/" -H "Content-Type: application/xml" -d "<D:mkcol $XMLNS_CR><D:set><D:prop><D:displayname>No type</D:displayname></D:prop></D:set></D:mkcol>")
check_code "MKCOL without the type of an address book" "$CODE" "403"
check_contains "condition" "$(body)" "valid-resourcetype"
K_BOOK_REFUSED="${CONTACTS_PATH}$(new_key)/"
CODE=$(dav MKCOL "$K_BOOK_REFUSED" -H "Content-Type: application/xml" -d "<D:mkcol $XMLNS_CR><D:set><D:prop>$MKCOL_BOOK<D:displayname>Never created</D:displayname><CS:getctag>1</CS:getctag></D:prop></D:set></D:mkcol>")
check_code "MKCOL with a property refused" "$CODE" "403"
check_contains "mkcol-response" "$(body)" "mkcol-response"
check_contains "getctag refused" "$(xpath "string(//*[local-name()='propstat'][*[local-name()='prop']/*[local-name()='getctag']]/*[local-name()='status'])")" "403"
check_contains "displayname, valid" "$(xpath "string(//*[local-name()='propstat'][*[local-name()='prop']/*[local-name()='displayname']]/*[local-name()='status'])")" "424"
CODE=$(propfind "$K_BOOK_REFUSED" 0 D:displayname)
check_code "nothing created" "$CODE" "404"
FIRST_DIRECTORY=$(printf '%s\n' $DIRECTORIES | head -1)
if [ -n "$FIRST_DIRECTORY" ]; then
    CODE=$(dav DELETE "$FIRST_DIRECTORY")
    check_code "DELETE of a directory" "$CODE" "403"
    check_contains "privilege lacking" "$(body)" "unbind"
else
    skip "DELETE of a directory: no directory"
fi
CODE=$(dav DELETE "$K_BOOK")
check_code "DELETE of the address book" "$CODE" "204"
CODE=$(dav GET "${K_BOOK}k-$RUN.vcf")
check_code "GET of its contact" "$CODE" "404"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH")
check_equal "gone over REST" "$(body | jq -r --arg key "$K_BOOK_KEY" '[.data.addressbooks[]? // .data[]? | select(.key == $key)] | length')" "0"


step "K4. Collections - the default ones and the shared ones"
info "The default calendar and address book (personal) are neither deleted nor renamed, over DAV (403; in a PROPPATCH, the name alone refused, the others 424) and over REST (403); their name written back unchanged is accepted. A calendar and an address book shared with the user, even with the right to erase their objects, are deleted by their owner only (403, unbind)."

PERSONAL="${HOME_PATH}personal/"
CODE=$(propfind "$PERSONAL" 0 D:displayname)
PERSONAL_NAME=$(prop "$PERSONAL" displayname)
CODE=$(dav DELETE "$PERSONAL")
check_code "DELETE of the default calendar" "$CODE" "403"
CODE=$(dav PROPPATCH "$PERSONAL" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>Not the default</D:displayname><IC:calendar-color>#112233</IC:calendar-color></D:prop></D:set></D:propertyupdate>")
check_code "PROPPATCH renaming the default calendar" "$CODE" "207"
check_contains "its name refused" "$(prop_status "$PERSONAL" displayname)" "403"
check_contains "the others not written" "$(prop_status "$PERSONAL" calendar-color)" "424"
CODE=$(dav PROPPATCH "$PERSONAL" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS><D:set><D:prop><D:displayname>$PERSONAL_NAME</D:displayname></D:prop></D:set></D:propertyupdate>")
check_contains "its name written back unchanged" "$(prop_status "$PERSONAL" displayname)" "200"
CODE=$(propfind "$PERSONAL" 0 D:displayname)
check_equal "name kept" "$(prop "$PERSONAL" displayname)" "$PERSONAL_NAME"
CODE=$(req "$BASE/calendars" -H "$H_AUTH")
DEFAULT_CAL_KEY=$(body | jq -r '[.data.calendars[] | select(.is_default)][0].key')
CODE=$(req -X DELETE "$BASE/calendars/$DEFAULT_CAL_KEY" -H "$H_AUTH")
check_code "DELETE /calendars of the default calendar" "$CODE" "403"
check_equal "error_code" "$(extract '.error_code')" "S000652"
CODE=$(req -X PATCH "$BASE/calendars/$DEFAULT_CAL_KEY" -H "$H_JSON" -H "$H_AUTH" -d '{"name": "Not the default"}')
check_code "PATCH /calendars renaming the default calendar" "$CODE" "403"
check_equal "error_code" "$(extract '.error_code')" "S000653"
PERSONAL_BOOK="${CONTACTS_PATH}personal/"
CODE=$(dav DELETE "$PERSONAL_BOOK")
check_code "DELETE of the default address book" "$CODE" "403"
CODE=$(dav PROPPATCH "$PERSONAL_BOOK" -H "Content-Type: application/xml" -d "<D:propertyupdate $XMLNS_CR><D:set><D:prop><D:displayname>Not the default</D:displayname></D:prop></D:set></D:propertyupdate>")
check_contains "its name refused" "$(prop_status "$PERSONAL_BOOK" displayname)" "403"
CODE=$(req "$BASE/addressbooks" -H "$H_AUTH")
DEFAULT_BOOK_KEY=$(body | jq -r '[.data.addressbooks[]? // .data[]? | select(.is_default)][0].key')
CODE=$(req -X DELETE "$BASE/addressbooks/$DEFAULT_BOOK_KEY" -H "$H_AUTH")
check_code "DELETE /addressbooks of the default address book" "$CODE" "403"
check_equal "error_code" "$(extract '.error_code')" "S000724"
CODE=$(req -X PATCH "$BASE/addressbooks/$DEFAULT_BOOK_KEY" -H "$H_JSON" -H "$H_AUTH" -d '{"name": "Not the default"}')
check_code "PATCH /addressbooks renaming the default address book" "$CODE" "403"
check_equal "error_code" "$(extract '.error_code')" "S000725"

CODE=$(req -X POST "$BASE/calendars" -H "$H_JSON" -H "$H_OTHER" -d "{\"name\": \"Shared K $RUN\"}")
check_code "POST /calendars of $OTHER" "$CODE" "201"
K_SHARED_CAL_KEY=$(extract '.data.key')
CODE=$(req -X PUT "$BASE/calendars/$K_SHARED_CAL_KEY/share" -H "$H_JSON" -H "$H_OTHER" -d "[{\"c_email\": \"$USER\", \"uid\": \"$USER\", \"user_class\": \"user\", \"subscribe\": true, \"rights\": {\"public\": \"modify\", \"confidential\": \"modify\", \"private\": \"modify\", \"can_create_objects\": true, \"can_erase_objects\": true}}]")
check_code "PUT /calendars/share by $OTHER, subscribing the user" "$CODE" "200"
K_SHARED_CAL="${HOME_PATH}$(sogo5_name "$OTHER")_${K_SHARED_CAL_KEY}/"
CODE=$(dav DELETE "$K_SHARED_CAL")
check_code "DELETE of a calendar shared with the user" "$CODE" "403"
check_contains "privilege lacking" "$(body)" "unbind"
CODE=$(req "$BASE/calendars/$K_SHARED_CAL_KEY" -H "$H_OTHER")
check_code "the calendar kept for $OTHER" "$CODE" "200"
CODE=$(req -X POST "$BASE/addressbooks" -H "$H_JSON" -H "$H_OTHER" -d "{\"name\": \"Shared book K $RUN\"}")
check_code "POST /addressbooks of $OTHER" "$CODE" "201"
K_SHARED_BOOK_KEY=$(extract '.data.key')
CODE=$(req -X PUT "$BASE/addressbooks/$K_SHARED_BOOK_KEY/share" -H "$H_JSON" -H "$H_OTHER" -d "[{\"c_email\": \"$USER\", \"uid\": \"$USER\", \"user_class\": \"user\", \"subscribe\": true, \"rights\": {\"can_view\": true, \"can_create_objects\": true, \"can_edit_objects\": true, \"can_erase_objects\": true}}]")
check_code "PUT /addressbooks/share by $OTHER, subscribing the user" "$CODE" "200"
CODE=$(dav DELETE "${CONTACTS_PATH}$(sogo5_name "$OTHER")_${K_SHARED_BOOK_KEY}/")
check_code "DELETE of an address book shared with the user" "$CODE" "403"
check_contains "privilege lacking" "$(body)" "unbind"
CODE=$(req -X DELETE "$BASE/calendars/$K_SHARED_CAL_KEY" -H "$H_OTHER")
check_code "DELETE of the calendar by $OTHER" "$CODE" "200"
CODE=$(req -X DELETE "$BASE/addressbooks/$K_SHARED_BOOK_KEY" -H "$H_OTHER")
check_code "DELETE of the address book by $OTHER" "$CODE" "200"


step "62. Delete - test calendar"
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
