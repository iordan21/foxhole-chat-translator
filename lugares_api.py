"""Baixa os nomes de regiões e lugares do mapa pela API oficial da guerra do Foxhole
e grava em lugares.txt. Rode de novo quando o mapa mudar (nova guerra/atualização):
    .venv\\Scripts\\python.exe lugares_api.py
"""
import json
import re
import sys
import urllib.request
from pathlib import Path

API = "https://war-service-live.foxholeservices.com/api/worldconquest/maps"
SAIDA = Path(__file__).resolve().parent / "lugares.txt"

# A API escreve os nomes das regiões sem apóstrofo; estes são os nomes como aparecem no jogo.
CORRECOES = {
    "Allods Bight": "Allod's Bight", "Callahans Passage": "Callahan's Passage",
    "Callums Cape": "Callum's Cape", "Fishermans Row": "Fisherman's Row",
    "Kings Cage": "King's Cage", "Linn Mercy": "Linn of Mercy", "Loch Mor": "Loch Mór",
    "Morgens Crossing": "Morgen's Crossing", "Olavis Wake": "Olavi's Wake",
    "Pipers Enclave": "Piper's Enclave", "Reavers Pass": "Reaver's Pass",
    "Dead Lands": "Deadlands", "Oarbreaker": "Oarbreaker Isles",
}

# Primeiras palavras que também são palavras comuns em começo de frase: não viram apelido.
APELIDO_COMUM = {"The", "Red", "Great", "Ash", "Basin", "Drowned", "Howl", "King's", "Linn", "Loch",
                 "Reaching", "Shackled", "Speaking", "Tyrant", "Viper", "Mooring", "Tempest"}


def baixar(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def main():
    regioes, lugares = set(), set()
    for mapa in baixar(API):
        nome = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", re.sub(r"Hex$", "", mapa))
        regioes.add(CORRECOES.get(nome, nome))
        try:
            for item in baixar(f"{API}/{mapa}/static").get("mapTextItems", []):
                if item.get("text", "").strip():
                    lugares.add(item["text"].strip())
        except Exception as e:
            print("não consegui", mapa, e, file=sys.stderr)
    # Apelido: a primeira palavra da região ("Endless" = Endless Shore). Só vale escrito com maiúscula.
    apelidos = {r.split()[0] for r in regioes if " " in r} - APELIDO_COMUM
    linhas = ["# Nomes do mapa do Foxhole que NÃO devem ser traduzidos.",
              "# Nome de duas ou mais palavras: protegido sempre (maiúscula ou minúscula, com ou sem apóstrofo).",
              "# Nome de uma palavra só: protegido apenas quando escrito com letra maiúscula",
              "# (senão 'origin' ou 'anchor' numa frase normal deixariam de ser traduzidos).",
              "# Gerado por lugares_api.py; pode acrescentar nomes à mão no fim.", "",
              "# --- regiões"] + sorted(regioes) + ["", "# --- apelidos de região"] + sorted(apelidos) + \
             ["", "# --- cidades e lugares"] + sorted(lugares - regioes)
    SAIDA.write_text("\n".join(linhas) + "\n", encoding="utf-8")
    print(f"{len(regioes)} regiões, {len(apelidos)} apelidos, {len(lugares)} lugares -> {SAIDA.name}")


if __name__ == "__main__":
    main()
