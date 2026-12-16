"""Tradutor do chat do Foxhole.

Lê a área do chat na tela (OCR do Windows), traduz as linhas novas para
português e mostra numa janela por cima do jogo. Não toca em nenhum arquivo
nem na memória do Foxhole: só olha a tela, como um print.

Uso:
    TradutorFoxhole.exe  ou  tradutor.bat     abre a janela
    python tradutor.py --teste X.png [saida.txt]   roda OCR + tradução numa imagem e sai
"""
from __future__ import annotations

import asyncio
import ctypes
import difflib
import json
import os
import queue
import re
import sys
import threading
import unicodedata
import time
import tkinter as tk
import tkinter.font as tkfont
import urllib.parse
import urllib.request
from pathlib import Path

import mss
from PIL import Image, ImageOps, ImageTk

from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapDecoder
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

import shutil
import subprocess
import base64
import webbrowser

VERSAO = "1.1.3"
REPO = "iordan21/foxhole-chat-translator"

EMPACOTADO = getattr(sys, "frozen", False)          # rodando como TradutorFoxhole.exe
# Arquivos que vão junto: dentro do .exe (extraídos pelo PyInstaller) ou a pasta do projeto.
PASTA = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
# O que o programa grava (config) e o que você pode editar (glossário, lugares) fica aqui,
# porque o .exe não consegue gravar dentro de si mesmo.
DADOS = Path(os.environ.get("APPDATA", Path.home())) / "TradutorFoxhole"
DADOS.mkdir(parents=True, exist_ok=True)
# TRADUTOR_CONFIG permite testar com outro arquivo sem mexer na sua configuração.
CONFIG = Path(os.environ.get("TRADUTOR_CONFIG", DADOS / "config.json"))
CONFIG_ANTIGO = [Path(sys.executable).parent / "config.json", Path(__file__).resolve().parent / "config.json"]


def ler_texto(arquivo: Path) -> str:
    """Lê um arquivo que você pode ter editado: aceita UTF-8 (com ou sem BOM) e o ANSI
    do Bloco de Notas, que antes fazia o programa nem abrir."""
    dados = arquivo.read_bytes()
    try:
        return dados.decode("utf-8-sig")
    except UnicodeDecodeError:
        return dados.decode("cp1252", errors="replace")


def _chave_linha(linha: str, exata: bool) -> str:
    """O que identifica uma linha: o termo antes do '=' (glossário) ou o nome (lugares)."""
    linha = linha.strip()
    if not linha or linha.startswith("#"):
        return ""
    chave = linha.split("=", 1)[0].strip() if "=" in linha else linha
    return chave if exata else chave.lower()


def juntar_novos(fabrica: Path, destino: Path, exata: bool) -> int:
    """Acrescenta no arquivo do usuário as linhas de fábrica que ele ainda não tem,
    sem tocar no que ele escreveu ou mudou."""
    if not fabrica.exists() or not destino.exists():
        return 0
    tem = {_chave_linha(l, exata) for l in ler_texto(destino).splitlines()}
    novas, vistas = [], set()
    for l in fabrica.read_text(encoding="utf-8").splitlines():
        k = _chave_linha(l, exata)
        if k and k not in tem and k not in vistas:
            novas.append(l.strip())
            vistas.add(k)
    if novas:
        # Regrava inteiro em UTF-8: acrescentar UTF-8 num arquivo ANSI misturaria os dois.
        destino.write_text(ler_texto(destino).rstrip("\n") + f"\n\n# --- novos na versão {VERSAO}\n"
                           + "\n".join(novas) + "\n", encoding="utf-8")
    return len(novas)


TERMOS_NOVOS = 0   # quantos termos a atualização acrescentou (aparece como aviso)


def _arquivo_editavel(nome: str, exata: bool) -> Path:
    """No .exe: copia o arquivo de fábrica para DADOS na primeira vez e usa a cópia
    (assim você pode editar). A cada versão nova, junta os termos novos de fábrica.
    Rodando pelo .py: usa o da pasta do projeto."""
    global TERMOS_NOVOS
    if not EMPACOTADO:
        return PASTA / nome
    destino = DADOS / nome
    marca = DADOS / f".versao-{nome}"
    if not destino.exists() and (PASTA / nome).exists():
        shutil.copyfile(PASTA / nome, destino)
        marca.write_text(VERSAO, encoding="utf-8")
    elif not marca.exists() or marca.read_text(encoding="utf-8").strip() != VERSAO:
        # Só uma vez por versão: se você apagar um termo de propósito, ele não volta sozinho.
        TERMOS_NOVOS += juntar_novos(PASTA / nome, destino, exata)
        marca.write_text(VERSAO, encoding="utf-8")
    return destino


GLOSSARIO = _arquivo_editavel("glossario.txt", exata=True)   # "AT" e "at" são termos diferentes
LUGARES = _arquivo_editavel("lugares.txt", exata=False)
RESPOSTAS = _arquivo_editavel("respostas.txt", exata=False)  # respostas curtas em português

# Primeira vez com a config nova: traz a área do chat e a posição que você já tinha.
if "TRADUTOR_CONFIG" not in os.environ and not CONFIG.exists():
    for antigo in CONFIG_ANTIGO:
        if antigo.exists():
            shutil.copyfile(antigo, CONFIG)
            break

INTERVALO = 1.2          # segundos entre uma leitura e outra
PARECIDO = 0.86          # quão parecida uma linha precisa ser para contar como "já vista"
RECENTE = 8              # leituras da tela em que "parecida" ainda pode ser a mesma linha lida torta
LEMBRAR = 300            # quantas linhas antigas guardar para não traduzir de novo

# Faz as coordenadas do Tk baterem com os pixels reais da tela (escala do Windows).
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass


# ---------------------------------------------------------------- config

def ler_config() -> dict:
    if CONFIG.exists():
        try:
            return json.loads(CONFIG.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def salvar_config(cfg: dict) -> None:
    CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def ler_glossario() -> list[tuple[re.Pattern, str]]:
    regras = []
    if not GLOSSARIO.exists():
        return regras
    for linha in ler_texto(GLOSSARIO).splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        termo, troca = (p.strip() for p in linha.split("=", 1))
        if termo and termo.lower() != troca.lower():
            # Termo escrito TODO EM MAIÚSCULA só vale em maiúscula ("AT" = antitanque, "at" não).
            flags = 0 if termo.isupper() and len(termo) <= 4 else re.I
            regras.append((re.compile(rf"(?<![\w']){re.escape(termo)}(?![\w'])", flags), troca))
    return regras


# ---------------------------------------------------------------- nomes do mapa

MARCA = "ZQX{}Q"   # o Google deixa esse marcador intacto (testado)


def _padrao_nome(nome: str) -> str:
    """Aceita o nome com ou sem apóstrofo e com ou sem acento (Loch Mór / Loch Mor)."""
    partes = []
    for c in nome:
        base = unicodedata.normalize("NFD", c)[0]
        if c in "'’":
            partes.append("['’]?")
        elif c.isspace():
            partes.append(r"\s+")
        elif base != c:
            partes.append(f"[{re.escape(c)}{re.escape(base)}]")
        else:
            partes.append(re.escape(c))
    return "".join(partes)


def ler_lugares() -> list[re.Pattern]:
    """Nomes de duas ou mais palavras valem com qualquer maiúscula/minúscula;
    nomes de uma palavra só valem escritos com maiúscula (senão 'origin' numa frase
    normal deixaria de ser traduzido)."""
    if not LUGARES.exists():
        return []
    compostos, simples = [], []
    for linha in ler_texto(LUGARES).splitlines():
        nome = linha.strip()
        if nome and not nome.startswith("#"):
            (compostos if " " in nome else simples).append(nome)

    def juntar(nomes):
        nomes = sorted(set(nomes), key=len, reverse=True)  # o mais comprido primeiro
        return r"(?<![\w'’])(?:" + "|".join(_padrao_nome(n) for n in nomes) + r")(?![\w'’])"

    regras = []
    if compostos:
        regras.append(re.compile(juntar(compostos), re.I))
    if simples:
        regras.append(re.compile(juntar(simples)))
    return regras


_lugares: list[re.Pattern] | None = None

# Lugares do mapa que também são palavra comum em inglês. No começo da frase a maiúscula
# não prova que é o lugar ("Climb the hill", "Escape now"), então ali eles são traduzidos.
PALAVRA_COMUM = {"anchor", "arise", "bronze", "climb", "endless", "escape", "exile", "gold", "hush",
                 "linger", "longing", "lookout", "mute", "perish", "reflection", "rip", "savages",
                 "sentry", "sever", "silver", "stem", "stray", "tear", "terra", "vessel",
                 "weathered", "wound"}


def proteger(texto: str) -> tuple[str, list[str]]:
    """Troca os nomes do mapa por marcadores antes de traduzir."""
    global _lugares
    if _lugares is None:
        _lugares = ler_lugares()
    guardados: list[str] = []

    def guardar(m):
        comeco = not m.string[:m.start()].strip() or m.string[:m.start()].rstrip()[-1] in ".!?"
        if comeco and m.group(0).lower() in PALAVRA_COMUM:
            return m.group(0)
        guardados.append(m.group(0))
        return MARCA.format(len(guardados))

    for regra in _lugares:
        texto = regra.sub(guardar, texto)
    return texto, guardados


def devolver(texto: str, guardados: list[str]) -> str:
    for i, nome in enumerate(guardados, 1):
        texto = re.sub(MARCA.format(i), lambda _m, n=nome: n, texto, flags=re.I)
    return texto


def traduzir_protegido(texto: str, para: str = "pt", de: str = "auto") -> tuple[str, str]:
    protegido, guardados = proteger(texto)
    traducao, idioma = traduzir(protegido, para=para, de=de)
    return devolver(traducao, guardados), idioma


# ---------------------------------------------------------------- a sua resposta

ABREVIACOES = {"vc": "você", "vcs": "vocês", "tb": "também", "tbm": "também", "pq": "porque",
               "blz": "beleza", "vlw": "obrigado", "agr": "agora", "cade": "cadê", "hj": "hoje",
               # sem acento o Google entende outra coisa ("caminhao" virava "walk")
               "caminhao": "caminhão", "caminhoes": "caminhões", "nao": "não", "ta": "está",
               "tao": "estão", "municao": "munição", "medico": "médico", "ingles": "inglês",
               "ate": "até", "ja": "já", "so": "só", "la": "lá", "voce": "você"}
_respostas: dict[str, str] | None = None


def _simplificar(texto: str) -> str:
    """'Não tem!' e 'nao tem' viram a mesma coisa; o '?' fica, porque muda o sentido."""
    texto = "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if not unicodedata.combining(c))
    pergunta = texto.rstrip(" .!").endswith("?")
    return " ".join(texto.strip(" .!?").split()) + ("?" if pergunta else "")


def ler_respostas() -> dict[str, str]:
    if not RESPOSTAS.exists():
        return {}
    pares = (l.split("=", 1) for l in ler_texto(RESPOSTAS).splitlines()
             if "=" in l and not l.strip().startswith("#"))
    return {_simplificar(a): b.strip() for a, b in pares if b.strip()}


def _tem_existe(texto: str) -> str:
    """'tem bmats na base' saía 'has bmats on the base'. Quando o inglês vem torto assim
    (ou vira pergunta sem você ter perguntado), troca o 'tem' por 'há', que o Google entende."""
    if texto.rstrip().endswith("?") or not re.match(r"tem\s+(?!que\b|de\b|como\b)", texto, re.I):
        return texto
    ingles = traduzir_protegido(texto, para="en", de="pt")[0]
    if re.match(r"((he|she|it)\s+)?has\b|(is|are) there\b|do(es)? ", ingles, re.I):
        return re.sub(r"^tem\b", "há", texto, flags=re.I)
    return texto


def traduzir_resposta(texto: str, para: str, origem: str) -> str:
    """Traduz o que você escreveu. A origem é o seu idioma, e não 'adivinhe': em frase
    curta o Google erra ('tem' e 'sim' ele acha que são inglês e devolve sem traduzir)."""
    global _respostas
    if mesmo_idioma(origem, para):
        return traduzir_protegido(texto, para=para)[0]
    if mesmo_idioma(origem, "pt"):
        if _respostas is None:
            _respostas = ler_respostas()
        pronta = _respostas.get(_simplificar(texto))
        if pronta:
            return pronta if mesmo_idioma(para, "en") else traduzir(pronta, para=para, de="en")[0]
        texto = re.sub(r"\w+", lambda m: ABREVIACOES.get(m.group(0).lower(), m.group(0)), texto)
        texto = _tem_existe(texto)
    return traduzir_protegido(texto, para=para, de=origem)[0]


# ---------------------------------------------------------------- OCR

CJK = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
CIRILICO = re.compile(r"[Ѐ-ӿ]")
# Letras cirílicas que não se parecem com nenhuma latina. O leitor de russo às vezes
# "lê" um B ou um T de uma frase inglesa como cirílico; essas aqui ele não inventa.
CIRILICO_SO = re.compile(r"[бвгдёжзийклмнптфцчшщъыьэюяБГДЁЖЗИЙЛПФЦЧШЩЪЫЬЭЮЯ]")


def _motor(tags) -> OcrEngine | None:
    for tag in tags:
        lang = Language(tag)
        if OcrEngine.is_language_supported(lang):
            return OcrEngine.try_create_from_language(lang)
    return None


def criar_ocrs() -> dict[str, OcrEngine]:
    """Um leitor por alfabeto. O do Windows só lê um idioma por vez, então o chat
    passa pelos três e cada linha fica com o leitor que entende o alfabeto dela.
    Russo e chinês só entram se o pacote de OCR deles estiver instalado."""
    motores = {}
    latino = _motor(("en-US", "en-GB")) or OcrEngine.try_create_from_user_profile_languages()
    if latino:
        motores["latino"] = latino
    ru = _motor(("ru-RU", "ru"))
    if ru:
        motores["russo"] = ru
    zh = _motor(("zh-Hans-CN", "zh-CN", "zh-Hans", "zh-Hant-TW", "zh-TW", "zh-Hant"))
    if zh:
        motores["chines"] = zh
    return motores


PACOTES_OCR = {"en-US": ("inglês", ("en-US", "en-GB")),
               "ru-RU": ("russo", ("ru-RU", "ru")),
               "zh-CN": ("chinês", ("zh-Hans-CN", "zh-CN", "zh-Hans"))}


def pacotes_faltando() -> list[str]:
    """Pacotes de OCR do Windows que não estão instalados (ex.: ['ru-RU', 'zh-CN'])."""
    return [tag for tag, (_, tags) in PACOTES_OCR.items()
            if not any(OcrEngine.is_language_supported(Language(t)) for t in tags)]


def instalar_pacotes(tags: list[str]) -> bool:
    """Instala os pacotes de OCR. O Windows pede permissão de Administrador (UAC).
    Espera terminar. Devolve False se a permissão foi negada ou deu erro."""
    comandos = "; ".join(f"Add-WindowsCapability -Online -Name 'Language.OCR~~~{t}~0.0.1.0'" for t in tags)
    interno = base64.b64encode(comandos.encode("utf-16-le")).decode()
    externo = ("Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
               f"-ArgumentList '-NoProfile','-EncodedCommand','{interno}'")
    r = subprocess.run(["powershell", "-NoProfile", "-Command", externo],
                       creationflags=0x08000000, capture_output=True)  # CREATE_NO_WINDOW
    return r.returncode == 0


def descrever(motores: dict[str, OcrEngine]) -> str:
    partes = [motores["latino"].recognizer_language.language_tag if "latino" in motores else "sem inglês"]
    partes.append(motores["russo"].recognizer_language.language_tag if "russo" in motores else "sem russo")
    partes.append(motores["chines"].recognizer_language.language_tag if "chines" in motores else "sem chinês")
    return "OCR: " + ", ".join(partes)


def eh_chines(texto: str) -> bool:
    # O leitor de chinês às vezes inventa um ou dois ideogramas no meio de uma
    # frase inglesa; só conta como chinês se tiver ideograma de sobra.
    cjk = len(CJK.findall(texto))
    latinas = len(re.findall(r"[A-Za-z]", texto))
    return cjk >= 2 and cjk * 2 >= latinas


def tirar_espacos_cjk(texto: str) -> str:
    """O leitor de chinês devolve '我 们 需 要'; chinês não usa espaço entre ideogramas."""
    pont = "\uff1a\uff0c\u3002\uff01\uff1f"
    return re.sub(rf"(?<=[\u3400-\u9fff{pont}])\s+(?=[\u3400-\u9fff{pont}])", "", texto)


def eh_russo(texto: str) -> bool:
    letras = [c for c in texto if c.isalpha()]
    cir = len(CIRILICO.findall(texto))
    return len(CIRILICO_SO.findall(texto)) >= 2 and letras and cir / len(letras) >= 0.4


def preparar(img: Image.Image) -> Image.Image:
    """Chat do Foxhole é letra clara em fundo escuro e fonte pequena:
    aumenta 2x e inverte para letra escura em fundo claro, que o OCR lê melhor."""
    img = img.convert("L")
    img = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
    img = ImageOps.autocontrast(img, cutoff=1)
    return ImageOps.invert(img)


def _caixa(linha) -> tuple[float, float, float]:
    """(topo, base, borda direita) da linha na imagem, pelas caixas das palavras."""
    caixas = [w.bounding_rect for w in linha.words]
    return (min(c.y for c in caixas), max(c.y + c.height for c in caixas),
            max(c.x + c.width for c in caixas))


def _mesma_altura(a, b) -> bool:
    meio = (a[0] + a[1]) / 2
    return b[0] <= meio <= b[1]


async def ler_linhas(motores: dict[str, OcrEngine], img: Image.Image) -> list[tuple[str, float]]:
    """Linhas de cima para baixo, cada uma com a borda direita em pixels."""
    import io
    buf = io.BytesIO()
    preparar(img).save(buf, format="PNG")
    stream = InMemoryRandomAccessStream()
    escritor = DataWriter(stream)
    escritor.write_bytes(buf.getvalue())
    await escritor.store_async()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()

    lidas = {}
    for nome, motor in motores.items():
        resultado = await motor.recognize_async(bitmap)
        lidas[nome] = [(_caixa(l), l.text.strip()) for l in resultado.lines
                       if l.text.strip() and l.words]

    # Primeiro as linhas em chinês e russo (cada leitor só fica com o alfabeto dele),
    # depois o leitor latino preenche as alturas que sobraram.
    escolhidas = []
    for nome, teste in (("chines", eh_chines), ("russo", eh_russo)):
        for caixa, texto in lidas.get(nome, []):
            if teste(texto) and not any(_mesma_altura(caixa, c) for c, _ in escolhidas):
                escolhidas.append((caixa, tirar_espacos_cjk(texto) if nome == "chines" else texto))
    for caixa, texto in lidas.get("latino", []):
        if not any(_mesma_altura(caixa, c) or _mesma_altura(c, caixa) for c, _ in escolhidas):
            escolhidas.append((caixa, texto))
    escolhidas.sort(key=lambda x: x[0][0])
    return [(t, c[2]) for c, t in escolhidas]


def separar(linha: str) -> tuple[str, str, str] | None:
    """Se a linha começa uma mensagem, devolve (nome, canal, mensagem).
    Formato do Foxhole: '[Weathered Expanse (Logi)] [Randers]: texto'."""
    linha = re.sub(r"^[^\[\s]{1,2}\s+(?=\[)", "", linha)  # sujeira do OCR antes do '['
    m = re.match(r"^(\[.{1,90}?)[:：]\s*(.*)$", linha)
    if m:
        cab, msg = m.groups()
        c = re.search(r"\(([^()\[\]]{1,20})\)\s*\]", cab)
        canal = c.group(1).strip() if c else ""
        partes = re.split(r"[\]\)]\s+\[", cab)
        if len(partes) > 1:
            nome = partes[-1]
        else:
            pedacos = [p for p in re.split(r"\]\s*", cab.lstrip("[")) if p.strip()]
            nome = pedacos[-1] if pedacos else cab
        nome = nome.strip().rstrip("]) ").strip()
        return nome, canal, msg
    m = re.match(r"^([^\s:：\[\]]{1,30}(?:\s[^\s:：\[\]]{1,30})?)[:：]\s*(.+)$", linha)
    if m:
        return m.group(1), "", m.group(2)
    return None


def agrupar(linhas: list[tuple[str, float]]) -> list[tuple[str, str, str]]:
    """Junta as linhas em mensagens (nome, canal, texto). Uma linha sem cabeçalho só é
    continuação se a de cima chegou perto da borda direita (quebrou por falta de espaço);
    senão é uma linha solta, normalmente aviso do jogo ('fulano matou ...')."""
    if not linhas:
        return []
    limite = 0.8 * max(d for _, d in linhas)
    msgs: list[list[str]] = []
    direita_ant = 0.0
    for i, (texto, direita) in enumerate(linhas):
        sep = separar(texto)
        if sep:
            msgs.append(list(sep))
        elif msgs and direita_ant >= limite:
            msgs[-1][2] += " " + texto
        elif i == 0:
            pass  # linha sem nome no topo: o começo da mensagem já saiu da área, está cortada
        else:
            msgs.append(["", "", texto])
        direita_ant = direita
    return [tuple(m) for m in msgs]


def normalizar(s: str) -> str:
    # \w do Python pega letra de qualquer alfabeto (chinês, cirílico...)
    return re.sub(r"[\W_]", "", s.lower())


# ---------------------------------------------------------------- tradução

_cache: dict[tuple[str, str, str], tuple[str, str]] = {}
_castigo: dict[str, float] = {}   # serviço que falhou fica de fora até esse horário
servico_atual = ""                 # o último que respondeu (aparece no rodapé)


def _baixar_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=6) as r:
        return json.loads(r.read().decode("utf-8"))


def _google(texto, para, de):
    dados = _baixar_json("https://translate.googleapis.com/translate_a/single?client=gtx&dt=t"
                         f"&sl={de}&tl={para}&q={urllib.parse.quote(texto)}")
    traducao = "".join(p[0] for p in dados[0] if p and p[0])
    idioma = dados[2] if len(dados) > 2 and isinstance(dados[2], str) else de
    return traducao, idioma


def _google2(texto, para, de):
    dados = _baixar_json("https://clients5.google.com/translate_a/t?client=dict-chrome-ex"
                         f"&sl={de}&tl={para}&q={urllib.parse.quote(texto)}")
    item = dados[0]
    if isinstance(item, list):
        return item[0], (item[1] if len(item) > 1 else de)
    return item, de


def _mymemory(texto, para, de):
    origem = "Autodetect" if de == "auto" else de
    destino = {"pt": "pt-BR"}.get(para, para)
    dados = _baixar_json("https://api.mymemory.translated.net/get?"
                         f"q={urllib.parse.quote(texto)}&langpair={origem}|{destino}")
    if dados.get("quotaFinished") or int(dados.get("responseStatus", 200)) != 200:
        raise RuntimeError(dados.get("responseDetails") or "cota do MyMemory acabou")
    rd = dados["responseData"]
    return rd["translatedText"], rd.get("detectedLanguage") or de


SERVICOS = [("Google", _google), ("Google 2", _google2), ("MyMemory", _mymemory)]


def _idioma_curto(idioma: str) -> str:
    idioma = (idioma or "?").strip()
    return idioma if idioma.lower().startswith("zh") else idioma.split("-")[0].lower()


def traduzir(texto: str, para: str = "pt", de: str = "auto") -> tuple[str, str]:
    """Devolve (tradução, idioma detectado). Tenta o Google; se falhar, os reservas."""
    global servico_atual
    chave = (texto, para, de)
    if chave in _cache:
        return _cache[chave]
    erro: Exception | None = None
    for nome, servico in SERVICOS:
        if _castigo.get(nome, 0) > time.time():
            continue
        try:
            traducao, idioma = servico(texto, para, de)
            if not traducao:
                raise RuntimeError("resposta vazia")
        except Exception as e:
            erro = e
            _castigo[nome] = time.time() + 60
            continue
        servico_atual = nome
        resultado = (traducao, _idioma_curto(idioma))
        _cache[chave] = resultado
        if len(_cache) > 3000:
            _cache.clear()
        return resultado
    raise erro or RuntimeError("todos os tradutores estão fora agora")


def mesmo_idioma(a: str, b: str) -> bool:
    return (a or "").split("-")[0].lower() == (b or "").split("-")[0].lower()


def traduzir_mensagem(nome: str, canal: str, msg: str, glossario, para: str = "pt") -> dict | None:
    if not msg.strip():
        return None  # só um "Nome:" sem mensagem, geralmente lixo do OCR
    msg_limpa, guardados = proteger(msg)  # nomes do mapa primeiro, para o glossário não mexer neles
    for padrao, troca in glossario:
        msg_limpa = padrao.sub(troca, msg_limpa)
    base = {"tipo": "msg", "nome": nome, "canal": canal, "original": msg}
    try:
        traducao, idioma = traduzir(msg_limpa, para=para)
        traducao = devolver(traducao, guardados)
    except Exception as e:
        return base | {"traducao": f"(erro ao traduzir: {e})", "idioma": "?", "erro": True}
    if idioma != "?" and mesmo_idioma(idioma, para):
        if not nome:
            return None  # linha solta já no seu idioma = aviso do próprio jogo
        traducao = msg
    return base | {"traducao": traducao, "idioma": idioma}


# ---------------------------------------------------------------- leitor (thread)

class Leitor(threading.Thread):
    def __init__(self, saida: queue.Queue):
        super().__init__(daemon=True)
        self.saida = saida
        self.area: dict | None = None
        self.pausado = False
        self.vistos: list[dict] = []  # {"nome", "textos": formas já lidas, "quando"}
        self.leitura = 0
        self.sem_rede = False
        self.glossario = ler_glossario()
        self.destino = "pt"          # para qual idioma traduzir
        self.recarregar = False      # recria os leitores de OCR (depois de instalar pacotes)

    def novas(self, mensagens: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
        """Das mensagens que estão na tela agora, quais ainda não foram traduzidas.

        O OCR lê a mesma linha um pouco diferente a cada vez, então "parecida" precisa
        contar como a mesma. Mas "north bridge" e "south bridge" também são parecidas.
        O que separa os dois casos: cada linha da tela só pode ser UMA mensagem já vista.
        Se a antiga continua na tela, a parecida que apareceu é outra."""
        if mensagens:
            self.leitura += 1  # com o chat fechado a contagem para
        agora = self.leitura
        usadas: set[int] = set()
        faltam = []
        for m in mensagens:                       # 1º: as iguais
            nome, texto = normalizar(m[0]), normalizar(m[2])
            if len(nome + texto) < 2:
                continue
            for v in self.vistos:
                if id(v) not in usadas and v["nome"] == nome and texto in v["textos"]:
                    usadas.add(id(v))
                    v["quando"] = agora
                    break
            else:
                faltam.append((m, nome, texto))
        novas = []
        for m, nome, texto in faltam:             # 2º: as parecidas, só com as que sobraram
            for v in self.vistos:
                if id(v) in usadas or agora - v["quando"] > RECENTE:
                    continue
                if self._parecida(nome, texto, v):
                    usadas.add(id(v))
                    v["quando"] = agora
                    v["textos"] = (v["textos"] + [texto])[-8:]
                    v["nome"] = nome or v["nome"]
                    break
            else:
                novas.append(m)
        return novas

    @staticmethod
    def _parecida(nome: str, texto: str, v: dict) -> bool:
        a = nome + texto
        for t in v["textos"]:
            b = v["nome"] + t
            if difflib.SequenceMatcher(None, b, a).ratio() >= PARECIDO or (len(a) >= 8 and a in b):
                return True
        return False

    def lembrar(self, m: tuple[str, str, str]) -> None:
        self.vistos.append({"nome": normalizar(m[0]), "textos": [normalizar(m[2])], "quando": self.leitura})
        del self.vistos[:-LEMBRAR]

    def run(self):
        asyncio.run(self._laco())

    async def _laco(self):
        motores = criar_ocrs()
        self.saida.put(("status", descrever(motores)))
        self.saida.put(("faltando", pacotes_faltando()))
        with mss.mss() as tela:
            while True:
                await asyncio.sleep(INTERVALO)
                if self.recarregar:
                    self.recarregar = False
                    motores = criar_ocrs()
                    self.saida.put(("status", descrever(motores)))
                if self.pausado or not self.area:
                    continue
                try:
                    shot = tela.grab(self.area)
                    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    mensagens = agrupar(await ler_linhas(motores, img))
                except Exception as e:
                    self.saida.put(("status", f"erro no OCR: {e}"))
                    continue
                try:
                    self._traduzir_novas(mensagens)
                except Exception as e:  # uma mensagem estranha não pode parar o tradutor
                    self.saida.put(("status", f"erro: {e}"))

    def _traduzir_novas(self, mensagens):
        for m in self.novas(mensagens):
            traduzida = traduzir_mensagem(*m, self.glossario, para=self.destino)
            if traduzida and traduzida.get("erro"):
                # Não marca como vista: tenta de novo enquanto ela estiver na tela.
                if not self.sem_rede:
                    self.sem_rede = True
                    self.saida.put(("aviso", "Sem conexão com os tradutores. Vou continuar tentando."))
                return
            self.sem_rede = False
            self.lembrar(m)
            if traduzida:
                self.saida.put(("msg", traduzida))


# ---------------------------------------------------------------- escolher área

def escolher_area(raiz: tk.Tk) -> dict | None:
    """Tira um print da tela inteira e deixa você arrastar um retângulo no chat."""
    with mss.mss() as tela:
        mon = tela.monitors[0]  # todos os monitores juntos
        shot = tela.grab(mon)
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    escuro = Image.blend(img, Image.new("RGB", img.size, "black"), 0.35)

    janela = tk.Toplevel(raiz)
    janela.overrideredirect(True)
    janela.geometry(f"{mon['width']}x{mon['height']}+{mon['left']}+{mon['top']}")
    janela.attributes("-topmost", True)
    foto = ImageTk.PhotoImage(escuro)
    tela_c = tk.Canvas(janela, highlightthickness=0, cursor="crosshair")
    tela_c.pack(fill="both", expand=True)
    tela_c.create_image(0, 0, image=foto, anchor="nw")
    tela_c.create_text(mon["width"] // 2, 40, fill="white", font=("Segoe UI", 16, "bold"),
                       text="Arraste um retângulo em volta do CHAT do Foxhole   (Esc cancela)")
    estado = {"ini": None, "ret": None, "area": None}

    def apertou(e):
        estado["ini"] = (e.x, e.y)
        estado["ret"] = tela_c.create_rectangle(e.x, e.y, e.x, e.y, outline="#ffcc00", width=2)

    def arrastou(e):
        if estado["ret"]:
            x0, y0 = estado["ini"]
            tela_c.coords(estado["ret"], x0, y0, e.x, e.y)

    def soltou(e):
        if not estado["ini"]:
            return
        x0, y0 = estado["ini"]
        x1, y1 = e.x, e.y
        l, t = min(x0, x1), min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        if w > 40 and h > 20:
            estado["area"] = {"left": l + mon["left"], "top": t + mon["top"], "width": w, "height": h}
        janela.destroy()

    tela_c.bind("<ButtonPress-1>", apertou)
    tela_c.bind("<B1-Motion>", arrastou)
    tela_c.bind("<ButtonRelease-1>", soltou)
    janela.bind("<Escape>", lambda e: janela.destroy())
    janela.focus_force()
    janela.foto = foto
    raiz.wait_window(janela)
    return estado["area"]


# ---------------------------------------------------------------- janela

RESPONDER = {"EN": "en", "RU": "ru", "ZH": "zh-CN", "ES": "es", "PT": "pt", "FR": "fr", "DE": "de"}  # idioma da sua frase
# Para qual idioma o chat é traduzido.
DESTINOS = {"Português": "pt", "English": "en", "Español": "es", "Русский": "ru", "中文": "zh-CN",
            "Français": "fr", "Deutsch": "de", "Polski": "pl", "Українська": "uk", "Türkçe": "tr"}


def _numero_versao(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def checar_versao(fila: queue.Queue) -> None:
    """Pergunta ao GitHub qual é a última versão. Só avisa; não baixa nada."""
    try:
        dados = _baixar_json(f"https://api.github.com/repos/{REPO}/releases/latest")
        nova = dados.get("tag_name", "").lstrip("v")
        if nova and _numero_versao(nova) > _numero_versao(VERSAO):
            fila.put(("versao", (nova, dados.get("html_url") or f"https://github.com/{REPO}/releases")))
    except Exception:
        pass  # sem internet ou GitHub fora: fica quieto

FUNDO = "#14161a"
TEXTO = "#e8e8e8"
APAGADO = "#8a8f98"
NOME = "#ffcc66"

SOME_EM = 25          # padrão: segundos que uma mensagem fica no modo discreto
MAX_DISCRETO = 4      # padrão: quantas mensagens o modo discreto mostra no máximo
SEM_CANAL = "(sem canal)"
OPCOES_TEMPO = (10, 15, 25, 40, 60)
OPCOES_QUANTAS = (2, 3, 4, 6, 8)
OPCOES_FONTE = (9, 10, 11, 12, 14)

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
VK_RETURN, VK_CONTROL = 0x0D, 0x11
ATALHOS = {1: ("Ctrl+Alt+T", MOD_CONTROL | MOD_ALT, ord("T")),   # abrir para responder
           2: ("Ctrl+Alt+H", MOD_CONTROL | MOD_ALT, ord("H")),   # esconder / mostrar
           3: ("Ctrl+Enter", MOD_CONTROL, VK_RETURN)}            # traduzir e enviar no chat do jogo
ENVIAR_NO_JOGO = 3

from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x80000, 0x20
WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80, 0x08000000

# Tipos de 64 bits para as funções de área de transferência e processo.
user32.GetClipboardData.restype = ctypes.c_void_p
user32.SetClipboardData.argtypes = (wintypes.UINT, ctypes.c_void_p)
user32.SetClipboardData.restype = ctypes.c_void_p
user32.GetForegroundWindow.restype = wintypes.HWND
kernel32.GlobalAlloc.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = (ctypes.c_void_p,)
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = (ctypes.c_void_p,)
kernel32.OpenProcess.restype = ctypes.c_void_p
kernel32.QueryFullProcessImageNameW.argtypes = (ctypes.c_void_p, wintypes.DWORD,
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)

PROCESSOS_JOGO = ("war-win64-shipping.exe",)   # o Foxhole


# ---------------------------------------------------------------- teclado e área de transferência

def _abrir_clip() -> bool:
    for _ in range(25):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.01)
    return False


def ler_clip() -> str:
    if not _abrir_clip():
        return ""
    try:
        h = user32.GetClipboardData(13)  # CF_UNICODETEXT
        if not h:
            return ""
        p = kernel32.GlobalLock(h)
        try:
            return ctypes.wstring_at(p) if p else ""
        finally:
            kernel32.GlobalUnlock(h)
    finally:
        user32.CloseClipboard()


def escrever_clip(texto: str) -> bool:
    if not _abrir_clip():
        return False
    try:
        user32.EmptyClipboard()
        if texto:
            dados = ctypes.create_unicode_buffer(texto)
            h = kernel32.GlobalAlloc(0x0002, ctypes.sizeof(dados))  # GMEM_MOVEABLE
            p = kernel32.GlobalLock(h)
            ctypes.memmove(p, dados, ctypes.sizeof(dados))
            kernel32.GlobalUnlock(h)
            user32.SetClipboardData(13, h)
        return True
    finally:
        user32.CloseClipboard()


def apertar(*teclas: int) -> None:
    """Aperta as teclas em ordem e solta na ordem inversa (ex.: Ctrl, A = Ctrl+A)."""
    for vk in teclas:
        user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), 0, 0)
        time.sleep(0.015)
    for vk in reversed(teclas):
        user32.keybd_event(vk, user32.MapVirtualKeyW(vk, 0), 0x2, 0)  # KEYEVENTF_KEYUP
        time.sleep(0.015)


def esperar_soltar(*teclas: int, limite: float = 1.5) -> None:
    fim = time.time() + limite
    while time.time() < fim and any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in teclas):
        time.sleep(0.01)


def processo_da_frente() -> str:
    hwnd = user32.GetForegroundWindow()
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        n = wintypes.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return Path(buf.value).name.lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def enviar_no_chat(para: str, fila: queue.Queue, origem: str = "pt") -> None:
    """Você escreveu no seu idioma na caixa de chat do jogo e apertou Ctrl+Enter:
    copia o texto, traduz, troca pelo traduzido e aperta Enter."""
    esperar_soltar(VK_CONTROL, VK_RETURN)  # senão o nosso Enter sairia como Ctrl+Enter
    janela = user32.GetForegroundWindow()
    antes = ler_clip()
    try:
        escrever_clip("")
        apertar(VK_CONTROL, ord("A"))
        apertar(VK_CONTROL, ord("C"))
        texto = ""
        for _ in range(15):
            time.sleep(0.02)
            texto = ler_clip().strip()
            if texto:
                break
        if not texto:
            fila.put(("aviso", "Não consegui copiar o texto do chat. A caixa do chat estava aberta? "
                               "Se estava, o jogo não aceita Ctrl+C: use Ctrl+Alt+T."))
            return  # não aperta Enter: melhor não enviar do que enviar errado
        traducao = traduzir_resposta(texto, para, origem)
        if user32.GetForegroundWindow() != janela:
            # A tradução demorou e você trocou de janela: não digita no programa errado.
            fila.put(("aviso", f"Não enviei, você saiu do jogo antes: {traducao}"))
            return
        if traducao != texto:
            if not escrever_clip(traducao):
                fila.put(("aviso", "Não enviei: outro programa está usando a área de transferência. Tente de novo."))
                return
            apertar(VK_CONTROL, ord("A"))
            apertar(VK_CONTROL, ord("V"))
            time.sleep(0.05)
        apertar(VK_RETURN)
        fila.put(("msg", {"tipo": "eu", "traducao": traducao, "original": texto, "enviada": True}))
    except Exception as e:
        fila.put(("aviso", f"Falhou ao enviar: {e}"))
    finally:
        # Com o jogo lento, devolver cedo demais faria ele colar o que VOCÊ tinha copiado.
        time.sleep(0.6)
        escrever_clip(antes)  # devolve o que você tinha copiado antes


class Atalhos(threading.Thread):
    """Atalhos globais do Windows: funcionam com o jogo na frente."""

    def __init__(self, fila: queue.Queue):
        super().__init__(daemon=True)
        self.fila = fila
        self.idioma = "en"                  # para onde vai a sua frase
        self.origem = "pt"                  # o idioma em que você escreve
        self.processos = PROCESSOS_JOGO

    def _registrar(self, id_: int) -> bool:
        nome, mod, tecla = ATALHOS[id_]
        return bool(user32.RegisterHotKey(None, id_, mod | MOD_NOREPEAT, tecla))

    def run(self):
        for id_, (nome, _, _) in ATALHOS.items():
            if not self._registrar(id_):
                self.fila.put(("status", f"não consegui usar {nome}: outro programa já usa esse atalho"))
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message != 0x0312:  # WM_HOTKEY
                continue
            id_ = int(msg.wParam)
            if id_ != ENVIAR_NO_JOGO:
                self.fila.put(("atalho", id_))
            elif processo_da_frente() in self.processos:
                enviar_no_chat(self.idioma, self.fila, self.origem)
            else:
                # Não é o jogo: devolve o Ctrl+Enter para o programa da frente.
                user32.UnregisterHotKey(None, ENVIAR_NO_JOGO)
                if user32.GetAsyncKeyState(VK_CONTROL) & 0x8000:
                    apertar(VK_RETURN)  # o Ctrl ainda está apertado por você
                else:  # já soltou: um Enter sozinho enviaria a mensagem em alguns programas
                    apertar(VK_CONTROL, VK_RETURN)
                time.sleep(0.05)
                self._registrar(ENVIAR_NO_JOGO)


class Janela:
    """Dois modos:
    discreto  - só as últimas mensagens, sem botões, some sozinho, o clique atravessa.
    completo  - histórico, botões e campo para responder (Ctrl+Alt+T)."""

    def __init__(self):
        self.cfg = ler_config()
        self.fila: queue.Queue = queue.Queue()
        self.leitor = Leitor(self.fila)
        self.mensagens: list[dict] = []
        self.modo = ""
        self.escondido = False
        self.jogo = 0           # janela que estava na frente antes do Ctrl+Alt+T
        self.desenhado = None   # o que o modo discreto está mostrando agora
        self.hwnd = 0

        r = self.raiz = tk.Tk()
        r.title("Tradutor do chat - Foxhole")
        try:
            r.iconbitmap(default=str(PASTA / "icone.ico"))
        except Exception:
            pass
        r.overrideredirect(True)
        r.configure(bg=FUNDO)
        r.attributes("-topmost", True)
        tamanho = self.cfg.get("fonte", 10)
        self.fonte = tkfont.Font(family="Segoe UI", size=tamanho)
        self.fonte_nome = tkfont.Font(family="Segoe UI", size=tamanho, weight="bold")
        self.fonte_peq = tkfont.Font(family="Segoe UI", size=max(tamanho - 2, 7))
        self.fonte_sis = tkfont.Font(family="Segoe UI", size=max(tamanho - 2, 7), slant="italic")
        self.ocultos = set(self.cfg.get("canais_ocultos", []))
        self.canais_vistos = set(self.ocultos)

        botao = dict(bg="#2a2e36", fg=TEXTO, activebackground="#3a3f4a", activeforeground=TEXTO,
                     relief="flat", padx=8, pady=1, font=("Segoe UI", 9))
        self.barra = tk.Frame(r, bg="#1d2026")
        alca = tk.Label(self.barra, text="⠿ Tradutor", bg="#1d2026", fg=APAGADO,
                        font=("Segoe UI", 9), cursor="fleur", padx=6)
        alca.pack(side="left")
        tk.Button(self.barra, text="Área do chat", command=self.nova_area, **botao).pack(side="left", padx=2, pady=3)
        self.b_pausa = tk.Button(self.barra, text="Pausar", command=self.pausar, **botao)
        self.b_pausa.pack(side="left", padx=2)
        tk.Button(self.barra, text="Limpar", command=self.limpar, **botao).pack(side="left", padx=2)
        menu_estilo = dict(bg="#2a2e36", fg=TEXTO, activebackground="#3a3f4a", activeforeground=TEXTO,
                           relief="flat", font=("Segoe UI", 9), padx=8, pady=1)
        self.b_canais = tk.Menubutton(self.barra, text="Canais ▾", **menu_estilo)
        self.m_canais = tk.Menu(self.b_canais, tearoff=False, bg="#2a2e36", fg=TEXTO,
                                selectcolor=TEXTO, postcommand=self._montar_canais)
        self.b_canais["menu"] = self.m_canais
        self.b_canais.pack(side="left", padx=2)
        b_ajustes = tk.Menubutton(self.barra, text="⚙ ▾", **menu_estilo)
        b_ajustes["menu"] = self._menu_ajustes(b_ajustes)
        b_ajustes.pack(side="left", padx=2)
        tk.Button(self.barra, text="✕", command=self.fechar, **(botao | {"bg": "#5a2a2a"})).pack(side="right", padx=4)
        self.mostrar_orig = tk.BooleanVar(value=self.cfg.get("mostrar_original", True))
        tk.Checkbutton(self.barra, text="original", variable=self.mostrar_orig, command=self.desenhar,
                       bg="#1d2026", fg=APAGADO, selectcolor=FUNDO, activebackground="#1d2026",
                       font=("Segoe UI", 9)).pack(side="right")
        for w in (self.barra, alca):
            w.bind("<ButtonPress-1>", self._pegar)
            w.bind("<B1-Motion>", self._mover)

        self.lista = tk.Text(r, bg=FUNDO, fg=TEXTO, wrap="word", relief="flat", padx=8, pady=4,
                             font=self.fonte, state="disabled", cursor="arrow", height=1)
        self.lista.pack(fill="both", expand=True)
        self.lista.tag_configure("nome", foreground=NOME, font=self.fonte_nome)
        self.lista.tag_configure("canal", foreground=APAGADO, font=self.fonte_peq)
        self.lista.tag_configure("orig", foreground=APAGADO, font=self.fonte_peq)
        self.lista.tag_configure("sis", foreground="#6fa8dc", font=self.fonte_sis)
        self.lista.tag_configure("link", foreground="#8fd18f", underline=True, font=self.fonte_sis)
        self.lista.tag_bind("link", "<Button-1>", self._abrir_link)
        self.lista.tag_bind("link", "<Enter>", lambda e: self.lista.config(cursor="hand2"))
        self.lista.tag_bind("link", "<Leave>", lambda e: self.lista.config(cursor="arrow"))
        self.faltando: list[str] = []

        self.rodape = tk.Frame(r, bg=FUNDO)
        self.entrada = tk.Entry(self.rodape, bg="#20232a", fg=TEXTO, insertbackground=TEXTO,
                                relief="flat", font=("Segoe UI", 11))
        self.entrada.pack(side="left", fill="x", expand=True, ipady=4)
        self.entrada.bind("<Return>", self.enviar)
        self.idioma_resp = tk.StringVar(value=self.cfg.get("responder_em", "EN"))
        menu = tk.OptionMenu(self.rodape, self.idioma_resp, *RESPONDER)
        menu.config(bg="#2a2e36", fg=TEXTO, activebackground="#3a3f4a", activeforeground=TEXTO,
                    relief="flat", highlightthickness=0, font=("Segoe UI", 9), width=3)
        menu["menu"].config(bg="#2a2e36", fg=TEXTO, font=("Segoe UI", 9))
        menu.pack(side="left", padx=(4, 0))
        tk.Button(self.rodape, text="↵", command=self.enviar, **botao).pack(side="left", padx=(4, 0))
        self.status = tk.Frame(r, bg=FUNDO)
        self.status_txt = tk.Label(self.status, text="", bg=FUNDO, fg=APAGADO, font=("Segoe UI", 8), anchor="w")
        self.status_txt.pack(side="left", fill="x", expand=True)
        grip = tk.Label(self.status, text="◢", bg=FUNDO, fg=APAGADO, cursor="size_nw_se")
        grip.pack(side="right")
        grip.bind("<B1-Motion>", self._redimensionar)

        r.bind("<Escape>", lambda e: self.voltar_ao_jogo())
        self.leitor.area = self.cfg.get("area")
        self.leitor.destino = self.cfg.get("traduzir_para", "pt")
        self.leitor.start()
        threading.Thread(target=checar_versao, args=(self.fila,), daemon=True).start()
        self.atalhos = Atalhos(self.fila)
        self.atalhos.processos = tuple(self.cfg.get("processos_jogo", PROCESSOS_JOGO))
        self.atalhos.idioma = RESPONDER.get(self.idioma_resp.get(), "en")
        self.atalhos.origem = self.leitor.destino  # você escreve no idioma em que lê
        self.idioma_resp.trace_add("write", lambda *_: setattr(
            self.atalhos, "idioma", RESPONDER.get(self.idioma_resp.get(), "en")))
        self.atalhos.start()
        self.cfg["janela"] = self._dentro_da_tela(self.cfg.get("janela", ""))
        r.geometry(self.cfg["janela"])
        r.after(150, self._iniciar)
        r.after(100, self.receber)
        r.after(1000, self.tique)

    @staticmethod
    def _dentro_da_tela(geo: str) -> str:
        """Posição salva num monitor que não existe mais deixaria a janela invisível."""
        padrao = "460x300+40+80"
        m = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", geo)
        if not m:
            return padrao
        _, _, x, y = map(int, m.groups())
        ponto = wintypes.POINT(x + 60, y + 15)   # a barra de arrastar precisa estar visível
        return geo if user32.MonitorFromPoint(ponto, 0) else padrao

    def _iniciar(self):
        self.raiz.update_idletasks()
        self.hwnd = user32.GetParent(self.raiz.winfo_id()) or self.raiz.winfo_id()
        # Não aparecer em capturas de tela: senão o OCR leria a própria tradução.
        user32.SetWindowDisplayAffinity(self.hwnd, 0x11)
        self.sistema("Modo discreto: só as últimas mensagens aparecem, somem sozinhas e o clique "
                     "passa através da janela. Ctrl+Alt+T abre esta janela para responder "
                     "(Enter copia e volta ao jogo, Esc volta sem enviar). Ctrl+Alt+H esconde/mostra. "
                     "No chat do jogo: escreva no seu idioma e aperte Ctrl+Enter para enviar traduzido "
                     "(idioma do seletor EN/RU/ZH). "
                     "Arraste pela barra de cima: a janela discreta aparece no mesmo lugar e largura.")
        if TERMOS_NOVOS:
            self.mensagens.append({"tipo": "aviso", "hora": time.time(),
                                   "texto": f"Atualização: {TERMOS_NOVOS} termos novos no glossário e nos lugares."})
        if self.leitor.area:
            self.discreto()
        else:
            self.sistema("Primeiro clique em \"Área do chat\" com o Foxhole aberto.")
            self.completo()

    # -- estilos do Windows
    def _clique_atravessa(self, sim: bool):
        est = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE) | WS_EX_LAYERED | WS_EX_TOOLWINDOW
        if sim:
            est |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
        else:
            est &= ~(WS_EX_TRANSPARENT | WS_EX_NOACTIVATE)
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, est)

    def _transparencia(self, valor: float):
        self.raiz.attributes("-alpha", valor)

    # -- modos
    def discreto(self):
        if self.modo == "completo":
            self.cfg["janela"] = self.raiz.geometry()
        self.modo = "discreto"
        for w in (self.barra, self.rodape, self.status):
            w.pack_forget()
        self._clique_atravessa(True)
        self.desenhado = None
        self.desenhar()

    def completo(self):
        frente = user32.GetForegroundWindow()
        if frente and frente != self.hwnd:
            self.jogo = frente
        self.modo = "completo"
        self._clique_atravessa(False)
        self.barra.pack(fill="x", before=self.lista)
        self.rodape.pack(fill="x", padx=6, pady=(4, 2))
        self.status.pack(fill="x", padx=(8, 2))
        self.raiz.geometry(self.cfg.get("janela", "460x300+40+80"))
        self._transparencia(0.95)
        self.desenhar()
        self.raiz.after(60, self._focar)

    def _focar(self):
        user32.SetForegroundWindow(self.hwnd)
        self.raiz.focus_force()
        self.entrada.focus_set()

    def voltar_ao_jogo(self):
        if self.modo != "completo":
            return
        self.discreto()
        if self.jogo:
            user32.SetForegroundWindow(self.jogo)

    # -- arrastar / redimensionar (só no modo completo, sem borda do Windows)
    def _pegar(self, e):
        self._dx, self._dy = e.x_root - self.raiz.winfo_x(), e.y_root - self.raiz.winfo_y()

    def _mover(self, e):
        self.raiz.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _redimensionar(self, e):
        w = max(260, e.x_root - self.raiz.winfo_rootx())
        h = max(160, e.y_root - self.raiz.winfo_rooty())
        self.raiz.geometry(f"{w}x{h}")

    # -- ações
    def nova_area(self):
        self._transparencia(0)
        self.raiz.update()
        time.sleep(0.2)
        area = escolher_area(self.raiz)
        self._transparencia(0.95)
        if area:
            self.cfg["area"] = area
            salvar_config(self.cfg)
            self.leitor.vistos.clear()
            self.leitor.area = area
            self.sistema(f"Lendo a área {area['width']}x{area['height']} em ({area['left']}, {area['top']}). "
                         "Aperte Esc para voltar ao jogo.")
        self._focar()

    def pausar(self):
        self.leitor.pausado = not self.leitor.pausado
        self.b_pausa.config(text="Continuar" if self.leitor.pausado else "Pausar")

    def limpar(self):
        self.mensagens.clear()
        self.desenhar()

    def enviar(self, _=None):
        texto = self.entrada.get().strip()
        if not texto:
            self.voltar_ao_jogo()
            return
        try:
            destino = RESPONDER.get(self.idioma_resp.get(), "en")
            traducao = traduzir_resposta(texto, destino, self.leitor.destino)
        except Exception as e:
            self.sistema(f"Não consegui traduzir: {e}")
            return
        self.raiz.clipboard_clear()
        self.raiz.clipboard_append(traducao)
        self.entrada.delete(0, "end")
        self.mensagens.append({"tipo": "eu", "hora": time.time(), "traducao": traducao, "original": texto})
        self.voltar_ao_jogo()

    # -- canais e ajustes
    def _montar_canais(self):
        self.m_canais.delete(0, "end")
        self._vars_canais = []  # o Tk não guarda as variáveis sozinho; sem isso o ✓ some
        if not self.canais_vistos:
            self.m_canais.add_command(label="(nenhum canal apareceu ainda)", state="disabled")
            return
        for canal in sorted(self.canais_vistos, key=str.lower):
            var = tk.BooleanVar(value=canal not in self.ocultos)
            self.m_canais.add_checkbutton(label=canal, variable=var,
                                          command=lambda c=canal, v=var: self._mudar_canal(c, v.get()))
            self._vars_canais.append(var)

    def _mudar_canal(self, canal: str, mostrar: bool):
        (self.ocultos.discard if mostrar else self.ocultos.add)(canal)
        self.cfg["canais_ocultos"] = sorted(self.ocultos)
        salvar_config(self.cfg)
        self.b_canais.config(text=f"Canais ({len(self.ocultos)} oculto{'s' if len(self.ocultos) != 1 else ''}) ▾"
                             if self.ocultos else "Canais ▾")
        self.desenhado = None
        self.desenhar()

    def _menu_ajustes(self, dono) -> tk.Menu:
        menu = tk.Menu(dono, tearoff=False, bg="#2a2e36", fg=TEXTO, selectcolor=TEXTO)
        self._v_tempo = tk.IntVar(value=self.cfg.get("some_em", SOME_EM))
        self._v_quantas = tk.IntVar(value=self.cfg.get("max_discreto", MAX_DISCRETO))
        self._v_fonte = tk.IntVar(value=self.cfg.get("fonte", 10))
        for titulo, var, opcoes, chave, sufixo in (
                ("Some depois de", self._v_tempo, OPCOES_TEMPO, "some_em", " s"),
                ("Mensagens no modo discreto", self._v_quantas, OPCOES_QUANTAS, "max_discreto", ""),
                ("Tamanho da letra", self._v_fonte, OPCOES_FONTE, "fonte", "")):
            sub = tk.Menu(menu, tearoff=False, bg="#2a2e36", fg=TEXTO, selectcolor=TEXTO)
            for op in opcoes:
                sub.add_radiobutton(label=f"{op}{sufixo}", value=op, variable=var,
                                    command=lambda c=chave, v=var: self._ajustar(c, v.get()))
            menu.add_cascade(label=titulo, menu=sub)
        self._v_destino = tk.StringVar(value=self.cfg.get("traduzir_para", "pt"))
        sub = tk.Menu(menu, tearoff=False, bg="#2a2e36", fg=TEXTO, selectcolor=TEXTO)
        for nome, codigo in DESTINOS.items():
            sub.add_radiobutton(label=nome, value=codigo, variable=self._v_destino,
                                command=lambda: self._mudar_destino(self._v_destino.get()))
        menu.insert_cascade(0, label="Traduzir para", menu=sub)
        menu.add_separator()
        menu.add_command(label="Instalar leitura (OCR) que falta...", command=self.instalar_ocr)
        menu.add_command(label=f"Página do projeto (versão {VERSAO})",
                         command=lambda: webbrowser.open(f"https://github.com/{REPO}"))
        return menu

    def _mudar_destino(self, codigo: str):
        self.cfg["traduzir_para"] = codigo
        salvar_config(self.cfg)
        self.leitor.destino = codigo
        self.atalhos.origem = codigo
        self.leitor.vistos.clear()  # retraduz o que está na tela no idioma novo
        nome = next((n for n, c in DESTINOS.items() if c == codigo), codigo)
        self.sistema(f"Traduzindo o chat para: {nome}.")

    def instalar_ocr(self):
        faltam = pacotes_faltando()
        if not faltam:
            self.sistema("Todos os pacotes de OCR já estão instalados (inglês, russo, chinês).")
            return
        nomes = ", ".join(PACOTES_OCR[t][0] for t in faltam)
        self.sistema(f"Instalando a leitura de {nomes}. O Windows vai pedir permissão de "
                     "Administrador; depois pode levar alguns minutos (baixa da Microsoft).")

        def trabalho():
            ok = instalar_pacotes(faltam)
            ainda = pacotes_faltando()
            if not ainda:
                self.leitor.recarregar = True
                self.fila.put(("aviso", "Pronto: leitura de " + nomes + " instalada."))
            elif not ok:
                self.fila.put(("aviso", "A instalação não aconteceu (permissão negada ou erro). "
                                        "Tente de novo em ⚙ → Instalar leitura."))
            else:
                self.leitor.recarregar = True
                self.fila.put(("aviso", "Ainda falta: " + ", ".join(PACOTES_OCR[t][0] for t in ainda)
                               + ". Pode precisar reiniciar o Windows."))
            self.fila.put(("faltando", ainda))

        threading.Thread(target=trabalho, daemon=True).start()

    def _abrir_link(self, evento):
        indice = self.lista.index(f"@{evento.x},{evento.y}")
        for m in reversed(self.mensagens):
            if m.get("url") and m.get("texto_link"):
                inicio = self.lista.search(m["texto_link"], "1.0", "end")
                if inicio and self.lista.compare(inicio, "<=", indice) and \
                        self.lista.compare(indice, "<=", f"{inicio}+{len(m['texto_link'])}c"):
                    webbrowser.open(m["url"])
                    return

    def _ajustar(self, chave: str, valor: int):
        self.cfg[chave] = valor
        salvar_config(self.cfg)
        if chave == "fonte":
            self.fonte.configure(size=valor)
            self.fonte_nome.configure(size=valor)
            self.fonte_peq.configure(size=max(valor - 2, 7))
            self.fonte_sis.configure(size=max(valor - 2, 7))
        self.desenhado = None
        self.desenhar()

    def _oculta(self, m: dict) -> bool:
        return m["tipo"] == "msg" and (m.get("canal") or SEM_CANAL) in self.ocultos

    def fechar(self):
        if self.modo == "completo":
            self.cfg["janela"] = self.raiz.geometry()
        self.cfg["mostrar_original"] = self.mostrar_orig.get()
        self.cfg["responder_em"] = self.idioma_resp.get()
        salvar_config(self.cfg)
        self.raiz.destroy()

    # -- tela
    def sistema(self, texto: str):
        self.mensagens.append({"tipo": "sis", "hora": time.time(), "texto": texto})
        self.desenhar()

    def _inserir(self, m: dict, com_original: bool):
        t = self.lista
        if m["tipo"] in ("sis", "aviso"):
            t.insert("end", m["texto"], "sis")
            if m.get("texto_link"):
                t.insert("end", " ", "sis")
                t.insert("end", m["texto_link"], "link")
        elif m["tipo"] == "eu":
            t.insert("end", "você → ", "nome")
            t.insert("end", m["traducao"])
            if com_original:
                t.insert("end", "\n   " + m["original"]
                         + ("" if m.get("enviada") else "  (copiado, cole no jogo)"), "orig")
        else:
            if m["nome"]:
                t.insert("end", m["nome"], "nome")
                if m["canal"]:
                    t.insert("end", f" {m['canal']}", "canal")
                t.insert("end", ": ", "nome")
            t.insert("end", m["traducao"])
            if com_original and not mesmo_idioma(m["idioma"], self.leitor.destino):
                t.insert("end", "\n   " + m["original"], "orig")

    def desenhar(self):
        agora = time.time()
        if self.modo == "discreto":
            some_em = self.cfg.get("some_em", SOME_EM)
            visiveis = [m for m in self.mensagens if m["tipo"] != "sis" and not self._oculta(m)
                        and agora - m["hora"] < some_em][-self.cfg.get("max_discreto", MAX_DISCRETO):]
            assinatura = (tuple(id(m) for m in visiveis), self.escondido)
            if assinatura == self.desenhado:
                return
            self.desenhado = assinatura
        else:
            visiveis = [m for m in self.mensagens if not self._oculta(m)][-300:]
        completo = self.modo == "completo"
        t = self.lista
        t.config(state="normal")
        t.delete("1.0", "end")
        for i, m in enumerate(visiveis):
            if i:
                t.insert("end", "\n")
            self._inserir(m, completo and self.mostrar_orig.get())
        t.config(state="disabled")
        t.see("end")

        if completo:
            return
        if not visiveis or self.escondido:
            self._transparencia(0)  # some sem esconder a janela (esconder roubaria o foco do jogo)
            return
        # Altura justa para o texto, no lugar e largura da janela completa.
        geo = re.match(r"(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)", self.cfg.get("janela", "460x300+40+80"))
        largura, x, y = int(geo.group(1)), geo.group(3), geo.group(4)
        self.raiz.geometry(f"{largura}x400{x}{y}")
        self.raiz.update_idletasks()
        linhas = t.count("1.0", "end", "displaylines")
        linhas = (linhas[0] if isinstance(linhas, tuple) else linhas) or 1
        altura = linhas * self.fonte.metrics("linespace") + 12
        self.raiz.geometry(f"{largura}x{altura}{x}{y}")
        self._transparencia(self.cfg.get("transparencia", 0.80))

    def _atualizar_status(self):
        partes = [getattr(self, "status_ocr", "")]
        if servico_atual:
            partes.append(f"tradutor: {servico_atual}")
        self.status_txt.config(text="  ·  ".join(p for p in partes if p))

    def tique(self):
        self.raiz.after(1000, self.tique)  # agenda antes: um erro abaixo não para o relógio
        self._atualizar_status()
        if self.modo == "discreto":
            self.desenhar()

    def receber(self):
        self.raiz.after(150, self.receber)  # agenda antes: um erro abaixo não para a janela
        try:
            while True:
                tipo, dado = self.fila.get_nowait()
                if tipo == "status":
                    self.status_ocr = dado
                    self._atualizar_status()
                elif tipo == "msg":
                    if dado["tipo"] == "msg":
                        self.canais_vistos.add(dado.get("canal") or SEM_CANAL)
                    self.mensagens.append(dado | {"hora": time.time()})
                    del self.mensagens[:-500]
                    self.desenhar()
                elif tipo == "aviso":
                    self.mensagens.append({"tipo": "aviso", "hora": time.time(), "texto": dado})
                    self.desenhar()
                elif tipo == "faltando":
                    novos = [t for t in dado if t not in self.faltando]
                    self.faltando = list(dado)
                    if novos:
                        nomes = ", ".join(PACOTES_OCR[t][0] for t in dado)
                        self.mensagens.append({"tipo": "aviso", "hora": time.time(),
                                               "texto": f"Falta a leitura (OCR) de {nomes}: "
                                                        "Ctrl+Alt+T → ⚙ → Instalar leitura."})
                        self.desenhar()
                elif tipo == "versao":
                    nova, url = dado
                    self.mensagens.append({"tipo": "aviso", "hora": time.time(), "url": url,
                                           "texto": f"Versão {nova} disponível (você tem a {VERSAO}).",
                                           "texto_link": "Baixar no GitHub"})
                    self.desenhar()
                elif tipo == "atalho" and dado == 1:
                    self.voltar_ao_jogo() if self.modo == "completo" else self.completo()
                elif tipo == "atalho" and dado == 2:
                    self.escondido = not self.escondido
                    if self.modo == "discreto":
                        self.desenhar()
        except queue.Empty:
            pass


# ---------------------------------------------------------------- teste

def teste(caminho: str) -> None:
    glossario = ler_glossario()
    motores = criar_ocrs()
    print(descrever(motores))
    img = Image.open(caminho).convert("RGB")
    for nome, canal, msg in agrupar(asyncio.run(ler_linhas(motores, img))):
        t = traduzir_mensagem(nome, canal, msg, glossario)
        if not t:
            print(f"(escondido) {nome}: {msg}\n")
            continue
        cab = f"{nome} [{canal}]: " if canal else (f"{nome}: " if nome else "")
        print(f"LIDO : {msg}\nTRAD : {cab}{t['traducao']}  [{t['idioma']}]\n")


_trava = None


def ja_esta_aberto() -> bool:
    """Um nome reservado no Windows: se já existe, outra cópia do tradutor está rodando
    (duas cópias brigam pelos atalhos e o Ctrl+Enter para de funcionar)."""
    global _trava
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    _trava = k32.CreateMutexW(None, False, "Local\\TradutorChatFoxhole")
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--teste":
        # O .exe não tem console: aí o resultado vai para o arquivo do 3º argumento.
        if len(sys.argv) > 3:
            sys.stdout = open(sys.argv[3], "w", encoding="utf-8")
        else:
            sys.stdout.reconfigure(encoding="utf-8")
        teste(sys.argv[2])
        sys.stdout.flush()
    elif ja_esta_aberto():
        ctypes.windll.user32.MessageBoxW(
            None, "O Tradutor do chat já está aberto.\n\nAperte Ctrl+Alt+T para ver a janela dele.",
            "Tradutor do chat", 0x40)
    else:
        Janela().raiz.mainloop()
