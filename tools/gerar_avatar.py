#!/usr/bin/env python3
"""Converte esp32/avatar/happy_anim.c (SDK do Muse, Apache 2.0) no binário que o applet embute.

Formato de assets/jollybot.bin:
  u16 largura, u16 altura, u16 quadros, u16 cores (little-endian)
  cores × RGBA (o índice 0, o fundo preto, sai transparente)
  quadros × largura × altura índices de paleta

Uso: gerar_avatar.py happy_anim.c jollybot.bin [previa.png]
"""
import re
import struct
import sys
import zlib

W, H = 56, 59


def ler(caminho):
    fonte = open(caminho, encoding="utf-8").read()
    paleta_txt, quadros_txt = fonte.split("happy_anim_frames", 1)
    cores = re.findall(r"//\s*#([0-9a-fA-F]{6})", paleta_txt)
    paleta = [bytes.fromhex(c) + (b"\x00" if i == 0 else b"\xff") for i, c in enumerate(cores)]
    numeros = [int(n) for n in re.findall(r"\b\d+\b", quadros_txt.split("=", 1)[1])]
    quadros = len(numeros) // (W * H)
    assert len(numeros) == quadros * W * H, "tamanho inesperado dos quadros"
    assert max(numeros) < len(paleta), "índice fora da paleta"
    return paleta, quadros, bytes(numeros)


def png(caminho, largura, altura, rgba):
    def bloco(tipo, dados):
        corpo = tipo + dados
        return struct.pack(">I", len(dados)) + corpo + struct.pack(">I", zlib.crc32(corpo))
    linhas = b"".join(b"\x00" + rgba[y * largura * 4:(y + 1) * largura * 4] for y in range(altura))
    with open(caminho, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + bloco(b"IHDR", struct.pack(">IIBBBBB", largura, altura, 8, 6, 0, 0, 0))
                + bloco(b"IDAT", zlib.compress(linhas)) + bloco(b"IEND", b""))


def previa(caminho, paleta, quadros, dados, escolhidos, zoom=4, fundo=b"\x20\x22\x30\xff"):
    largura, altura = W * zoom * len(escolhidos), H * zoom
    tela = bytearray(fundo * (largura * altura))
    for k, q in enumerate(escolhidos):
        base = q * W * H
        for y in range(H):
            for x in range(W):
                i = dados[base + y * W + x]
                if i == 0:
                    continue
                cor = paleta[i]
                for dy in range(zoom):
                    ini = ((y * zoom + dy) * largura + k * W * zoom + x * zoom) * 4
                    tela[ini:ini + 4 * zoom] = cor * zoom
    png(caminho, largura, altura, bytes(tela))


if __name__ == "__main__":
    paleta, quadros, dados = ler(sys.argv[1])
    with open(sys.argv[2], "wb") as f:
        f.write(struct.pack("<HHHH", W, H, quadros, len(paleta)) + b"".join(paleta) + dados)
    print(f"{quadros} quadros {W}x{H}, {len(paleta)} cores -> {sys.argv[2]}")
    if len(sys.argv) > 3:
        escolhidos = [int(n) for n in sys.argv[4].split(",")] if len(sys.argv) > 4 else list(range(0, quadros, 6))
        previa(sys.argv[3], paleta, quadros, dados, escolhidos)
