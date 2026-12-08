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
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    resp = requests.get(url, headers=headers, timeout=10)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header"]):
        tag.decompose()
    testo = " ".join(soup.get_text(separator=" ").split())
    return testo[:8000]

def chiama_gemini_json(prompt):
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
                config=types.GenerateContentConfig(
                    response_mime_type="application/json"
                ),
            )
            return json.loads(response.text)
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
    return jsonify(carica_ricette())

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
        resp = requests.get(url_ricerca, headers=headers,
