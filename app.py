import base64
import json
import os
import re
import time
import urllib.parse
import requests
from bs4 import BeautifulSoup
from flask import Flask, jsonify, render_template, request
from google import genai
from google.genai import types

app = Flask(__name__)
RICETTE_FILE = "ricette.json"

def carica_ricette():
    with open(RICETTE_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def salva_su_github(contenuto_json, titolo_ricetta):
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPO")
    if not token or not repo:
        return

    url = f"https://api.github.com/repos/{repo}/contents/{RICETTE_FILE}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json"
    }
    try:
        r_get = requests.get(url, headers=headers, timeout=10)
        sha = r_get.json().get("sha") if r_get.status_code == 200 else None

        payload = {
            "message": f"Aggiornamento ricette: {titolo_ricetta}",
            "content": base64.b64encode(contenuto_json.encode("utf-8")).decode("utf-8"),
        }
        if sha:
            payload["sha"] = sha

        requests.put(url, headers=headers, json=payload, timeout=10)
    except Exception as e:
        print("Errore salvataggio GitHub:", e)

def salva_ricette(lista, titolo_ricetta="Aggiornamento"):
    contenuto = json.dumps(lista, ensure_ascii=False, indent=2)
    with open(RICETTE_FILE, "w", encoding="utf-8") as f:
        f.write(contenuto)
    salva_su_github(contenuto, titolo_ricetta)

def _trova_prima_foto_gz(query):
    url_ricerca = f"https://www.giallozafferano.it/ricerca-ricette/{urllib.parse.quote(query)}/"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        resp = requests.get(url_ricerca, headers=headers, timeout=8)
        if resp.status_code != 200:
            return ""
        soup = BeautifulSoup(resp.text, "html.parser")
        for card in soup.select("article.gz-card"):
            img_tag = card.select_one("img")
            if img_tag:
                img = (img_tag.get("data-src") or img_tag.get("src") or "").strip()
                if img.startswith("http") and any(ext in img.lower() for ext in (".jpg", ".jpeg", ".png", ".webp")):
                    return img
    except Exception as e:
        print("Errore foto GZ:", e)
    return ""

def cerca_foto_gz(query):
    query = (query or "").strip()
    if not query:
        return ""
    foto = _trova_prima_foto_gz(query)
    if foto:
        return foto

    stop = {"di", "da", "in", "con", "su", "per", "a", "e", "o", "al", "allo", "alla", "ai", "agli", "alle", "del", "della", "dei", "delle", "il", "lo", "la", "i", "gli", "le", "un", "una", "light", "fit", "proteici", "proteiche", "veloce", "veloci"}
    parole = [p for p in re.findall(r"[a-zA-ZàèéìòùÀÈÉÌÒÙ]+", query.lower()) if p not in stop and len(p) > 2]
    if len(parole) >= 2:
        foto = _trova_prima_foto_gz(" ".join(parole[:2]))
        if foto:
            return foto
    if parole:
        return _trova_prima_foto_gz(parole[0])
    return ""

def estrai_testo_url(url):
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    resp = requests.get(url, headers=headers, timeout=10)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    testo = " ".join(soup.get_text(separator=" ").split())
    return testo[:8000]

def chiama_gemini_json(prompt, temperature=None):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY non configurata su Render.")
    client = genai.Client(api_key=api_key)
    cfg_args = {"response_mime_type": "application/json"}
    if temperature is not None:
        cfg_args["temperature"] = temperature
    ultimo_errore = ""
    for tentativo in range(3):
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(**cfg_args),
            )
            return json.loads(response.text)
        except Exception as e:
            ultimo_errore = str(e)
            if "503" in ultimo_errore and tentativo < 2:
                time.sleep(2)
                continue
            break
    raise RuntimeError(ultimo_errore)

def chiama_gemini_testo(prompt):
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY non configurata su Render.")
    client = genai.Client(api_key=api_key)
    ultimo_errore = ""
    for tentativo in range(3):
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
            )
            return (response.text or "").strip()
        except Exception as e:
            ultimo_errore = str(e)
            if "503" in ultimo_errore and tentativo < 2:
                time.sleep(2)
                continue
            break
    raise RuntimeError(ultimo_errore)

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/ricette")
def api_ricette():
    ricette = carica_ricette()
    modificato = False
    for r in ricette:
        img = r.get("img") or ""
        if not img or "pollinations.ai" in img:
            foto = cerca_foto_gz(r.get("titolo", ""))
            if foto:
                r["img"] = foto
                modificato = True
            elif "pollinations.ai" in img:
                r["img"] = ""
                modificato = True
    if modificato:
        salva_ricette(ricette, "Aggiornamento foto reali GialloZafferano")
    return jsonify(ricette)

@app.route("/api/ricette/<ricetta_id>", methods=["DELETE"])
def api_elimina_ricetta(ricetta_id):
    ricette = carica_ricette()
    trovata = next((r for r in ricette if r.get("id") == ricetta_id), None)
    if not trovata:
        return jsonify({"errore": "Ricetta non trovata."}), 404
    nuove = [r for r in ricette if r.get("id") != ricetta_id]
    salva_ricette(nuove, f"Eliminata: {trovata.get('titolo', ricetta_id)}")
    return jsonify({"ok": True})

@app.route("/api/chiedi-chef", methods=["POST"])
def api_chiedi_chef():
    data = request.json or {}
    ricetta = data.get("ricetta") or {}
    domanda = (data.get("domanda") or "").strip()
    step_index = data.get("step_index")
    cronologia = data.get("cronologia") or []

    if not domanda:
        return jsonify({"errore": "Scrivi o tocca una domanda per lo Chef."}), 400

    titolo = ricetta.get("titolo", "Ricetta")
    tipo = "Cecotec Mambo Touch" if ricetta.get("tipo") != "tradizionale" else "Cucina Tradizionale (Induzione livelli 1-Boost / Forno / Airfryer / A freddo)"
    ingredienti = ", ".join(ricetta.get("ingredienti") or [])
    steps = ricetta.get("step") or []

    steps_txt = "\n".join(
        f"Step {i+1} ({s.get('titolo', '')}): {s.get('descrizione', '')} [Accessorio: {s.get('accessorio', '--')}, Dettaglio: {s.get('misurino', '--')}, Tempo: {s.get('tempo', '--')}, Vel/Strum: {s.get('velocita', '--')}, Temp/Liv: {s.get('temperatura', '--')}, PC/Mod: {s.get('pc', '--')}]"
        for i, s in enumerate(steps)
    )

    dove_si_trova = "Nella schermata iniziale degli ingredienti."
    if isinstance(step_index, int) and 0 <= step_index < len(steps):
        s_att = steps[step_index]
        dove_si_trova = f"Al passo {step_index + 1} di {len(steps)}: \"{s_att.get('titolo', '')}\" — {s_att.get('descrizione', '')}"

    storico_txt = ""
    if cronologia:
        ultimi = cronologia[-4:]
        storico_txt = "Domande precedenti su questa ricetta:\n" + "\n".join(
            f"- Utente: {m.get('q', '')}\n  Chef: {m.get('a', '')}" for m in ultimi
        )

    prompt = f"""
Sei un aiuto-chef italiano pratico e diretto che sta assistendo l'utente in cucina mentre prepara questa ricetta.
Ricetta: {titolo}
Modalità: {tipo}
Ingredienti: {ingredienti}
Passaggi completi:
{steps_txt}

Punto attuale dell'utente: {dove_si_trova}
{storico_txt}

Domanda dell'utente: {domanda}

REGOLE DI RISPOSTA:
- Rispondi in italiano, in modo chiarissimo, pratico e sintetico (MASSIMO 2-4 righe brevi).
- Niente saluti lunghi o premesse inutili: vai dritto alla soluzione pratica.
- Se parli di piano a induzione usa solo i livelli da Liv. 1 a Liv. 9 o Boost.
- Non usare markdown complesso (niente titoli o tabelle), solo testo semplice e leggibile su uno schermo da cucina.
"""
    try:
        risposta = chiama_gemini_testo(prompt)
        return jsonify({"risposta": risposta})
    except Exception as e:
        return jsonify({"errore": f"Errore Aiuto Chef: {str(e)}"}), 500

@app.route("/api/idee", methods=["POST"])
def api_idee():
    data = request.json or {}
    pasto = (data.get("pasto") or "Pranzo").strip()
    stile = (data.get("stile") or "normale").strip()
    veloce = bool(data.get("veloce"))
    metodo = (data.get("metodo") or "mambo").strip()
    escludi = data.get("escludi") or []

    if pasto in ("Colazione", "Merenda"):
        regole_pasto = """
TIPO DI PASTO (VINCOLO ASSOLUTO):
- Deve essere una vera COLAZIONE o MERENDA all'italiana: PREVALENTEMENTE DOLCE, leggera e con ingredienti semplicissimi di tutti i giorni (es. yogurt, skyr, latte, fette biscottate, pane e marmellata, miele, frutta fresca, fiocchi d'avena, biscotti, ricotta, cacao, crema di nocciole/arachidi, pancake o crepes se prevista cottura).
- DIVIETO ASSOLUTO di proporre piatti da pranzo o cena (niente pasta, riso salato, tonno, carne, pesce, insalatone, legumi o verdure salate). Al massimo 1 proposta su 5 può essere uno spuntino salato leggero da bar/merenda (es. toast semplice o pane e formaggio), le altre 4 devono essere DOLCI.
"""
    else:
        regole_pasto = f"""
TIPO DI PASTO:
- Vero {pasto.upper()} italiano (piatti salati, completi o unici, adatti a un pasto principale).
"""

    if metodo == "mambo":
        strumento_txt = "Cecotec Mambo Touch (anche Vaporiera)"
    elif "Senza cottura" in metodo:
        strumento_txt = "SENZA COTTURA / A FREDDO (nessun fornello, forno o robot: solo assemblaggio manuale a freddo)"
    else:
        strumento_txt = metodo

    stile_txt = (
        "FIT e bilanciato (più proteico, leggero, pochi zuccheri/grassi aggiunti, adatto a chi si allena ma comunque gustoso)"
        if stile == "fit"
        else "di tutti i giorni (semplice, goloso/saporito e pratico)"
    )
    tempo_txt = (
        "VINCOLO RIGIDO DI TEMPO: OGNI ricetta deve richiedere AL MASSIMO 20 minuti totali."
        if veloce
        else "Tempi realistici per la cucina di tutti i giorni."
    )
    escludi_txt = ""
    if escludi:
        elenco = "; ".join(escludi[-25:])
        escludi_txt = f"""
LISTA NERA (DIVIETO ASSOLUTO):
- NON proporre nessuno di questi piatti già mostrati: {elenco}.
- Cambia completamente ingredienti principali e combinazioni rispetto alla lista nera!
"""

    prompt = f"""
Sei uno chef italiano pratico. Proponi ESATTAMENTE 5 idee COMPLETAMENTE DIVERSE tra loro per: {pasto}.
{regole_pasto}
Stile richiesto: {stile_txt}.
Modalità / Strumento: {strumento_txt}.
{tempo_txt}
{escludi_txt}

REGOLE FONDAMENTALI:
- Usa SOLO ingredienti comuni che si trovano in qualsiasi supermercato italiano di tutti i giorni (zero ingredienti esotici, costosi o introvabili).
- Le 5 proposte devono essere ben varie tra loro (non ripetere lo stesso ingrediente protagonista in due proposte).

Restituisci ESCLUSIVAMENTE un array JSON valido di 5 oggetti con questa struttura:
[
  {{
    "titolo": "Nome del piatto",
    "tempo": "5 min",
    "ingredienti_chiave": "Ingrediente 1, ingrediente 2, ingrediente 3, ingrediente 4"
  }}
]
"""
    try:
        proposte = chiama_gemini_json(prompt, temperature=1.0)
        return jsonify(proposte)
    except Exception as e:
        return jsonify({"errore": f"Errore generazione idee: {str(e)}"}), 500

@app.route("/api/frigo", methods=["POST"])
def api_frigo():
    data = request.json or {}
    ingredienti = (data.get("ingredienti") or "").strip()
    metodo = (data.get("metodo") or "mambo").strip()
    if not ingredienti:
        return jsonify({"errore": "Inserisci almeno un ingrediente che hai in frigo."}), 400

    strumento_txt = "Cecotec Mambo Touch (anche Vaporiera)" if metodo == "mambo" else metodo
    prompt = f"""
Sei uno chef italiano. L'utente ha in frigo questi ingredienti: {ingredienti}.
Dai per scontati gli ingredienti base da dispensa (olio EVO, sale, pepe, aglio, cipolla, pasta, riso, farina, uova, burro, spezie).
Strumento scelto: {strumento_txt}.

Proponi ESATTAMENTE 3 idee di ricette italiane gustose, diverse tra loro e realistiche con questi ingredienti.
Restituisci ESCLUSIVAMENTE un array JSON valido di 3 oggetti con questa struttura:
[
  {{
    "titolo": "Nome del piatto",
    "tempo": "25 min",
    "descrizione": "Breve descrizione invitante di 1 riga."
  }}
]
"""
    try:
        proposte = chiama_gemini_json(prompt)
        return jsonify(proposte)
    except Exception as e:
        return jsonify({"errore": f"Errore proposte frigo: {str(e)}"}), 500

@app.route("/api/cerca-gz", methods=["POST"])
def api_cerca_gz():
    data = request.json or {}
    query = (data.get("query") or "").strip()
    if not query:
        return jsonify({"errore": "Scrivi cosa vuoi cercare su GialloZafferano."}), 400

    url_ricerca = f"https://www.giallozafferano.it/ricerca-ricette/{urllib.parse.quote(query)}/"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        resp = requests.get(url_ricerca, headers=headers, timeout=10)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        risultati = []
        visti = set()

        for card in soup.select("article.gz-card"):
            a = card.select_one("h2.gz-title a") or card.select_one("a[href*='ricette.giallozafferano.it']")
            if not a:
                continue
            href = a.get("href", "").strip()
            titolo = a.get_text(strip=True)
            if not href or not titolo or href in visti:
                continue
            visti.add(href)
            img_tag = card.select_one("img")
            img = ""
            if img_tag:
                img = img_tag.get("data-src") or img_tag.get("src") or ""
            risultati.append({"titolo": titolo, "url": href, "img": img})
            if len(risultati) >= 8:
                break

        if not risultati:
            for a in soup.select("a[href*='ricette.giallozafferano.it/']"):
                href = a.get("href", "").strip()
                titolo = a.get_text(strip=True)
                if len(titolo) > 5 and href not in visti and href.endswith(".html"):
                    visti.add(href)
                    risultati.append({"titolo": titolo, "url": href, "img": ""})
                    if len(risultati) >= 8:
                        break

        return jsonify(risultati)
    except Exception as e:
        return jsonify({"errore": f"Errore ricerca GialloZafferano: {str(e)}"}), 500

@app.route("/api/genera", methods=["POST"])
def api_genera():
    data = request.json or {}
    richiesta = (data.get("richiesta") or "").strip()
    porzioni = int(data.get("porzioni") or 2)
    metodo = (data.get("metodo") or "mambo").strip()
    img_fornita = (data.get("img") or "").strip()

    if not richiesta:
        return jsonify({"errore": "Inserisci un piatto, degli ingredienti o un link."}), 400

    contenuto_sorgente = richiesta
    if richiesta.startswith("http://") or richiesta.startswith("https://"):
        try:
            testo_pagina = estrai_testo_url(richiesta)
            contenuto_sorgente = f"Traduci e adatta la seguente ricetta presa dal web:\n{testo_pagina}"
        except Exception as e:
            return jsonify({"errore": f"Impossibile leggere il link: {str(e)}"}), 400

    if metodo == "mambo":
        tipo_ricetta = "mambo"
        regole = """
Sei uno chef esperto del robot da cucina Cecotec Mambo Touch (completo di Vaporiera a 2 livelli).
Regole Mambo Touch:
- Accessori possibili: "Lame", "MamboMix", "Farfalla", "Vaporiera", "Nessuno (ciotola)".
- Usa "MamboMix" per soffritti, risotti, sughi, spezzatini e tutto ciò che non va tritato.
- Usa "Vaporiera" (120°C, PC 10, acqua nella caraffa) per pesce, verdure, piatti leggeri o cotture su due livelli.
- Usa "Velocità 0" se bisogna cuocere senza rompere ingredienti delicati (es. polpette o vaporiera).
- Misurino: "Chiuso", "Appoggiato", "Senza", oppure "--".
- Potenza calorifica (pc): da "1" a "10" se c'è temperatura, altrimenti "--".
"""
        esempio_step = """
    {
      "titolo": "Titolo breve step",
      "descrizione": "Aggiungi la cipolla (1/2) e l'olio EVO (25 g) e avvia.",
      "accessorio": "MamboMix",
      "misurino": "Senza",
      "tempo": "5 min",
      "velocita": "1",
      "temperatura": "120°C",
      "pc": "7"
    }"""
    elif "Senza cottura" in metodo:
        tipo_ricetta = "tradizionale"
        regole = """
Sei uno chef italiano esperto di preparazioni veloci SENZA COTTURA (a freddo).
Regole Senza Cottura:
- Nessun uso di fornelli, forno o robot: solo preparazione manuale a freddo.
- Nel campo "accessorio" indica l'utensile (es. "Ciotola", "Tagliere e coltello", "Piatto", "Cucchiaio").
- Nel campo "misurino" indica un dettaglio utile (es. "A freddo", "In frigo 5 min", "--").
- Nel campo "velocita" scrivi sempre "Manuale".
- Nel campo "temperatura" scrivi sempre "--".
- Nel campo "pc" indica l'azione chiave (es. "Assembla", "Mescola", "Taglia", "Condisci").
"""
        esempio_step = """
    {
      "titolo": "Componi la ciotola",
      "descrizione": "Versa lo yogurt greco (170 g) nella ciotola, aggiungi i fiocchi d'avena (40 g), il miele (10 g) e le noci (15 g).",
      "accessorio": "Ciotola",
      "misurino": "A freddo",
      "tempo": "3 min",
      "velocita": "Manuale",
      "temperatura": "--",
      "pc": "Assembla"
    }"""
    else:
        tipo_ricetta = "tradizionale"
        regole = f"""
Sei uno chef italiano esperto di cucina tradizionale casalinga.
Strumento principale richiesto: {metodo} (es. Piano a Induzione, Forno, Friggitrice ad aria).
Regole Cucina Tradizionale:
- Nel campo "accessorio" indica l'utensile (es. "Padella antiaderente", "Pentola", "Teglia forno", "Cestello Airfryer").
- Nel campo "misurino" indica un dettaglio utile (es. "Con coperchio", "Senza coperchio", "Carta forno", "--").
- Nel campo "velocita" indica lo strumento usato in quello step (es. "Induzione", "Forno", "Airfryer", "Manuale").
- Nel campo "temperatura": per Piano a Induzione usa SOLO livelli da "Liv. 1" a "Liv. 9" oppure "Boost" (mai gradi o "fuoco medio"); per Forno o Friggitrice ad aria usa i gradi (es. "190°C"); altrimenti "--".
- Nel campo "pc" indica la modalità o azione chiave (es. "Ventilato", "Statico", "Gira a metà", "Mescola", "--").
"""
        esempio_step = """
    {
      "titolo": "Cottura in padella",
      "descrizione": "Scalda l'olio EVO (20 g) e aggiungi il petto di pollo (350 g) con sale e pepe.",
      "accessorio": "Padella antiaderente",
      "misurino": "Senza coperchio",
      "tempo": "8 min",
      "velocita": "Induzione",
      "temperatura": "Liv. 7",
      "pc": "Gira spesso"
    }"""

    prompt = f"""
{regole}
Crea o converti la seguente richiesta in una ricetta strutturata per {porzioni} porzioni, in italiano.
Richiesta: {contenuto_sorgente}

REGOLA FONDAMENTALE:
- In OGNI step, nella "descrizione", scrivi SEMPRE la grammatura o quantità esatta di ogni ingrediente tra parentesi nel momento in cui va aggiunto (es. "Aggiungi la passata (250 g), le patate (350 g) e l'acqua calda (150 ml)"), così chi cucina non deve mai tornare indietro alla lista ingredienti.
- Includi SEMPRE uno step finale chiaro di conclusione: se il piatto deve raffreddarsi, rassodare in frigorifero (es. budini, cheesecake, creme), riposare o essere mantecato/impiattato prima di servire, specificalo chiaramente come ultimo step.
- Categoria: scegli una tra "Primi", "Secondi", "Contorni", "Sughi & Salse", "Impasti", "Dolci", "Siciliane", "Fit & Proteici", "Veloci".
- Aggiungi un campo "img_query" in italiano con 2 parole semplici per cercare una foto simile su GialloZafferano (es. "pollo zucchine", "risotto zafferano", "pancake yogurt").

Restituisci ESCLUSIVAMENTE un oggetto JSON valido con questa struttura esatta:
{{
  "id": "slug-univoco-senza-spazi",
  "tipo": "{tipo_ricetta}",
  "titolo": "Titolo Ricetta",
  "categoria": "Primi",
  "tempo_totale": "30 min",
  "porzioni": {porzioni},
  "img_query": "2 parole in italiano",
  "ingredienti": ["ingrediente 1", "ingrediente 2"],
  "step": [{esempio_step}
  ]
}}
"""

    try:
        nuova_ricetta = chiama_gemini_json(prompt)
        nuova_ricetta["tipo"] = tipo_ricetta
        img_query = nuova_ricetta.pop("img_query", "")

        if img_fornita:
            nuova_ricetta["img"] = img_fornita
        else:
            nuova_ricetta["img"] = cerca_foto_gz(img_query) or cerca_foto_gz(nuova_ricetta.get("titolo", ""))

        slug = re.sub(r"[^a-z0-9]+", "-", nuova_ricetta.get("titolo", "ricetta").lower()).strip("-")
        ricette = carica_ricette()
        nuova_ricetta["id"] = f"{slug}-{len(ricette) + 1}"
        ricette.insert(0, nuova_ricetta)
        salva_ricette(ricette, nuova_ricetta.get("titolo", "Nuova ricetta"))
        return jsonify(nuova_ricetta)
    except Exception as e:
        return jsonify({"errore": f"Errore generazione AI: {str(e)}"}), 500

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
