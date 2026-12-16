# Ilha do Muse

Um applet não oficial para conversar com o Muse pelo painel do **COSMIC Desktop** no Linux. Clique no mascote para escrever ou falar, acompanhar tarefas, enviar uma captura de tela ou ver pedidos de aprovação. A decisão de aprovar ou recusar continua no app do Muse.

A interface é em Rust e a ponte é em Python. Não é um modelo de IA independente: para conversar, você precisa de uma conta Muse com acesso ao [Muse Gadget SDK para Linux](https://github.com/facebookincubator/muse-gadget-sdk/tree/main/linux) e de um PC pareado com essa conta. Nenhuma chave, sessão, conversa ou modelo de voz acompanha o projeto.

## Instalação

1. **Pareie seu PC** seguindo o [guia oficial do SDK](https://github.com/facebookincubator/muse-gadget-sdk/blob/main/linux/README.md). Use seu próprio token apenas no fluxo oficial. Se já usa o serviço `musegadget` neste PC, não precisa refazer o pareamento. Confira `systemctl status musegadget` e o acesso do seu usuário ao chat com `musegadget chat`.

   **Antes de parear:** o SDK permite que o Muse execute comandos e acesse arquivos com as permissões da conta Linux escolhida. Prefira uma conta sem privilégios administrativos. Não cole tokens em issues, no código ou em `config.json`.

2. **Prepare o ambiente.** Use uma sessão COSMIC em Wayland, systemd de usuário, PipeWire, Rust e Cargo recentes (referência: 1.95) e Python 3.12. Exemplo para Pop!_OS/Ubuntu com o Rust já instalado:

   ```bash
   sudo apt install git build-essential cmake pkg-config libexpat1-dev libfontconfig-dev \
     libfreetype-dev libxkbcommon-dev libwayland-dev python3-venv libportaudio2 \
     wl-clipboard ffmpeg libnotify-bin xdg-utils
   ```

   **Ver tela** também usa `cosmic-screenshot`. As ações executadas no PC só aparecem se o usuário puder ler o log de `musegadget` no journal.

3. **Instale sem sudo** e ative a ponte:

   ```bash
   git clone https://github.com/FernandoBolzan/ilha-muse.git
   cd ilha-muse
   ./instalar.sh
   systemctl --user daemon-reload
   systemctl --user enable --now muse-ponte.service
   ~/.local/bin/ilha-muse mudo on
   ```

   O instalador compila o applet, baixa o pacote Python do SDK em uma revisão fixa e grava os arquivos no perfil do usuário. O comando `mudo on` permite começar só com texto, sem microfone nem modelos de voz.

4. Em **Configurações do COSMIC → Área de trabalho → Painel → Applets**, adicione **Ilha do Muse**. Se não aparecer, saia da sessão e entre novamente. Clique no mascote e envie uma mensagem.

## Voz local (opcional)

Whisper transcreve a fala e Kokoro lê as respostas em português. A primeira preparação requer internet e vários GB livres. O processo de voz trabalha com o cache local; **a transcrição é enviada ao Muse**. Há suporte a GPU NVIDIA com CUDA compatível e alternativa `small` em CPU. O detector nativo do SDK é opcional: sem ele, a ativação por voz usa Whisper e pode consumir mais recursos.

Exemplo com Python 3.11 e o módulo `venv` instalados:

```bash
sudo apt install espeak-ng libsndfile1 acl
voz="$HOME/.local/share/ilha-muse/voz"
python3.11 -m venv "$voz"
"$voz/bin/python" -m pip install 'faster-whisper==1.2.1' 'kokoro==0.9.4'
"$voz/bin/python" - <<'PY'
from faster_whisper.utils import download_model
from huggingface_hub import snapshot_download

download_model('small')
# Com CUDA, descomente também a linha a seguir:
# download_model('large-v3')
snapshot_download('hexgrad/Kokoro-82M', allow_patterns=[
    'config.json', 'kokoro-v1_0.pth', 'voices/pf_dora.pt',
    'voices/pm_alex.pt', 'voices/pm_santa.pt',
])
PY
```

Para conversar pelo microfone, a ponte abre uma sessão própria. Se o pareamento for restrito ao root, **revise `ponte/liberar-voz.sh` antes de executar**. Ele concede ao seu usuário e a todos os processos dessa conta leitura de `pairing.json` e `identity.json` em `/var/lib/musegadget`, e instala um monitor systemd para reaplicar a permissão. Não é necessário para o chat escrito. Não faça isso em uma conta compartilhada.

```bash
sudo bash ponte/liberar-voz.sh  # apenas se precisar dessa permissão
~/.local/bin/ilha-muse mudo off
~/.local/bin/ilha-muse falar
```

Clique em **Terminei** para enviar a fala, ou faça uma pausa. **Cancelar** descarta a gravação. Para desfazer a permissão: `sudo bash ponte/liberar-voz.sh --desfazer`.

## Controles e privacidade

Se `~/.local/bin` estiver no `PATH`, você também pode usar o terminal ou configurar atalhos no COSMIC:

```bash
ilha-muse msg 'Qual é a previsão para amanhã?'
ilha-muse falar
ilha-muse pronto
ilha-muse parar
ilha-muse mudo on
ilha-muse limpar
```

- **Ei Muse** e **Conversa direta** começam desligados. Quando ativos, mantêm o microfone aberto. **Mudo** interrompe a voz e deixa apenas o texto. As respostas e mensagens do app podem ser lidas em voz alta quando o mudo está desligado.
- **Ver tela** e **Colar** enviam a captura ou o conteúdo da área de transferência ao Muse. Confira se não há informações sensíveis antes de usar. Notificações podem mostrar trechos das respostas.
- Preferências: `~/.config/ilha-muse/config.json`. Para escolher entre várias VMs, defina `vm_id` na configuração local. Se usar outro ambiente de voz, defina `python_voz` com o caminho absoluto do interpretador. Reinicie a ponte com `systemctl --user restart muse-ponte` quando não houver conversa em andamento.
- Histórico local: `~/.local/state/ilha-muse/conversa.jsonl` (até 1.000 registros). `ilha-muse limpar` limpa a conversa da ilha, não a conta no serviço. Estado e socket ficam em `$XDG_RUNTIME_DIR`.

## Diagnóstico e remoção

Confira `systemctl --user status muse-ponte` e `journalctl --user -u muse-ponte -n 50`. Não publique logs sem remover dados pessoais. Para rodar os testes a partir da raiz após instalar:

```bash
cargo test --release --locked
(cd ponte && ~/.local/share/ilha-muse/venv/bin/python -m unittest test_muse_ponte)
```

Para remover, retire a Ilha do painel e desfaça a permissão opcional da voz, se aplicada. Depois:

```bash
systemctl --user disable --now muse-ponte.service
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/muse-ponte.service" \
  "${XDG_DATA_HOME:-$HOME/.local/share}/applications/com.greenhub.CosmicAppletMuse.desktop" \
  ~/.local/bin/{cosmic-applet-muse,ilha-muse}
systemctl --user daemon-reload
```

Remova `~/.local/share/ilha-muse` se não precisar mais dos ambientes Python. Preferências, histórico, cache de modelos e o serviço oficial do Muse são separados. Para desparear o computador, siga o guia oficial do SDK.

## Licença

[Apache 2.0](LICENSE). O avatar foi convertido do Muse Gadget SDK da Meta com `tools/gerar_avatar.py`; veja [NOTICE](NOTICE). Projeto independente, sem afiliação ou endosso da Meta ou da System76.
