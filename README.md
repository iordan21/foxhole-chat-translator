<p align="center"><img src="icone.png" width="96" alt="ícone"></p>

# Tradutor do chat do Foxhole · Foxhole Chat Translator

**PT-BR** · [English below](#english)

Traduz o chat do Foxhole em tempo real para o seu idioma (português, espanhol, inglês, russo, chinês, francês, alemão, polonês, ucraniano ou turco) e deixa você responder em outro idioma sem sair do jogo.

- Lê o chat **pela tela** (OCR do Windows). Não mexe em nenhum arquivo do jogo nem na memória dele.
- Mostra as últimas mensagens numa janelinha discreta por cima do jogo, que some sozinha e deixa o clique passar.
- Entende a gíria do jogo (`bmats`, `shirts`, `logi`, `QRF`, `BT`, `hex`...) e **não traduz nomes do mapa** (`Endless Shore`, `Weathered Expanse`...).
- Lê inglês, russo e chinês. Esconde os avisos do próprio jogo.
- **Ctrl+Enter:** escreva no seu idioma na caixa de chat do jogo e aperte Ctrl+Enter: a mensagem é traduzida e enviada.

> Projeto de fã, sem ligação com a Siege Camp. "Foxhole" é marca da Siege Camp.

## Instalar

1. Baixe o `TradutorFoxhole.exe` em [Releases](../../releases) e abra. Não precisa instalar nada.
   O Windows pode mostrar "O Windows protegeu o computador" porque o programa não é assinado: clique em *Mais informações* → *Executar assim mesmo*.
2. Instale a leitura (OCR) de inglês, russo e chinês, uma vez só: se faltar, o programa avisa. Clique em **Ctrl+Alt+T → ⚙ → Instalar leitura (OCR) que falta** e aceite a permissão de Administrador do Windows. Leva alguns minutos.
   Ou, num **PowerShell como Administrador**:
   ```powershell
   "en-US","ru-RU","zh-CN" | % { Add-WindowsCapability -Online -Name "Language.OCR~~~$_~0.0.1.0" }
   ```
   Sem eles o programa funciona, mas lê inglês pior e não lê russo nem chinês.
3. No Foxhole, use o modo de janela **sem bordas (borderless)**. Em tela cheia exclusiva a janela do tradutor não aparece.

## Usar

1. Na primeira vez a janela abre completa: clique em **Área do chat** e arraste um retângulo em volta do chat do jogo.
2. Aperte **Esc**: o tradutor fica discreto, mostrando só as últimas mensagens traduzidas.

| Atalho | O que faz |
|---|---|
| **Ctrl+Enter** (com o chat do jogo aberto) | Traduz o que você escreveu e envia |
| **Ctrl+Alt+T** | Abre a janela completa (histórico, botões, responder) |
| **Ctrl+Alt+H** | Esconde / mostra o tradutor |
| **Esc** (na janela completa) | Volta para o jogo |

Na janela completa: **Canais ▾** esconde canais que você não quer ver; **⚙ ▾** escolhe **para qual idioma traduzir** o chat, o tempo na tela, quantas mensagens aparecem e o tamanho da letra; e **EN / RU / ZH / ES / PT / FR / DE** escolhe o idioma da sua resposta.

O programa abre uma cópia só (uma segunda avisa e fecha) e, ao abrir, pergunta ao GitHub se tem versão nova: se tiver, mostra um aviso com o link. Ele não baixa nada sozinho.

## Leia antes de usar

- **Ctrl+Enter aperta teclas por você** (Ctrl+A, Ctrl+C, Ctrl+V, Enter) dentro do jogo, como uma macro de teclado. Ele só age com o Foxhole na frente e não lê nem altera o jogo, mas **use por sua conta e risco**: não há garantia de como a Siege Camp vê automação de teclado. Se preferir zero risco, não use o Ctrl+Enter: escreva em Ctrl+Alt+T, Enter copia a tradução, e você cola no jogo.
- **As mensagens do chat são enviadas para o Google Tradutor** (por um endereço gratuito e não oficial) para serem traduzidas. Se o Google falhar, o programa usa outro endereço do Google e depois o MyMemory. Esses serviços podem limitar ou parar a qualquer momento.
- O OCR erra às vezes, principalmente com fonte pequena. Tradução automática também erra.
- A interface do programa é em português.

## Ajustar

Os arquivos editáveis ficam em `%APPDATA%\TradutorFoxhole`:
- `glossario.txt`: gíria do jogo → inglês normal (termo em MAIÚSCULA só vale em maiúscula).
- `respostas.txt`: respostas curtas em português e como elas saem em inglês (`tem = yes, we have`).
- `lugares.txt`: nomes do mapa que não são traduzidos. Gerado da API oficial da guerra pelo `lugares_api.py`.
- `config.json`: área do chat, posição da janela e ajustes.

## Rodar pelo código

Windows 10/11 e Python 3.11:
```powershell
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe mss pillow winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization pyinstaller
.\tradutor.bat
```
Para gerar o `.exe`: `montar-exe.bat` (sai em `dist\`).

---

## English

Translates Foxhole chat in real time into your language (Portuguese, Spanish, English, Russian, Chinese, French, German, Polish, Ukrainian or Turkish) and lets you reply in another language without leaving the game. The interface is in Brazilian Portuguese: press **Ctrl+Alt+T → ⚙ → Traduzir para** to pick your language, and **⚙ → Instalar leitura (OCR) que falta** to install the Windows OCR packs.

- Reads the chat **from the screen** (Windows OCR). It does not touch game files or game memory.
- Shows the latest messages in a small click-through overlay that fades out on its own.
- Knows Foxhole slang and **does not translate map names**. Reads English, Russian and Chinese.
- **Ctrl+Enter:** type in your language in the game's chat box and press Ctrl+Enter: the message is translated and sent.
- Checks GitHub for a newer version on startup (notice only, no auto-download).

**Before using:** Ctrl+Enter simulates key presses (Ctrl+A/C/V, Enter) in the game, like a keyboard macro. **Use at your own risk.** Chat messages are sent to Google Translate (unofficial free endpoint), with Google's second endpoint and MyMemory as fallbacks.

Fan project, not affiliated with Siege Camp.

## Licença · License

MIT. Veja [LICENSE](LICENSE).

Desenvolvido por Iordan, com assistência do [Claude Code](https://claude.com/claude-code).
