import json
import os
from flask import Flask, jsonify, render_template

app = Flask(__name__)

def carica_ricette():
    with open("ricette.json", "r", encoding="utf-8") as f:
        return json.load(f)

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/ricette")
def api_ricette():
    return jsonify(carica_ricette())

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
