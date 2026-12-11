#!/usr/bin/env python3
"""Headless Thunderbird driven from the standard input, for test_dav_calendar.sh.

One command per line, answered by "OK <n>" followed by n lines, or by "ERROR <message>":

    open <url>                  subscribe to a calendar and wait for its first sync
    sync <url>                  sync a calendar again
    events <url> <from> <to>    "title|start|end" of its events, occurrences included, between two days (YYYYMMDD)
    tasks <url>                 "title|start|due|status|percent" of its tasks
    details <url> <title>       "name=value" lines of the first item with this title
    create <url> <uid> <start> <end> <title>    create an event, dates in UTC (YYYYMMDDTHHMMSSZ)
    create_series <url> <uid> <start> <end> <rule> <title>    create a series of a RRULE value (FREQ=...), dates
                                                in UTC, or at the local time of a zone: Europe/Paris:20380215T100000
    modify <url> <uid> <start> <end> <title>    change the dates and the title of an event
    delete <url> <uid>                          delete an event
    answer <url> <uid> <mail> <status>          answer an invitation as the attendee of this address
    answer_occurrence <url> <uid> <rid> <mail> <status>    answer one occurrence of an invitation, RECURRENCE-ID in UTC
    move_occurrence <url> <uid> <rid> <start> <end>    move one occurrence of a series, RECURRENCE-ID in UTC
    retitle_occurrence <url> <uid> <rid> <title>       change the title of one occurrence of a series
    add_alarm <url> <uid> <offset>              add an alarm before the start of an event, offset in iCalendar (-PT10M)
    acknowledge_alarm <url> <uid>               dismiss the alarms of an event, as the alarm window does
    transparency <url> <uid> <transp>           show the time of an event as busy or free: TRANSP OPAQUE or TRANSPARENT
    delete_occurrence <url> <uid> <rid>                delete one occurrence of a series
    attachments <url> <uid>                     "url|MANAGED-ID" of the attachments of an event, of a series its own
    remove_attachments <url> <uid>              remove the attachments of an event, as its dialog
    remove_occurrence_attachments <url> <uid> <rid>    remove the attachments of one occurrence of a series
    freebusy <url> <mail> <from> <to>           "TYPE|start|end" of the busy time of an address between two days
                                                (YYYYMMDD), asked by the free/busy service as the attendee grid
    requests                    "METHOD status" of the requests sent since the last call

The writes answer the "METHOD status" of the PUT and DELETE they sent.

The account is read from DAV_USER and DAV_PASSWORD. Exit code 3 when Thunderbird is not found (set THUNDERBIRD to
its binary if it is not in a usual place). Thunderbird runs on a temporary profile, removed at the end.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

BINARIES = ("/Applications/Thunderbird.app/Contents/MacOS/thunderbird", "/usr/bin/thunderbird", "/snap/bin/thunderbird")
SCRIPT_TIMEOUT = 60
# Thunderbird starts in a few seconds, or rarely never does: it is then started again, on a new profile.
START_TIMEOUT = 20
START_ATTEMPTS = 3

PREFS = {
    "calendar.timezone.useSystemTimezone": False,
    "app.update.auto": False,
    "app.update.disabledForTesting": True,
    "app.donation.eoy.version.viewed": 999,
    "datareporting.healthreport.uploadEnabled": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "datareporting.policy.dataSubmissionPolicyBypassNotification": True,
    "extensions.getAddons.cache.enabled": False,
    "extensions.update.enabled": False,
    "mail.provider.suppress_dialog_on_startup": True,
    "mail.rights.version": 1,
    "mail.shell.checkDefaultClient": False,
    "mail.spotlight.firstRunDone": True,
    "mail.winsearch.firstRunDone": True,
    "mailnews.start_page.enabled": False,
    "network.captive-portal-service.enabled": False,
    "network.connectivity-service.enabled": False,
    # Nothing but the DAV server is reachable
    "network.proxy.type": 1,
    "network.proxy.http": "127.0.0.1",
    "network.proxy.http_port": 9,
    "network.proxy.ssl": "127.0.0.1",
    "network.proxy.ssl_port": 9,
    "toolkit.telemetry.enabled": False,
}

# Run in the main process of Thunderbird. The functions are kept in the sandbox from one command to the next.
LIBRARY = r"""
if (!globalThis.dav) {
  const { cal } = ChromeUtils.importESModule("resource:///modules/calendar/calUtils.sys.mjs");
  const { CalEvent } = ChromeUtils.importESModule("resource:///modules/CalEvent.sys.mjs");
  const { CalRecurrenceInfo } = ChromeUtils.importESModule("resource:///modules/CalRecurrenceInfo.sys.mjs");
  const { CalAlarm } = ChromeUtils.importESModule("resource:///modules/CalAlarm.sys.mjs");
  const dav = { requests: [], lastRequest: 0, prefix: null, calendars: {} };
  Services.obs.addObserver({ observe(subject) {
    const channel = subject.QueryInterface(Ci.nsIHttpChannel);
    if (channel.URI.prePath == dav.prefix) {
      dav.lastRequest = Date.now();
      dav.requests.push(channel.requestMethod + " " + channel.responseStatus);
    }
  } }, "http-on-examine-response");

  // Wait for the end of a sync or a write: requests were answered, then none for a while.
  dav.wait = (start) => new Promise((resolve, reject) => {
    const began = Date.now();
    let failed = false;
    let failure = null;
    Promise.resolve().then(start).catch((error) => { failed = true; failure = error; });
    const timer = window.setInterval(() => {
      const now = Date.now();
      if (failed) { window.clearInterval(timer); reject(failure); }
      else if (dav.lastRequest >= began && now - dav.lastRequest > 1500) { window.clearInterval(timer); resolve([]); }
      else if (now - began > 45000) { window.clearInterval(timer); reject("no answer from the server"); }
    }, 100);
  });

  // Run a change of a calendar and return the PUT and DELETE it sent.
  dav.write = async (change) => {
    const first = dav.requests.length;
    await dav.wait(change);
    return dav.requests.splice(first).filter((request) => /^(PUT|DELETE) /.test(request));
  };

  dav.item = async (url, uid) => {
    const item = await dav.calendars[url].getItem(uid);
    if (!item) { throw "no item " + uid; }
    return item;
  };

  dav.create = (url, uid, start, end, title) => {
    const event = new CalEvent();
    event.id = uid;
    event.title = title;
    event.startDate = cal.createDateTime(start);
    event.endDate = cal.createDateTime(end);
    return dav.write(() => dav.calendars[url].addItem(event));
  };

  // A date in UTC with its final Z, else at the local time of the zone it follows: Europe/Paris:20380215T100000
  dav.local = (text) => {
    const [zone, time] = text.includes(":") ? text.split(":") : [null, text];
    const date = cal.createDateTime(time);
    if (zone) { date.timezone = cal.timezoneService.getTimezone(zone); }
    return date;
  };

  dav.createSeries = (url, uid, start, end, rule, title) => {
    const event = new CalEvent();
    event.id = uid;
    event.title = title;
    event.startDate = dav.local(start);
    event.endDate = dav.local(end);
    event.recurrenceInfo = new CalRecurrenceInfo(event);
    event.recurrenceInfo.appendRecurrenceItem(cal.createRecurrenceRule("RRULE:" + rule));
    return dav.write(() => dav.calendars[url].addItem(event));
  };

  dav.modify = async (url, uid, start, end, title) => {
    const item = await dav.item(url, uid);
    const changed = item.clone();
    changed.title = title;
    changed.startDate = cal.createDateTime(start);
    changed.endDate = cal.createDateTime(end);
    return dav.write(() => dav.calendars[url].modifyItem(changed, item));
  };

  dav.remove = async (url, uid) => {
    const item = await dav.item(url, uid);
    return dav.write(() => dav.calendars[url].deleteItem(item));
  };

  dav.occurrence = async (url, uid, rid) => {
    const item = await dav.item(url, uid);
    const occurrence = item.recurrenceInfo && item.recurrenceInfo.getOccurrenceFor(cal.createDateTime(rid));
    if (!occurrence) { throw "no occurrence " + rid; }
    return occurrence;
  };

  dav.moveOccurrence = async (url, uid, rid, start, end) => {
    const occurrence = await dav.occurrence(url, uid, rid);
    const changed = occurrence.clone();
    changed.startDate = cal.createDateTime(start);
    changed.endDate = cal.createDateTime(end);
    return dav.write(() => dav.calendars[url].modifyItem(changed, occurrence));
  };

  dav.retitleOccurrence = async (url, uid, rid, title) => {
    const occurrence = await dav.occurrence(url, uid, rid);
    const changed = occurrence.clone();
    changed.title = title;
    return dav.write(() => dav.calendars[url].modifyItem(changed, occurrence));
  };

  dav.addAlarm = async (url, uid, offset) => {
    const item = await dav.item(url, uid);
    const changed = item.clone();
    const alarm = new CalAlarm();
    alarm.action = "DISPLAY";
    alarm.related = Ci.calIAlarm.ALARM_RELATED_START;
    alarm.offset = cal.createDuration(offset);
    changed.addAlarm(alarm);
    return dav.write(() => dav.calendars[url].modifyItem(changed, item));
  };

  dav.acknowledgeAlarm = async (url, uid) => {
    const item = await dav.item(url, uid);
    const changed = item.clone();
    changed.alarmLastAck = cal.dtz.now();
    return dav.write(() => dav.calendars[url].modifyItem(changed, item));
  };

  // As "Show Time As" of the event dialog
  dav.setTransparency = async (url, uid, transp) => {
    const item = await dav.item(url, uid);
    const changed = item.clone();
    changed.setProperty("TRANSP", transp);
    return dav.write(() => dav.calendars[url].modifyItem(changed, item));
  };

  // As the dialog of Thunderbird deleting "this occurrence": the series without it
  dav.removeOccurrence = async (url, uid, rid) => {
    const occurrence = await dav.occurrence(url, uid, rid);
    const series = occurrence.parentItem.clone();
    series.recurrenceInfo.removeOccurrenceAt(occurrence.recurrenceId);
    return dav.write(() => dav.calendars[url].modifyItem(series, occurrence.parentItem));
  };

  dav.attachments = async (url, uid) => {
    const item = await dav.item(url, uid);
    return item.getAttachments().map((a) => [a.uri ? a.uri.spec : "", a.getParameter("MANAGED-ID") || ""].join("|"));
  };

  // As the attachments of the event dialog: the event written without them
  dav.removeAttachments = async (url, uid) => {
    const item = await dav.item(url, uid);
    const changed = item.clone();
    changed.removeAllAttachments();
    return dav.write(() => dav.calendars[url].modifyItem(changed, item));
  };

  // The same in "this occurrence": the occurrence becomes a component of its own, without them
  dav.removeOccurrenceAttachments = async (url, uid, rid) => {
    const occurrence = await dav.occurrence(url, uid, rid);
    const changed = occurrence.clone();
    changed.removeAllAttachments();
    return dav.write(() => dav.calendars[url].modifyItem(changed, occurrence));
  };

  // As the invitation bar of Thunderbird: the status of the attendee, and the attendee who answered.
  dav.answered = (item, mail, status) => {
    const changed = item.clone();
    const attendee = changed.getAttendees().find((a) => a.id.toLowerCase() == "mailto:" + mail.toLowerCase());
    if (!attendee) { throw "no attendee " + mail; }
    const answer = attendee.clone();
    answer.participationStatus = status;
    changed.removeAttendee(attendee);
    changed.addAttendee(answer);
    changed.setProperty("X-MOZ-INVITED-ATTENDEE", answer.id);
    return changed;
  };

  dav.answer = async (url, uid, mail, status) => {
    const item = await dav.item(url, uid);
    return dav.write(() => dav.calendars[url].modifyItem(dav.answered(item, mail, status), item));
  };

  // "This occurrence" of the invitation bar: the occurrence becomes a component of its own
  dav.answerOccurrence = async (url, uid, rid, mail, status) => {
    const occurrence = await dav.occurrence(url, uid, rid);
    return dav.write(() => dav.calendars[url].modifyItem(dav.answered(occurrence, mail, status), occurrence));
  };

  dav.open = async (url, user, password) => {
    const uri = Services.io.newURI(url);
    dav.prefix = uri.prePath;
    Services.prefs.setCharPref("network.proxy.no_proxies_on", uri.host);
    const LoginInfo = Components.Constructor("@mozilla.org/login-manager/loginInfo;1", Ci.nsILoginInfo, "init");
    if (!(await Services.logins.searchLoginsAsync({ origin: uri.prePath, httpRealm: "SOGo" })).length) {
      await Services.logins.addLoginAsync(new LoginInfo(uri.prePath, null, "SOGo", user, password, "", ""));
    }
    // Right after its start, the calendar manager of Thunderbird may not be ready yet: registered again a little later
    let calendar = null;
    for (let attempt = 1; ; attempt++) {
      calendar = cal.manager.createCalendar("caldav", uri);
      calendar.name = url;
      calendar.setProperty("username", user);
      calendar.setProperty("cache.enabled", true);
      try {
        await dav.wait(() => cal.manager.registerCalendar(calendar));
        break;
      } catch (error) {
        if (cal.manager.getCalendarById(calendar.id)) { cal.manager.unregisterCalendar(calendar); }
        if (attempt == 3) { throw error; }
        await new Promise((resolve) => window.setTimeout(resolve, 2000));
      }
    }
    dav.calendars[url] = cal.manager.getCalendarById(calendar.id);
    if (dav.calendars[url].getProperty("disabled")
        || !Components.isSuccessCode(dav.calendars[url].getProperty("currentStatus"))) {
      throw "the calendar could not be read";
    }
    return ["read_only=" + dav.calendars[url].readOnly];
  };

  dav.sync = (url) => dav.wait(() => dav.calendars[url].refresh());

  dav.items = (url, filter, from, to) => dav.calendars[url].getItemsAsArray(filter, 0, from, to);
  dav.day = (text) => cal.createDateTime(text + "T000000Z");
  dav.date = (date) => !date ? "" : date.isDate ? date.icalString : date.getInTimezone(cal.dtz.UTC).icalString;
  dav.text = (text) => (text || "").replace(/\r?\n/g, "\\n");

  dav.events = async (url, from, to) => {
    const filter = Ci.calICalendar.ITEM_FILTER_TYPE_EVENT | Ci.calICalendar.ITEM_FILTER_CLASS_OCCURRENCES;
    const events = await dav.items(url, filter, dav.day(from), dav.day(to));
    return events.map((e) => [dav.text(e.title), dav.date(e.startDate), dav.date(e.endDate)].join("|"));
  };

  dav.freebusy = (url, mail, from, to) => {
    if (!dav.calendars[url]) { throw "calendar not open " + url; }
    const names = {};
    for (const name of ["FREE", "BUSY", "BUSY_UNAVAILABLE", "BUSY_TENTATIVE", "UNKNOWN"]) {
      names[Ci.calIFreeBusyInterval[name]] = name;
    }
    return new Promise((resolve) => {
      cal.freeBusyService.getFreeBusyIntervals("mailto:" + mail, dav.day(from), dav.day(to),
        Ci.calIFreeBusyInterval.BUSY_ALL, {
          QueryInterface: ChromeUtils.generateQI(["calIGenericOperationListener"]),
          onResult(operation, result) {
            if (operation && operation.isPending) { return; }
            resolve((result || []).map((i) => [names[i.freeBusyType], dav.date(i.interval.start),
              dav.date(i.interval.end)].join("|")));
          },
        });
    });
  };

  dav.tasks = async (url) => {
    const filter = Ci.calICalendar.ITEM_FILTER_TYPE_TODO | Ci.calICalendar.ITEM_FILTER_COMPLETED_ALL;
    const tasks = await dav.items(url, filter, null, null);
    return tasks.map((t) => [dav.text(t.title), dav.date(t.entryDate), dav.date(t.dueDate), t.status || "",
      t.percentComplete].join("|"));
  };

  dav.details = async (url, title) => {
    const items = await dav.items(url, Ci.calICalendar.ITEM_FILTER_ALL_ITEMS, null, null);
    const item = items.find((i) => i.title == title);
    if (!item) { throw "no item " + title; }
    return [
      "title=" + dav.text(item.title),
      "description=" + dav.text(item.descriptionText),
      "location=" + dav.text(item.getProperty("LOCATION")),
      "url=" + (item.getProperty("URL") || ""),
      "class=" + (item.privacy || ""),
      "status=" + (item.status || ""),
      "transp=" + (item.getProperty("TRANSP") || ""),
      "priority=" + (item.priority || ""),
      "categories=" + item.getCategories().sort().join(","),
      "alarms=" + item.getAlarms().map((a) => a.action + " " + (a.offset ? a.offset.icalString : "")).sort().join(","),
      "organizer=" + (item.organizer ? item.organizer.id : ""),
      "attendees=" + item.getAttendees().map((a) => a.id + " " + a.participationStatus).sort().join(","),
    ];
  };

  dav.takeRequests = async () => dav.requests.splice(0);
  globalThis.dav = dav;
}
const [name, args, resolve] = arguments;
Promise.resolve().then(() => globalThis.dav[name](...args)).then(
  (lines) => resolve({ lines }), (error) => resolve({ error: String(error && error.message || error) }));
"""


class Thunderbird:
    """A headless Thunderbird, driven with the Marionette protocol."""

    def __init__(self, binary: str, timezone: str) -> None:
        self.binary = binary
        self.timezone = timezone
        self.profile: str = ""
        self.process: subprocess.Popen[bytes] | None = None
        self.socket: socket.socket | None = None
        self.port: int = 0
        self.buffer: bytes = b""
        self.command_id: int = 0

    def start(self) -> None:
        """Start Thunderbird and open a session."""
        for attempt in range(1, START_ATTEMPTS + 1):
            try:
                self._start()
                return
            except (OSError, RuntimeError):
                self._stop()
                if attempt == START_ATTEMPTS:
                    raise

    def _start(self) -> None:
        """Start Thunderbird once."""
        self.profile = tempfile.mkdtemp(prefix="thunderbird-dav-")
        self.buffer = b""
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        prefs = {**PREFS, "marionette.port": self.port, "calendar.timezone.local": self.timezone}
        with open(os.path.join(self.profile, "user.js"), "w", encoding="utf-8") as file:
            file.writelines(f"user_pref({json.dumps(name)}, {json.dumps(value)});\n" for name, value in prefs.items())
        self.process = subprocess.Popen(
            [
                self.binary,
                "--headless",
                "--no-remote",
                "--profile",
                self.profile,
                "--marionette",
                "--remote-allow-system-access",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "MOZ_CRASHREPORTER_DISABLE": "1"},
        )
        self.socket = self._connect()
        self._receive()
        self._command("WebDriver:NewSession")
        self._command("WebDriver:SetTimeouts", script=SCRIPT_TIMEOUT * 1000)
        self._command("Marionette:SetContext", value="chrome")
        self.socket.settimeout(SCRIPT_TIMEOUT + 10)

    def _connect(self) -> socket.socket:
        """Wait for Thunderbird to listen."""
        for _ in range(START_TIMEOUT * 2):
            try:
                return socket.create_connection(("127.0.0.1", self.port), timeout=START_TIMEOUT)
            except OSError:
                if self.process is not None and self.process.poll() is not None:
                    break
                time.sleep(0.5)
        raise RuntimeError("Thunderbird did not start")

    def _receive(self) -> list:
        """Read a message, "<length>:<json>"."""
        while b":" not in self.buffer:
            self.buffer += self._read()
        length, self.buffer = self.buffer.split(b":", 1)
        while len(self.buffer) < int(length):
            self.buffer += self._read()
        message, self.buffer = self.buffer[: int(length)], self.buffer[int(length) :]
        return json.loads(message)

    def _read(self) -> bytes:
        data = self.socket.recv(65536) if self.socket is not None else b""
        if not data:
            raise RuntimeError("Thunderbird closed the connection")
        return data

    def _command(self, name: str, **params: object) -> dict:
        """Send a command and return its result."""
        if self.socket is None:
            raise RuntimeError("Thunderbird is not started")
        self.command_id += 1
        message = json.dumps([0, self.command_id, name, params]).encode()
        self.socket.sendall(str(len(message)).encode() + b":" + message)
        _, _, error, result = self._receive()
        if error:
            raise RuntimeError(f"{name}: {error.get('message')}")
        return result

    def call(self, name: str, *args: str) -> list[str]:
        """Call a function of the library and return its lines."""
        result = self._command(
            "WebDriver:ExecuteAsyncScript", script=LIBRARY, args=[name, list(args)], newSandbox=False, sandbox="system"
        )["value"]
        if not result or "error" in result:
            raise RuntimeError(result["error"] if result else f"no answer to {name}, the password may be refused")
        return result["lines"]

    def close(self) -> None:
        """Stop Thunderbird and remove its profile, which keeps the password: no other signal stops it."""
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        self._stop()

    def _stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            try:
                self._command("Marionette:Quit", flags=["eForceQuit"])
                self.process.wait(10)
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired):
                self.process.kill()
                self.process.wait()
        if self.socket is not None:
            self.socket.close()
            self.socket = None
        # The child processes of Thunderbird may still write in the profile for a while
        for _ in range(40):
            shutil.rmtree(self.profile, ignore_errors=True)
            if not os.path.exists(self.profile):
                break
            time.sleep(0.25)


def run(thunderbird: Thunderbird, line: str) -> list[str]:
    """Run a command line."""
    command, _, rest = line.strip().partition(" ")
    if command == "open":
        return thunderbird.call("open", rest, os.environ["DAV_USER"], os.environ["DAV_PASSWORD"])
    if command in ("sync", "tasks"):
        return thunderbird.call(command, rest)
    if command == "events":
        return thunderbird.call("events", *rest.split(" "))
    if command == "details":
        return thunderbird.call("details", *rest.split(" ", 1))
    if command in ("create", "modify"):
        return thunderbird.call(command, *rest.split(" ", 4))
    if command == "create_series":
        return thunderbird.call("createSeries", *rest.split(" ", 5))
    if command == "delete":
        return thunderbird.call("remove", *rest.split(" "))
    if command == "answer":
        return thunderbird.call("answer", *rest.split(" "))
    if command == "answer_occurrence":
        return thunderbird.call("answerOccurrence", *rest.split(" "))
    if command == "move_occurrence":
        return thunderbird.call("moveOccurrence", *rest.split(" "))
    if command == "retitle_occurrence":
        return thunderbird.call("retitleOccurrence", *rest.split(" ", 3))
    if command == "add_alarm":
        return thunderbird.call("addAlarm", *rest.split(" "))
    if command == "acknowledge_alarm":
        return thunderbird.call("acknowledgeAlarm", *rest.split(" "))
    if command == "transparency":
        return thunderbird.call("setTransparency", *rest.split(" "))
    if command == "delete_occurrence":
        return thunderbird.call("removeOccurrence", *rest.split(" "))
    if command in ("attachments", "remove_attachments"):
        return thunderbird.call("attachments" if command == "attachments" else "removeAttachments", *rest.split(" "))
    if command == "remove_occurrence_attachments":
        return thunderbird.call("removeOccurrenceAttachments", *rest.split(" "))
    if command == "freebusy":
        return thunderbird.call("freebusy", *rest.split(" "))
    if command == "requests":
        return thunderbird.call("takeRequests")
    raise RuntimeError(f"unknown command {command}")


def main() -> int:
    """Start Thunderbird in the time zone given as argument and run the commands of the standard input."""
    binary = os.environ.get("THUNDERBIRD") or shutil.which("thunderbird")
    binary = binary or next((path for path in BINARIES if os.access(path, os.X_OK)), None)
    if binary is None:
        return 3
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(1))
    thunderbird = Thunderbird(binary=binary, timezone=sys.argv[1] if len(sys.argv) > 1 else "UTC")
    try:
        thunderbird.start()
        print("OK 0", flush=True)
        for line in sys.stdin:
            try:
                lines = run(thunderbird, line)
                print("\n".join([f"OK {len(lines)}", *lines]), flush=True)
            except (RuntimeError, KeyError, TypeError) as error:
                print("ERROR " + str(error).replace("\n", " "), flush=True)
    except (OSError, RuntimeError) as error:
        print("ERROR " + str(error).replace("\n", " "), flush=True)
        return 1
    finally:
        thunderbird.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
