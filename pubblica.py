"""Annuncia su Telegram i nuovi articoli di mondoleonessa.com.

Per ogni articolo nuovo:
  1. pubblica il post, con la foto dell'articolo, nel canale Telegram;
  2. manda a te, in privato, lo stesso testo da inoltrare al canale WhatsApp.

Usa solo la libreria standard di Python.

Comandi:
  python pubblica.py            controlla la sitemap e annuncia le novità
  python pubblica.py chat-id    il bot risponde con il chat id a chi gli ha scritto
  python pubblica.py prova      invia l'ultimo articolo solo a te, in privato
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from html.parser import HTMLParser
from pathlib import Path

SITEMAP = os.environ.get("SITEMAP_URL", "https://mondoleonessa.com/sitemap.xml")
API = os.environ.get("TELEGRAM_API", "https://api.telegram.org")
PERCORSO_ARTICOLI = "/news/"
FILE_STATO = Path(os.environ.get("FILE_STATO", "stato.json"))
MAX_GIORNI = 3      # articoli più vecchi non vengono mai annunciati
MAX_PER_GIRO = 5    # gli eventuali altri escono al controllo successivo


class Errore(Exception):
    pass


class RichiestaRifiutata(Errore):
    """Telegram non accetta il contenuto (per esempio la foto)."""


def variabile(nome):
    valore = os.environ.get(nome, "").strip()
    if not valore:
        raise Errore(f"Manca il secret {nome}.")
    return valore


# ---------- Sito ----------

def scarica(url):
    richiesta = urllib.request.Request(
        url, headers={"User-Agent": "MondoLeonessaBot/1.0 (+https://mondoleonessa.com)"}
    )
    with urllib.request.urlopen(richiesta, timeout=30) as risposta:
        return risposta.read()


def leggi_sitemap():
    """Restituisce [(url, data)] dal più vecchio al più recente."""
    radice = ET.fromstring(scarica(SITEMAP))
    articoli = []
    for nodo in radice.findall("{*}url"):
        url = (nodo.findtext("{*}loc") or "").strip()
        percorso = urllib.parse.urlparse(url).path
        if not percorso.startswith(PERCORSO_ARTICOLI) or percorso == PERCORSO_ARTICOLI:
            continue
        try:
            giorno = date.fromisoformat((nodo.findtext("{*}lastmod") or "").strip()[:10])
        except ValueError:
            giorno = date.today()
        articoli.append((url, giorno))
    if not articoli:
        raise Errore("Nessun articolo trovato nella sitemap: il formato potrebbe essere cambiato.")
    articoli.reverse()  # la sitemap parte dal più recente
    articoli.sort(key=lambda a: a[1])
    return articoli


class LettoreMeta(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.titolo = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            chiave = attrs.get("property") or attrs.get("name")
            if chiave and attrs.get("content"):
                self.meta.setdefault(chiave.lower(), attrs["content"])
        elif tag == "title" and not self.titolo:
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, testo):
        if self._in_title:
            self.titolo += testo


def componi_post(url):
    """Restituisce (testo, url della foto oppure None)."""
    lettore = LettoreMeta()
    lettore.feed(scarica(url).decode("utf-8", "replace"))
    titolo = " ".join((lettore.meta.get("og:title") or lettore.titolo).split())
    for separatore in (" | ", " - ", " – ", " — "):
        coda = separatore + "Mondo Leonessa"
        if titolo.lower().endswith(coda.lower()):
            titolo = titolo[: -len(coda)].strip()
    if not titolo:
        raise Errore(f"Titolo non trovato in {url}")
    lancio = lettore.meta.get("og:description") or lettore.meta.get("description") or ""
    lancio = " ".join(lancio.split())
    if len(lancio) > 300:
        lancio = lancio[:300].rsplit(" ", 1)[0].rstrip(",;:.") + "…"

    parti = [f"🔵⚪ {titolo}"]
    if lancio and lancio != titolo:
        parti.append(lancio)
    parti.append(f"👉 Leggi l'articolo: {url}")
    foto = lettore.meta.get("og:image")
    return "\n\n".join(parti), urllib.parse.urljoin(url, foto) if foto else None


# ---------- Telegram ----------

def telegram(metodo, **dati):
    richiesta = urllib.request.Request(
        f"{API}/bot{variabile('TELEGRAM_BOT_TOKEN')}/{metodo}",
        data=json.dumps(dati).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(richiesta, timeout=30) as risposta:
            return json.load(risposta)["result"]
    except urllib.error.HTTPError as e:
        try:
            motivo = json.load(e).get("description", "")
        except ValueError:
            motivo = ""
        tipo = RichiestaRifiutata if e.code == 400 else Errore
        raise tipo(f"Telegram ha rifiutato {metodo}: {e.code} {motivo}") from None


def invia_post(chat, testo, foto, **extra):
    if foto and len(testo) <= 1000:  # Telegram accetta didascalie fino a 1024 caratteri
        try:
            return telegram("sendPhoto", chat_id=chat, photo=foto, caption=testo, **extra)
        except RichiestaRifiutata as e:
            print(f"Foto non accettata, invio solo il testo: {e}")
    return telegram("sendMessage", chat_id=chat, text=testo, **extra)


def invia_canale(testo, foto):
    invia_post(variabile("TELEGRAM_CANALE"), testo, foto)


def invia_privato(testo, foto):
    link = "https://wa.me/?text=" + urllib.parse.quote(testo)
    pulsante = {"inline_keyboard": [[{"text": "Apri in WhatsApp", "url": link}]]}
    invia_post(variabile("TELEGRAM_CHAT_ID"), testo, foto, reply_markup=pulsante)


DESTINAZIONI = {"canale": invia_canale, "privato": invia_privato}


# ---------- Comandi ----------

def salva(stato):
    FILE_STATO.write_text(json.dumps(stato, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def controlla():
    for nome in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CANALE", "TELEGRAM_CHAT_ID"):
        variabile(nome)
    articoli = leggi_sitemap()

    if not FILE_STATO.exists():
        salva({url: sorted(DESTINAZIONI) for url, _ in articoli})
        print(f"Primo avvio: {len(articoli)} articoli già online segnati come annunciati.")
        return

    stato = json.loads(FILE_STATO.read_text(encoding="utf-8"))
    limite = date.today() - timedelta(days=MAX_GIORNI)
    da_fare = []
    for url, giorno in articoli:
        if url not in stato and giorno < limite:
            stato[url] = sorted(DESTINAZIONI)
        elif len(stato.get(url, [])) < len(DESTINAZIONI):
            da_fare.append(url)
    salva(stato)

    errori = 0
    for url in da_fare[:MAX_PER_GIRO]:
        try:
            testo, foto = componi_post(url)
        except (Errore, OSError) as e:
            print(f"ERRORE pagina {url}: {e}")
            errori += 1
            continue
        for nome, invia in DESTINAZIONI.items():
            if nome in stato.get(url, []):
                continue
            try:
                invia(testo, foto)
            except (Errore, OSError) as e:
                print(f"ERRORE {nome} {url}: {e}")
                errori += 1
                continue
            # Salvato subito: un errore successivo non provoca doppioni.
            stato[url] = sorted([*stato.get(url, []), nome])
            salva(stato)
            print(f"Inviato ({nome}): {url}")
            time.sleep(1)
    if not da_fare:
        print("Nessun articolo nuovo.")
    if errori:
        raise Errore(f"{errori} invii non riusciti: verranno ritentati al prossimo controllo.")


def chat_id():
    chat = {
        m["message"]["chat"]["id"]
        for m in telegram("getUpdates")
        if m.get("message", {}).get("chat", {}).get("type") == "private"
    }
    if not chat:
        raise Errore("Nessun messaggio ricevuto: scrivi /start al bot e riprova.")
    for c in chat:
        telegram("sendMessage", chat_id=c, text=f"Il tuo chat id è: {c}")
    print("Il bot ha risposto su Telegram con il chat id.")


def prova():
    invia_privato(*componi_post(leggi_sitemap()[-1][0]))
    print("Messaggio di prova inviato in privato.")


if __name__ == "__main__":
    comandi = {"controlla": controlla, "chat-id": chat_id, "prova": prova}
    scelta = sys.argv[1] if len(sys.argv) > 1 else "controlla"
    if scelta not in comandi:
        sys.exit(f"Comando sconosciuto: {scelta}")
    try:
        comandi[scelta]()
    except (Errore, OSError, ET.ParseError) as e:
        sys.exit(f"ERRORE: {e}")
