#!/usr/bin/env python3
"""Ponte entre o Muse e a ilha do painel.

Liga o Muse (SDK musegadget) ao applet:
  - conversa por voz: o microfone é transcrito aqui mesmo (faster-whisper), o texto vai para
    o Muse e a resposta é falada aqui mesmo (Kokoro);
  - três jeitos de conversar: clicar em Falar, chamar "Hey Muse", ou a conversa direta,
    que fica ouvindo e respondendo sem parar até você desligar;
  - mensagens de texto, pelo socket do serviço musegadget;
  - o que o Muse executa neste PC, lido do log do serviço.

Publica o estado em $XDG_RUNTIME_DIR/ilha-muse.json, a conversa (textos inteiros, para
mensagens longas) em $XDG_RUNTIME_DIR/ilha-muse-conversa.json — guardada também em
~/.local/state/ilha-muse/conversa.jsonl — e recebe comandos de uma linha em
$XDG_RUNTIME_DIR/muse-ponte.sock:
  falar | parar | pular | hey on|off | direto on|off | msg <texto>
  tela [pergunta] | colar [pergunta] | copiar | repetir | limpar
  voz <nome> | velocidade <0.5 a 2> | sons on|off | falar_texto on|off
"""
from __future__ import annotations

import array
import asyncio
import json
import logging
import math
import os
import re
import signal
import sys
import time
from pathlib import Path

log = logging.getLogger("muse-ponte")

RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
ARQUIVO_ESTADO = RUNTIME / "ilha-muse.json"
SOCKET = RUNTIME / "muse-ponte.sock"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "ilha-muse" / "config.json"
AQUI = Path(__file__).resolve().parent

PADRAO = {
    "hey_muse": False,          # ouvir "Hey Muse" o tempo todo (o microfone fica aberto)
    "sensibilidade": "default",  # low | default | high
    "direto": False,            # conversa direta: ouve e responde sem parar
    "vm_id": "",                # vazio: usa a única VM da conta
    "microfone": "",            # nome do microfone no PipeWire (pactl list short sources); vazio: o padrão do sistema
    "limiar_voz": 450,          # RMS do microfone acima do qual conta como fala (0 a 32767)
    "espera_s": 8,              # fora da conversa direta: sem fala por tanto tempo, encerra
    "voz": "pf_dora",           # voz do Kokoro (pf_dora é a feminina em português)
    "velocidade": 1.0,
    "falar_texto": True,        # também falar as respostas das mensagens escritas
    "descarregar_s": 600,       # tira os modelos de voz da GPU depois de tanto tempo sem uso
    # Ambiente opcional com Kokoro e faster-whisper.
    "python_voz": str(Path.home() / ".local/share/ilha-muse/voz/bin/python"),
    "pausa_s": 1.8,             # silêncio depois da fala que fecha a gravação (pausas para pensar)
    "sons": True,               # bipe curto quando começa a ouvir e quando entendeu
    "falar_max_letras": 900,    # respostas maiores: fala até aqui e avisa que o resto está escrito
    "prazo_texto_s": 1800,      # quanto esperar o Muse terminar uma tarefa pedida por mensagem
    "notificar_apos_s": 20,     # resposta que demorou mais que isso também vira notificação
    "ler_app": True,            # ler em voz alta o que o Muse mandar no chat (app do celular, avisos)
    "hey_whisper": True,        # Hey Muse também pela transcrição local (o detector nativo é fraco)
    "mudo": False,              # não ouve nem fala: microfone fechado, respostas só escritas
    "url_app": "https://muse.ai",  # onde se aprova ou recusa o que o Muse pede
}
ESTADO_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "ilha-muse"
ARQUIVO_CONVERSA = RUNTIME / "ilha-muse-conversa.json"
HISTORICO_CONVERSA = ESTADO_DIR / "conversa.jsonl"
CONVERSA_MAX = 80            # itens que a ilha recebe
CONVERSA_DISCO = 1000        # linhas guardadas no disco
STATUS_PT = {
    "thinking": "pensando", "researching": "pesquisando", "planning": "planejando",
    "executing": "executando", "generating": "escrevendo", "working": "trabalhando",
    "processing": "processando", "responding": "respondendo",
}

# Volume: RMS de PCM16 que já conta como voz cheia, e curva para a boca não ficar tímida.
RMS_CHEIO = 6000.0
# A caixa de som toca até uns 320 ms depois do último pedaço entregue.
CAUDA_FALA_S = 0.45
AVISO_S = 14.0
PUBLICAR_S = 0.066
NOMES_DE_ACAO = {
    "system.run": "rodando um comando",
    "file.read": "lendo um arquivo",
    "file.write": "gravando um arquivo",
    "device.health": "checando o PC",
}
RE_INVOCA = re.compile(r"link_client: invoke (\S+)")
RE_TERMINA = re.compile(r"link_client: (\S+) .* in \d+ ms\s*$")


TAXA = 24000                 # PCM16LE mono a 24 kHz: o que o áudio do SDK e o Kokoro usam
QUADRO = 1920                # 960 amostras, 40 ms: o maior pedaço que a caixa de som aceita
INICIO_FALA_S = 0.12         # tanto de som seguido acima do limiar abre a gravação
FIM_FALA_S = 1.8             # tanto de silêncio depois da fala fecha a gravação (padrão de pausa_s)
COMECO_FALA_S = 3.0          # nos primeiros segundos da fala a pausa tolerada é maior (a gente pensa)
FOLGA_COMECO_S = 0.6
GPU_APERTADA_MIB = 1200      # menos que isso livre na placa: a voz parada é descarregada
GPU_FOLGADA_MIB = 6000       # mais que isso livre (o jogo fechou): volta ao normal
TRANSIENTE_S = 0.12          # som alto mais curto que isso (clique, tecla) não conta como fala
ANTES_DA_FALA_S = 0.3        # guardado de antes do limiar, para não cortar a primeira sílaba
MAXIMO_FALA_S = 60.0         # uma fala sem pausa para aqui


def rms_de(pcm: bytes) -> float:
    amostras = array.array("h")
    amostras.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    if not amostras:
        return 0.0
    return math.sqrt(sum(a * a for a in amostras) / len(amostras))


def nivel_de(pcm: bytes) -> float:
    """Volume de 0 a 1 de um pedaço de PCM16LE mono."""
    return min(1.0, rms_de(pcm) / RMS_CHEIO) ** 0.6


def texto_limpo(texto: str) -> str:
    """Tira a marcação de Markdown que a ilha não desenha (negrito, títulos, links)."""
    texto = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", texto)
    texto = re.sub(r"\*\*|__", "", texto)
    texto = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", texto)
    texto = re.sub(r"(?<!`)`(?!`)", "", texto)
    return re.sub(r"\n{3,}", "\n\n", texto).strip()


RE_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D\u2B00-\u2BFF]")


def texto_para_voz(texto: str) -> str:
    """O que a voz deve ler: sem código, links, emojis, tabelas nem marcadores de lista."""
    texto = re.sub(r"```.*?(```|$)", ". O código está escrito na ilha. ", texto, flags=re.S)
    texto = re.sub(r"\[([^\]\n]+)\]\([^)\s]+\)", r"\1", texto)
    texto = re.sub(r"https?://\S+|www\.\S+", "o link", texto)
    texto = RE_EMOJI.sub("", texto)
    texto = re.sub(r"\*\*|__|`|~~", "", texto)
    texto = re.sub(r"(?m)^\s{0,3}#{1,6}\s*(.+)$", r"\1.", texto)
    texto = re.sub(r"(?m)^[ \t]*\|?[ \t:|-]+\|[ \t:|-]*$", "", texto)  # linha separadora de tabela
    texto = re.sub(r"(?m)^[ \t]*\|(.*)\|[ \t]*$", lambda m: ", ".join(c.strip() for c in m.group(1).split("|")) + ".", texto)
    texto = re.sub(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+", "", texto)
    # Fim de linha sem pontuação vira pausa: listas e títulos não saem emendados.
    texto = re.sub(r"([^\s.!?…:;,])[ \t]*\n", r"\1.\n", texto)
    texto = re.sub(r"[ \t]+", " ", texto)
    return re.sub(r"\s*\n\s*", "\n", texto).strip()


def cortar_fala(texto: str, maximo: int) -> tuple[str, bool]:
    """Corta uma fala longa no fim de frase antes de `maximo` letras. Devolve (fala, cortou)."""
    if maximo <= 0 or len(texto) <= maximo:
        return texto, False
    trecho = texto[:maximo]
    fim = max(trecho.rfind(p) for p in (". ", "! ", "? ", "…", ".\n", "\n"))
    if fim < maximo * 0.4:
        fim = trecho.rfind(" ")
    return trecho[: fim + 1 if fim > 0 else maximo].rstrip(), True


def status_em_portugues(codigo: str | None) -> str:
    return STATUS_PT.get(codigo or "", "")


def bipe(frequencias: tuple[float, ...], dur_s: float = 0.07, volume: float = 0.18) -> bytes:
    """Um bipe curto e suave (PCM16LE mono 24 kHz), uma nota por frequência."""
    amostras = array.array("h")
    n = int(TAXA * dur_s)
    rampa = max(1, int(TAXA * 0.01))
    for f in frequencias:
        for i in range(n):
            env = min(1.0, i / rampa, (n - i) / rampa)
            amostras.append(int(32767 * volume * env * math.sin(2 * math.pi * f * i / TAXA)))
    return amostras.tobytes()


RE_ATIVACAO = re.compile(
    r"(?:\b(?:hey|hei|hêi|rei|ei|ey|eí|ê|oi|ok|okay|olá|ola|e aí)\b[\s,.!]*"
    r"(?:muse|miuse|miúse|miuze?|miúze?|miuzi|miúzi|mius|miús|muze|musa|mus[eé])"
    r"|^\W*(?:muse|miuse|miúse|miuze?|miúze?|miuzi|miúzi)[,.!])(?!\w)",
    re.I)


def achar_ativacao(texto: str, nome: str = "") -> str | None:
    """Se a fala chama o Muse ("Ei Muse", "Hey Muse, …" ou o nome dele), devolve o pedido que
    veio junto ("" se só chamou). None se não chamou."""
    m = RE_ATIVACAO.search(texto)
    if m is None and nome and nome.lower() not in ("muse", ""):
        m = re.search(rf"(?:\b(?:hey|ei|oi|ok|olá|ola)\b[\s,.!]*)?\b{re.escape(nome)}\b", texto, re.I)
    if m is None:
        return None
    resto = texto[m.end():].strip(" ,.!?;:-—")
    return resto if len(resto) >= 3 else ""


def texto_de_mensagem(evento: dict, atual):
    """Acompanha uma mensagem do Muse pelos eventos do chat. Devolve (id, Reply) ou (None, None)."""
    from musegadget.muse_turn import Reply, _update_reply

    payload = evento.get("payload")
    nome = evento.get("event")
    if evento.get("type") != "event" or not isinstance(payload, dict) or nome not in (
            "delta.message_start", "delta.text_append", "delta.message_done", "message.assistant"):
        return None, None
    mid = payload.get("message_id") or evento.get("message_id") or payload.get("id")
    if not isinstance(mid, str) or not mid:
        return None, None
    return mid, _update_reply(atual or Reply(mid), nome, payload)


def _texto(v, limite: int = 160) -> str:
    if not isinstance(v, str):
        return ""
    v = " ".join(v.split())
    return v if len(v) <= limite else v[: limite - 1].rstrip() + "…"


def aprovacao_da(bruta: dict) -> dict | None:
    """Resume um pedido de aprovação do Muse (approvals.snapshot) no que a ilha mostra.
    Só leitura: aprovar ou recusar é no app do Muse (o SDK não oferece como responder)."""
    if not isinstance(bruta, dict) or not isinstance(bruta.get("approval_id"), str):
        return None
    d = bruta.get("display") if isinstance(bruta.get("display"), dict) else {}
    detalhes = []
    doc = d.get("request_preview_document") if isinstance(d.get("request_preview_document"), dict) else {}
    for bloco in doc.get("blocks") or []:
        for linha in (bloco.get("rows") or []) if isinstance(bloco, dict) else []:
            if isinstance(linha, dict) and _texto(linha.get("label")) and _texto(linha.get("value")):
                detalhes.append([_texto(linha.get("label"), 40), _texto(linha.get("value"), 120)])
    if not detalhes:
        for linha in d.get("detail_rows") or []:
            if isinstance(linha, dict) and _texto(linha.get("label")) and _texto(linha.get("value")):
                detalhes.append([_texto(linha.get("label"), 40), _texto(linha.get("value"), 120)])
    opcoes = [_texto(o.get("label_text"), 30) for o in bruta.get("decision_options") or []
              if isinstance(o, dict) and _texto(o.get("label_text"))]
    expira = bruta.get("request_expires_at_ms")
    return {
        "id": bruta["approval_id"],
        "app": _texto(d.get("display_name"), 40) or "Muse",
        "titulo": _texto(d.get("action_description") or d.get("action_label") or d.get("summary_title"), 90)
                  or "Ação que precisa da sua aprovação",
        "explicacao": _texto(d.get("rich_explanation") or d.get("short_explanation")
                             or d.get("purpose_summary") or d.get("reason"), 280),
        "detalhes": detalhes[:6],
        "opcoes": opcoes[:4],
        "expira_ms": expira if isinstance(expira, (int, float)) and not isinstance(expira, bool) else None,
    }


def aprovacoes_do_evento(evento: dict) -> tuple[list[dict], dict[str, str]] | None:
    """De um approvals.snapshot: (pendentes resumidas, {id: resultado} das recentes). None se não é."""
    if not isinstance(evento, dict) or evento.get("event") != "approvals.snapshot":
        return None
    payload = evento.get("payload") if isinstance(evento.get("payload"), dict) else {}
    agora_ms = time.time() * 1000
    pendentes = []
    for bruta in payload.get("pending_approvals") or payload.get("approvals") or []:
        a = aprovacao_da(bruta)
        if a is not None and (a["expira_ms"] is None or a["expira_ms"] > agora_ms):
            pendentes.append(a)
    recentes = {}
    for bruta in payload.get("recent_approvals") or []:
        if isinstance(bruta, dict) and isinstance(bruta.get("approval_id"), str):
            d = bruta.get("display") if isinstance(bruta.get("display"), dict) else {}
            recentes[bruta["approval_id"]] = _texto(d.get("outcome_label") or bruta.get("decision"), 40)
    return pendentes, recentes


def wav_de(pcm: bytes) -> bytes:
    import io
    import wave

    saida = io.BytesIO()
    with wave.open(saida, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(TAXA)
        w.writeframes(pcm)
    return saida.getvalue()


class Gravador:
    """Recorta uma fala do microfone: começa quando há som acima do limiar e termina no silêncio.

    alimentar() devolve None enquanto grava, "fala" quando a fala terminou (ou bateu no teto)
    e "silencio" se ninguém falou dentro da espera (espera_s=None espera para sempre).
    """

    def __init__(self, limiar: float, espera_s: float | None, pausa_s: float = FIM_FALA_S,
                 maximo_s: float = MAXIMO_FALA_S, folga_comeco_s: float = FOLGA_COMECO_S) -> None:
        self.limiar_base, self.espera_s, self.pausa_s = float(limiar), espera_s, float(pausa_s)
        self.folga_comeco_s = float(folga_comeco_s)
        self.maximo_s = float(maximo_s)
        # Ruído de fundo medido enquanto ninguém fala: o limiar sobe junto em sala barulhenta.
        self.piso = float(limiar) / 3.0
        self._antes: list[bytes] = []
        self._antes_s = 0.0
        self._fala: list[bytes] = []
        self._fala_s = 0.0
        self._som_s = 0.0
        self._quieto_s = 0.0
        self._alto_seguido_s = 0.0
        self._passou_s = 0.0
        self.falando = False

    def alimentar(self, pcm: bytes) -> str | None:
        dura = len(pcm) / (2 * TAXA)
        rms = rms_de(pcm)
        alto = rms >= self.limiar
        if not self.falando:
            if not alto:
                self.piso += (rms - self.piso) * 0.05
            self._passou_s += dura
            self._antes.append(pcm)
            self._antes_s += dura
            self._som_s = self._som_s + dura if alto else 0.0
            # Mantém o trecho que antecede a fala mais o que já conta como início dela.
            while self._antes_s - len(self._antes[0]) / (2 * TAXA) >= ANTES_DA_FALA_S + self._som_s:
                self._antes_s -= len(self._antes.pop(0)) / (2 * TAXA)
            if self._som_s >= INICIO_FALA_S:
                self.falando = True
                self._fala, self._fala_s = self._antes, self._antes_s
                self._antes = []
            elif self.espera_s is not None and self._passou_s >= self.espera_s:
                return "silencio"
            return None
        self._fala.append(pcm)
        self._fala_s += dura
        # Só som contínuo conta como fala: um clique de tecla ou de mouse (um quadro só)
        # não zera a pausa, senão a gravação não acaba enquanto a pessoa digita.
        self._alto_seguido_s = self._alto_seguido_s + dura if alto else 0.0
        if self._alto_seguido_s >= TRANSIENTE_S:
            self._quieto_s = 0.0
        elif not alto or self._quieto_s > 0.0:
            self._quieto_s += dura
        # Logo no começo a pessoa costuma parar para pensar: tolera uma pausa maior.
        pausa = self.pausa_s + (self.folga_comeco_s if self._fala_s - self._quieto_s < COMECO_FALA_S else 0.0)
        if self._quieto_s >= pausa or self._fala_s >= self.maximo_s:
            return "fala"
        return None

    @property
    def duracao(self) -> float:
        return self._fala_s

    @property
    def limiar(self) -> float:
        return max(self.limiar_base, self.piso * 3.0)

    def wav(self) -> bytes:
        return wav_de(b"".join(self._fala))


class VozLocal:
    """O processo que transcreve e fala (voz_local.py), carregado só quando a voz é usada."""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.proc: asyncio.subprocess.Process | None = None
        self.trava = asyncio.Lock()
        self.usado_em = time.monotonic()
        self._id = 0

    def ativo(self) -> bool:
        return self.proc is not None and self.proc.returncode is None

    def ocupado(self) -> bool:
        return self.trava.locked()

    async def _garantir(self) -> None:
        if self.ativo():
            return
        python = Path(self.cfg["python_voz"])
        if not python.exists():
            raise FileNotFoundError(f"não achei o Python da voz local em {python}")
        # O faster-whisper na GPU precisa das bibliotecas da NVIDIA que vêm dentro do ambiente.
        nvidia = sorted(str(d) for d in python.parent.parent.glob("lib/python*/site-packages/nvidia/*/lib"))
        ambiente = dict(os.environ, HF_HUB_OFFLINE="1",
                        LD_LIBRARY_PATH=":".join(nvidia + [os.environ.get("LD_LIBRARY_PATH", "")]).strip(":"))
        self.proc = await asyncio.create_subprocess_exec(
            str(python), str(AQUI / "voz_local.py"), stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            limit=64 * 1024 * 1024, env=ambiente)
        pronto = json.loads(await asyncio.wait_for(self.proc.stdout.readline(), 60) or b"{}")
        if not pronto.get("pronto"):
            raise ConnectionError("a voz local não iniciou")

    async def _pedir(self, pedido: dict, prazo: float):
        """Manda um pedido e devolve as respostas dele; as de pedidos abandonados são puladas."""
        async with self.trava:
            self.usado_em = time.monotonic()  # conta a partir do pedido, não da primeira resposta
            await self._garantir()
            proc = self.proc  # fechar() não troca o processo no meio: ele também pega a trava
            self._id += 1
            ident = self._id
            proc.stdin.write(json.dumps({**pedido, "id": ident}).encode() + b"\n")
            await proc.stdin.drain()
            while True:
                linha = await asyncio.wait_for(proc.stdout.readline(), prazo)
                if not linha:
                    raise ConnectionError("a voz local parou")
                resposta = json.loads(linha)
                if resposta.get("id") != ident:
                    continue
                self.usado_em = time.monotonic()
                yield resposta
                if resposta.get("fim"):
                    return

    async def aquecer(self, partes: tuple[str, ...] = ("ouvir", "falar")) -> None:
        async for _ in self._pedir({"op": "aquecer", "partes": list(partes)}, 180):
            pass

    async def transcrever(self, wav: bytes) -> str:
        import base64

        async for r in self._pedir({"op": "transcrever", "wav_b64": base64.b64encode(wav).decode()}, 180):
            if r.get("erro"):
                raise RuntimeError(r["erro"])
            if r.get("fim"):
                return str(r.get("texto") or "")
        return ""

    async def falar(self, texto: str):
        """Gera a fala e devolve o PCM aos pedaços, frase por frase."""
        import base64

        pedido = {"op": "falar", "texto": texto, "voz": self.cfg["voz"], "velocidade": self.cfg["velocidade"]}
        async for r in self._pedir(pedido, 180):
            if r.get("erro"):
                raise RuntimeError(r["erro"])
            if r.get("pcm_b64"):
                yield base64.b64decode(r["pcm_b64"])

    async def fechar(self) -> None:
        async with self.trava:  # nunca no meio de um pedido, nem trocando o processo de um pedido novo
            proc, self.proc = self.proc, None
            if proc is not None and proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 5)
                except asyncio.TimeoutError:
                    proc.kill()



def tempo_de_leitura(texto: str) -> float:
    """Quanto tempo uma resposta escrita fica na ilha: o bastante para ler, sem prender a tela."""
    return max(3.0, min(25.0, len(texto) / 14.0))


def interpretar_comando(linha: str) -> tuple[str, str]:
    """'msg oi tudo bem' -> ('msg', 'oi tudo bem'); 'hey on' -> ('hey', 'on')."""
    partes = linha.strip().split(None, 1)
    if not partes:
        return "", ""
    return partes[0].lower(), partes[1].strip() if len(partes) > 1 else ""


def acao_do_log(linha: str, atual: str | None) -> tuple[str | None, bool]:
    """Lê uma linha do log do musegadget. Devolve (ação em curso, se a linha mudou algo)."""
    m = RE_INVOCA.search(linha)
    if m:
        return m.group(1), True
    m = RE_TERMINA.search(linha)
    if m and atual is not None and m.group(1) == atual:
        return None, True
    return atual, False


class Medidor:
    """Envolve o áudio ao vivo do SDK para medir o volume do microfone e da fala."""

    def __init__(self, audio, ponte: "Ponte") -> None:
        self._audio, self._ponte = audio, ponte

    async def frames(self):
        async for pcm in self._audio.frames():
            self._ponte.nivel_mic = nivel_de(pcm)
            yield pcm

    def write(self, pcm: bytes):
        nivel = nivel_de(pcm)
        if nivel > 0.04:
            self._ponte.nivel_fala = nivel
            self._ponte.ultima_fala = time.monotonic()
        return self._audio.write(pcm)

    def __getattr__(self, nome):
        return getattr(self._audio, nome)


class Ponte:
    def __init__(self) -> None:
        self.cfg = dict(PADRAO)
        try:
            self.cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        self.voz = VozLocal(self.cfg)
        self.base = "parado"       # parado | pensando | falando (fora de conversa por voz)
        self.texto = ""
        self.acao: str | None = None
        self.acao_ate = 0.0
        self.ultima_acao = ""
        self.aviso = ""
        self.aviso_ate = 0.0
        self.hey_ativo = False
        self.voce = ""             # a última fala transcrita, para a ilha mostrar
        # Voz
        self.em_chamada = False
        self.trabalhando = False
        self.fala = ""
        self.nivel_mic = 0.0
        self.nivel_fala = 0.0
        self.ultima_fala = 0.0
        self.gatilho = asyncio.Event()
        self.quer_falar = False
        self.tarefa_chamada: asyncio.Task | None = None
        self.parada_pedida = False  # distingue "Parar" na ilha de a ponte inteira sendo encerrada
        self.tarefa_texto: asyncio.Task | None = None
        self._detector = None
        self._detector_erro = ""
        self._publicado = ""
        self._publicado_em = 0.0
        self.status = ""           # o que o Muse diz estar fazendo (pesquisando, executando…)
        self.nome = ""             # o nome que a pessoa deu ao Muse
        self.corte = 0             # sobe a cada "pular"/"parar"/"mudo": corta a fala que está saindo
        self.gpu_apertada = False   # jogo ou outro programa precisa da placa: a voz cede a vez
        self.terminar_fala = False  # "Terminei" da ilha: fecha a gravação agora, sem esperar a pausa
        self.falas_ativas = 0      # falas da ponte tocando agora (o Hey Muse não deve se ouvir)
        self.tarefa_leitura: asyncio.Task | None = None  # leitura em voz alta de mensagem do chat
        self.ultima_resposta = ""
        self.ids_entregues: dict[str, None] = {}  # mensagens do Muse que os turnos da ilha já entregaram
        self.turnos_ativos = 0                    # turnos da própria ilha em andamento
        self.fila_app: asyncio.Queue | None = None
        self.aprovacoes: list[dict] = []          # pedidos de aprovação esperando você no app
        self.aprovacoes_avisadas: dict[str, str] = {}  # id -> título, já anunciadas
        self.historia: list[dict] = self._carregar_conversa()
        self.rev = int(time.time()) % 1_000_000_000

    # ---------- Estado ----------

    def salvar_cfg(self) -> None:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cfg, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, CONFIG)

    def avisar(self, texto: str, segundos: float = AVISO_S) -> None:
        log.warning("%s", texto)
        self.aviso, self.aviso_ate = texto, time.monotonic() + segundos
        self.publicar()

    # ---------- Conversa (textos inteiros, para mensagens longas) ----------

    @staticmethod
    def _carregar_conversa() -> list[dict]:
        try:
            linhas = HISTORICO_CONVERSA.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        itens = []
        for linha in linhas[-CONVERSA_MAX:]:
            try:
                item = json.loads(linha)
            except ValueError:
                continue
            if isinstance(item, dict) and isinstance(item.get("texto"), str):
                itens.append(item)
        return itens

    def registrar(self, quem: str, texto: str) -> None:
        """quem: voce | muse | acao | nota."""
        texto = texto.strip()
        if not texto:
            return
        if quem == "muse":
            self.ultima_resposta = texto
        ultimo = self.historia[-1] if self.historia else None
        # A mesma ação repetida em seguida vira um contador, sem encher a conversa.
        if quem == "acao" and ultimo and ultimo.get("quem") == "acao" and ultimo.get("base") == texto:
            ultimo["vezes"] = int(ultimo.get("vezes", 1)) + 1
            ultimo["texto"] = f"{texto} ×{ultimo['vezes']}"
            self.publicar_conversa(gravar=None)
            return
        item = {"quem": quem, "texto": texto, "hora": time.strftime("%H:%M")}
        if quem == "acao":
            item["base"] = texto
        self.historia.append(item)
        del self.historia[:-CONVERSA_MAX]
        self.publicar_conversa(gravar=item)

    def publicar_conversa(self, gravar: dict | None) -> None:
        self.rev += 1
        corpo = json.dumps({"rev": self.rev, "itens": [
            {k: v for k, v in i.items() if k in ("quem", "texto", "hora")} for i in self.historia]},
            ensure_ascii=False)
        tmp = ARQUIVO_CONVERSA.with_suffix(".tmp")
        try:
            tmp.write_text(corpo, encoding="utf-8")
            os.replace(tmp, ARQUIVO_CONVERSA)
        except OSError as exc:
            log.warning("não consegui publicar a conversa: %s", exc)
        if gravar is None:
            return
        try:
            ESTADO_DIR.mkdir(parents=True, exist_ok=True)
            with HISTORICO_CONVERSA.open("a", encoding="utf-8") as f:
                f.write(json.dumps(gravar, ensure_ascii=False) + "\n")
            if HISTORICO_CONVERSA.stat().st_size > 2_000_000:
                linhas = HISTORICO_CONVERSA.read_text(encoding="utf-8").splitlines()[-CONVERSA_DISCO:]
                HISTORICO_CONVERSA.write_text("\n".join(linhas) + "\n", encoding="utf-8")
        except OSError as exc:
            log.warning("não consegui guardar a conversa: %s", exc)

    def limpar_conversa(self) -> None:
        self.historia.clear()
        try:
            HISTORICO_CONVERSA.unlink()
        except OSError:
            pass
        self.publicar_conversa(gravar=None)

    def retrato(self) -> dict:
        """O que vai para o arquivo de estado agora."""
        agora = time.monotonic()
        soando = agora - self.ultima_fala < CAUDA_FALA_S
        estado, texto, nivel = self.base, self.texto, None
        if self.em_chamada:
            if soando:
                estado, texto, nivel = "falando", self.fala, self.nivel_fala
            elif self.trabalhando:
                estado, texto = "pensando", self.status
            else:
                estado, texto, nivel = "ouvindo", "", self.nivel_mic
        elif estado == "falando" and soando:
            nivel = self.nivel_fala  # resposta de mensagem escrita sendo falada
        # O que o Muse executa no PC aparece por cima, menos enquanto ele fala.
        # Fica visível até acao_ate mesmo se o comando terminar em milissegundos.
        if (self.acao is not None or agora < self.acao_ate) and estado != "falando":
            estado, nivel = "agindo", None
            texto = NOMES_DE_ACAO.get(self.ultima_acao, self.ultima_acao)
        if estado == "pensando" and not texto:
            texto = self.status
        retrato = {"estado": estado, "texto": texto, "hey_muse": self.hey_ativo,
                   "direto": bool(self.cfg["direto"]), "voce": self.voce, "nome": self.nome,
                   "rev": self.rev, "sons": bool(self.cfg["sons"]),
                   "falar_texto": bool(self.cfg["falar_texto"]), "ler_app": bool(self.cfg["ler_app"]),
                   "mudo": bool(self.cfg["mudo"]),
                   "aprovacoes": [{k: a[k] for k in ("id", "app", "titulo", "explicacao", "detalhes", "opcoes")}
                                  for a in self.aprovacoes]}
        if nivel is not None:
            retrato["nivel"] = round(nivel, 3)
        if self.aviso and agora < self.aviso_ate:
            retrato["aviso"] = self.aviso
        return retrato

    def publicar(self, forcar: bool = False) -> None:
        corpo = json.dumps(self.retrato(), ensure_ascii=False)
        agora = time.monotonic()
        # Reescreve mesmo sem mudança de vez em quando: o applet trata estado ativo parado
        # há 20 s como ponte travada.
        if not forcar and corpo == self._publicado and agora - self._publicado_em < 5.0:
            return
        tmp = ARQUIVO_ESTADO.with_suffix(".ponte.tmp")
        tmp.write_text(corpo, encoding="utf-8")
        os.replace(tmp, ARQUIVO_ESTADO)
        self._publicado, self._publicado_em = corpo, agora

    def definir(self, base: str, texto: str = "") -> None:
        self.base, self.texto = base, texto
        self.publicar()

    async def relogio(self) -> None:
        while True:
            falando = time.monotonic() - self.ultima_fala < CAUDA_FALA_S
            await asyncio.sleep(PUBLICAR_S if self.em_chamada or falando else 0.5)
            try:
                self.publicar()
            except OSError as exc:  # disco cheio, pasta sumiu: tenta de novo no próximo tique
                log.warning("não consegui publicar o estado: %s", exc)
            # Ação que nunca viu o fim (serviço reiniciou no meio) não fica na tela para sempre.
            if self.acao is not None and time.monotonic() - self.acao_ate > 120:
                self.acao = None
            # Modelos de voz parados ocupam a GPU à toa.
            ocupada = self.voz.ocupado() or (self.tarefa_texto is not None and not self.tarefa_texto.done())
            if (self.voz.ativo() and not ocupada and not self.em_chamada and not self.cfg["direto"]
                    and not self.cfg["hey_muse"]
                    and time.monotonic() - self.voz.usado_em > float(self.cfg["descarregar_s"])):
                log.info("voz local sem uso: descarregando")
                await self.voz.fechar()

    async def vigiar_gpu(self) -> None:
        """Com a placa de vídeo quase cheia (um jogo, por exemplo), descarrega a voz parada:
        o "Ei Muse" segue no detector rápido (CPU) e a transcrição volta quando a placa folga."""
        import shutil

        if not shutil.which("nvidia-smi"):
            return
        while True:
            await asyncio.sleep(20)
            try:
                codigo, saida = await self._rodar("nvidia-smi", "--query-gpu=memory.used,memory.total",
                                                  "--format=csv,noheader,nounits", prazo=10)
                usada, total = (float(x) for x in saida.decode().splitlines()[0].split(","))
            except Exception:
                continue
            livre = total - usada
            if not self.gpu_apertada and livre < GPU_APERTADA_MIB:
                self.gpu_apertada = True
                log.info("placa de vídeo quase cheia (%.0f MiB livres): a voz cede a vez", livre)
            elif self.gpu_apertada and livre > GPU_FOLGADA_MIB:
                self.gpu_apertada = False
                log.info("placa de vídeo folgou (%.0f MiB livres)", livre)
            ocupada = self.voz.ocupado() or (self.tarefa_texto is not None and not self.tarefa_texto.done())
            if (self.gpu_apertada and self.voz.ativo() and not ocupada and not self.em_chamada
                    and not self.cfg["direto"] and time.monotonic() - self.voz.usado_em > 45):
                log.info("descarregando a voz para liberar a placa de vídeo")
                await self.voz.fechar()

    # ---------- O que o Muse executa no PC ----------

    async def seguir_log(self) -> None:
        while True:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "journalctl", "-u", "musegadget", "-f", "-n", "0", "-o", "cat",
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, limit=1024 * 1024)
            except OSError as exc:
                log.warning("sem journalctl, a ilha não mostra as ações do Muse: %s", exc)
                return
            try:
                async for bruto in proc.stdout:
                    linha = bruto.decode("utf-8", "replace")
                    nova, mudou = acao_do_log(linha, self.acao)
                    if mudou:
                        if nova is not None:
                            self.ultima_acao = nova
                            self.acao_ate = time.monotonic() + 1.5
                            self.registrar("acao", NOMES_DE_ACAO.get(nova, nova))
                        self.acao = nova
                        self.publicar()
                    elif "the Muse removed this device" in linha:
                        self.avisar("O Muse removeu este PC. Pareie de novo com: sudo musegadget pair")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # linha gigante, journal reiniciado: segue lendo
                log.warning("leitura do log do Muse caiu: %s", type(exc).__name__)
            finally:
                self.acao = None
                if proc.returncode is None:
                    proc.terminate()
                await proc.wait()
            await asyncio.sleep(3)

    # ---------- Áudio ----------

    def abrir_audio(self):
        try:
            from musegadget.voice_audio import LiveAudio

            self.fixar_microfone()
            return Medidor(LiveAudio(), self)
        except Exception as exc:
            self.avisar(f"Não consegui abrir microfone e caixa de som: {exc}")
            return None

    def fixar_microfone(self) -> None:
        """Prende a captura ao microfone configurado, em vez do padrão do sistema (que muda
        quando outro aparelho é plugado ou um app troca a entrada). O SDK abre o dispositivo
        padrão do PortAudio; aqui a entrada padrão vira o ALSA "pipewire", que obedece a
        PIPEWIRE_NODE. Não usar o ALSA "pulse": com ele a thread de áudio do PortAudio gira
        sem dormir e come um núcleo inteiro (medido: 53 a 99% contra 1% pelo PipeWire)."""
        microfone = str(self.cfg.get("microfone") or "")
        if not microfone:
            return
        import sounddevice

        os.environ["PIPEWIRE_NODE"] = microfone
        os.environ["PULSE_SOURCE"] = microfone
        entradas = {aparelho["name"]: indice for indice, aparelho in enumerate(sounddevice.query_devices())
                    if aparelho["max_input_channels"] > 0}
        for nome in ("pipewire", "pulse"):
            if nome in entradas:
                if nome == "pulse":
                    log.warning("sem a entrada ALSA 'pipewire': usando 'pulse', que gasta mais CPU")
                sounddevice.default.device = (entradas[nome], sounddevice.default.device[1])
                return
        log.warning("sem entrada ALSA do PipeWire: a captura segue no microfone padrão do sistema")

    async def tocar(self, audio, pcm: bytes) -> None:
        while True:
            try:
                na_fila = audio.write(pcm)
                break
            except OSError as exc:
                if "queue full" not in str(exc):
                    raise
                await asyncio.sleep(0.02)
        # A caixa de som toca em tempo real: segura o passo para a fila não estourar.
        if isinstance(na_fila, int) and na_fila > 3 * QUADRO:
            await asyncio.sleep(0.04)

    async def falar(self, audio, texto: str, limitar: bool = True) -> None:
        """Fala o texto com a voz local, medindo o volume para o mascote mexer junto.
        Respostas longas: fala o começo e avisa que o resto está escrito na ilha."""
        if self.cfg["mudo"]:
            return
        fala = texto_para_voz(texto)
        if limitar:
            fala, cortou = cortar_fala(fala, int(self.cfg["falar_max_letras"]))
            if cortou:
                fala += " … O resto está escrito na ilha."
        if not fala:
            return
        minha = None  # o corte vale para a fala que já está saindo, não para as que esperam a vez
        self.falas_ativas += 1
        try:
            async for pcm in self.voz.falar(fala):
                if minha is None:
                    minha = self.corte
                cortada = False
                for i in range(0, len(pcm), QUADRO):
                    if self.corte != minha or self.cfg["mudo"]:
                        cortada = True
                        break
                    await self.tocar(audio, pcm[i:i + QUADRO])
                if cortada:
                    audio.flush()
                    log.info("fala cortada")
                    break
            else:
                await asyncio.sleep(0.45)  # o fim da fila ainda está saindo na caixa
        except asyncio.CancelledError:
            try:
                audio.flush()
            except Exception:
                pass
            raise
        finally:
            self.falas_ativas -= 1
            self.ultima_fala = max(self.ultima_fala, time.monotonic())

    async def soar(self, audio, qual: str) -> None:
        """Bipe de aviso: "ouvindo" (subindo) ou "entendi" (descendo)."""
        if not self.cfg["sons"] or self.cfg["mudo"] or audio is None:
            return
        pcm = bipe((880.0, 1320.0)) if qual == "ouvindo" else bipe((990.0, 660.0), 0.05, 0.12)
        try:
            for i in range(0, len(pcm), QUADRO):
                audio.write(pcm[i:i + QUADRO])  # direto: o bipe não mexe na boca do mascote
            await asyncio.sleep(len(pcm) / (2 * TAXA) + 0.12)
        except Exception as exc:
            log.debug("bipe falhou: %s", exc)

    async def gravar(self, audio, espera_s: float | None) -> bytes | None:
        """Ouve até a pessoa terminar de falar. None se ninguém falou dentro da espera."""
        gravador = Gravador(self.cfg["limiar_voz"], espera_s, float(self.cfg["pausa_s"]))
        tudo: list[bytes] = []  # para o "Terminei" de quem falou baixo demais para abrir a gravação
        pico = 0.0
        try:
            async for pcm in audio.frames():
                fim = gravador.alimentar(pcm)
                if not gravador.falando:
                    tudo.append(pcm)
                    del tudo[:-int(30 / 0.04)]
                    pico = max(pico, rms_de(pcm))
                if self.terminar_fala:
                    if gravador.falando:
                        log.info("fala fechada pelo botão (%.1f s)", gravador.duracao)
                        return gravador.wav()
                    if pico >= gravador.limiar_base * 0.3 and tudo:
                        # Falou baixo: o Whisper decide se havia fala (sem fala, volta vazio).
                        log.info("fala fechada pelo botão, abaixo do limiar (pico %.0f)", pico)
                        return wav_de(b"".join(tudo))
                    self.avisar("Não ouvi nada. Fale um pouco mais perto do microfone.", 5)
                    return None
                if fim == "fala":
                    log.info("fala fechada pela pausa (%.1f s)", gravador.duracao)
                    return gravador.wav()
                if fim == "silencio":
                    return None
            return None
        finally:
            self.terminar_fala = False

    # ---------- Texto ----------

    async def _socket_servico(self):
        from musegadget import config

        return await asyncio.open_unix_connection(str(config.socket_path()), limit=8 * 1024 * 1024)

    async def _pedido_servico(self, pedido: dict, prazo: float = 30) -> dict:
        leitor, escritor = await self._socket_servico()
        try:
            escritor.write(json.dumps(pedido).encode() + b"\n")
            await escritor.drain()
            return json.loads(await asyncio.wait_for(leitor.readline(), prazo) or b"{}")
        finally:
            escritor.close()

    async def acompanhar(self, leitor_resp, seguidor, ao_responder, prazo_s: float) -> int:
        """Segue um turno do Muse: atualiza o status e entrega cada resposta pronta, na ordem.
        Devolve quantas respostas foram entregues."""
        turno, entregues, prazo = leitor_resp.turn, set(), time.monotonic() + prazo_s
        self.turnos_ativos += 1
        try:
            return await self._acompanhar(turno, entregues, prazo, leitor_resp, seguidor, ao_responder)
        finally:
            self.turnos_ativos -= 1
            for mid in turno.replies:
                self.marcar_entregue(mid)
            self.status = ""

    def marcar_entregue(self, mid: str) -> None:
        self.ids_entregues[mid] = None
        while len(self.ids_entregues) > 500:
            self.ids_entregues.pop(next(iter(self.ids_entregues)))

    def talvez_parado(self) -> None:
        """Volta a "parado" só se nada mais está usando a ilha (outra mensagem, leitura, voz)."""
        atual = asyncio.current_task()
        for t in (self.tarefa_texto, self.tarefa_leitura):
            if t is not None and t is not atual and not t.done():
                return
        if not self.em_chamada:
            self.definir("parado")

    async def _acompanhar(self, turno, entregues, prazo, leitor_resp, seguidor, ao_responder) -> int:
        while True:
            novo_status = status_em_portugues(turno.activity_code) if turno.busy else ""
            if novo_status != self.status:
                self.status = novo_status
                self.publicar()
            for mid, resposta in list(turno.replies.items()):
                if resposta.done and mid not in entregues and resposta.text.strip():
                    entregues.add(mid)
                    self.marcar_entregue(mid)
                    self.status = ""
                    await ao_responder(texto_limpo(resposta.text))
            agora = time.monotonic()
            if turno.settled(agora) or (entregues and turno.complete(agora)):
                break
            if self.aprovacoes and agora > prazo - 60:
                prazo = agora + 60  # o Muse espera a sua decisão no app: o turno não venceu
            if seguidor.done() or agora > prazo:
                # Sobrou texto ainda sendo escrito: entrega o que veio.
                for mid, resposta in list(turno.replies.items()):
                    if mid not in entregues and resposta.text.strip():
                        entregues.add(mid)
                        await ao_responder(texto_limpo(resposta.text))
                if not entregues:
                    self.avisar("O Muse não respondeu a tempo." if agora > prazo
                                else "A conexão com o Muse caiu antes da resposta.")
                break
            leitor_resp.changed.clear()
            try:
                await asyncio.wait_for(leitor_resp.changed.wait(), 0.25)
            except asyncio.TimeoutError:
                pass
        return len(entregues)

    async def mensagem(self, texto: str, imagem: dict | None = None) -> None:
        from musegadget import service
        from musegadget.muse_turn import MuseTurn

        inicio = time.monotonic()
        if not self.em_chamada:
            self.definir("pensando")
        # A voz carrega enquanto o Muse pensa: a resposta sai sem a espera do modelo.
        if self.cfg["falar_texto"] and not self.em_chamada:
            aquecendo = asyncio.ensure_future(self.voz.aquecer(("falar",)))
            aquecendo.add_done_callback(lambda t: t.cancelled() or t.exception())
        try:
            sub_leitor, sub_escritor = await self._socket_servico()
        except OSError:
            self.definir("parado")
            self.avisar("O serviço do Muse não respondeu. Veja: systemctl status musegadget")
            return
        leitor_resp = service._ReplyReader(MuseTurn(None))
        audio = None
        pronto = asyncio.Event()

        async def bombear():
            async for bruto in sub_leitor:
                registro = json.loads(bruto)
                tipo = registro.get("type")
                if tipo == "ready":
                    pronto.set()
                elif tipo == "chat_event":
                    leitor_resp.take(registro.get("event") or {})
                elif tipo == "error":
                    raise ConnectionError(registro.get("error") or "assinatura do chat falhou")

        seguidor = asyncio.ensure_future(bombear())
        try:
            sub_escritor.write(json.dumps({"op": "subscribe_chat"}).encode() + b"\n")
            await sub_escritor.drain()
            espera = asyncio.ensure_future(pronto.wait())
            await asyncio.wait({espera, seguidor}, timeout=15, return_when=asyncio.FIRST_COMPLETED)
            espera.cancel()
            if not pronto.is_set():
                self.definir("parado")
                self.avisar("Não consegui acompanhar as respostas do Muse (o serviço está conectado?).")
                return
            pedido = {"message": texto}
            if imagem is not None:
                pedido["image"] = imagem
            resposta = await self._pedido_servico(pedido, 60)
            if not resposta.get("ok"):
                self.definir("parado")
                self.avisar(f"Mensagem não entregue: {resposta.get('error') or 'erro desconhecido'}")
                return
            leitor_resp.acknowledge(service.acknowledgement(resposta), fresh=False)

            async def ao_responder(fala: str) -> None:
                nonlocal audio
                self.registrar("muse", fala)
                if self.em_chamada:
                    return  # a conversa por voz é dona da caixa de som; o texto fica na ilha
                if self.cfg["mudo"]:
                    return  # mudo: a resposta fica só escrita na conversa
                self.definir("falando", fala)
                if self.cfg["falar_texto"] and not self.cfg["mudo"] and audio is None:
                    audio = self.abrir_audio()
                try:
                    if audio is not None:
                        await self.falar(audio, fala)
                    else:
                        await asyncio.sleep(tempo_de_leitura(fala))
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    log.warning("não consegui falar a resposta: %s", exc)
                    await asyncio.sleep(tempo_de_leitura(fala))
                self.definir("pensando")

            entregues = await self.acompanhar(leitor_resp, seguidor, ao_responder,
                                              float(self.cfg["prazo_texto_s"]))
            if entregues and time.monotonic() - inicio > float(self.cfg["notificar_apos_s"]):
                self.notificar(self.ultima_resposta)
        finally:
            seguidor.cancel()
            await asyncio.gather(seguidor, return_exceptions=True)
            sub_escritor.close()
            if audio is not None:
                audio.close()
            self.status = ""
            self.talvez_parado()

    def notificar(self, texto: str) -> None:
        nome = self.nome or "Muse"
        resumo = texto if len(texto) <= 240 else texto[:237].rstrip() + "…"
        self.em_segundo_plano(self._rodar("notify-send", "-a", "Ilha do Muse", "-i",
                                          "audio-input-microphone-symbolic", f"{nome} respondeu", resumo, prazo=10))

    def em_segundo_plano(self, corotina) -> None:
        """Tarefa sem dono: o erro dela vai para o log em vez de sumir ("never retrieved")."""
        def ver(t: asyncio.Task) -> None:
            if not t.cancelled() and t.exception() is not None:
                log.warning("tarefa em segundo plano falhou: %s", t.exception())
        asyncio.ensure_future(corotina).add_done_callback(ver)

    def pedir_mensagem(self, texto: str, imagem: dict | None = None, mostrar: str | None = None) -> None:
        if self.tarefa_texto is not None and not self.tarefa_texto.done():
            self.avisar("Ainda estou esperando a resposta da mensagem anterior.", 5)
            return
        self.tarefa_texto = asyncio.create_task(self.conversar_texto(texto, imagem, mostrar))

    async def conversar_texto(self, texto: str, imagem: dict | None = None, mostrar: str | None = None) -> None:
        self.registrar("voce", mostrar or texto)
        await self._texto_seguro(texto, imagem)

    async def _texto_seguro(self, texto: str, imagem: dict | None = None) -> None:
        try:
            await self.mensagem(texto, imagem)
        except asyncio.CancelledError:
            self.talvez_parado()
            raise
        except Exception as exc:  # a ponte não pode cair por causa de uma mensagem
            log.warning("mensagem falhou: %s: %s", type(exc).__name__, exc)
            self.talvez_parado()
            self.avisar(f"Falha ao falar com o Muse ({type(exc).__name__}).")

    # ---------- Tela e área de transferência ----------

    async def _rodar(self, *cmd: str, prazo: float = 20, entrada: bytes | None = None) -> tuple[int, bytes]:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.PIPE if entrada is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            saida, _ = await asyncio.wait_for(proc.communicate(entrada), prazo)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return -1, b""
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.kill()  # "parar" no meio do print: o processo não fica solto
            raise
        return proc.returncode, saida

    async def capturar_tela(self) -> dict | None:
        """Tira um print da tela e devolve a imagem pronta para o Muse (JPEG até 2 MiB)."""
        import base64
        import shutil
        import tempfile

        with tempfile.TemporaryDirectory(dir=RUNTIME, prefix="ilha-tela-") as pasta:
            codigo, _ = await self._rodar("cosmic-screenshot", "--interactive=false", "--modal=false",
                                          "--notify=false", "-s", pasta)
            pngs = sorted(Path(pasta).glob("*.png"), key=lambda f: f.stat().st_mtime)
            if codigo != 0 or not pngs:
                self.avisar("Não consegui tirar o print da tela.")
                return None
            ffmpeg = shutil.which("ffmpeg") or str(Path.home() / ".local/bin/ffmpeg")
            for largura, q in ((1920, 4), (1600, 6), (1280, 9)):
                jpg = Path(pasta) / f"tela-{largura}.jpg"
                codigo, _ = await self._rodar(ffmpeg, "-loglevel", "error", "-y", "-i", str(pngs[-1]), "-vf",
                                              f"scale='min({largura},iw)':-2", "-q:v", str(q), str(jpg))
                if codigo == 0 and jpg.exists() and jpg.stat().st_size <= 2 * 1024 * 1024 - 4096:
                    return {"mime_type": "image/jpeg", "filename": "tela.jpg",
                            "data_base64": base64.b64encode(jpg.read_bytes()).decode("ascii")}
            dados = pngs[-1].read_bytes()
            if len(dados) <= 2 * 1024 * 1024 - 4096:
                return {"mime_type": "image/png", "filename": "tela.png",
                        "data_base64": base64.b64encode(dados).decode("ascii")}
        self.avisar("O print ficou grande demais para enviar ao Muse.")
        return None

    async def enviar_tela(self, pergunta: str) -> None:
        if not self.em_chamada:
            self.definir("pensando")
        imagem = await self.capturar_tela()
        if imagem is None:
            self.talvez_parado()
            return
        pergunta = pergunta or "Olhe minha tela e me diga o que você vê e como pode me ajudar."
        await self.conversar_texto(pergunta, imagem, mostrar=f"🖼 {pergunta}")

    async def enviar_area(self, pergunta: str) -> None:
        """Manda ao Muse o que está copiado: texto ou imagem."""
        import base64

        codigo, tipos = await self._rodar("wl-paste", "--list-types", prazo=5)
        tipos_l = tipos.decode("utf-8", "replace").split() if codigo == 0 else []
        imagem_tipo = next((t for t in ("image/png", "image/jpeg", "image/webp", "image/gif") if t in tipos_l), None)
        if imagem_tipo:
            codigo, dados = await self._rodar("wl-paste", "--no-newline", "-t", imagem_tipo, prazo=10)
            if codigo == 0 and 0 < len(dados) <= 2 * 1024 * 1024 - 4096:
                pergunta = pergunta or "O que é esta imagem?"
                imagem = {"mime_type": imagem_tipo, "filename": "colado." + imagem_tipo.split("/")[1],
                          "data_base64": base64.b64encode(dados).decode("ascii")}
                await self.conversar_texto(pergunta, imagem, mostrar=f"🖼 {pergunta}")
                return
            self.avisar("A imagem copiada é grande demais (máximo 2 MiB).")
            return
        codigo, dados = await self._rodar("wl-paste", "--no-newline", "-t", "text", prazo=5)
        texto = dados.decode("utf-8", "replace").strip() if codigo == 0 else ""
        if not texto:
            self.avisar("Não há nada copiado para mandar.", 6)
            return
        texto = texto[:30000]
        mensagem = f"{pergunta}\n\n{texto}" if pergunta else texto
        mostrar = (f"{pergunta}\n" if pergunta else "") + f"📋 {texto[:300]}{'…' if len(texto) > 300 else ''}"
        await self.conversar_texto(mensagem, mostrar=mostrar)

    async def copiar_resposta(self) -> None:
        if not self.ultima_resposta:
            self.avisar("Ainda não há resposta para copiar.", 5)
            return
        codigo, _ = await self._rodar("wl-copy", prazo=5, entrada=self.ultima_resposta.encode("utf-8"))
        self.avisar("Resposta copiada." if codigo == 0 else "Não consegui copiar.", 4)

    async def repetir(self) -> None:
        if not self.ultima_resposta or self.em_chamada:
            return
        if self.cfg["mudo"]:
            self.avisar("O mudo está ligado: a resposta está escrita na conversa.", 5)
            return
        audio = self.abrir_audio()
        if audio is None:
            return
        self.definir("falando", self.ultima_resposta)
        try:
            await self.falar(audio, self.ultima_resposta, limitar=False)
        finally:
            audio.close()
            self.talvez_parado()

    def tarefa_avulsa(self, corotina) -> None:
        """Roda um comando demorado (print, colar, copiar) sem prender o socket da ilha."""
        if self.tarefa_texto is not None and not self.tarefa_texto.done():
            corotina.close()
            self.avisar("Ainda estou esperando a resposta da mensagem anterior.", 5)
            return

        async def segura():
            try:
                await corotina
            except asyncio.CancelledError:
                self.talvez_parado()
                raise
            except Exception as exc:
                log.warning("comando falhou: %s: %s", type(exc).__name__, exc)
                self.avisar(f"Não deu certo ({type(exc).__name__}).")
                self.talvez_parado()
        self.tarefa_texto = asyncio.create_task(segura())

    async def buscar_nome(self) -> None:
        """O nome que a pessoa deu ao Muse, para a ilha chamar pelo nome."""
        while True:
            try:
                r = await self._pedido_servico({"op": "muse_name"}, 10)
                nome = r.get("muse_name") if r.get("ok") else None
                if isinstance(nome, str) and nome.strip() and nome.strip() != self.nome:
                    self.nome = nome.strip()[:24]
                    self.publicar()
                await asyncio.sleep(600 if self.nome else 30)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(60)

    # ---------- Conversa por voz ----------

    def detector(self):
        if self._detector is None and not self._detector_erro:
            try:
                from musegadget.wakeword import WakeWordDetector

                self._detector = WakeWordDetector(sensitivity=self.cfg["sensibilidade"])
            except Exception as exc:
                self._detector_erro = type(exc).__name__
                log.warning("Hey Muse indisponível: %s", exc)
        return self._detector

    async def credenciais(self):
        """Pareamento, identidade e a VM a usar. Avisa na ilha e devolve None se faltar algo."""
        from musegadget import config, identity, muse_api

        for tentativa in (1, 2):
            try:
                pareamento = config.load_json(config.PAIRING_FILE)
                ident = identity.load_or_create()
                break
            except PermissionError:
                # O serviço regrava o pareamento ao renovar o token; a permissão volta em instantes.
                if tentativa == 1:
                    await asyncio.sleep(1.5)
                    continue
                self.avisar(f"A voz precisa de permissão. Rode uma vez: sudo bash {AQUI}/liberar-voz.sh", 30)
                return None
        if not pareamento or not pareamento.get("access_token") or ident.paired is None:
            self.avisar("Este PC não está pareado com o Muse. Rode: sudo musegadget pair", 30)
            return None
        no = ident.paired_node_id(pareamento)
        try:
            vms, status = await asyncio.wait_for(asyncio.to_thread(
                muse_api.fetch_vms_with_status, pareamento["access_token"],
                muse_api.api_root(pareamento.get("api_url_v2", ""))), muse_api.FETCH_TIMEOUT_S)
        except (OSError, asyncio.TimeoutError):
            vms, status = [], None
        if status != 200:
            self.avisar("Não consegui consultar o Muse agora. Confira a internet e tente de novo.")
            return None
        desejada = self.cfg.get("vm_id") or ""
        escolhidas = [vm for vm in vms if vm["vm_id"] == desejada] if desejada else vms
        if len(escolhidas) != 1:
            self.avisar(f"Achei {len(vms)} VMs do Muse; escolha uma em {CONFIG} (vm_id).", 30)
            return None
        return pareamento, no, escolhidas[0]

    async def abrir_sessao(self):
        """Uma sessão própria com a VM do Muse para a conversa (não mexe na do serviço).
        Devolve (sessão, conexão, fechar) ou None, já tendo avisado na ilha."""
        from musegadget import __version__, server_hosts
        from musegadget.link_client import DeviceDescription, LinkSession

        cred = await self.credenciais()
        if cred is None:
            return None
        pareamento, no, vm = cred
        sessao = LinkSession(
            noise_host=server_hosts.noise_host(pareamento.get("noise_host")),
            vm_id=vm["vm_id"], vm_auth_token=vm["vm_auth_token"], app_id="hatch-web",
            register_device=False,
            device=DeviceDescription(no, "Muse voice", __version__, {}),
            run_command=lambda *sem_uso: {"ok": False, "error": "unsupported command"},
        )
        parar = asyncio.Event()
        conexao = asyncio.create_task(sessao.run(parar))

        async def fechar() -> None:
            parar.set()
            try:
                await asyncio.wait_for(conexao, 3)
            except asyncio.CancelledError:
                conexao.cancel()
                await asyncio.gather(conexao, return_exceptions=True)
                raise
            except Exception:
                conexao.cancel()
                await asyncio.gather(conexao, return_exceptions=True)

        try:
            await sessao.wait_transport_ready(15)
        except BaseException:
            await fechar()
            raise
        return sessao, conexao, fechar

    async def turno(self, sessao, audio, texto: str) -> None:
        """Manda a fala transcrita ao Muse e fala cada resposta assim que ela fica pronta."""
        from musegadget import service
        from musegadget.muse_turn import MuseTurn

        leitor = service._ReplyReader(MuseTurn(None))
        aberto = asyncio.Event()
        seguidor = asyncio.ensure_future(service._follow(sessao, None, aberto, leitor))
        try:
            await asyncio.wait_for(aberto.wait(), 15)
            # "mcu-wearable" pede ao Muse frases curtas e sem formatação, boas de ouvir.
            resposta = await sessao.send_chat(texto, device="mcu-wearable")
            if not resposta.get("ok"):
                raise ConnectionError(f"o Muse recusou a mensagem (HTTP {resposta.get('status')})")
            leitor.acknowledge(service.acknowledgement(resposta), fresh=False)

            async def ao_responder(fala: str) -> None:
                self.registrar("muse", fala)
                # Segue "pensando" até a voz começar a sair; aí o retrato vira "falando".
                self.fala = fala
                await self.falar(audio, fala)

            await self.acompanhar(leitor, seguidor, ao_responder, 300)
        finally:
            self.trabalhando = False
            if not seguidor.done():
                seguidor.cancel()
            await asyncio.gather(seguidor, return_exceptions=True)

    async def conversa(self, audio, continuo: bool, primeiro: str | None = None) -> str:
        """Ouve, transcreve, manda ao Muse, fala a resposta e volta a ouvir.
        Na conversa direta (continuo) isso segue até alguém mandar parar."""
        aberta = await self.abrir_sessao()
        if aberta is None:
            return "sem_credenciais"
        sessao, conexao, fechar = aberta
        # Os modelos de voz levam alguns segundos para carregar: começa já, enquanto a pessoa fala.
        aquecendo = asyncio.ensure_future(self.voz.aquecer())
        aquecendo.add_done_callback(lambda t: t.cancelled() or t.exception())
        sem_entender = 0
        primeira = True
        try:
            while True:
                self.trabalhando = False
                if primeiro:  # o pedido veio junto com o "Ei Muse"
                    texto, primeiro, primeira = primeiro, None, False
                    self.trabalhando = True
                    self.publicar()
                    await self.soar(audio, "entendi")
                else:
                    if primeira:
                        await self.soar(audio, "ouvindo")
                        primeira = False
                    wav = await self.gravar(audio, None if continuo else float(self.cfg["espera_s"]))
                    if wav is None:
                        return "silencio"
                    self.trabalhando = True
                    self.publicar()
                    await self.soar(audio, "entendi")
                    texto = await self.voz.transcrever(wav)
                if not texto:
                    self.avisar("Não entendi. Pode repetir?", 4)
                    sem_entender += 1
                    if not continuo and sem_entender >= 2:
                        return "nada_entendido"
                    continue
                sem_entender = 0
                log.info("fala transcrita (%d letras)", len(texto))
                self.voce = texto
                self.registrar("voce", texto)
                if conexao.done():  # a conversa direta pode durar horas: a sessão cai e volta
                    await fechar()
                    aberta = await self.abrir_sessao()
                    if aberta is None:
                        return "sem_credenciais"
                    sessao, conexao, fechar = aberta
                await self.turno(sessao, audio, texto)
        finally:
            if not aquecendo.done():
                aquecendo.cancel()
            try:
                audio.flush()
            except Exception:
                pass
            await fechar()

    async def uma_chamada(self, audio, continuo: bool = False, primeiro: str | None = None) -> None:
        self.fala, self.trabalhando, self.ultima_fala, self.nivel_mic = "", False, 0.0, 0.0
        self.em_chamada = True
        self.publicar()
        tarefa = asyncio.create_task(self.conversa(audio, continuo, primeiro))
        self.tarefa_chamada, self.parada_pedida = tarefa, False
        try:
            motivo = await tarefa
            log.info("conversa encerrada: %s", motivo)
            if continuo and motivo == "sem_credenciais":
                await asyncio.sleep(30)  # o aviso já foi para a ilha; tenta de novo sem girar
        except asyncio.CancelledError:
            # Cancelar quem espera uma tarefa cancela a tarefa também, então o estado dela não
            # diz quem pediu: só engole o cancelamento se foi o "Parar" da ilha.
            if not self.parada_pedida:
                tarefa.cancel()
                await asyncio.gather(tarefa, return_exceptions=True)
                raise
            log.info("conversa encerrada a pedido")
        except Exception as exc:
            # Erros de rede podem carregar credenciais: só o tipo vai para a ilha.
            log.warning("conversa falhou: %s: %s", type(exc).__name__, exc if isinstance(exc, (RuntimeError, FileNotFoundError)) else "")
            self.avisar(f"A conversa por voz falhou ({type(exc).__name__}).")
            if continuo:
                await asyncio.sleep(3)  # a conversa direta tenta de novo, sem girar em falso
        finally:
            self.em_chamada, self.tarefa_chamada = False, None
            self.definir("parado")

    async def laco_de_voz(self) -> None:
        while True:
            try:
                if self.cfg["mudo"]:
                    await self._esperar_clique()
                    continue
                if self.cfg["direto"]:
                    inicio = time.monotonic()
                    await self._conversa_direta()
                    if time.monotonic() - inicio < 3.0:
                        await asyncio.sleep(3.0)  # nada de girar em falso se a conversa cai na hora
                    continue
                detector = self.detector() if self.cfg["hey_muse"] else None
                if self.cfg["hey_muse"] and (detector is not None or self.cfg["hey_whisper"]):
                    await self._ouvir_hey_muse(detector)
                else:
                    await self._esperar_clique()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("laço de voz")
                self.avisar(f"Problema na voz ({type(exc).__name__}).")
                await asyncio.sleep(3)

    async def _conversa_direta(self) -> None:
        self.gatilho.clear()
        self.quer_falar = False
        audio = self.abrir_audio()
        if audio is None:
            self.cfg["direto"] = False  # sem microfone não há conversa; o resto segue valendo
            return
        try:
            await self.uma_chamada(audio, continuo=True)
        finally:
            audio.close()

    async def _esperar_clique(self) -> None:
        self.hey_ativo = False
        self.publicar()
        await self.gatilho.wait()
        self.gatilho.clear()
        if not self.quer_falar:
            return
        self.quer_falar = False
        if self.cfg["mudo"]:
            self.avisar("O mudo está ligado: desligue para falar com o Muse.", 5)
            return
        audio = self.abrir_audio()
        if audio is None:
            return
        try:
            await self.uma_chamada(audio)
        finally:
            audio.close()

    async def _checar_ativacao(self, wav: bytes) -> str | None:
        try:
            texto = await self.voz.transcrever(wav)
        except Exception as exc:
            log.warning("Hey Muse por transcrição falhou: %s %s", type(exc).__name__, exc)
            return None
        return achar_ativacao(texto, self.nome) if texto else None

    async def _esperar_ativacao(self, audio, detector, reamostrador) -> str | None:
        """Ouve até chamarem o Muse. Devolve o pedido que veio junto ("" se só chamou),
        ou None quando a ilha mudou algo (clique, troca de modo)."""
        usar_whisper = bool(self.cfg["hey_whisper"])

        async def ouvir() -> str | None:
            gravador = Gravador(self.cfg["limiar_voz"], None, 0.7, maximo_s=12.0)
            pendente: asyncio.Future | None = None
            async for pcm in audio.frames():
                # Enquanto a própria ilha fala (e um pouco depois, o eco da sala), não escuta:
                # senão ela transcreve a si mesma e pode se chamar no meio de uma resposta.
                if self.falas_ativas or time.monotonic() - self.ultima_fala < 0.8:
                    if gravador.falando or gravador.duracao:
                        gravador = Gravador(self.cfg["limiar_voz"], None, 0.7, maximo_s=12.0)
                    if detector is not None:
                        detector.reset()
                        reamostrador.reset()
                    continue
                if detector is not None and detector.feed(reamostrador.feed(pcm)):
                    log.info("Hey Muse detectado (detector nativo)")
                    return ""
                if usar_whisper and not self.gpu_apertada and gravador.alimentar(pcm) == "fala":
                    if 0.4 <= gravador.duracao <= 12.0 and (pendente is None or pendente.done()):
                        pendente = asyncio.ensure_future(self._checar_ativacao(gravador.wav()))
                    gravador = Gravador(self.cfg["limiar_voz"], None, 0.7, maximo_s=12.0)
                if pendente is not None and pendente.done():
                    achado = None if pendente.cancelled() or pendente.exception() else pendente.result()
                    pendente = None
                    if achado is not None:
                        log.info("Hey Muse detectado (transcrição)%s", " com pedido" if achado else "")
                        return achado
            return None

        escuta = asyncio.ensure_future(ouvir())
        clique = asyncio.ensure_future(self.gatilho.wait())
        try:
            await asyncio.wait({escuta, clique}, return_when=asyncio.FIRST_COMPLETED)
            if escuta.done():
                return escuta.result()
            self.gatilho.clear()
            if self.quer_falar:
                self.quer_falar = False
                return ""
            return None
        finally:
            for t in (escuta, clique):
                if not t.done():
                    t.cancel()
            await asyncio.gather(escuta, clique, return_exceptions=True)

    async def _ouvir_hey_muse(self, detector) -> None:
        audio = self.abrir_audio()
        if audio is None:
            self.cfg["hey_muse"] = False  # sem microfone não há o que ouvir; o clique segue valendo
            return
        self.hey_ativo = True
        self.publicar()
        # Com o "Hey Muse" ligado os modelos de voz ficam carregados, para responder sem espera.
        aquecendo = asyncio.ensure_future(self.voz.aquecer())
        aquecendo.add_done_callback(lambda t: t.cancelled() or t.exception())
        reamostrador = detector.resampler() if detector is not None else None
        try:
            while self.cfg["hey_muse"] and not self.cfg["direto"] and not self.cfg["mudo"]:
                if detector is not None:
                    detector.reset()
                    reamostrador.reset()
                pedido = await self._esperar_ativacao(audio, detector, reamostrador)
                if pedido is None or self.cfg["mudo"] or self.cfg["direto"] or not self.cfg["hey_muse"]:
                    continue
                await self.uma_chamada(audio, primeiro=pedido or None)
        finally:
            self.hey_ativo = False
            audio.close()
            self.publicar()

    # ---------- Ler em voz alta o que o Muse manda no chat ----------

    async def vigiar_chat(self) -> None:
        """Acompanha o chat principal do Muse e põe na fila o que chegar de novo, fora dos
        turnos da própria ilha: respostas pedidas pelo app do celular, avisos, lembretes."""
        self.fila_app = asyncio.Queue()
        vistos: dict[str, None] = {}
        espera = 5.0
        ja_conectou = False
        while True:
            try:
                leitor, escritor = await self._socket_servico()
            except OSError:
                await asyncio.sleep(espera)
                espera = min(60.0, espera * 2)
                continue
            mensagens: dict = {}
            pronto_em = None
            recuperadas = 0
            try:
                escritor.write(json.dumps({"op": "subscribe_chat"}).encode() + b"\n")
                await escritor.drain()
                async for bruto in leitor:
                    registro = json.loads(bruto)
                    tipo = registro.get("type")
                    if tipo == "ready":
                        pronto_em = time.monotonic()
                        espera = 5.0
                        continue
                    if tipo == "error":
                        erro = str(registro.get("error"))
                        log.info("acompanhamento do chat parou: %s", erro)
                        if "session ended" in erro or "stream reset" in erro:
                            espera = 1.0  # fim normal da sessão do Muse: volta logo
                        break
                    if tipo != "chat_event":
                        continue
                    evento = registro.get("event") or {}
                    aprov = aprovacoes_do_evento(evento)
                    if aprov is not None:
                        self.atualizar_aprovacoes(*aprov)
                        continue
                    payload = evento.get("payload") if isinstance(evento, dict) else None
                    chave = (payload or {}).get("message_id") or evento.get("message_id") or (payload or {}).get("id")
                    mid, resposta = texto_de_mensagem(evento, mensagens.get(chave))
                    if mid is None:
                        continue
                    mensagens[mid] = resposta
                    while len(mensagens) > 64:
                        mensagens.pop(next(iter(mensagens)))
                    # O que chega logo ao abrir é histórico reenviado: só marca como visto.
                    # Numa reconexão, o que não tinha sido visto chegou no intervalo: vai para a fila.
                    if pronto_em is None or time.monotonic() - pronto_em < 3.0:
                        if (ja_conectou and resposta.done and resposta.text.strip() and mid not in vistos
                                and recuperadas < 3):
                            recuperadas += 1
                            log.info("mensagem recuperada depois da reconexão")
                            vistos[mid] = None
                            self.fila_app.put_nowait((mid, texto_limpo(resposta.text)))
                        elif resposta.done or not ja_conectou:
                            vistos[mid] = None
                        continue
                    if resposta.done and resposta.text.strip() and mid not in vistos:
                        vistos[mid] = None
                        while len(vistos) > 500:
                            vistos.pop(next(iter(vistos)))
                        # Vai para a fila mesmo durante um turno da ilha: ler_chat decide depois
                        # se a mensagem era do turno (já entregue) ou veio de fora (app, aviso).
                        self.fila_app.put_nowait((mid, texto_limpo(resposta.text)))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.info("acompanhamento do chat caiu: %s", type(exc).__name__)
            finally:
                escritor.close()
                ja_conectou = ja_conectou or pronto_em is not None
            await asyncio.sleep(espera)
            espera = min(60.0, max(5.0, espera * 2))

    def atualizar_aprovacoes(self, pendentes: list[dict], recentes: dict[str, str]) -> None:
        """Mostra o que espera aprovação; avisa uma vez por pedido; anota quando foi decidido."""
        ids = {a["id"] for a in pendentes}
        for ident, titulo in list(self.aprovacoes_avisadas.items()):
            if ident not in ids:
                resultado = recentes.get(ident) or "resolvido ou expirado"
                self.registrar("nota", f"Aprovação: {titulo} — {resultado}")
                del self.aprovacoes_avisadas[ident]
        for a in pendentes:
            if a["id"] in self.aprovacoes_avisadas:
                continue
            self.aprovacoes_avisadas[a["id"]] = a["titulo"]
            log.info("aprovação pendente: %s / %s", a["app"], a["titulo"])
            self.registrar("nota", f"Precisa da sua aprovação ({a['app']}): {a['titulo']}")
            explica = a["explicacao"] or a["titulo"]
            self.em_segundo_plano(self._rodar(
                "notify-send", "-a", "Ilha do Muse", "-u", "critical", "-i", "dialog-question-symbolic",
                f"{self.nome or 'Muse'} precisa da sua aprovação", f"{a['app']}: {explica}", prazo=10))
            if self.fila_app is not None:
                self.fila_app.put_nowait((f"aprovacao:{a['id']}",
                                          f"Preciso da sua aprovação. {explica} Abra o Muse para aprovar ou recusar."))
        self.aprovacoes = pendentes
        self.publicar(forcar=True)

    async def ler_chat(self) -> None:
        """Fala o que vigiar_chat encontrou, quando a ilha não está ocupada com outra coisa."""
        while self.fila_app is None:
            await asyncio.sleep(0.5)
        while True:
            mid, texto = await self.fila_app.get()
            # Espera os turnos da ilha terminarem: só então se sabe se a mensagem era de um deles.
            await asyncio.sleep(1.0)
            while self.turnos_ativos:
                await asyncio.sleep(0.5)
            if mid in self.ids_entregues:
                continue  # um turno da ilha já mostrou (e falou) esta resposta
            aprovacao = mid.startswith("aprovacao:")
            if aprovacao and mid.split(":", 1)[1] not in self.aprovacoes_avisadas:
                continue  # já foi decidida no app antes da vez de falar
            if not aprovacao:  # a aprovação já está na conversa como nota e no cartão
                self.registrar("muse", texto)
            if not self.cfg["ler_app"] or self.cfg["mudo"]:
                continue
            while self.em_chamada or self.turnos_ativos or (
                    self.tarefa_texto is not None and not self.tarefa_texto.done()):
                await asyncio.sleep(1.0)
            if self.cfg["mudo"] or not self.cfg["ler_app"]:
                continue  # mudou enquanto esperava a vez
            log.info("lendo mensagem do Muse que chegou pelo chat (%d letras)", len(texto))
            self.tarefa_leitura = asyncio.create_task(self._ler_em_voz_alta(texto))
            # wait() não propaga o cancelamento da leitura ("parar") para este laço.
            await asyncio.wait({self.tarefa_leitura})

    async def _ler_em_voz_alta(self, texto: str) -> None:
        audio = self.abrir_audio()
        self.definir("falando", texto)
        try:
            if audio is not None:
                await self.falar(audio, texto)
            else:
                await asyncio.sleep(tempo_de_leitura(texto))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("não consegui ler a mensagem do chat: %s", exc)
        finally:
            if audio is not None:
                audio.close()
            self.talvez_parado()

    # ---------- Comandos da ilha ----------

    def comando(self, linha: str) -> None:
        verbo, resto = interpretar_comando(linha)
        log.info("comando: %s %s", verbo, resto if verbo in ("hey", "direto", "voz", "velocidade", "sons") else "")
        ligar = resto.lower() in ("on", "ligar", "ligado", "1", "true", "sim")
        if verbo == "falar":
            if not self.em_chamada:
                self.quer_falar = True
                self.gatilho.set()
        elif verbo == "pronto":
            # Só vale enquanto grava; pensando ou falando, o clique não tem o que fechar.
            if self.em_chamada and not self.trabalhando:
                self.terminar_fala = True
        elif verbo == "parar":
            if self.cfg["direto"]:  # senão a conversa direta recomeçaria na hora
                self.cfg["direto"] = False
                self.salvar_cfg()
            if self.tarefa_chamada is not None:
                self.parada_pedida = True
                self.tarefa_chamada.cancel()
            if self.tarefa_texto is not None and not self.tarefa_texto.done():
                self.tarefa_texto.cancel()
            if self.tarefa_leitura is not None and not self.tarefa_leitura.done():
                self.tarefa_leitura.cancel()
            self.corte += 1
            self.aviso_ate = 0.0
            self.gatilho.set()
            self.publicar()
        elif verbo == "pular":
            self.corte += 1
        elif verbo == "mudo":
            self.cfg["mudo"] = ligar if resto else not self.cfg["mudo"]
            self.salvar_cfg()
            if self.cfg["mudo"]:
                self.corte += 1  # corta a fala que estiver saindo
                if self.tarefa_chamada is not None:
                    self.parada_pedida = True
                    self.tarefa_chamada.cancel()
            self.gatilho.set()
            self.publicar(forcar=True)
        elif verbo == "direto":
            self.cfg["direto"] = ligar
            self.salvar_cfg()
            if self.tarefa_chamada is not None:
                self.parada_pedida = True
                self.tarefa_chamada.cancel()  # troca de modo: a conversa atual termina
            self.gatilho.set()
            self.publicar()
        elif verbo == "hey":
            if ligar and self.detector() is None and not self.cfg["hey_whisper"]:
                self.avisar("O “Hey Muse” não está disponível neste PC (o detector não carregou).", 20)
                return
            self.cfg["hey_muse"] = ligar
            self.salvar_cfg()
            self.gatilho.set()
        elif verbo == "msg" and resto:
            self.pedir_mensagem(resto)
        elif verbo == "tela":
            self.tarefa_avulsa(self.enviar_tela(resto))
        elif verbo == "colar":
            self.tarefa_avulsa(self.enviar_area(resto))
        elif verbo == "copiar":
            self.em_segundo_plano(self.copiar_resposta())
        elif verbo == "repetir":
            self.tarefa_avulsa(self.repetir())
        elif verbo == "abrir":
            self.em_segundo_plano(self._rodar("xdg-open", str(self.cfg["url_app"]), prazo=15))
        elif verbo == "limpar":
            self.limpar_conversa()
        elif verbo in ("sons", "falar_texto", "ler_app"):
            self.cfg[verbo] = ligar
            self.salvar_cfg()
            self.publicar(forcar=True)
        elif verbo == "voz" and resto:
            self.cfg["voz"] = resto.split()[0]
            self.salvar_cfg()
            self.avisar(f"Voz trocada para {self.cfg['voz']}.", 4)
        elif verbo == "pausa" and resto:
            try:
                self.cfg["pausa_s"] = max(0.6, min(5.0, float(resto.replace(",", "."))))
            except ValueError:
                return
            self.salvar_cfg()
            self.avisar(f"Vou esperar {self.cfg['pausa_s']:.1f} s de silêncio antes de responder.", 5)
        elif verbo == "velocidade" and resto:
            try:
                self.cfg["velocidade"] = max(0.5, min(2.0, float(resto.replace(",", "."))))
            except ValueError:
                return
            self.salvar_cfg()
            self.avisar(f"Velocidade da voz: {self.cfg['velocidade']:.2f}×", 4)

    async def atender(self, leitor: asyncio.StreamReader, escritor: asyncio.StreamWriter) -> None:
        try:
            linha = await asyncio.wait_for(leitor.readline(), 5)
            self.comando(linha.decode("utf-8", "replace"))
        except (asyncio.TimeoutError, OSError):
            pass
        finally:
            escritor.close()

    async def rodar(self) -> None:
        if SOCKET.exists():
            SOCKET.unlink()
        servidor = await asyncio.start_unix_server(self.atender, str(SOCKET), limit=1024 * 1024)
        os.chmod(SOCKET, 0o600)
        self.publicar(forcar=True)
        self.publicar_conversa(gravar=None)
        tarefas = [asyncio.create_task(t) for t in (self.relogio(), self.seguir_log(), self.laco_de_voz(),
                                                     self.buscar_nome(), self.vigiar_chat(), self.ler_chat(),
                                                     self.vigiar_gpu())]
        fim = asyncio.Event()
        laco = asyncio.get_running_loop()
        for sinal in (signal.SIGINT, signal.SIGTERM):
            laco.add_signal_handler(sinal, fim.set)
        log.info("ponte do Muse no ar: %s", SOCKET)
        try:
            await fim.wait()
        finally:
            for tarefa in tarefas + [t for t in (self.tarefa_texto,) if t is not None]:
                tarefa.cancel()
            await asyncio.gather(*tarefas, return_exceptions=True)
            servidor.close()
            await self.voz.fechar()
            # Sem socket, o applet mostra a ilha apagada em vez de um estado velho.
            for resto in (SOCKET, ARQUIVO_ESTADO, ARQUIVO_CONVERSA):
                try:
                    resto.unlink()
                except OSError:
                    pass
            if self._detector is not None:
                try:
                    self._detector.close()
                except Exception:
                    pass


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("websockets").setLevel(logging.WARNING)
    asyncio.run(Ponte().rodar())
    return 0


if __name__ == "__main__":
    sys.exit(main())
