import base64
import json
import os
import re
import time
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
            "message": f"Aggiunta ricetta AI: {titolo_ricetta}",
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

def estrai_testo_url(url):
    headers = {"User-Agent": "Mozilla/5.0"}
    resp = requests.get(url, headers=headers, timeout=10)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    testo = " ".join(soup.get_text(separator=" ").split())
    return testo[:8000]

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/ricette")
def api_ricette():
    return jsonify(carica_ricette())

@app.route("/api/genera", methods=["POST"])
def api_genera():
    data = request.json or {}
    richiesta = (data.get("richiesta") or "").strip()
    porzioni = int(data.get("porzioni") or 2)
    metodo = (data.get("metodo") or "mambo").strip()

    if not richiesta:
        return jsonify({"errore": "Inserisci un piatto, degli ingredienti o un link."}), 400

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return jsonify({"errore": "GEMINI_API_KEY non configurata su Render."}), 500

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
    else:
        tipo_ricetta = "tradizionale"
        regole = f"""
Sei uno chef italiano esperto di cucina tradizionale casalinga.
Strumento principale richiesto: {metodo} (es. Piano a Induzione, Forno, Friggitrice ad aria).
Regole Cucina Tradizionale:
- Nel campo "accessorio" indica l'utensile (es. "Padella antiaderente", "Pentola", "Teglia forno", "Cestello Airfryer").
- Nel campo "misurino" indica un dettaglio utile (es. "Con coperchio", "Senza coperchio", "Carta forno", "--").
- Nel campo "velocita" indica lo strumento usato in quello step (es. "Induzione", "Forno", "Airfryer", "Manuale").
- Nel campo "temperatura" indica temperatura o potenza (es. "190°C", "Potenza 6/9", "Fuoco medio", "--").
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
      "temperatura": "Potenza 7/9",
      "pc": "Gira spesso"
    }"""

    prompt = f"""
{regole}
Crea o converti la seguente richiesta in una ricetta strutturata per {porzioni} porzioni, in italiano.
Richiesta: {contenuto_sorgente}

REGOLA FONDAMENTALE:
- In OGNI step, nella "descrizione", scrivi SEMPRE la grammatura o quantità esatta di ogni ingrediente tra parentesi nel momento in cui va aggiunto (es. "Aggiungi la passata (250 g), le patate (350 g) e l'acqua calda (150 ml)"), così chi cucina non deve mai tornare indietro alla lista ingredienti.
- Categoria: scegli una tra "Primi", "Secondi", "Contorni", "Sughi & Salse", "Impasti", "Dolci", "Siciliane", "Fit & Proteici", "Veloci".

Restituisci ESCLUSIVAMENTE un oggetto JSON valido con questa struttura esatta:
{{
  "id": "slug-univoco-senza-spazi",
  "tipo": "{tipo_ricetta}",
  "titolo": "Titolo Ricetta",
  "categoria": "Primi",
  "tempo_totale": "30 min",
  "porzioni": {porzioni},
  "ingredienti": ["ingrediente 1", "ingrediente 2"],
  "step": [{esempio_step}
  ]
}}
"""

    client = genai.Client(api_key=api_key)
    ultimo_errore = ""
    for tentativo in range(3):
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json"
                ),
            )
            nuova_ricetta = json.loads(response.text)
            nuova_ricetta["tipo"] = tipo_ricetta
            slug = re.sub(r"[^a-z0-9]+", "-", nuova_ricetta.get("titolo", "ricetta").lower()).strip("-")
            ricette = carica_ricette()
            nuova_ricetta["id"] = f"{slug}-{len(ricette) + 1}"
            ricette.insert(0, nuova_ricetta)
            salva_ricette(ricette, nuova_ricetta.get("titolo", "Nuova ricetta"))
            return jsonify(nuova_ricetta)
        except Exception as e:
            ultimo_errore = str(e)
            if "503" in ultimo_errore and tentativo < 2:
                time.sleep(2)
                continue
            break

    return jsonify({"errore": f"Errore generazione AI: {ultimo_errore}"}), 500

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
