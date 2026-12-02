"""YouTube -> notizie Juventus sul bot JR.

Si avvia dal workflow "Notizie da YouTube" (a mano o dal Comando Rapido dell'iPhone) con il link di
un video. Gemini guarda il video direttamente dal link (niente sottotitoli da scaricare), tiene solo
quello che riguarda la Juventus o giocatori legati alla Juve e lo riscrive come notizie pronte da
pubblicare: il post su X sta nei 280 caratteri (contati come X), un solo messaggio per notizia. Le notizie arrivano sul bot
JR (stessa chat di Notizie quotidiani) già nel formato del canale @Juventus_Reborn, una per
messaggio, pronte da inoltrare: emoji iniziali, nomi in grassetto, foto e "Nome - YouTube" di chi
parla (sul canale di Romano può essere anche Moretto), @Juventus_Reborn.
"""
import difflib
import html
import json
import os
import re
import sys
import time
import unicodedata
from urllib.parse import quote

import requests

import bot_giornali as bg

MAX_CARATTERI = int(os.getenv("YOUTUBE_MAX_CARATTERI", "280"))   # tetto del testo (oltre al limite di X)
X_LIMITE = 280          # il post intero su X: emoji, testo con i #, "📲 @fonte"
# Sul post X oltre al testo: emoji iniziali (fino a 2) e spazio, riga vuota, "📲 " e un margine per
# una bandiera della fonte. Ogni nome in grassetto su X prende un # (Gianluca #Scamacca).
RISERVA_X = 5 + 2 + 3 + 2
ATTESA = int(os.getenv("YOUTUBE_ATTESA", "900"))     # quanto aspettare un video non ancora leggibile (s)
PAUSA = int(os.getenv("YOUTUBE_PAUSA", "120"))       # ogni quanto riprovare (s)
# risposta di un modello, poi il successivo (s): con 90 i Flash migliori non facevano in tempo (504)
TIMEOUT_GEMINI = int(os.getenv("YOUTUBE_TIMEOUT_GEMINI", "300"))
PEZZO = int(os.getenv("YOUTUBE_PEZZO", "12000"))            # caratteri di trascrizione letti per volta
SOVRAPPOSIZIONE = int(os.getenv("YOUTUBE_SOVRAPPOSIZIONE", "1500"))   # ripresi dal pezzo prima
RISCRITTURE = int(os.getenv("YOUTUBE_RISCRITTURE", "2"))     # tentativi per un testo oltre il limite
# Sotto ogni notizia il testo per X, con le stesse regole delle News della Mini App ImageGEN
# (cartelle app di ImageGEN_JR e LiveScore_JR, scaricate dal workflow). Senza: niente testo per X.
IMAGEGEN_PATH = os.getenv("IMAGEGEN_PATH", "")
TESTI_X = {}                                   # post HTML -> testo per X
PROVA = os.getenv("YOUTUBE_PROVA", "0").strip() == "1"       # stampa i post, non manda niente a Telegram
ATTESA_GEMINI = int(os.getenv("YOUTUBE_ATTESA_GEMINI", "1800"))   # Gemini Flash occupato (503): quanto aspettare (s)
ATTESA_SOTTOTITOLI = int(os.getenv("YOUTUBE_ATTESA_SOTTOTITOLI", "1800"))   # attesa massima dei sottotitoli (s)
MESSAGGIO = os.getenv("YOUTUBE_MESSAGGIO", "").strip()   # messaggio del video su cui è stato toccato il pulsante
CANCELLA_DOPO = int(os.getenv("YOUTUBE_CANCELLA_AVVISI", "60"))   # avvisi di servizio cancellati dopo (s)
_avvisi = []                                             # (message_id, quando) degli avvisi inviati
YOUTUBE_EMOJI_ID = "5974578526991425004"       # per gli avvisi

# Canali seguiti di più: chi può parlare (sul canale di Romano parla spesso anche Moretto).
CANALI = {
    "@fabrizioromanoitaliano": ["Fabrizio Romano", "Matteo Moretto"],
    "@fabrizioromano": ["Fabrizio Romano", "Matteo Moretto"],
    "@romeoagresti": ["Romeo Agresti"],
    "@mattemoretto": ["Matteo Moretto"],
}

# --- Formato dei post di @Juventus_Reborn (emoji personalizzate prese dai post del canale) ---
FIRMA_JR = ('<tg-emoji emoji-id="5985659276327132147">👉</tg-emoji> '
            '@Juventus_Reborn')                    # testo semplice, come negli altri post
FOTO = {                                       # foto di chi parla, prima di "Nome - YouTube"
    "fabrizio romano": "5785366354106261925",
    "matteo moretto": "5785259727248170398",
    "romeo agresti": "5784902446098685755",
    "gianluca di marzio": "5785253271912324677",
    "nicolo schira": "5785305056333012850",
    "mirko di natale": "5810081494302992771",
    "giovanni albanese": "5785204949235279563",
}
FOTO_GENERICA = "5406809207947142040"
TONI = {                                       # prima emoji: che tipo di notizia è
    "nuova": ("🆕", "5361979468887893611"),
    "aggiornamento": ("🆙", "5364105043907716258"),
    "valutazione": ("🤔", "5370724846936267183"),
    "suggestione": ("⁉️", "5467596412663372909"),
    "interesse": ("👀", "5424885441100782420"),
    "approfondimento": ("🧐", "5373153968769735192"),
    "fatto": ("✅", "5427009714745517609"),
    "saltata": ("❌", "5465665476971471368"),
    "ostacolo": ("⚠️", "5447644880824181073"),
    "urgente": ("🚨", "5395695537687123235"),
    "rientro": ("🔙", "5352759161945867747"),
    "in_arrivo": ("🔜", "5355075407743826720"),
    "soldi": ("💰", "5375296873982604963"),
    "accordo": ("🤝", "5357080225463149588"),
    "dichiarazione": ("🗣", "5370765563226236970"),
    "elogio": ("🔝", "5422354988103901774"),
    "silenzio": ("🤐", "5372800046284674872"),
}
FACCE = {                                      # tesserati Juve: la loro emoji va per prima
    "spalletti": ("👨‍🦲", "5785405760431207322"),
    "conceicao": ("🇵🇹", "5789811056847102509"),
    "yildiz": ("🇹🇷", "5789644098583404844"),
    "gonzalez": ("🇦🇷", "5807952577798611024"),
    "alajbegovic": ("🇧🇦", "5789842410108361950"),
    "bremer": ("🇧🇷", "5789828275370992311"),
    "boga": ("🇨🇮", "5789597223310335831"),
    "woltemade": ("🇩🇪", "5816639114795033093"),
    "kalulu": ("🇫🇷", "5789930585786949166"),
    "kolo muani": ("🇫🇷", "5789850871193935307"),
    "vicario": ("🇮🇹", "5789445537950344432"),
    "cambiaso": ("🇮🇹", "5791922170712039419"),
    "ekhator": ("🇮🇹", "5789870589388791439"),
    "gatti": ("🇮🇹", "5789729856195402778"),
    "koopmeiners": ("🇳🇱", "5789588886778814092"),
    "sarr": ("🇸🇳", "5816763346724069174"),
    "mckennie": ("🇺🇸", "5789765362690039962"),
    "zhegrova": ("🇽🇰", "5789535831047806543"),
    "celik": ("🇹🇷", "5789433847049363036"),
    "cabal": ("🇨🇴", "5789717237581491671"),
    "pinsoglio": ("🇮🇹", "5789708535977746989"),
    "milik": ("🇵🇱", "5789440070456974878"),
    "thuram": ("🇫🇷", "5789690608784253534"),
    "douglas luiz": ("🇧🇷", "5789538682906091775"),
}
# Grafia giusta dei tesserati, per Gemini (con il riconoscimento vocale sbaglia i nomi: "Pisilli").
TESSERATI = ("Luciano Spalletti (allenatore), Andrea Cambiaso, Arkadiusz Milik, Carlo Pinsoglio, Daniele Rugani, "
             "Douglas Luiz, Edon Zhegrova, Federico Gatti, Francisco Conceição, Gleison Bremer, "
             "Guglielmo Vicario, Jeff Ekhator, Jérémie Boga, Jhon Lucumí, Juan David Cabal, Kamil Grabara, "
             "Kenan Yildiz, Kerim Alajbegović, Khéphren Thuram, Lloyd Kelly, Manuel Locatelli, Neto Murara, "
             "Nick Woltemade, Nicolás González, Pape Matar Sarr, Pierre Kalulu, Randal Kolo Muani, "
             "Teun Koopmeiners, Weston McKennie, Zeki Çelik")
BANDIERE = {                                   # giocatori non della Juve: bandiera dopo il tono
    "IT": "5449723275628259037", "AR": "5262873863036872166", "BR": "5202074005346983800",
    "FR": "5202132623060640759", "PT": "5382075788369605892", "NL": "5411124743841524806",
    "NO": "5382300771641470186", "DK": "5381854399985366436", "CA": "5382084502858249131",
    "DE": "5409360418520967565", "ES": "5201957744877248121", "BE": "5411564862025244994",
    "SE": "5384542551296455687", "TR": "5226948110873278599", "ME": "5440827745523216914",
    "GR": "5381889099026149370", "HU": "5409065547541260699", "BA": "5382033281078275575",
    "CL": "5222427035023977899", "CO": "5341564321098907092",
}

_ID = re.compile(r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_-]{11})")

IMPORTANZE = ["alta", "media", "bassa", "inutile"]     # "inutile" (= non riguarda la Juve) si scarta

SCHEMA = {
    "type": "object",
    "properties": {
        "notizie": {
            "type": "array",
            "description": ("Una voce per ARGOMENTO (es. un giocatore o una trattativa), nell'ordine del "
                            "video. Vuota se non si parla della Juventus."),
            "items": {
                "type": "object",
                "properties": {
                    "argomento": {"type": "string", "description": "Di cosa parla, in poche parole (es. 'Sorloth')."},
                    "minuto": {"type": "string", "description": "Minuto del video in cui inizia (mm:ss)."},
                    "persona": {"type": "string", "description": "Nome e cognome di chi dice questa notizia nel video."},
                    "testo": {
                        "type": "string",
                        "description": (f"La notizia, nomi tra **. AL MASSIMO {MAX_CARATTERI} caratteri, mai di più. "
                                        "Mai la stessa cosa due volte."),
                    },
                    "tono": {"type": "string", "enum": list(TONI), "description": "Che tipo di notizia è."},
                    "protagonista": {"type": "string", "description": "Cognome del protagonista (giocatore o allenatore), vuoto se nessuno."},
                    "protagonista_juve": {"type": "boolean", "description": "Il protagonista è tesserato della Juventus."},
                    "nazione": {"type": "string", "description": "Codice ISO a 2 lettere della nazionalità del protagonista, vuoto se non è un giocatore."},
                    "riscontro": {
                        "type": "string",
                        "description": ("Le frasi dette nel video su questo argomento, trascritte parola per "
                                        "parola (nella lingua del video): devono bastare a controllare ogni "
                                        "dettaglio della notizia."),
                    },
                    "tipo": {
                        "type": "string", "enum": ["notizia", "opinione"],
                        "description": ("notizia: un fatto o un'indiscrezione che chi parla riporta (cosa fa o "
                                        "pensa il club, una trattativa, un infortunio). opinione: il suo giudizio, "
                                        "consiglio o previsione personale (\"secondo me\", \"io lo venderei\", "
                                        "\"dovrebbe\", \"mi stupirebbe\")."),
                    },
                    "importanza": {
                        "type": "string", "enum": list(IMPORTANZE),
                        "description": ("Quanto interessa a un tifoso della Juve: alta (novità vera e concreta), "
                                        "media, bassa (anche retroscena del passato, dettagli, cose vaghe), "
                                        "inutile (solo se non riguarda la Juventus)."),
                    },
                },
                "required": ["argomento", "minuto", "persona", "tipo", "importanza", "testo", "tono", "protagonista",
                             "protagonista_juve", "nazione", "riscontro"],
            },
        },
    },
    "required": ["notizie"],
}


def video_url(testo):
    """Link YouTube pulito (https://www.youtube.com/watch?v=ID) da qualsiasi forma di link."""
    trovato = _ID.search(str(testo or ""))
    if not trovato or "youtu" not in str(testo):
        raise ValueError("Link YouTube non valido.")
    return f"https://www.youtube.com/watch?v={trovato.group(1)}"


def info_video(url):
    """Titolo, canale e indirizzo del canale (oEmbed pubblico di YouTube, senza chiavi)."""
    try:
        r = requests.get("https://www.youtube.com/oembed", params={"url": url, "format": "json"}, timeout=15)
        if r.ok:
            dati = r.json()
            return {"titolo": dati.get("title", ""), "canale": dati.get("author_name", ""),
                    "canale_url": dati.get("author_url", "")}
    except (requests.RequestException, ValueError):
        pass
    return {"titolo": "", "canale": "", "canale_url": ""}


def persone_note(info):
    """Chi può parlare sul canale (lista, anche vuota)."""
    handle = info.get("canale_url", "").rstrip("/").rsplit("/", 1)[-1].lower()
    return CANALI.get(handle, [])


def _semplice(testo):
    testo = unicodedata.normalize("NFKD", str(testo or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^\w ]", " ", testo.lower()).split())


def _simile(a, b):
    return difflib.SequenceMatcher(None, a, b).ratio()


def nome_persona(persona, possibili, info):
    """Nome pulito di chi parla: se è uno dei nomi attesi per il canale si usa quella grafia."""
    trovato = _semplice(persona).split()
    noti = list(dict.fromkeys(list(possibili) + [n for v in CANALI.values() for n in v]))
    for nome in noti:
        if _semplice(nome).split()[-1] in trovato:
            return nome
    # nomi storpiati dall'IA ("Fabrizio Ormano", "Matteo Moreto"): si riconoscono per somiglianza
    for nome in noti:
        atteso = _semplice(nome)
        if trovato and (_simile(" ".join(trovato), atteso) >= 0.85
                        or (len(trovato) == 1 and _simile(trovato[0], atteso.split()[-1]) >= 0.8)):
            return nome
    if str(persona or "").strip():
        return " ".join(str(persona).split())
    return possibili[0] if possibili else (info.get("canale") or "YouTube")


REGOLA_OPINIONE = """
- NOTIZIA o OPINIONE ("tipo"): è notizia ciò che chi parla riporta come informazione: cosa fa,
  vuole o valuta il club, una trattativa, un contatto, un'offerta, una cifra, un infortunio, una
  scelta dell'allenatore, anche se detta con prudenza ("mi risulta", "da quello che so", "la Juve
  sta pensando a", "c'è stato un sondaggio", "potrebbe partire"). È opinione SOLO il suo giudizio
  personale: commenti, consigli, critiche, pagelle, analisi tattiche, previsioni sue ("secondo me",
  "io lo venderei", "la Juve dovrebbe", "mi stupirebbe", "sarebbe un errore"). Le opinioni vengono
  scartate: se in un argomento ci sono fatti e opinioni, tieni i fatti (tipo notizia) e lascia
  fuori le opinioni. Un fatto riportato non diventa opinione perché è detto con un "forse".
- Sono opinione anche (e vengono scartati): il racconto o il commento di una partita già giocata
  (gol, errori, giocate, chi ha giocato bene o male, com'è andato il primo tempo), le analisi sulla
  squadra ("è lunatica", "manca un'identità"), cosa la Juve "deve" fare, e le cose già risapute dette
  come contesto (risultati, classifica, chi era infortunato a inizio stagione).
""".strip()


def _chi_parla(possibili):
    if len(possibili) == 1:
        return (f'Parla {possibili[0]}: le sue notizie hanno "persona" {possibili[0]}. Se una notizia la dice '
                'un ospite o un altro giornalista, in "persona" metti il suo nome: quelle notizie non si usano.')
    if possibili:
        return (f"Sul canale può parlare {' oppure '.join(possibili)} (o un ospite): riconosci chi parla "
                '(voce, presentazione, titolo) e in "persona" metti chi dice quella notizia. Se la dice '
                'un ospite o un altro giornalista, in "persona" metti il suo nome: quelle notizie non si usano.')
    return 'In "persona" metti nome e cognome di chi dice quella notizia.'


def prompt(info, possibili, trascrizione=False):
    chi = _chi_parla(possibili)
    return f"""
{"Leggi la trascrizione di" if trascrizione else "Guarda e ascolta"} questo video YouTube ("{info.get('titolo', '')}", canale {info.get('canale', '')}).
{chi}
Trasforma in notizie per il canale Telegram Juventus Reborn SOLO le parti che riguardano la Juventus:
club, allenatore, dirigenti, squadra, giocatori della Juventus (anche in prestito) e giocatori
accostati alla Juventus o legati a lei (mercato, rinnovi, cessioni). Ignora tutto il resto.

Regole:
- Scrivi in italiano, anche se il video è in un'altra lingua.
- Stile del canale: frasi brevi e chiare, in terza persona, come questi esempi:
  "La **Juventus** valuta l'acquisto di un centravanti. Aveva trattato a lungo **Sorloth**,
  raggiungendo un accordo sui termini personali, ma non con l'**Atletico Madrid**. Al momento non ci
  sono comunicazioni tra le parti."
  "**Juve** e **Conte** non hanno mai parlato: oggi è solo una suggestione."
  Non iniziare con il nome di chi parla: è già nella firma del post.
- ITALIANO SCRITTO, NON PARLATO: frasi complete con soggetto e verbo, come un articolo di
  giornale. Mai elenchi di sostantivi ("Accostamenti tra X e Y."), mai parentesi, mai "dunque" o
  "quindi" a inizio frase. Le espressioni del parlato si dicono in buon italiano: "un acquisto di
  presente e futuro" -> "un acquisto pensato per il presente e per il futuro"; "non è calda" ->
  "al momento non è concreta"; "torna su" -> "si sarebbe di nuovo interessato a".
  Fedeltà vuol dire stessi fatti e stessa certezza, non copiare le parole del parlato.
- Grassetto: racchiudi tra ** i nomi di club, giocatori, allenatori e dirigenti (**Juventus**,
  **Sorloth**, **Atletico Madrid**). Nient'altro in grassetto.
- FEDELTÀ ASSOLUTA: scrivi solo quello che chi parla dice nel video, con le sue parole quando
  possibile. Niente deduzioni, commenti, conclusioni o contesto aggiunto: nessun nome, data, periodo
  ("in estate"), cifra, club o ruolo che non sia detto esplicitamente. Nel dubbio, lascia fuori.
- Non rafforzare e non attenuare: mantieni esattamente il grado di certezza ("potrebbe", "valuta",
  "c'è un contatto", "è vicino" non sono fatti certi) e le attribuzioni ("secondo il club…").
- Condensare vuol dire togliere, non riformulare cambiando il senso.
{REGOLA_OPINIONE}
- IMPORTANZA: alta = novità vera e concreta (trattativa, offerta, contatto, infortunio con tempi,
  scelta decisa); media = aggiornamento utile o retroscena (anche contatti e trattative del passato);
  bassa = dettaglio minore, cosa vaga o già nota; inutile = SOLO se non riguarda la Juventus (né il
  club, né i suoi giocatori, né l'allenatore, né il mercato della Juve). Tutto ciò che riguarda la
  Juve va tenuto: le inutili verranno scartate.
- DIREZIONE: non confondere mai acquisto e cessione, arrivo e partenza, chi compra e chi vende.
  "La Juve dovrebbe venderlo" non è "la Juve potrebbe prenderlo". Un giocatore della Juve non viene
  "preso" dalla Juve.
- Nomi dei tesserati della Juventus, scritti così: {TESSERATI}. Se nel video senti un nome simile,
  usa questa grafia; non inventare nomi che non senti.
- TEMA: capisci di cosa si sta parlando dalle frasi intorno, prima di scrivere. Non dare un tema
  che non è detto (futuro, mercato, rinnovo, infortunio). Se si dice che un giocatore ci sarà o non
  ci sarà in certe partite ("con il Venezia no, con il Como difficile"), si parla della sua
  disponibilità (infortunio, rientro, squalifica, scelta tecnica), non del suo futuro né del mercato.
- Ogni frase deve avere senso letta da sola da un tifoso: niente frasi confuse o tronche.
- "riscontro": trascrivi parola per parola le frasi del video su quell'argomento. Ogni dettaglio
  della notizia deve trovarsi nel riscontro; se non c'è, toglilo dalla notizia.
- UNA NOTIZIA PER ARGOMENTO. Un argomento è un giocatore, una trattativa, un tema (es. tutto quello
  che si dice su Sorloth e la Juve è UN argomento, anche se se ne parla in momenti diversi del video).
  Raccogli tutto quello che riguarda lo stesso argomento in una sola voce.
- Un solo testo per argomento, AL MASSIMO {MAX_CARATTERI} caratteri (spazi compresi, ** esclusi),
  MAI di più: togli ripetizioni e giri di parole, tieni tutti i fatti che contano (anche altri club
  interessati, motivi, tempi, cosa fanno agenti ed entourage). Ogni fatto si scrive UNA volta sola:
  niente riepiloghi finali.
- Argomenti diversi vanno in voci diverse: non unirli. Non spezzare un argomento in più voci.
- Non ripetere la stessa informazione: un concetto detto più volte nel video va scritto una volta.
- NOMI NON RIPETUTI: nello stesso testo un giocatore, un club o una persona si nomina UNA volta
  sola. La volta dopo usa un pronome o un riferimento ("il giocatore", "il centrocampista", "il
  club", "i nerazzurri", "lui") oppure unisci le frasi. Esempio:
  NO: "La **Juventus** si era informata su **Calhanoglu**, senza offerte scritte all'**Inter**.
  Attualmente **Calhanoglu** dà la priorità al rinnovo con l'**Inter**."
  SÌ: "La **Juventus** si era informata su **Calhanoglu**, senza offerte scritte all'**Inter**.
  Attualmente il giocatore dà la priorità al rinnovo con i nerazzurri."
- Importi in milioni di euro in forma compatta: "30 milioni di euro" -> "30M€", "tra 40 e 50" -> "40-50M€".
- Niente emoji, hashtag, titoli o HTML.
- "tono": nuova (notizia nuova), aggiornamento (novità su una cosa già nota), valutazione (il club
  valuta, riflette), suggestione (ipotesi, idea, nulla di concreto), interesse (piace, è osservato),
  approfondimento, fatto (deciso, ufficiale), saltata, ostacolo (problema, concorrenza), urgente,
  rientro (da infortunio), in_arrivo, soldi (cifre, bilancio), accordo, dichiarazione (parole
  riportate), elogio, silenzio (nessun contatto, tutto fermo).
- "protagonista": cognome del giocatore o allenatore principale della notizia (vuoto se nessuno);
  "protagonista_juve": se è della Juventus; "nazione": la sua nazionalità (ISO, es. NO, FR).
- Se nel video non si parla della Juventus, restituisci una lista vuota.
""".strip()


def estrai(url, info):
    """Lista di notizie, ognuna con la sua "persona" già sistemata."""
    from google.genai import types
    possibili = persone_note(info)
    video = types.Part(file_data=types.FileData(file_uri=url))
    risposta = bg._genera_json(video, prompt(info, possibili), schema=SCHEMA, intero=True, prima_flash=True, solo_flash=True, cicli=3,
                               config_extra={"media_resolution": "MEDIA_RESOLUTION_LOW",
                                             "thinking_config": {"thinking_budget": 8192},
                                             "http_options": {"timeout": TIMEOUT_GEMINI * 1000}})
    return solo_notizie(risposta.get("notizie") or [], possibili, info)


SCHEMA_RIFINITURA = {
    "type": "object",
    "properties": {
        "testi": {
            "type": "array",
            "description": "Un testo per ogni notizia, nello stesso ordine e con lo stesso numero.",
            "items": {"type": "object", "properties": {"n": {"type": "integer"}, "testo": {"type": "string"}},
                      "required": ["n", "testo"]},
        },
    },
    "required": ["testi"],
}

REGOLE_SCRITTURA = f"""
- FEDELTÀ: solo quello che c'è nel MATERIALE. Stessi fatti, stessa certezza ("potrebbe", "valuta",
  "c'è un sondaggio", "è vicino", "non risulta" restano tali), stesse attribuzioni ("secondo il
  club…"), stessi nomi, cifre e date. Niente deduzioni, commenti o contesto aggiunto: nessun nome,
  periodo ("in estate"), cifra, club o ruolo che non sia detto. Controlla ogni dettaglio sul RISCONTRO.
- DIREZIONE: non confondere mai acquisto e cessione, arrivo e partenza, chi compra e chi vende.
- Tieni i fatti che contano di più per un tifoso (cosa succede, chi, cifre, tempi); togli
  ripetizioni, giri di parole e dettagli secondari. Ogni fatto si scrive una volta sola.
- ITALIANO SCRITTO, NON PARLATO, da articolo di giornale: frasi complete con soggetto e verbo, in
  terza persona, scorrevoli e naturali. Mai elenchi di sostantivi ("Accostamenti tra X e Y."), mai
  parentesi, niente "dunque"/"quindi" a inizio frase, niente calchi del parlato ("non è calda" ->
  "al momento non è concreta").
- Non iniziare con il nome di chi parla: è già nella firma del post.
- Solo notizie: niente giudizi, commenti o aggettivi di chi parla ("clamoroso", "divisivo",
  "fortunatamente"), anche se sono nel materiale.
- Grassetto: racchiudi tra ** i nomi di club, giocatori, allenatori e dirigenti (**Juventus**,
  **Sorloth**). Nient'altro in grassetto.
- Ogni nome UNA volta sola nello stesso testo: poi "il giocatore", "il centrocampista", "i
  bianconeri", "il club", oppure unisci le frasi.
- Importi in forma compatta: "30 milioni di euro" -> "30M€", "tra 40 e 50 milioni" -> "40-50M€".
- Niente emoji, hashtag, titoli o HTML.
- LUNGHEZZA: ogni voce ha il suo LIMITE (caratteri, spazi compresi, ** esclusi): mai di più, un testo
  più lungo viene scartato. Usa lo spazio: se il MATERIALE ha altri fatti veri (chi, motivi, tempi,
  cifre, condizioni, altri club interessati, cosa fa l'entourage), mettili, fino a 20-40 caratteri
  sotto il LIMITE. Mai riempire con cose non dette, ripetizioni o commenti: se il materiale è poco,
  il testo resta corto.

Esempi:
NO: "Voci di un ritorno del **Chelsea** su **Kerim Alajbegović**, ma per la **Juventus** è un acquisto
di presente e futuro: i bianconeri contano assolutamente su di lui."
SÌ: "Si parla di un nuovo interesse del **Chelsea** per **Kerim Alajbegović**, ma la **Juventus** lo
considera un acquisto importante, per il presente e per il futuro, e punta assolutamente su di lui."
NO: "Accostamenti tra **Weston McKennie** e il **Manchester United** di **Maurizio Pochettino**. Per
gennaio i **Red Devils** hanno altre priorità (difesa e attacco), dunque l'opzione per il
centrocampista della **Juventus** non è calda."
SÌ: "Il **Manchester United** di **Maurizio Pochettino** viene accostato a **Weston McKennie**, ma
per gennaio i **Red Devils** cercano soprattutto un difensore e un centravanti: la pista per il
centrocampista della **Juventus** al momento non è concreta."
NO: "La **Juventus** si era informata su **Calhanoglu**, senza offerte all'**Inter**. Attualmente
**Calhanoglu** dà la priorità al rinnovo con l'**Inter**."
SÌ: "La **Juventus** si era informata su **Calhanoglu**, senza offerte all'**Inter**. Attualmente il
giocatore dà la priorità al rinnovo con i nerazzurri."
""".strip()


def _materiale(notizia):
    """Cosa sa chi scrive: i fatti estratti (o la bozza, se si è partiti dal video) e le parole dette."""
    fatti = [str(f).strip() for f in notizia.get("fatti") or [] if str(f).strip()]
    righe = [f"    - {f}" for f in fatti] or [f"    BOZZA: {notizia.get('bozza') or notizia.get('testo', '')}"]
    return "\n".join(righe) + f"\n    RISCONTRO (parole dette nel video): {notizia.get('riscontro', '')}"


def prompt_rifinitura(notizie):
    voci = "\n\n".join(f"[{i}] ARGOMENTO: {n.get('argomento', '')} — LIMITE: {limite(n)} caratteri\n{_materiale(n)}"
                        for i, n in enumerate(notizie, 1))
    return f"""
Sei il caporedattore del canale Telegram Juventus Reborn. Per ogni voce qui sotto c'è il MATERIALE
preso da un video YouTube (i fatti detti e le parole esatte): scrivi la notizia da pubblicare, in un
italiano giornalistico naturale e scorrevole, che suoni bene letto da un tifoso.

Regole:
{REGOLE_SCRITTURA}

Restituisci "testi": per ogni voce il numero [n] e la notizia, nello stesso ordine, una per voce.

{voci}
""".strip()


def prompt_accorcia(lunghe):
    voci = "\n\n".join(f"[{i}] TESTO ({peso_x(visibile(n['testo']))} caratteri, troppi; LIMITE: {limite(n)}): "
                        f"{n['testo']}\n{_materiale(n)}"
                        for i, n in lunghe)
    return f"""
Sei il caporedattore del canale Telegram Juventus Reborn. Questi testi superano il loro LIMITE di
caratteri (spazi compresi, ** esclusi): riscrivili più corti, 15-30 caratteri sotto il LIMITE,
tenendo i fatti più importanti e lo stesso grado di certezza. Non tagliare a metà: riscrivi frasi
complete e scorrevoli.

Regole:
{REGOLE_SCRITTURA}

Restituisci "testi": per ogni voce il numero [n] e il testo riscritto.

{voci}
""".strip()


def _chiedi_testi(richiesta, pensiero=4096):
    testi = bg._genera_json("Notizie da scrivere.", richiesta, schema=SCHEMA_RIFINITURA, chiave="testi",
                            prima_flash=True, solo_flash=True, cicli=2,
                            config_extra={"thinking_config": {"thinking_budget": pensiero},
                                          "http_options": {"timeout": TIMEOUT_GEMINI * 1000}})
    return {int(t.get("n", 0)): " ".join(str(t.get("testo") or "").split())
            for t in testi if isinstance(t, dict)}


def _numeri_inventati(notizia):
    """Cifre del testo che non compaiono nel materiale (solo per il log: può essere detta a parole)."""
    fonte = " ".join([str(notizia.get("riscontro") or ""), " ".join(map(str, notizia.get("fatti") or []))])
    return [c for c in dict.fromkeys(re.findall(r"\d+", visibile(notizia.get("testo", ""))))
            if c not in fonte]


def rifinisci(notizie):
    """Secondo passaggio: Gemini scrive i testi dal materiale (fatti + parole dette), in buon italiano.
    Un testo oltre MAX_CARATTERI non si taglia: si chiede di riscriverlo più corto (RISCRITTURE volte);
    se resta lungo si tiene la bozza, se sta nel limite, altrimenti si accorcia a frasi intere.
    Se Gemini non risponde restano i testi della prima estrazione."""
    if not notizie:
        return notizie
    bozze = [n.get("testo", "") for n in notizie]
    for notizia, bozza in zip(notizie, bozze):
        notizia["bozza"] = bozza                              # il materiale resta quello di partenza
    try:
        nuovi = _chiedi_testi(prompt_rifinitura(notizie))
    except Exception as e:                                    # noqa: BLE001 - meglio i testi grezzi che niente
        print(f"Scrittura dei testi non riuscita ({e}): uso quelli della prima estrazione.")
        nuovi = {}
    for i, notizia in enumerate(notizie, 1):
        if nuovi.get(i):
            notizia["testo"] = nuovi[i]
    for tentativo in range(1, RISCRITTURE + 1):
        lunghe = [(i, n) for i, n in enumerate(notizie, 1) if troppo_lungo(n.get("testo", ""), n)]
        if not lunghe:
            break
        print(f"Testi oltre il limite di X: {len(lunghe)}, li faccio riscrivere ({tentativo}/{RISCRITTURE}).")
        try:
            corti = _chiedi_testi(prompt_accorcia(lunghe), pensiero=2048)
        except Exception as e:                                # noqa: BLE001
            print(f"Riscrittura non riuscita ({e}).")
            break
        for i, notizia in lunghe:
            if corti.get(i):
                notizia["testo"] = corti[i]
    for notizia, bozza in zip(notizie, bozze):
        testo = notizia.get("testo", "")
        if troppo_lungo(testo, notizia):
            notizia["testo"] = (bozza if bozza and not troppo_lungo(bozza, notizia)
                                else _accorcia(testo, limite(notizia, testo)))
            print(f"  [ancora lungo, uso {'la bozza' if notizia['testo'] == bozza else 'le frasi intere'}] "
                  f"{notizia.get('argomento', '')}")
        print(f"  [scritto, {peso_x(visibile(notizia['testo']))}/{limite(notizia)} car.] "
              f"{notizia.get('argomento', '')}: {notizia['testo']}")
        dubbi = _numeri_inventati(notizia)
        if dubbi:
            print(f"      ⚠️ cifre non trovate nel riscontro: {', '.join(dubbi)}")
    return notizie


def _riassunto(notizia):
    return (notizia.get("testo") or " | ".join(map(str, notizia.get("fatti") or [])))[:200]


def solo_notizie(notizie, possibili, info):
    """Toglie le opinioni di chi parla (commenti, consigli, previsioni): sul canale vanno le notizie."""
    tenute = []
    for notizia in notizie:
        notizia["persona"] = nome_persona(notizia.get("persona"), possibili, info)
        if possibili and notizia["persona"] not in possibili:
            # canali noti: solo le notizie di chi conta lì (Romano/Moretto, Agresti), non quelle degli ospiti
            print(f"  [scartata, la dice {notizia['persona']}] {notizia.get('argomento', '')}: {_riassunto(notizia)}")
            continue
        if str(notizia.get("tipo") or "notizia").lower() == "opinione":
            print(f"  [scartata, opinione] {notizia.get('argomento', '')}: {_riassunto(notizia)}")
            continue
        if str(notizia.get("importanza") or "").lower() == "inutile":
            print(f"  [scartata, inutile] {notizia.get('argomento', '')}: {_riassunto(notizia)}")
            continue
        tenute.append(notizia)
    return tenute


# --- Trascrizione da Supadata + notizie scritte da Gemini Flash leggendo il testo --------------
# Attiva con YOUTUBE_SUPADATA=1 nel workflow; se non va, o è spenta, Gemini Flash guarda il video.

SUPADATA_ATTIVO = os.getenv("YOUTUBE_SUPADATA", "0").strip() == "1"
SUPADATA_API_KEY = os.getenv("SUPADATA_API_KEY", "").strip()
SUPADATA_URL = "https://api.supadata.ai/v1/transcript"

AVVISO_SOTTOTITOLI = """
- La trascrizione viene dai sottotitoli automatici: senza punteggiatura, senza chi parla, e i nomi
  possono essere scritti male (es. "Zegò" = Zhegrova, "Conceisao" = Conceição). Correggili con la
  grafia giusta (tesserati Juve come nell'elenco sopra) e capisci il senso dalle frasi intorno.
""".strip()


def _mmss(ms):
    secondi = int((ms or 0) // 1000)
    return f"{secondi // 60:02d}:{secondi % 60:02d}"


def trascrivi_supadata(url, dormi=time.sleep, get=None):
    """Sottotitoli del video presi da Supadata (100 al mese gratis), come "[mm:ss] parole"."""
    if not SUPADATA_API_KEY:
        raise RuntimeError("SUPADATA_API_KEY mancante")
    get = get or requests.get
    intestazioni = {"x-api-key": SUPADATA_API_KEY}
    r = get(SUPADATA_URL, timeout=120, headers=intestazioni,
            params={"url": url, "lang": "it", "mode": "native", "chunkSize": 600})
    if r.status_code == 202:                         # lavoro lungo: si aspetta il risultato
        job = r.json().get("jobId")
        for _ in range(60):
            dormi(5)
            r = get(f"{SUPADATA_URL}/{job}", timeout=60, headers=intestazioni)
            stato = r.json().get("status") if r.status_code == 200 else "errore"
            if stato == "completed":
                break
            if stato in ("failed", "errore"):
                raise RuntimeError(f"Supadata: lavoro {job} non riuscito ({r.text[:200]})")
        else:
            raise RuntimeError("Supadata: troppo tempo")
    if r.status_code != 200:
        raise RuntimeError(f"Supadata: HTTP {r.status_code} {r.text[:200]}")
    contenuto = r.json().get("content")
    if isinstance(contenuto, str):
        return contenuto
    return "\n".join(f"[{_mmss(c.get('offset'))}] {' '.join(str(c.get('text', '')).split())}"
                     for c in contenuto or [] if str(c.get("text", "")).strip())


SCHEMA_PUNTI = {
    "type": "object",
    "properties": {
        "notizie": {
            "type": "array",
            "description": ("Una voce per ARGOMENTO (un giocatore, una trattativa, un tema) che riguarda la "
                            "Juventus, nell'ordine del video. Vuota se non si parla della Juventus."),
            "items": {
                "type": "object",
                "properties": {
                    "argomento": {"type": "string", "description": "Di cosa parla, in poche parole (es. 'Sorloth')."},
                    "minuto": {"type": "string", "description": "Minuto del video in cui inizia (mm:ss)."},
                    "persona": {"type": "string", "description": "Nome e cognome di chi lo dice nel video."},
                    "fatti": {
                        "type": "array", "items": {"type": "string"},
                        "description": ("Ogni informazione detta su questo argomento, una per elemento, in "
                                        "italiano chiaro: stessi fatti, stessa certezza, nomi e cifre esatti."),
                    },
                    "riscontro": {
                        "type": "string",
                        "description": ("Le frasi dette nel video su questo argomento, parola per parola: "
                                        "devono bastare a controllare ogni fatto."),
                    },
                    "tipo": SCHEMA["properties"]["notizie"]["items"]["properties"]["tipo"],
                    "importanza": SCHEMA["properties"]["notizie"]["items"]["properties"]["importanza"],
                    "tono": {"type": "string", "enum": list(TONI), "description": "Che tipo di notizia è."},
                    "protagonista": {"type": "string", "description": "Cognome del protagonista (giocatore o allenatore), vuoto se nessuno."},
                    "protagonista_juve": {"type": "boolean", "description": "Il protagonista è tesserato della Juventus."},
                    "nazione": {"type": "string", "description": "Codice ISO a 2 lettere della nazionalità del protagonista, vuoto se non è un giocatore."},
                },
                "required": ["argomento", "minuto", "persona", "fatti", "riscontro", "tipo", "importanza", "tono",
                             "protagonista", "protagonista_juve", "nazione"],
            },
        },
    },
    "required": ["notizie"],
}


def prompt_punti(info, possibili, pezzo=1, pezzi=1):
    parte = (f"Questo è il pezzo {pezzo} di {pezzi} della trascrizione: può iniziare o finire a metà di un "
             "discorso, usa quello che si capisce." if pezzi > 1 else "")
    return f"""
Leggi la trascrizione del video YouTube "{info.get('titolo', '')}" (canale {info.get('canale', '')}). {parte}
{_chi_parla(possibili)}
Devi trovare TUTTO quello che riguarda la Juventus: club, allenatore, dirigenti, squadra, giocatori
della Juventus (anche in prestito) e giocatori accostati o legati alla Juventus (mercato, rinnovi,
cessioni). Ignora tutto il resto. Non scrivere ancora le notizie: raccogli i fatti, un'altra persona
le scriverà.

Regole:
- COMPLETO: non saltare niente che riguardi la Juve. Ogni giocatore, trattativa, contatto, sondaggio,
  offerta, cifra, rinnovo, cessione, infortunio, rientro, squalifica, scelta di formazione, parole
  dell'allenatore o dei dirigenti, retroscena: ognuno ha la sua voce, anche se se ne parla in una
  frase sola. Una notizia persa è il danno più grave; una voce in più non fa male.
- UNA VOCE PER ARGOMENTO: tutto quello che si dice sullo stesso giocatore o sulla stessa trattativa
  va in una voce sola, anche se se ne parla in momenti diversi. Argomenti diversi in voci diverse.
  Un fatto che riguarda più giocatori insieme (es. "gli infortunati sono X, Y e Z", "si allenano a
  parte X e Y") è UNA voce, non una per giocatore.
- Nei "fatti" metti solo informazioni che contano per un tifoso: lascia fuori i dettagli di contorno
  (età, compleanni, dove alloggia, quanto è durata una risposta) se non sono il punto del discorso.
  Il contesto che conta invece va tenuto: altri club interessati, motivi, tempi, condizioni, cosa
  fanno agenti ed entourage.
- "fatti": ogni informazione in una frase breve in italiano, fedele: stessi fatti, stessa certezza
  ("potrebbe", "valuta", "c'è un sondaggio" non sono fatti certi), stesse attribuzioni, cifre, date e
  nomi esatti. Niente deduzioni né contesto aggiunto. Non ripetere lo stesso fatto.
- "riscontro": copia parola per parola le frasi della trascrizione su quell'argomento. Ogni fatto
  deve trovarsi lì; se non c'è, toglilo.
{REGOLA_OPINIONE}
- IMPORTANZA: alta = novità vera e concreta (trattativa, offerta, contatto, infortunio con tempi,
  scelta decisa); media = aggiornamento utile o retroscena (anche contatti e trattative del passato);
  bassa = dettaglio minore, cosa vaga o già nota; inutile = se non riguarda la Juventus, oppure se è
  solo cronaca di una partita già giocata: chi ha segnato, gli assist, chi ha giocato bene o male, il
  risultato (sono già nei tabellini: non sono notizie per il canale). Infortuni, rientri e scelte
  dell'allenatore emersi dalla partita invece sono notizie.
- DIREZIONE: non confondere mai acquisto e cessione, arrivo e partenza, chi compra e chi vende.
  "La Juve dovrebbe venderlo" non è "la Juve potrebbe prenderlo".
- TEMA: capisci di cosa si parla dalle frasi intorno. Se si dice che un giocatore ci sarà o non ci
  sarà in certe partite, si parla della sua disponibilità (infortunio, rientro, squalifica, scelta
  tecnica), non del suo futuro né del mercato.
- Nomi dei tesserati della Juventus, scritti così: {TESSERATI}. Se nella trascrizione c'è un nome
  simile, usa questa grafia; non inventare nomi.
{AVVISO_SOTTOTITOLI}
- "tono": nuova, aggiornamento, valutazione (il club valuta), suggestione (ipotesi, nulla di
  concreto), interesse (piace, è osservato), approfondimento, fatto (deciso, ufficiale), saltata,
  ostacolo (problema, concorrenza), urgente, rientro (da infortunio), in_arrivo, soldi (cifre,
  bilancio), accordo, dichiarazione (parole riportate), elogio, silenzio (nessun contatto, tutto fermo).
- "protagonista": cognome del giocatore o allenatore principale (vuoto se nessuno);
  "protagonista_juve": se è della Juventus; "nazione": la sua nazionalità (ISO, es. NO, FR).
- Se non si parla della Juventus, restituisci una lista vuota.
""".strip()


def pezzi_trascrizione(testo, lunghezza=None, sovrapposizione=None):
    """La trascrizione in pezzi da `lunghezza` caratteri, a righe intere; ogni pezzo riprende le ultime
    righe del precedente (`sovrapposizione` caratteri), così un discorso a cavallo non si perde."""
    lunghezza = lunghezza or PEZZO
    sovrapposizione = min(SOVRAPPOSIZIONE if sovrapposizione is None else sovrapposizione, lunghezza // 3)
    righe = [r for r in str(testo).splitlines() if r.strip()]
    if len(righe) <= 1 and len(testo) > lunghezza:        # testo senza a capo: si divide alle frasi
        righe = [r for r in re.split(r"(?<=[.!?])\s+", testo) if r.strip()]
    pezzi, attuale = [], []
    for riga in righe:
        if attuale and sum(len(r) + 1 for r in attuale) + len(riga) > lunghezza:
            pezzi.append("\n".join(attuale))
            ripresa = []
            for r in reversed(attuale):
                if sum(len(x) + 1 for x in ripresa) + len(r) > sovrapposizione:
                    break
                ripresa.insert(0, r)
            attuale = ripresa
        attuale.append(riga)
    if attuale and (not pezzi or "\n".join(attuale) not in pezzi[-1]):
        pezzi.append("\n".join(attuale))
    return pezzi or [str(testo)]


def _secondi(minuto):
    try:
        parti = [int(p) for p in str(minuto).strip().split(":")]
    except ValueError:
        return 10 ** 6
    secondi = 0
    for p in parti:
        secondi = secondi * 60 + p
    return secondi


def _stesso(a, b):
    """Stesso argomento: stesso nome di argomento o stesso protagonista."""
    if _chiave(a.get("argomento")) and _chiave(a.get("argomento")) == _chiave(b.get("argomento")):
        return True
    pa, pb = _semplice(a.get("protagonista")).split(), _semplice(b.get("protagonista")).split()
    return bool(pa and pb and pa[-1] == pb[-1])


def _peso(voce):
    return IMPORTANZE.index(voce["importanza"]) if voce.get("importanza") in IMPORTANZE else 2


def unisci_voci(voci):
    """Voci dello stesso argomento (da pezzi diversi o ripetute) unite in una, fatti senza doppioni,
    nell'ordine del video."""
    unite = []
    for voce in voci:
        voce = {**voce, "fatti": [str(f).strip() for f in voce.get("fatti") or [] if str(f).strip()]}
        uguale = next((u for u in unite if _stesso(u, voce)), None)
        if not uguale:
            unite.append(voce)
            continue
        for fatto in voce["fatti"]:
            if all(_simile(_semplice(fatto), _semplice(f)) < 0.85 for f in uguale["fatti"]):
                uguale["fatti"].append(fatto)
        riscontro = " ".join(str(voce.get("riscontro") or "").split())
        if riscontro and riscontro not in str(uguale.get("riscontro") or ""):
            uguale["riscontro"] = f"{uguale.get('riscontro', '')} […] {riscontro}".strip(" […]")
        if _peso(voce) < _peso(uguale):                     # si tiene l'importanza (e il tono) più alta
            uguale["importanza"], uguale["tono"] = voce.get("importanza"), voce.get("tono") or uguale.get("tono")
        if _secondi(voce.get("minuto")) < _secondi(uguale.get("minuto")):
            uguale["minuto"] = voce.get("minuto")
        for campo in ("protagonista", "nazione", "persona"):
            uguale[campo] = uguale.get(campo) or voce.get(campo)
    for voce in unite:
        if not voce.get("testo"):
            voce["testo"] = " ".join(voce["fatti"])          # bozza, se poi la scrittura non riesce
    return sorted(unite, key=lambda v: _secondi(v.get("minuto")))


def notizie_gemini_testo(testo, info, possibili):
    """Gemini Flash legge la trascrizione un pezzo alla volta e raccoglie tutti i fatti sulla Juve."""
    pezzi = pezzi_trascrizione(testo)
    voci = []
    for i, pezzo in enumerate(pezzi, 1):
        if len(pezzi) > 1:
            print(f"Pezzo {i}/{len(pezzi)} della trascrizione ({len(pezzo)} caratteri).")
        risposta = bg._genera_json(f"Trascrizione del video:\n{pezzo}", prompt_punti(info, possibili, i, len(pezzi)),
                                   schema=SCHEMA_PUNTI, intero=True, prima_flash=True, solo_flash=True, cicli=3,
                                   config_extra={"thinking_config": {"thinking_budget": 8192},
                                                 "http_options": {"timeout": TIMEOUT_GEMINI * 1000}})
        trovate = risposta.get("notizie") or []
        for voce in trovate:
            print(f"  [trovato {voce.get('minuto', '?')}] {voce.get('argomento', '')} ({voce.get('tipo')}, "
                  f"{voce.get('importanza')}): {' | '.join(map(str, voce.get('fatti') or []))[:300]}")
        voci += trovate
    return voci


def estrai_da_trascrizione(url, info, trascrizione=None):
    """Trascrizione Supadata -> fatti di Gemini Flash. Errore se non va: si passa al video."""
    possibili = persone_note(info)
    testo = trascrizione if trascrizione is not None else trascrivi_supadata(url)
    if len(testo.strip()) < 50:
        raise RuntimeError("trascrizione vuota")
    print(f"Trascrizione da Supadata: {len(testo)} caratteri.")
    return unisci_voci(solo_notizie(notizie_gemini_testo(testo, info, possibili), possibili, info))


def _chiave(argomento):
    return _semplice(argomento)


def _pulisci(testo):
    """Testo escapato per Telegram, con i ** del grassetto ancora dentro."""
    testo = html.unescape(str(testo or ""))
    testo = re.sub(r"<[^<>]*>", "", testo).replace("`", "")
    testo = re.sub(r"\*{3,}", "**", testo)
    testo = bg._normalizza_importi_euro(testo)
    return html.escape(" ".join(testo.split()).strip(), quote=False)


def visibile(testo):
    return html.unescape(re.sub(r"</?b>", "", testo).replace("**", ""))


def peso_x(testo):
    """Caratteri contati come X: lettere latine (anche accentate) e punteggiatura 1 (anche “ ” ’ –),
    il resto 2 (€, emoji; una bandiera 2 in tutto)."""
    n, meta = 0, False
    for c in str(testo or ""):
        cp = ord(c)
        if 0x1F1E6 <= cp <= 0x1F1FF:                 # bandiera: due lettere, 2 in tutto
            n += 0 if meta else 2
            meta = not meta
            continue
        meta = False
        if cp in (0x200D, 0xFE0F):                   # pezzi delle emoji composte
            continue
        n += 1 if cp <= 4351 or 8192 <= cp <= 8205 or 8208 <= cp <= 8223 or 8242 <= cp <= 8247 else 2
    return n


def limite(notizia, testo=None):
    """Caratteri (contati come X) che il testo può avere perché il post su X stia nei 280: tolti emoji,
    fonte ("📲 @NomeCognome") e un # per ogni nome in grassetto. Mai oltre MAX_CARATTERI."""
    testo = notizia.get("testo", "") if testo is None else testo
    persona = str(notizia.get("persona") or "")
    profilo = 1 + len(re.sub(r"\W", "", persona)) if persona else 15
    nomi = len(re.findall(r"\*\*.+?\*\*", testo))
    return min(MAX_CARATTERI, X_LIMITE - RISERVA_X - profilo - nomi)


def troppo_lungo(testo, notizia):
    return peso_x(visibile(testo)) > limite(notizia, testo)


def grassetto(testo):
    """**nome** -> <b>nome</b>; se i ** sono spaiati (es. dopo una divisione) si tolgono."""
    if testo.count("**") % 2:
        return testo.replace("*", "")
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", testo).replace("*", "")


def _accorcia(testo, limite=None):
    """Riassunto in UN solo messaggio di al massimo `limite` caratteri visibili (** esclusi), mai diviso.
    Se Gemini sfora si tengono le frasi intere che ci stanno; se non ci sta nemmeno la prima, si taglia
    a una virgola o a uno spazio e si chiude con "…"."""
    limite = limite or MAX_CARATTERI
    testo = " ".join(testo.split())
    if peso_x(visibile(testo)) <= limite:
        return testo

    def chiudi(t):      # un ** rimasto spaiato dal taglio si toglie, gli altri grassetti restano
        if t.count("**") % 2:
            i = t.rfind("**")
            t = t[:i] + t[i + 2:]
        return t.rstrip(" ,;:-–")

    frasi = re.split(r"(?<=[.!?])\s+", testo)
    tenute = ""
    for frase in frasi:
        prova = (tenute + " " + frase.strip()).strip()
        if peso_x(visibile(prova)) > limite:
            break
        tenute = prova
    if tenute:
        return chiudi(tenute)
    for separatore in (r"[,;:]\s", r"\s"):
        tagli = [m.start() for m in re.finditer(separatore, testo)
                 if peso_x(visibile(testo[:m.start()])) <= limite - 1]
        if tagli:
            return chiudi(testo[:tagli[-1]]) + "…"
    return testo[:limite - 1] + "…"


def emoji(emoji_id, fallback):
    return f'<tg-emoji emoji-id="{emoji_id}">{fallback}</tg-emoji>'


def emoji_iniziali(notizia):
    """Come sul canale: faccia del giocatore Juve + tono, oppure tono + bandiera."""
    fallback, emoji_id = TONI.get(notizia.get("tono"), TONI["nuova"])
    tono = emoji(emoji_id, fallback)
    chi = _semplice(notizia.get("protagonista"))
    if chi:
        for nome, (bandiera, faccia) in FACCE.items():
            if nome in chi or nome.split()[-1] == chi.split()[-1]:
                return emoji(faccia, bandiera) + tono
    nazione = str(notizia.get("nazione") or "").strip().upper()
    if chi and not notizia.get("protagonista_juve") and re.fullmatch(r"[A-Z]{2}", nazione):
        bandiera = "".join(chr(0x1F1E6 + ord(c) - 65) for c in nazione)
        return tono + (emoji(BANDIERE[nazione], bandiera) if nazione in BANDIERE else bandiera)
    return tono


def post(testo, persona, iniziali):
    foto = emoji(FOTO.get(_semplice(persona), FOTO_GENERICA), "📲")
    nome = html.escape(persona, quote=False)
    # un solo paragrafo con righe vuote come sul canale (tra due <p> Telegram non lascia spazio);
    # la foto fuori dal corsivo, altrimenti non si vede
    return (f"<p>{iniziali} {grassetto(testo)}<br><br>"
            f"{foto}<i> {nome} - YouTube</i><br><br>"
            f"{FIRMA_JR}</p>")


def testo_x(testo, persona, iniziali):
    """Testo per X come le News della Mini App: emoji (bandiera dopo il tono), #nomi, "📲 @profilo".
    None se le regole di ImageGEN non ci sono."""
    try:
        for cartella in filter(None, IMAGEGEN_PATH.split(os.pathsep)):
            if cartella not in sys.path:
                sys.path.append(cartella)
        import notizie
    except Exception as e:  # noqa: BLE001 - senza ImageGEN la notizia esce lo stesso
        print(f"Testo per X non preparato (ImageGEN non disponibile: {type(e).__name__}: {e})")
        return None
    emoji_x = html.unescape(re.sub(r"<[^>]+>", "", iniziali)).strip()
    fonte = f"\n\n📲 {persona}" if persona and persona != "YouTube" else ""
    try:
        return notizie.x_version(f"{emoji_x} {visibile(testo)}{fonte}".strip())
    except Exception as e:  # noqa: BLE001
        print(f"Testo per X non preparato: {type(e).__name__}: {e}")
        return None


def tasto_x(testo):
    """Tasto sotto la notizia: apre X con il testo già scritto nel formato X."""
    peso = peso_x(testo)
    etichetta = f"𝕏 Pubblica su X ({peso}/{X_LIMITE})" + (" ⚠️" if peso > X_LIMITE else "")
    return {"inline_keyboard": [[{"text": etichetta, "url": "https://x.com/intent/post?text=" + quote(testo, safe="")}]]}


def invia_x(testo, risposta):
    """Riserva: il testo per X in un messaggio a parte, se la notizia con il tasto non è partita."""
    payload = {
        "chat_id": bg.CHAT_ID,
        "text": testo,
        "link_preview_options": {"is_disabled": True},
        "reply_markup": tasto_x(testo),
    }
    if risposta:
        payload["reply_parameters"] = {"message_id": risposta, "allow_sending_without_reply": True}
    return bg._post_telegram("sendMessage", payload, label="Testo per X")


def prepara(notizie):
    """Post pronti per il canale, un argomento dopo l'altro. Voci con lo stesso argomento si uniscono
    (Gemini a volte lo divide lo stesso); un riassunto oltre il limite si accorcia, mai diviso in più messaggi."""
    argomenti = {}
    for notizia in notizie:
        parti = notizia.get("parti") or [notizia.get("testo", "")]     # "parti": vecchio formato
        chiave = _chiave(notizia.get("argomento")) or f"#{len(argomenti)}"
        voce = argomenti.setdefault(chiave, {**notizia, "parti": [], "riscontro": []})
        voce["parti"] += [t for t in (_pulisci(p) for p in parti) if t]
        if notizia.get("riscontro"):
            voce["riscontro"].append(" ".join(str(notizia["riscontro"]).split()))
    pronti = []
    for voce in argomenti.values():
        if not voce["parti"]:
            continue
        persona = voce.get("persona") or "YouTube"
        iniziali = emoji_iniziali(voce)
        print(f"  [{voce.get('minuto', '?')}] {voce.get('argomento', '')} — {persona}, "
              f"tono {voce.get('tono')}, {voce.get('protagonista') or '-'} {voce.get('nazione') or ''}")
        for frase in voce["riscontro"]:
            print(f"      riscontro: «{frase[:600]}»")
        for parte in voce["parti"]:
            print(f"      {visibile(parte)}")
            testo = _accorcia(parte, limite({**voce, "persona": persona}, parte))
            pronti.append(post(testo, persona, iniziali))
            x = testo_x(testo, persona, iniziali)
            if x:
                TESTI_X[pronti[-1]] = x
    return pronti


def intestazione(persona):
    return f"<h2>{emoji(YOUTUBE_EMOJI_ID, '🖥')} {html.escape(persona, quote=False)} - YouTube</h2>"


def invia(posts, url, info):
    """Solo i post, pronti da inoltrare sul canale. Senza notizie un avviso, per sapere che è finito."""
    if not posts:
        return avviso("Nessuna notizia sulla Juventus.", info, intestata=False) is not None   # risponde al video
    if PROVA:
        print(f"PROVA: {len(posts)} post, nessun invio a Telegram.")
        for testo in posts:
            print("-----")
            print(testo)
            if TESTI_X.get(testo):
                print(f"X ({peso_x(TESTI_X[testo])}/{X_LIMITE}):\n{TESTI_X[testo]}")
        return True
    ok = True
    for i, testo in enumerate(posts):
        if i:
            time.sleep(1)
        x = TESTI_X.get(testo)
        # Un messaggio solo: la notizia per Telegram con sotto il tasto che la apre su X.
        message_id = bg._post_telegram_rich(testo, reply_markup=tasto_x(x)) if x else None
        if message_id is None:
            message_id = bg._post_telegram_rich(testo)
            if message_id is not None and x:
                time.sleep(1)
                invia_x(x, message_id)
        ok = (message_id is not None) and ok
    return ok


def avviso(testo, info=None, resta=False, intestata=True):
    """Messaggio di servizio, in risposta al messaggio del video quando si parte dal pulsante.
    Gli avvisi d'attesa ("riprovo…") si cancellano appena il lavoro va avanti; gli altri
    CANCELLA_DOPO secondi dopo l'invio (a fine lavoro): restano solo le notizie.
    resta=True: non si cancella (oggi nessun avviso lo usa: anche "Gemini è occupato" se ne va)."""
    if PROVA:
        print(f"PROVA, avviso non inviato: {testo}")
        return -1
    risposta = int(MESSAGGIO) if MESSAGGIO.isdigit() else None
    # in risposta al messaggio del video il canale si vede già: niente intestazione ripetuta
    testa = intestazione((info or {}).get("canale") or "YouTube") if intestata and risposta is None else ""
    message_id = bg._post_telegram_rich(f"{testa}<p>{testo}</p>", reply_to=risposta)
    if message_id and not resta:
        _avvisi.append((message_id, time.monotonic()))
    return message_id


def _cancella(message_id):
    try:
        r = requests.post(f"https://api.telegram.org/bot{bg.TELEGRAM_TOKEN}/deleteMessage",
                          json={"chat_id": bg.CHAT_ID, "message_id": message_id}, timeout=10)
        if not r.ok:
            print(f"Avviso {message_id} non cancellato: {r.text[:150]}")
    except requests.RequestException as e:
        print(f"Avviso {message_id} non cancellato: {e}")


def togli(message_id):
    """Cancella subito un avviso d'attesa ormai superato (il lavoro è andato avanti)."""
    if not message_id or message_id < 0:
        return
    _avvisi[:] = [a for a in _avvisi if a[0] != message_id]
    _cancella(message_id)


def cancella_avvisi(dormi=time.sleep, adesso=time.monotonic):
    """A fine lavoro: aspetta che ogni avviso abbia CANCELLA_DOPO secondi e lo cancella."""
    for message_id, inviato in sorted(_avvisi, key=lambda a: a[1]):
        resta = inviato + CANCELLA_DOPO - adesso()
        if resta > 0:
            print(f"Avvisi: li cancello tra {resta:.0f}s.")
            dormi(resta)
        _cancella(message_id)
    _avvisi.clear()


def avvisa_errore(url, errore):
    avviso(f"⚠️ Non sono riuscito a leggere il video: {html.escape(str(errore)[:300], quote=False)}"
           f"<br>{html.escape(url)}")


def sottotitoli(url):
    """True se il video ha già i sottotitoli (anche automatici), False se non ancora, None se non si
    riesce a saperlo. YouTube Data API (captions.list), senza Gemini."""
    chiave = os.getenv("YOUTUBE_API_KEY", "").strip()
    if not chiave:
        return None
    try:
        r = requests.get("https://www.googleapis.com/youtube/v3/captions",
                         params={"part": "snippet", "videoId": url.rsplit("=", 1)[-1], "key": chiave},
                         timeout=15)
        if r.status_code != 200:
            print(f"Sottotitoli: risposta {r.status_code} {r.text[:200]}")
            return None
        tracce = r.json().get("items") or []
    except (requests.RequestException, ValueError) as e:
        print(f"Sottotitoli: {e}")
        return None
    print("Sottotitoli: " + (", ".join(
        f"{(t.get('snippet') or {}).get('language')}/{(t.get('snippet') or {}).get('trackKind')}/"
        f"{(t.get('snippet') or {}).get('status')}" for t in tracce) or "nessuno"))
    return any((t.get("snippet") or {}).get("status", "serving") == "serving" for t in tracce)


def aspetta_sottotitoli(url, info, attesa=None, pausa=None, dormi=time.sleep, controlla=None):
    """Prima di Gemini: se i sottotitoli non ci sono ancora si aspetta (controllo ogni PAUSA secondi,
    al massimo ATTESA_SOTTOTITOLI) e si avvisa una volta. Restituisce True se ci sono."""
    attesa = ATTESA_SOTTOTITOLI if attesa is None else attesa
    pausa = PAUSA if pausa is None else pausa
    controlla = controlla or sottotitoli
    inizio, avvisato = time.monotonic(), None
    while True:
        stato = controlla(url)
        if stato is None:
            print("Sottotitoli: non verificabili, passo a Gemini.")
            togli(avvisato)
            return None
        if stato:
            togli(avvisato)
            return True
        if time.monotonic() - inizio + pausa > attesa:
            togli(avvisato)
            avviso(f"⚠️ Sottotitoli ancora assenti dopo {attesa // 60} minuti: provo comunque a leggere "
                   "il video.", info)
            return False
        if not avvisato:
            avvisato = avviso(f"⏳ Sottotitoli non ancora pubblicati: controllo ogni {max(1, pausa // 60)} minuti "
                   f"(al massimo {attesa // 60}) e appena ci sono estraggo le notizie.", info) or -1
        print(f"Sottotitoli non ancora pronti: ricontrollo tra {pausa}s.")
        dormi(pausa)


class GeminiOccupato(RuntimeError):
    """Gemini Flash occupato (503) per tutta l'attesa: meglio nessuna notizia che una inventata."""


def _occupato(errore):
    testo = str(errore)
    return ("503" in testo or "UNAVAILABLE" in testo or "overloaded" in testo.lower()
            or "DEADLINE_EXCEEDED" in testo or "INTERNAL" in testo
            or "servererror" in type(errore).__name__.lower()      # qualsiasi errore 5xx di Gemini
            or bg._scaduto(errore))


def estrai_con_attesa(url, info, attesa=None, pausa=None, dormi=time.sleep, attesa_gemini=None,
                      trascrizione=None):
    """Riprova ogni PAUSA secondi, con un solo avviso, se:
    - Gemini non riesce ancora a leggere il video (appena pubblicato): per ATTESA secondi;
    - Gemini Flash è occupato (503): per ATTESA_GEMINI secondi, poi GeminiOccupato.
    Quota giornaliera di Gemini finita: inutile aspettare."""
    attesa = ATTESA if attesa is None else attesa
    attesa_gemini = ATTESA_GEMINI if attesa_gemini is None else attesa_gemini
    pausa = PAUSA if pausa is None else pausa
    inizio, avvisato = time.monotonic(), {}
    try:
        return _estrai_riprovando(url, info, attesa, attesa_gemini, pausa, dormi, inizio, avvisato,
                                  trascrizione)
    finally:
        for message_id in avvisato.values():
            togli(message_id)


def _estrai_riprovando(url, info, attesa, attesa_gemini, pausa, dormi, inizio, avvisato, trascrizione=None):
    while True:
        try:
            if trascrizione:                  # testo già scaricato: si riprova con quello, non si butta
                return estrai_da_trascrizione(url, info, trascrizione=trascrizione)
            return estrai(url, info)
        except Exception as e:
            passati = time.monotonic() - inizio
            if re.search(r"PerDay|per day|daily", str(e), re.IGNORECASE):
                raise
            occupato = _occupato(e)
            limite = attesa_gemini if occupato else attesa
            if passati + pausa > limite:
                if occupato:
                    raise GeminiOccupato(f"Gemini occupato da {limite // 60} minuti") from e
                raise
            minuti = max(1, pausa // 60)
            if occupato:
                print(f"Gemini Flash occupato ({str(e)[:150]}): riprovo tra {pausa}s.")
                testo = f"⏳ Gemini è occupato: riprovo ogni {minuti} minuti per {limite // 60} minuti."
            else:
                print(f"{'Gemini' if trascrizione else 'Video'} non ancora leggibile ({type(e).__name__}): riprovo tra {pausa}s.")
                testo = (f"⏳ Gemini non riesce ancora a scrivere le notizie dalla trascrizione: riprovo ogni {minuti} "
                         f"minuti per {limite // 60} minuti." if trascrizione else
                         f"⏳ Il video non è ancora leggibile: riprovo ogni {minuti} minuti per {limite // 60} minuti.")
            if occupato not in avvisato:
                avvisato[occupato] = avviso(testo, info) or -1
            dormi(pausa)


def main(link):
    try:
        return elabora(link)
    finally:
        cancella_avvisi()


def elabora(link):
    try:
        url = video_url(link)
    except ValueError as e:
        avvisa_errore(str(link), e)
        print(e)
        return 1
    info = info_video(url)
    print(f"Video: {info['titolo'] or url} ({info['canale'] or 'canale sconosciuto'})")
    aspetta_sottotitoli(url, info)
    trascrizione = None
    if SUPADATA_ATTIVO:
        try:
            trascrizione = trascrivi_supadata(url)          # scaricata una volta sola
            if len(trascrizione.strip()) < 50:
                raise RuntimeError("trascrizione vuota")
        except Exception as e:
            trascrizione = None
            print(f"Trascrizione Supadata non riuscita ({e}): provo Gemini Flash sul video.")
    try:
        notizie = estrai_con_attesa(url, info, trascrizione=trascrizione)
    except GeminiOccupato as e:
        print(f"{e}: nessuna notizia inviata.")
        avviso(f"⚠️ Gemini è occupato da troppo tempo: non ho estratto niente. Riprova più tardi "
               f"col pulsante.<br>{html.escape(url)}", info)
        return 0          # Gemini occupato non è un errore del bot: il lavoro su GitHub resta verde
    except Exception as e:
        print(f"Gemini non è riuscito a leggere il video: {e}")
        avvisa_errore(url, e)
        return 1
    print(f"Notizie trovate: {len(notizie)}")
    notizie = rifinisci(notizie)
    return 0 if invia(prepara(notizie), url, info) else 1


if __name__ == "__main__":
    sys.exit(main(os.getenv("YOUTUBE_URL") or (sys.argv[1] if len(sys.argv) > 1 else "")))
