#!/usr/bin/env python3
"""Voz local da ilha do Muse: transcreve o que a pessoa fala (faster-whisper) e fala as
respostas (Kokoro), tudo nesta máquina. Roda no ambiente Python que já tem os dois
instalados; a ponte conversa com ele por linhas JSON.

Pedidos (stdin, uma linha cada):
  {"id": 1, "op": "aquecer"}                         carrega os dois modelos
  {"id": 2, "op": "transcrever", "wav_b64": "..."}   WAV PCM16 mono
  {"id": 3, "op": "falar", "texto": "...", "voz": "pf_dora", "velocidade": 1.0}

Respostas (stdout, uma linha cada, sempre com o id do pedido):
  {"id": 1, "fim": true}
  {"id": 2, "texto": "...", "fim": true}
  {"id": 3, "pcm_b64": "..."}  (um por trecho, PCM16LE mono 24 kHz)  ...  {"id": 3, "fim": true}
  {"id": n, "erro": "...", "fim": true}
"""
import base64
import io
import json
import os
import sys

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # os modelos já estão no cache; nada sai da máquina

# O protocolo usa o stdout: qualquer print de biblioteca vai para o stderr.
SAIDA = sys.stdout.buffer
sys.stdout = sys.stderr

MODELO_WHISPER = os.environ.get("ILHA_WHISPER", "large-v3")
IDIOMA = os.environ.get("ILHA_IDIOMA", "pt")
# Frases que o Whisper inventa quando só há ruído.
ALUCINACOES = {
    "", "obrigado.", "obrigada.", "obrigado", "tchau.", "tchau, tchau.", "e aí", "...",
    "legendas pela comunidade amara.org", "legendas pela comunidade amara.org.",
    "legenda adriana zanotto", "amém.", "amém", "obrigado por assistir.", "obrigado por assistir",
    "inscreva-se no canal.", "inscreva-se no canal", "até a próxima.", "até mais.", "música",
    "[música]", "(música)", "legendas por", "sous-titres réalisés para la communauté d'amara.org",
}
TRECHOS_ALUCINADOS = ("amara.org", "inscreva-se", "deixe seu like", "ative o sininho")

_whisper = None
_kokoro = None
_vozes = {}


def responder(objeto):
    SAIDA.write(json.dumps(objeto, ensure_ascii=False).encode("utf-8") + b"\n")
    SAIDA.flush()


def whisper():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel

        try:
            _whisper = WhisperModel(MODELO_WHISPER, device="cuda", compute_type="float16")
        except Exception as exc:  # sem GPU utilizável: modelo menor na CPU
            print(f"whisper na GPU falhou ({type(exc).__name__}: {exc}); usando small na CPU", file=sys.stderr)
            _whisper = WhisperModel("small", device="cpu", compute_type="int8")
    return _whisper


def kokoro():
    global _kokoro
    if _kokoro is None:
        import kokoro as modulo

        _kokoro = modulo.KPipeline(lang_code="p", repo_id="hexgrad/Kokoro-82M")
    return _kokoro


def eh_alucinacao(texto):
    t = texto.strip().lower()
    return t in ALUCINACOES or any(x in t for x in TRECHOS_ALUCINADOS) or not any(c.isalnum() for c in t)


def transcrever(wav):
    trechos, _ = whisper().transcribe(
        io.BytesIO(wav), language=IDIOMA, beam_size=int(os.environ.get("ILHA_BEAM", "3")),
        condition_on_previous_text=False, without_timestamps=True, temperature=(0.0, 0.2, 0.4),
        vad_filter=True, vad_parameters={"min_silence_duration_ms": 500},
        initial_prompt="Conversa em português com o assistente Muse.", hotwords="Muse")
    texto = " ".join(t.text.strip() for t in trechos
                     if t.no_speech_prob < 0.6 and t.avg_logprob > -1.2).strip()
    return "" if eh_alucinacao(texto) else texto


def falar(pedido):
    import numpy as np

    voz = pedido.get("voz") or "pf_dora"
    # Um trecho por frase: a primeira sai na caixa de som enquanto as outras ainda são geradas.
    for resultado in kokoro()(pedido["texto"], voice=voz, speed=float(pedido.get("velocidade") or 1.0),
                              split_pattern=r"(?<=[.!?…:;])\s+|\n+"):
        audio = resultado.audio
        if audio is None:
            continue
        audio = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
        pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        responder({"id": pedido["id"], "pcm_b64": base64.b64encode(pcm).decode("ascii")})


def main():
    responder({"pronto": True})
    for linha in sys.stdin:
        try:
            pedido = json.loads(linha)
        except ValueError:
            continue
        ident = pedido.get("id")
        try:
            op = pedido.get("op")
            if op == "aquecer":
                partes = pedido.get("partes") or ["ouvir", "falar"]
                if "ouvir" in partes:
                    whisper()
                if "falar" in partes:
                    kokoro()
                responder({"id": ident, "fim": True})
            elif op == "transcrever":
                responder({"id": ident, "texto": transcrever(base64.b64decode(pedido["wav_b64"])), "fim": True})
            elif op == "falar":
                falar(pedido)
                responder({"id": ident, "fim": True})
            else:
                responder({"id": ident, "erro": f"operação desconhecida: {op}", "fim": True})
        except Exception as exc:
            print(f"falha em {pedido.get('op')}: {type(exc).__name__}: {exc}", file=sys.stderr)
            responder({"id": ident, "erro": f"{type(exc).__name__}: {exc}"[:300], "fim": True})


if __name__ == "__main__":
    main()
