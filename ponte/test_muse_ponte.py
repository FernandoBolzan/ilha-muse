import asyncio
import time
import unittest

import tempfile
from pathlib import Path

import muse_ponte as mp

# Os testes nunca tocam a conversa e o estado de verdade.
_TMP = Path(tempfile.mkdtemp(prefix="ilha-teste-"))
mp.ARQUIVO_CONVERSA = _TMP / "conversa.json"
mp.HISTORICO_CONVERSA = _TMP / "conversa.jsonl"
mp.ESTADO_DIR = _TMP
mp.ARQUIVO_ESTADO = _TMP / "estado.json"
mp.CONFIG = _TMP / "config.json"


class Puras(unittest.TestCase):
    def test_nivel_de_silencio_e_de_voz_cheia(self):
        self.assertEqual(mp.nivel_de(b"\x00\x00" * 960), 0.0)
        cheio = (20000).to_bytes(2, "little", signed=True) * 960
        self.assertEqual(mp.nivel_de(cheio), 1.0)
        meio = (1500).to_bytes(2, "little", signed=True) * 960
        self.assertTrue(0.3 < mp.nivel_de(meio) < 0.6)
        self.assertEqual(mp.nivel_de(b""), 0.0)
        self.assertEqual(mp.nivel_de(b"\x01"), 0.0)  # byte solto não quebra

    def test_tempo_de_leitura_tem_piso_e_teto(self):
        self.assertEqual(mp.tempo_de_leitura("oi"), 3.0)
        self.assertEqual(mp.tempo_de_leitura("x" * 140), 10.0)
        self.assertEqual(mp.tempo_de_leitura("x" * 5000), 25.0)

    def test_comandos_da_ilha(self):
        self.assertEqual(mp.interpretar_comando("falar\n"), ("falar", ""))
        self.assertEqual(mp.interpretar_comando("msg oi, tudo  bem?\n"), ("msg", "oi, tudo  bem?"))
        self.assertEqual(mp.interpretar_comando("HEY on"), ("hey", "on"))
        self.assertEqual(mp.interpretar_comando("  \n"), ("", ""))

    def test_log_do_servico_vira_acao(self):
        inicio = "2026-12-09 23:50:01,100 INFO musegadget.link_client: invoke system.run"
        fim = "2026-12-09 23:50:01,400 INFO musegadget.link_client: system.run ok in 300 ms"
        outro = "2026-12-09 23:50:01,400 INFO musegadget.link_client: file.read ok in 3 ms"
        self.assertEqual(mp.acao_do_log(inicio, None), ("system.run", True))
        self.assertEqual(mp.acao_do_log(fim, "system.run"), (None, True))
        self.assertEqual(mp.acao_do_log(outro, "system.run"), ("system.run", False))
        self.assertEqual(mp.acao_do_log("INFO musegadget.link_client: registered with the Muse", None), (None, False))


def tom(amplitude, segundos):
    """PCM16 de valor constante: RMS igual à amplitude."""
    return [(amplitude).to_bytes(2, "little", signed=True) * 960 for _ in range(int(round(segundos / 0.04)))]


class Gravacao(unittest.TestCase):
    def rodar(self, pedacos, espera=8):
        g = mp.Gravador(450, espera, 0.9, folga_comeco_s=0.0)
        for i, pcm in enumerate(pedacos):
            fim = g.alimentar(pcm)
            if fim:
                return g, fim, (i + 1) * 0.04
        return g, None, len(pedacos) * 0.04

    def duracao(self, g):
        import io, wave
        with wave.open(io.BytesIO(g.wav())) as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 24000))
            return w.getnframes() / 24000

    def test_fala_seguida_de_silencio_fecha_a_gravacao(self):
        g, fim, quando = self.rodar(tom(0, 1.0) + tom(3000, 2.0) + tom(0, 2.0))
        self.assertEqual(fim, "fala")
        self.assertAlmostEqual(quando, 1.0 + 2.0 + 0.9, delta=0.09)
        # fala + silêncio final + o trecho guardado de antes; o resto do silêncio inicial fica de fora
        self.assertAlmostEqual(self.duracao(g), 0.3 + 2.0 + 0.9, delta=0.09)

    def test_ninguem_falou_dentro_da_espera(self):
        _, fim, quando = self.rodar(tom(100, 10.0), espera=3)
        self.assertEqual(fim, "silencio")
        self.assertAlmostEqual(quando, 3.0, delta=0.09)

    def test_conversa_direta_espera_para_sempre(self):
        _, fim, _ = self.rodar(tom(100, 120.0), espera=None)
        self.assertIsNone(fim)

    def test_estalo_curto_nao_abre_gravacao(self):
        g, fim, _ = self.rodar(tom(0, 0.5) + tom(9000, 0.08) + tom(0, 0.5))
        self.assertIsNone(fim)
        self.assertFalse(g.falando)

    def test_fala_sem_fim_para_no_teto(self):
        g, fim, quando = self.rodar(tom(3000, 90.0))
        self.assertEqual(fim, "fala")
        self.assertAlmostEqual(quando, mp.MAXIMO_FALA_S, delta=0.5)

    def test_pausa_curta_no_meio_da_frase_nao_corta(self):
        _, fim, quando = self.rodar(tom(3000, 1.0) + tom(0, 0.5) + tom(3000, 1.0) + tom(0, 1.5))
        self.assertEqual(fim, "fala")
        self.assertAlmostEqual(quando, 1.0 + 0.5 + 1.0 + 0.9, delta=0.09)


class Texto(unittest.TestCase):
    def test_tira_markdown(self):
        self.assertEqual(mp.texto_limpo("**Pagamento** — o `mais` urgente"), "Pagamento — o mais urgente")
        self.assertEqual(mp.texto_limpo("## Título\ntexto"), "Título\ntexto")
        self.assertEqual(mp.texto_limpo("2 * 3 = 6"), "2 * 3 = 6")


class Retrato(unittest.TestCase):
    def ponte(self):
        p = mp.Ponte()
        p.cfg = dict(mp.PADRAO)
        return p

    def test_parado_por_padrao(self):
        p = self.ponte()
        self.assertEqual(p.retrato(),
                         {"estado": "parado", "texto": "", "hey_muse": False, "direto": False, "voce": "",
                          "nome": "", "rev": p.rev, "sons": True, "falar_texto": True, "ler_app": True, "mudo": False, "aprovacoes": []})

    def test_conversa_alterna_entre_ouvir_pensar_e_falar(self):
        p = self.ponte()
        p.em_chamada, p.nivel_mic = True, 0.4
        self.assertEqual((p.retrato()["estado"], p.retrato()["nivel"]), ("ouvindo", 0.4))
        p.trabalhando = True
        self.assertEqual(p.retrato()["estado"], "pensando")
        self.assertNotIn("nivel", p.retrato())
        p.ultima_fala, p.nivel_fala, p.fala = time.monotonic(), 0.8, "Oi!"
        r = p.retrato()
        self.assertEqual((r["estado"], r["texto"], r["nivel"]), ("falando", "Oi!", 0.8))

    def test_resposta_escrita_falada_leva_o_volume_da_voz(self):
        p = self.ponte()
        p.base, p.texto = "falando", "Resposta"
        self.assertNotIn("nivel", p.retrato())  # sem áudio: o applet anima sozinho
        p.ultima_fala, p.nivel_fala = time.monotonic(), 0.6
        self.assertEqual(p.retrato()["nivel"], 0.6)

    def test_acao_aparece_por_cima_menos_durante_a_fala(self):
        p = self.ponte()
        p.acao, p.ultima_acao = "system.run", "system.run"
        self.assertEqual((p.retrato()["estado"], p.retrato()["texto"]), ("agindo", "rodando um comando"))
        p.em_chamada, p.ultima_fala = True, time.monotonic()
        self.assertEqual(p.retrato()["estado"], "falando")

    def test_acao_curta_fica_visivel_um_instante_e_depois_some(self):
        p = self.ponte()
        p.acao, p.ultima_acao, p.acao_ate = None, "file.read", time.monotonic() + 1
        self.assertEqual(p.retrato()["texto"], "lendo um arquivo")
        p.acao_ate = time.monotonic() - 1
        self.assertEqual(p.retrato()["estado"], "parado")

    def test_aviso_expira(self):
        p = self.ponte()
        p.aviso, p.aviso_ate = "sem microfone", time.monotonic() + 5
        self.assertEqual(p.retrato()["aviso"], "sem microfone")
        p.aviso_ate = time.monotonic() - 1
        self.assertNotIn("aviso", p.retrato())


class Comandos(unittest.TestCase):
    def ponte(self):
        p = mp.Ponte()
        p.cfg = dict(mp.PADRAO)
        p.salvar_cfg = lambda: None
        p.publicar = lambda forcar=False: None
        return p

    def test_falar_pede_conversa_e_acorda_o_laco(self):
        p = self.ponte()
        p.comando("falar")
        self.assertTrue(p.quer_falar and p.gatilho.is_set())

    def test_falar_durante_uma_conversa_nao_abre_outra(self):
        p = self.ponte()
        p.em_chamada = True
        p.comando("falar")
        self.assertFalse(p.quer_falar)

    def test_conversa_direta_liga_e_parar_desliga(self):
        p = self.ponte()
        p.comando("direto on")
        self.assertTrue(p.cfg["direto"] and p.gatilho.is_set())
        p.comando("parar")
        self.assertFalse(p.cfg["direto"])


class Encerramento(unittest.IsolatedAsyncioTestCase):
    def ponte(self):
        p = mp.Ponte()
        p.cfg = dict(mp.PADRAO)
        p.salvar_cfg = lambda: None
        p.publicar = lambda forcar=False: None
        p.inicios = 0

        async def conversa(audio, continuo, primeiro=None):
            p.inicios += 1
            await asyncio.sleep(3600)

        p.conversa = conversa
        return p

    async def test_parar_na_ilha_encerra_a_conversa_e_a_ponte_segue(self):
        p = self.ponte()
        chamada = asyncio.create_task(p.uma_chamada(object()))
        await asyncio.sleep(0.01)
        self.assertTrue(p.em_chamada)
        p.comando("parar")
        await asyncio.wait_for(chamada, 1)  # termina sem levantar
        self.assertFalse(p.em_chamada)

    async def test_encerrar_a_ponte_no_meio_da_conversa_nao_fica_preso(self):
        p = self.ponte()
        chamada = asyncio.create_task(p.uma_chamada(object()))
        await asyncio.sleep(0.01)
        chamada.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await asyncio.wait_for(chamada, 1)
        self.assertFalse(p.em_chamada)




class Novidades(unittest.TestCase):
    def test_voz_nao_le_codigo_links_nem_emojis(self):
        t = mp.texto_para_voz("## Resumo\nVeja https://exemplo.com/x 🎉\n- primeiro item\n- segundo\n```\nls -la\n```\nFim.")
        self.assertNotIn("http", t)
        self.assertNotIn("🎉", t)
        self.assertNotIn("ls -la", t)
        self.assertNotIn("##", t)
        self.assertIn("Resumo.", t)
        self.assertIn("primeiro item.", t)
        self.assertIn("código está escrito na ilha", t)

    def test_link_markdown_vira_so_o_texto_na_voz(self):
        self.assertEqual(mp.texto_para_voz("Abra [o painel](https://x.y/z)."), "Abra o painel.")

    def test_tabela_vira_frases(self):
        t = mp.texto_para_voz("| a | b |\n|---|---|\n| 1 | 2 |")
        self.assertEqual(t, "a, b.\n1, 2.")

    def test_fala_longa_corta_no_fim_de_frase(self):
        texto = "Primeira frase curta. " * 80
        fala, cortou = mp.cortar_fala(texto, 100)
        self.assertTrue(cortou)
        self.assertLessEqual(len(fala), 100)
        self.assertTrue(fala.endswith("."))
        self.assertEqual(mp.cortar_fala("curta.", 100), ("curta.", False))
        self.assertEqual(mp.cortar_fala(texto, 0), (texto, False))

    def test_texto_limpo_mantem_listas_e_mostra_url_do_link(self):
        self.assertEqual(mp.texto_limpo("**Oi**\n- item\n[site](https://a.b)"), "Oi\n- item\nsite (https://a.b)")

    def test_status_e_bipe(self):
        self.assertEqual(mp.status_em_portugues("researching"), "pesquisando")
        self.assertEqual(mp.status_em_portugues(None), "")
        pcm = mp.bipe((880.0,), 0.05)
        self.assertEqual(len(pcm), int(24000 * 0.05) * 2)

    def test_limiar_sobe_com_ruido_de_fundo(self):
        g = mp.Gravador(450, None)
        for pcm in tom(400, 3.0):  # ruído constante abaixo do limiar
            self.assertIsNone(g.alimentar(pcm))
        self.assertGreater(g.limiar, 1000)  # agora ruído de 400 não abre gravação
        self.assertFalse(g.falando)


class Cliques(unittest.TestCase):
    def test_clique_de_tecla_nao_segura_a_gravacao(self):
        g = mp.Gravador(450, None, 1.0, folga_comeco_s=0.0)
        fim = None
        pedacos = tom(3000, 1.0) + (tom(0, 0.2) + tom(4000, 0.04)) * 20  # fala, depois teclado
        for n, pcm in enumerate(pedacos):
            fim = g.alimentar(pcm)
            if fim:
                break
        self.assertEqual(fim, "fala")
        self.assertLess(g.duracao, 2.6)

    def test_fala_continua_ainda_zera_a_pausa(self):
        g = mp.Gravador(450, None, 1.0, folga_comeco_s=0.0)
        for pcm in tom(3000, 1.0) + tom(0, 0.8) + tom(3000, 1.0):
            self.assertIsNone(g.alimentar(pcm))


class Conversa(unittest.TestCase):
    def test_registra_guarda_e_agrupa_acoes_repetidas(self):
        p = mp.Ponte()
        p.registrar("voce", "oi")
        p.registrar("muse", "olá! " * 400)
        p.registrar("acao", "rodando um comando")
        p.registrar("acao", "rodando um comando")
        self.assertEqual(p.historia[-1]["texto"], "rodando um comando ×2")
        self.assertEqual(p.ultima_resposta, ("olá! " * 400).strip())
        import json
        publicado = json.loads(mp.ARQUIVO_CONVERSA.read_text())
        self.assertEqual(len(publicado["itens"]), 3)
        self.assertEqual(len(publicado["itens"][1]["texto"]), len(("olá! " * 400).strip()))  # texto inteiro
        self.assertEqual(len(mp.Ponte().historia), 3)  # sobrevive a reiniciar
        p.limpar_conversa()
        self.assertEqual(mp.Ponte().historia, [])

    def test_historia_nao_esconde_o_metodo_de_conversa_por_voz(self):
        p = mp.Ponte()
        self.assertTrue(callable(p.conversa))
        self.assertIsInstance(p.historia, list)

    def test_pausa_para_pensar_no_comeco_nao_corta(self):
        g = mp.Gravador(450, 8)  # padrão: 1,8 s de pausa, 2,4 s no começo da fala
        pedacos = tom(3000, 1.0) + tom(0, 2.1) + tom(3000, 2.0) + tom(0, 2.5)
        fins = [g.alimentar(p) for p in pedacos]
        self.assertNotIn("fala", fins[:int(3.1 / 0.04)])  # a pausa de 2,1 s no começo não fechou
        self.assertIn("fala", fins)

    def test_ativacao_por_transcricao(self):
        self.assertEqual(mp.achar_ativacao("Ei, Muse."), "")
        self.assertEqual(mp.achar_ativacao("Hey Muse, que horas são?"), "que horas são")
        self.assertEqual(mp.achar_ativacao("Rei miúz, liga a luz da sala"), "liga a luz da sala")
        self.assertEqual(mp.achar_ativacao("Muse, abre o navegador"), "abre o navegador")
        self.assertIsNone(mp.achar_ativacao("coloca uma música aí"))
        self.assertIsNone(mp.achar_ativacao("eu gosto de museus"))
        self.assertIsNone(mp.achar_ativacao("conversa normal sem chamar ninguém"))
        self.assertEqual(mp.achar_ativacao("Oi Jolly, tudo bem?", "Jolly"), "tudo bem")

    def test_mensagem_do_chat_acumula_ate_ficar_pronta(self):
        ev = lambda nome, **pl: {"type": "event", "event": nome, "payload": {"message_id": "m1", **pl}}
        mid, r = mp.texto_de_mensagem(ev("delta.text_append", text="Oi, "), None)
        mid, r = mp.texto_de_mensagem(ev("delta.text_append", text="tudo bem?"), r)
        self.assertEqual((mid, r.text, r.done), ("m1", "Oi, tudo bem?", False))
        mid, r = mp.texto_de_mensagem(ev("delta.message_done"), r)
        self.assertTrue(r.done)
        self.assertEqual(mp.texto_de_mensagem({"type": "event", "event": "agent.status", "payload": {}}, None), (None, None))

    def test_mudo_liga_desliga_e_corta_a_fala(self):
        p = mp.Ponte()
        p.cfg = dict(mp.PADRAO)
        p.salvar_cfg = lambda: None
        p.publicar = lambda forcar=False: None
        p.comando("mudo on")
        self.assertTrue(p.cfg["mudo"] and p.corte == 1 and p.gatilho.is_set())
        p.comando("mudo")  # sem argumento alterna
        self.assertFalse(p.cfg["mudo"])

    def test_comandos_de_ajuste(self):
        p = mp.Ponte()
        p.cfg = dict(mp.PADRAO)
        p.salvar_cfg = lambda: None
        p.publicar = lambda forcar=False: None
        p.comando("velocidade 1,3")
        self.assertEqual(p.cfg["velocidade"], 1.3)
        p.comando("velocidade 9")
        self.assertEqual(p.cfg["velocidade"], 2.0)
        p.comando("sons off")
        self.assertFalse(p.cfg["sons"])
        p.comando("pular")
        self.assertEqual(p.corte, 1)


class Aprovacoes(unittest.TestCase):
    def snapshot(self, pendentes, recentes=()):
        import time as _t
        def bruta(ident, expira=None):
            return {"approval_id": ident,
                    "decision_options": [{"kind": "allow_once", "label_text": "Allow"}, {"kind": "deny", "label_text": "Deny"}],
                    "display": {"display_name": "GitHub", "action_description": "Create a GitHub pull request",
                                "rich_explanation": "Criar PR no GreenHub atualizando o Vite",
                                "request_preview_document": {"blocks": [{"type": "fields", "rows": [
                                    {"label": "Repository", "value": "GreenHub"}, {"label": "Account", "value": "Fulano"}]}]}},
                    "request_expires_at_ms": expira if expira is not None else _t.time() * 1000 + 600000}
        return {"event": "approvals.snapshot", "payload": {
            "pending_approvals": [bruta(i) for i in pendentes],
            "recent_approvals": [{"approval_id": i, "display": {"outcome_label": "Allowed"}} for i in recentes]}}

    def test_resume_o_pedido_para_a_ilha(self):
        pend, rec = mp.aprovacoes_do_evento(self.snapshot(["a1"]))
        a = pend[0]
        self.assertEqual((a["app"], a["titulo"]), ("GitHub", "Create a GitHub pull request"))
        self.assertEqual(a["detalhes"], [["Repository", "GreenHub"], ["Account", "Fulano"]])
        self.assertEqual(a["opcoes"], ["Allow", "Deny"])
        self.assertIsNone(mp.aprovacoes_do_evento({"event": "agent.status", "payload": {}}))

    def test_pedido_expirado_nao_aparece(self):
        ev = self.snapshot(["a1"])
        ev["payload"]["pending_approvals"][0]["request_expires_at_ms"] = 1000
        self.assertEqual(mp.aprovacoes_do_evento(ev)[0], [])

    def test_avisa_uma_vez_e_anota_a_decisao(self):
        p = mp.Ponte()
        p.publicar = lambda forcar=False: None
        avisos = []
        p.em_segundo_plano = lambda c: (c.close(), avisos.append(1))
        p.fila_app = asyncio.Queue()
        p.atualizar_aprovacoes(*mp.aprovacoes_do_evento(self.snapshot(["a1"])))
        p.atualizar_aprovacoes(*mp.aprovacoes_do_evento(self.snapshot(["a1"])))
        self.assertEqual((len(avisos), p.fila_app.qsize(), len(p.aprovacoes)), (1, 1, 1))
        p.atualizar_aprovacoes(*mp.aprovacoes_do_evento(self.snapshot([], ["a1"])))
        self.assertEqual(p.aprovacoes, [])
        self.assertIn("Allowed", p.historia[-1]["texto"])
        self.assertEqual(p.retrato()["aprovacoes"], [])
        p.limpar_conversa()


class Revisao(unittest.IsolatedAsyncioTestCase):
    """Regressões dos achados da revisão independente."""

    async def test_terminei_fecha_a_gravacao_sem_esperar_a_pausa(self):
        p = self.ponte()
        p.em_chamada = True
        avisos = []
        p.avisar = lambda t, s=0: avisos.append(t)

        class Microfone:
            async def frames(self_m):
                for n, pcm in enumerate(tom(3000, 1.0) + tom(3000, 30.0)):  # fala sem parar
                    if n == 40:
                        p.comando("pronto")
                    yield pcm
                    await asyncio.sleep(0)
        wav = await asyncio.wait_for(p.gravar(Microfone(), None), 5)
        self.assertIsNotNone(wav)
        self.assertFalse(p.terminar_fala)

        class Calado:
            async def frames(self_m):
                for n, pcm in enumerate(tom(0, 30.0)):
                    if n == 10:
                        p.comando("pronto")
                    yield pcm
                    await asyncio.sleep(0)
        self.assertIsNone(await asyncio.wait_for(p.gravar(Calado(), None), 5))
        self.assertTrue(avisos)

    async def test_terminei_manda_fala_baixa_para_o_whisper(self):
        p = self.ponte()
        p.em_chamada = True
        p.avisar = lambda t, s=0: None

        class Baixinho:
            async def frames(self_m):
                for n, pcm in enumerate(tom(300, 30.0)):  # abaixo do limiar (450), acima do ruído
                    if n == 50:
                        p.comando("pronto")
                    yield pcm
                    await asyncio.sleep(0)
        wav = await asyncio.wait_for(p.gravar(Baixinho(), None), 5)
        self.assertIsNotNone(wav)

    async def test_aprovacao_pendente_segura_o_prazo(self):
        p = self.ponte()
        p.aprovacoes = [{"id": "a1"}]

        class Turno:
            busy, activity_code, replies = True, "needs_approval", {}

            def settled(self, agora):
                return False

            def complete(self, agora):
                return False

        class Leitor:
            turn = Turno()
            changed = asyncio.Event()
        seguidor = asyncio.get_running_loop().create_future()
        tarefa = asyncio.create_task(p.acompanhar(Leitor(), seguidor, None, 0.1))
        await asyncio.sleep(0.6)
        self.assertFalse(tarefa.done())  # com aprovação pendente, 0,1 s de prazo não vence
        p.aprovacoes = []
        await asyncio.sleep(0.1)
        seguidor.set_result(None)
        await asyncio.wait_for(tarefa, 3)

    async def test_pronto_fora_da_gravacao_nao_faz_nada(self):
        p = self.ponte()
        p.em_chamada, p.trabalhando = True, True
        p.comando("pronto")
        self.assertFalse(p.terminar_fala)

    def ponte(self):
        p = mp.Ponte()
        p.cfg = dict(mp.PADRAO)
        p.salvar_cfg = lambda: None
        p.publicar = lambda forcar=False: None
        return p

    async def test_mudo_corta_tambem_a_fala_que_esperava_a_vez(self):
        p = self.ponte()
        trava = asyncio.Lock()

        async def falar(texto):
            async with trava:
                for _ in range(20):
                    await asyncio.sleep(0.02)
                    yield b"\0" * 3840
        p.voz.falar = falar
        tocado = {"A": 0, "B": 0}

        class Caixa:
            def __init__(self, nome):
                self.nome = nome

            def write(self, pcm):
                tocado[self.nome] += 1
                return 0

            def flush(self):
                pass
        a = asyncio.create_task(p.falar(Caixa("A"), "lendo o chat"))
        await asyncio.sleep(0.05)
        b = asyncio.create_task(p.falar(Caixa("B"), "resposta da mensagem"))
        await asyncio.sleep(0.05)
        p.comando("mudo on")
        await asyncio.wait_for(asyncio.gather(a, b), 3)
        self.assertLess(tocado["A"], 40)
        self.assertEqual(tocado["B"], 0)
        self.assertEqual(p.falas_ativas, 0)

    async def test_pular_nao_corta_a_proxima_fala(self):
        p = self.ponte()
        trava = asyncio.Lock()

        async def falar(texto):
            async with trava:
                for _ in range(10):
                    await asyncio.sleep(0.02)
                    yield b"\0" * 3840
        p.voz.falar = falar
        tocado = {"A": 0, "B": 0}

        class Caixa:
            def __init__(self, nome):
                self.nome = nome

            def write(self, pcm):
                tocado[self.nome] += 1
                return 0

            def flush(self):
                pass
        a = asyncio.create_task(p.falar(Caixa("A"), "primeira"))
        await asyncio.sleep(0.05)
        b = asyncio.create_task(p.falar(Caixa("B"), "segunda"))
        await asyncio.sleep(0.02)
        p.comando("pular")
        await asyncio.wait_for(asyncio.gather(a, b), 3)
        self.assertLess(tocado["A"], 20)
        self.assertEqual(tocado["B"], 20)  # a segunda fala inteira (10 pedaços de 2 quadros)

    async def test_conversa_direta_sem_credenciais_nao_gira(self):
        p = self.ponte()
        p.cfg["direto"] = True
        chamadas = {"n": 0}

        class Audio:
            def close(self):
                pass

            def flush(self):
                pass
        p.abrir_audio = lambda: Audio()

        async def conversa(audio, continuo, primeiro=None):
            chamadas["n"] += 1
            return "sem_credenciais"
        p.conversa = conversa
        laco = asyncio.create_task(p.laco_de_voz())
        await asyncio.sleep(0.5)
        laco.cancel()
        await asyncio.gather(laco, return_exceptions=True)
        self.assertLessEqual(chamadas["n"], 2)

    async def test_mensagem_de_fora_chega_mesmo_durante_um_turno(self):
        p = self.ponte()
        p.fila_app = asyncio.Queue()
        falou = []

        async def ler(texto):
            falou.append(texto)
        p._ler_em_voz_alta = ler
        p.cfg["mudo"] = False
        p.turnos_ativos = 1
        p.fila_app.put_nowait(("de-fora", "lembrete: reunião às 15h"))
        p.fila_app.put_nowait(("do-turno", "resposta do turno"))
        leitor = asyncio.create_task(p.ler_chat())
        await asyncio.sleep(0.3)
        p.marcar_entregue("do-turno")
        p.turnos_ativos = 0
        await asyncio.sleep(3.0)
        leitor.cancel()
        await asyncio.gather(leitor, return_exceptions=True)
        self.assertEqual(falou, ["lembrete: reunião às 15h"])
        self.assertIn("lembrete: reunião às 15h", [i["texto"] for i in p.historia])

    async def test_voltar_ao_parado_nao_atropela_outra_tarefa(self):
        p = self.ponte()
        estados = []
        p.definir = lambda base, texto="": estados.append(base)
        p.tarefa_leitura = asyncio.create_task(asyncio.sleep(1))
        p.talvez_parado()
        self.assertEqual(estados, [])
        p.tarefa_leitura.cancel()
        await asyncio.gather(p.tarefa_leitura, return_exceptions=True)
        p.talvez_parado()
        self.assertEqual(estados, ["parado"])


if __name__ == "__main__":
    unittest.main()
