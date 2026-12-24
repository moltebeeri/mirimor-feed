#!/usr/bin/env python3
"""Erzeugt aus https://www.mirimor.ch/kalender/ einen iCal-Feed.
Aufruf: python3 mirimor_feed.py [ausgabe.ics] [lokale.html]
Braucht nur Python 3.9+, keine Zusatzpakete."""
import hashlib, os, re, sys, urllib.request
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser

URL = "https://www.mirimor.ch/kalender/"
MIN_TERMINE = 10  # weniger = Seitenaufbau hat sich wohl geändert -> Abbruch
MONATE = {m: i + 1 for i, m in enumerate(
    "januar februar märz april mai juni juli august september oktober november dezember".split())}
MONATE["abril"] = 4  # Tippfehler auf der Seite

KOPF = re.compile(r"^([A-Za-zä]+)\s+(20\d\d)$")
DATUM = re.compile(r"^\d[\d.,\s–-]*\.\s*\d{1,2}\.?$")
STATUS = re.compile(r"\s*\b(Geplant|Abgesagt)\b\s*!?\s*", re.I)
KONTAKT = re.compile(r"\[email|@|\b0\d\d[\s/]*\d{3}\s*\d\d\s*\d\d")
HINWEIS = re.compile(r"^(mit |kein |dies ist|achtung|neues ok|orga |anmeldung|burgbelebung)", re.I)
DATEI = re.compile(r"\.pdf$|^adobe acrobat|^[\d.]+ [KM]B$|^download$", re.I)


class Zeilen(HTMLParser):
    """Zerlegt die Seite in Zeilen: (Text, fetter Text, Links)."""
    def __init__(self):
        super().__init__()
        self.zeilen, self.fett, self.stumm = [], 0, 0
        self.neu()

    def neu(self):
        self.text, self.bold, self.links = "", "", []

    def ende(self):
        s = lambda t: re.sub(r"[\s\u200b]+", " ", t).strip()
        if s(self.text):
            self.zeilen.append((s(self.text), s(self.bold), self.links))
        self.neu()

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"): self.stumm += 1
        elif tag in ("strong", "b"): self.fett += 1
        elif tag in ("p", "br", "div", "hr", "li", "h1", "h2", "h3"): self.ende()
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith("http"): self.links.append(href)

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"): self.stumm = max(0, self.stumm - 1)
        elif tag in ("strong", "b"): self.fett = max(0, self.fett - 1)
        elif tag in ("p", "div", "li", "h1", "h2", "h3"): self.ende()

    def handle_data(self, d):
        if not self.stumm:
            self.text += d
            if self.fett: self.bold += d


def tage(text, jahr):
    """'19-21.02' -> ein Zeitraum, '06, 07.02' -> Einzeltage, '30.04-02.05' -> Zeitraum."""
    monat, out = None, []
    for teil in reversed(re.split(r"\s*,\s*", text.replace("–", "-"))):
        paare = []
        for p in reversed(teil.split("-")):
            z = [int(x) for x in re.findall(r"\d+", p)]
            if len(z) > 1: monat = z[1]
            paare.insert(0, (z[0], monat))
        a, b = paare[0], paare[-1]
        start = date(jahr, a[1], a[0])
        out.insert(0, (start, date(jahr + (b[1] < a[1]), b[1], b[0])))
    return out


def lies(html):
    p = Zeilen(); p.feed(html); p.ende()
    jahr = monat = akt = None
    termine = []
    for text, bold, links in p.zeilen:
        k = KOPF.match(text)
        if k and k[1].lower() in MONATE:
            jahr, monat, akt = int(k[2]), MONATE[k[1].lower()], None
        elif jahr and re.fullmatch(r"(\d ){3}\d", text):
            akt = None
        elif jahr and DATUM.match(text):
            try:
                t = tage(text, jahr)
            except (ValueError, IndexError, TypeError):
                print(f"WARNUNG: Datum nicht lesbar: {text!r} ({monat}.{jahr})", file=sys.stderr)
                akt = None
                continue
            if monat not in (t[0][0].month, t[-1][1].month):
                print(f"WARNUNG: {text!r} steht unter Monat {monat}.{jahr}", file=sys.stderr)
            akt = {"tage": t, "titel": [], "rest": [], "links": [], "status": "", "sonst": False}
            termine.append(akt)
        elif akt:
            akt["links"] += [l for l in links if l not in akt["links"]]
            text = re.sub(r"\s*\(Anmeldung\)", "", text)
            s = STATUS.search(text)
            if s:
                akt["status"] = s[1].lower()
                text, bold = STATUS.sub(" ", text).strip(), STATUS.sub(" ", bold).strip()
            if text.lower() == "sonstiges":
                akt["sonst"] = True
            elif not text or KONTAKT.search(text) or DATEI.search(text):
                pass
            elif re.match(r"^((https?://|www\.)\S+\s*)+$", text) or (links and re.fullmatch(r"[\w.-]+\.\w{2,}\S*", text)):
                pass  # reine Linkzeile
            elif bold and len(bold) > len(text) / 2 and not akt["rest"]:
                akt["titel"].append(text)
            else:
                akt["rest"].append(text)
    return [t for t in termine if t["titel"] or t["rest"]]


def esc(s):
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def falte(zeile):
    out, akt = [], ""
    for c in zeile:
        if len((akt + c).encode()) > 73:
            out.append(akt); akt = " "
        akt += c
    return "\r\n".join(out + [akt])


def kurzort(ort, titel):
    """Ortschaft für den Betreff: 'Kriegliweg 40, 3074 Muri b.Bern / Parkplatz' -> 'Muri b.Bern'.
    Leer, wenn sie schon im Titel steht."""
    plz = re.search(r"\b\d{4}\s+([^\d,/]+)", ort)
    kurz = plz[1] if plz else ort.split(" / ")[0].split(",")[-1]
    kurz = re.sub(r"^in ", "", kurz.strip(" ."))
    norm = lambda t: re.sub(r"[\W_]+", " ", re.sub(r"\bsaint\b", "st", t.lower())).strip()
    drin = lambda t: f" {norm(t)} " in f" {norm(titel)} "
    name = re.sub(r"\s+([A-Z]{2}|D)$", "", kurz)  # ohne Kanton
    if not name or drin(name) or drin(norm(name).split()[-1]):
        return ""
    woerter = kurz.split()  # 'Park Seleger Moor Rifferswil' -> 'Rifferswil'
    while len(woerter) > 1 and drin(woerter[0]):
        woerter.pop(0)
    return " ".join(woerter) if woerter[0][0].isupper() else kurz


def vevents(termine, stempel):
    out = {}
    for t in termine:
        if not t["titel"]: t["titel"] = [t["rest"].pop(0)]
        titel = t["titel"][0]
        extra = t["titel"][1:]
        ort = next((r for r in t["rest"] if not HINWEIS.match(r)), "")
        notiz = extra + [r for r in t["rest"] if r != ort and not r.lower().startswith("anmeldung")]
        notiz = [n for n in notiz if n not in ("", ort)]
        summary = {"abgesagt": "ABGESAGT: "}.get(t["status"], "") + titel
        kurz = kurzort(ort, titel)
        if kurz: summary += " – " + kurz
        if t["status"] == "geplant": summary += " (geplant)"
        desc = "\n".join(notiz + t["links"] + ["", "Quelle: " + URL]).strip()
        for a, b in t["tage"]:
            uid = hashlib.sha1(f"{a}|{titel.lower()}".encode()).hexdigest()[:20] + "@mirimor-feed"
            z = ["BEGIN:VEVENT", "UID:" + uid, "DTSTAMP:" + stempel,
                 f"DTSTART;VALUE=DATE:{a:%Y%m%d}", f"DTEND;VALUE=DATE:{b + timedelta(1):%Y%m%d}",
                 "SUMMARY:" + esc(summary)]
            if ort: z.append("LOCATION:" + esc(ort))
            z.append("DESCRIPTION:" + esc(desc))
            if t["links"]: z.append("URL:" + t["links"][0])
            z.append("CATEGORIES:" + ("Sonstiges" if t["sonst"] else "Mittelalter"))
            z.append("STATUS:" + {"geplant": "TENTATIVE", "abgesagt": "CANCELLED"}.get(t["status"], "CONFIRMED"))
            z += ["TRANSP:TRANSPARENT", "END:VEVENT"]
            out[uid] = "\r\n".join(map(falte, z))
    return out


def vergangene(pfad, heute):
    """Vergangene Termine aus dem bisherigen Feed behalten (die Seite löscht sie)."""
    if not os.path.exists(pfad): return {}
    alt = open(pfad, encoding="utf-8", newline="").read()
    out = {}
    for ev in re.findall(r"BEGIN:VEVENT.*?END:VEVENT", alt, re.S):
        if re.search(r"DTEND;VALUE=DATE:(\d{8})", ev)[1] <= f"{heute:%Y%m%d}":
            out[re.search(r"UID:(\S+)", ev)[1]] = ev
    return out


def main():
    ziel = sys.argv[1] if len(sys.argv) > 1 else "mirimor.ics"
    if len(sys.argv) > 2:
        html = open(sys.argv[2], encoding="utf-8").read()
    else:
        req = urllib.request.Request(URL, headers={"User-Agent": "mirimor-feed/1.0"})
        html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8")
    jetzt = datetime.now(timezone.utc)
    termine = lies(html)
    if len(termine) < MIN_TERMINE:
        sys.exit(f"Nur {len(termine)} Termine gefunden, Feed bleibt unverändert.")
    ev = {**vergangene(ziel, jetzt.date()), **vevents(termine, f"{jetzt:%Y%m%dT000000Z}")}
    kopf = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//mirimor-feed//DE", "CALSCALE:GREGORIAN",
            "METHOD:PUBLISH", "X-WR-CALNAME:Mittelalter Schweiz (mirimor.ch)",
            "REFRESH-INTERVAL;VALUE=DURATION:P1D", "X-PUBLISHED-TTL:P1D"]
    with open(ziel, "w", encoding="utf-8", newline="") as f:
        f.write("\r\n".join(kopf + list(ev.values()) + ["END:VCALENDAR", ""]))
    print(f"{len(termine)} Einträge, {len(ev)} Kalendertermine -> {ziel}")


if __name__ == "__main__":
    main()
