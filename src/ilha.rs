// A ilha: a cápsula no painel e a janela que abre ao clicar.
// Direção visual "Traço": grafite, branco quente e um só azul, como o "M" azul em traço de
// caneta do logo do Muse. A voz aparece como um traço contínuo (avatar::Ondas); o mascote é o
// Jolly do SDK oficial. A janela põe a conversa no centro; os liga/desliga ficam em Ajustes.

use std::time::{Duration, Instant, SystemTime};

use cosmic::app::{Core, Task};
use cosmic::iced::window::Id;
use cosmic::iced::{Alignment, Background, Border, Color, Length, Limits, Rectangle, Subscription};
use cosmic::surface::action::{app_popup, destroy_popup};
use cosmic::theme::{Button as BotaoClasse, Container as CaixaClasse};
use cosmic::widget::{self, button, column, container, row, text, Canvas, Image, Space};
use cosmic::Element;

use crate::avatar::{self, Avatar, Ondas};
use crate::estado::{self, Aprovacao, Estado, TURQUESA, AMBAR, AZUL, AZUL_FORTE, AZUL_SUAVE, CINZA, FUNDO, INK, INK2};

const ID: &str = "com.greenhub.CosmicAppletMuse";

const SUPERFICIE: Color = Color::from_rgb(0x1E as f32 / 255.0, 0x1E as f32 / 255.0, 0x22 as f32 / 255.0);
const LINHA: Color = Color::from_rgba(1.0, 1.0, 1.0, 0.09);
const RAIO_PILULA: f32 = 12.0;
const RAIO_JANELA: f32 = 18.0;
const RAIO_BALAO: f32 = 14.0;
const LARGURA: f32 = 384.0;

// Parado, o boneco só pisca e respira: 8 quadros por segundo bastam e o applet quase não usa CPU.
const QUADRO_PARADO: u64 = 120;
const QUADRO_ATIVO: u64 = 33;
// Estado ativo sem atualização há tanto tempo é ponte travada: volta a parado.
const VALIDADE: Duration = Duration::from_secs(20);
// Velocidade da legenda aparecendo, em letras por segundo.
const LETRAS_POR_S: f32 = 38.0;
const LEGENDA_CAPSULA: usize = 28;
const ALTURA_CONVERSA: f32 = 340.0;
// Recado local (ex.: ponte parada) some sozinho depois deste tempo.
const AVISO_LOCAL: Duration = Duration::from_secs(8);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Ajuste {
    HeyMuse,
    Direta,
    LerRespostas,
    LerApp,
    Bipes,
    Mudo,
}

pub struct Ilha {
    core: Core,
    popup: Option<Id>,
    avatar: Avatar,
    estado: Estado,
    texto: String,
    texto_desde: Instant,
    /// Volume vindo da ponte; sem ele, o applet inventa um movimento.
    nivel_lido: Option<f32>,
    nivel: f32,
    inicio: Instant,
    /// Contagem de quadros da animação do mascote desde que o estado começou.
    fase: f32,
    ultimo_quadro: Instant,
    modificado: Option<SystemTime>,
    /// A conversa inteira, como a ponte publicou (textos completos).
    conversa: Vec<estado::Item>,
    rev_conversa: u64,
    nome: String,
    sons: bool,
    falar_texto: bool,
    ler_app: bool,
    mudo: bool,
    aprovacoes: Vec<Aprovacao>,
    ponte: bool,
    aviso: String,
    aviso_local: Option<(String, Instant)>,
    hey_muse: bool,
    direto: bool,
    rascunho: String,
    /// A janela mostra os Ajustes no lugar da conversa.
    ajustes: bool,
}

#[derive(Clone, Debug)]
pub enum Message {
    Surface(cosmic::surface::Action<Message>),
    PopupFechou(Id),
    Quadro,
    /// O botão redondo: fala, para ou envia, conforme o momento.
    Principal,
    Rascunho(String),
    Enviar,
    /// Comando simples para a ponte (pular, tela, colar, copiar, repetir, limpar…).
    Ponte(&'static str),
    Alternar(Ajuste),
    Ajustes,
}

fn cor(c: Color) -> cosmic::theme::Text {
    cosmic::theme::Text::Color(c)
}

fn com_alfa(c: Color, a: f32) -> Color {
    Color { a, ..c }
}

/// Botão sem fundo que acende de leve ao passar o mouse.
fn botao_fantasma(tinta: Color) -> BotaoClasse {
    fn estilo(tinta: Color, realce: bool) -> cosmic::widget::button::Style {
        let mut s = cosmic::widget::button::Style::new();
        s.background = realce.then_some(Background::Color(Color::from_rgba(1.0, 1.0, 1.0, 0.07)));
        s.border_radius = 10.0.into();
        s.text_color = Some(if realce { INK } else { tinta });
        s.icon_color = Some(if realce { INK } else { tinta });
        s
    }
    BotaoClasse::Custom {
        active: Box::new(move |_: bool, _: &cosmic::Theme| estilo(tinta, false)),
        disabled: Box::new(move |_: &cosmic::Theme| estilo(com_alfa(tinta, 0.4), false)),
        hovered: Box::new(move |_: bool, _: &cosmic::Theme| estilo(tinta, true)),
        pressed: Box::new(move |_: bool, _: &cosmic::Theme| estilo(tinta, true)),
    }
}

/// O botão redondo e cheio (microfone, parar, enviar).
fn botao_cheio(fundo: Color, tinta: Color) -> BotaoClasse {
    fn estilo(fundo: Color, tinta: Color, realce: f32) -> cosmic::widget::button::Style {
        let mut s = cosmic::widget::button::Style::new();
        let f = Color {
            r: (fundo.r + realce).clamp(0.0, 1.0),
            g: (fundo.g + realce).clamp(0.0, 1.0),
            b: (fundo.b + realce).clamp(0.0, 1.0),
            a: fundo.a,
        };
        s.background = Some(Background::Color(f));
        s.border_radius = 20.0.into();
        s.text_color = Some(tinta);
        s.icon_color = Some(tinta);
        s
    }
    BotaoClasse::Custom {
        active: Box::new(move |_: bool, _: &cosmic::Theme| estilo(fundo, tinta, 0.0)),
        disabled: Box::new(move |_: &cosmic::Theme| estilo(CINZA, FUNDO, 0.0)),
        hovered: Box::new(move |_: bool, _: &cosmic::Theme| estilo(fundo, tinta, 0.08)),
        pressed: Box::new(move |_: bool, _: &cosmic::Theme| estilo(fundo, tinta, -0.06)),
    }
}

fn icone<'a>(nome: &'static str, tamanho: u16) -> Element<'a, Message> {
    widget::icon::from_name(nome).size(tamanho).icon().into()
}

fn rotulo<'a>(t: String, tinta: Color) -> Element<'a, Message> {
    text::caption_heading(t)
        .size(12.0)
        .line_height(cosmic::iced::widget::text::LineHeight::Absolute(14.0.into()))
        .wrapping(cosmic::iced::widget::text::Wrapping::None)
        .class(cor(tinta))
        .into()
}

fn filete<'a>() -> Element<'a, Message> {
    container(Space::new().width(Length::Fill).height(Length::Fixed(1.0)))
        .class(CaixaClasse::custom(|_| widget::container::Style {
            background: Some(Background::Color(LINHA)),
            ..Default::default()
        }))
        .into()
}

/// Quantas letras da legenda já apareceram, dado o tempo desde que ela chegou.
pub fn letras_visiveis(total: usize, decorrido: Duration) -> usize {
    ((decorrido.as_secs_f32() * LETRAS_POR_S) as usize).min(total)
}

/// Fim da parte visível, limitado a `max` letras, com reticências quando cortou o começo.
pub fn cauda(texto: &str, visiveis: usize, max: usize) -> String {
    let letras: Vec<char> = texto.chars().take(visiveis).collect();
    if letras.len() <= max {
        return letras.into_iter().collect();
    }
    let ini = letras.len() - (max - 1);
    std::iter::once('…').chain(letras[ini..].iter().copied()).collect()
}

/// Corta no fim (para comandos): o início do comando é o que importa.
pub fn cabeca(texto: &str, max: usize) -> String {
    let n = texto.chars().count();
    if n <= max {
        return texto.to_string();
    }
    texto.chars().take(max - 1).chain(std::iter::once('…')).collect()
}

/// A legenda da voz chega aos pedaços: se o texto novo só continua o antigo,
/// a digitação segue de onde estava em vez de recomeçar.
pub fn continua(antigo: &str, novo: &str) -> bool {
    !antigo.is_empty() && novo.starts_with(antigo)
}

fn primeira_maiuscula(t: &str) -> String {
    let mut c = t.chars();
    c.next().map(|p| p.to_uppercase().chain(c).collect()).unwrap_or_default()
}

/// O comando que liga ou desliga um ajuste, dado o estado atual dele.
pub fn comando_do_ajuste(a: Ajuste, ligado: bool) -> &'static str {
    match (a, ligado) {
        (Ajuste::HeyMuse, true) => "hey off",
        (Ajuste::HeyMuse, false) => "hey on",
        (Ajuste::Direta, true) => "direto off",
        (Ajuste::Direta, false) => "direto on",
        (Ajuste::LerRespostas, true) => "falar_texto off",
        (Ajuste::LerRespostas, false) => "falar_texto on",
        (Ajuste::LerApp, true) => "ler_app off",
        (Ajuste::LerApp, false) => "ler_app on",
        (Ajuste::Bipes, true) => "sons off",
        (Ajuste::Bipes, false) => "sons on",
        (Ajuste::Mudo, true) => "mudo off",
        (Ajuste::Mudo, false) => "mudo on",
    }
}

impl Ilha {
    fn relogio(&self) -> f32 {
        self.inicio.elapsed().as_secs_f32()
    }

    fn em_chamada(&self) -> bool {
        matches!(self.estado, Estado::Ouvindo | Estado::Pensando | Estado::Falando)
    }

    fn ligado(&self, a: Ajuste) -> bool {
        match a {
            Ajuste::HeyMuse => self.hey_muse,
            Ajuste::Direta => self.direto,
            Ajuste::LerRespostas => self.falar_texto,
            Ajuste::LerApp => self.ler_app,
            Ajuste::Bipes => self.sons,
            Ajuste::Mudo => self.mudo,
        }
    }

    fn definir(&mut self, estado: Estado, texto: String, nivel: Option<f32>) {
        if estado != self.estado {
            self.fase = 0.0;
        }
        if texto != self.texto && !continua(&self.texto, &texto) {
            self.texto_desde = Instant::now();
        }
        self.estado = estado;
        self.texto = texto;
        self.nivel_lido = nivel;
    }

    fn ler_conversa(&mut self, rev: u64) {
        if rev == self.rev_conversa && !self.conversa.is_empty() {
            return;
        }
        if let Some((r, itens)) = std::fs::read_to_string(estado::caminho_conversa())
            .ok()
            .and_then(|s| estado::interpretar_conversa(&s))
        {
            self.rev_conversa = r;
            self.conversa = itens;
        }
    }

    /// Lê o estado que a ponte publicou. Sem ponte, a ilha fica apagada;
    /// estado ativo velho demais (ponte travada) volta a parado.
    fn ler(&mut self) {
        self.ponte = estado::caminho_ponte().exists();
        if !self.ponte {
            self.definir(Estado::Offline, String::new(), None);
            self.modificado = None;
            self.aviso.clear();
            self.hey_muse = false;
            self.direto = false;
            self.aprovacoes.clear();
            self.rev_conversa = 0;
            return;
        }
        let Some(mudou) = std::fs::metadata(estado::caminho()).and_then(|m| m.modified()).ok() else {
            if self.estado == Estado::Offline {
                self.definir(Estado::Parado, String::new(), None);
            }
            return;
        };
        let velho = mudou.elapsed().map(|d| d > VALIDADE).unwrap_or(false);
        if self.modificado != Some(mudou) {
            self.modificado = Some(mudou);
            if let Some(l) = std::fs::read_to_string(estado::caminho()).ok().and_then(|s| estado::interpretar(&s)) {
                self.aviso = l.aviso;
                self.hey_muse = l.hey_muse;
                self.direto = l.direto;
                self.nome = l.nome;
                self.sons = l.sons;
                self.falar_texto = l.falar_texto;
                self.ler_app = l.ler_app;
                self.mudo = l.mudo;
                self.aprovacoes = l.aprovacoes;
                self.ler_conversa(l.rev);
                if velho && !matches!(l.estado, Estado::Parado | Estado::Offline) {
                    self.definir(Estado::Parado, String::new(), None);
                } else {
                    self.definir(l.estado, l.texto, l.nivel);
                }
            }
        } else if velho && !matches!(self.estado, Estado::Parado | Estado::Offline) {
            self.definir(Estado::Parado, String::new(), None);
        }
    }

    /// Manda um comando para a ponte; se ela não responde, avisa na própria ilha.
    fn pedir(&mut self, comando: &str) -> bool {
        let ok = estado::pedir_a_ponte(comando);
        if !ok {
            self.aviso_local = Some(("A ponte do Muse não está rodando.".into(), Instant::now()));
        }
        ok
    }

    fn nivel_alvo(&self) -> f32 {
        if let Some(n) = self.nivel_lido {
            return n;
        }
        let t = self.relogio();
        match self.estado {
            Estado::Falando => (0.5 + 0.5 * (t * 9.0).sin() * (t * 2.3).cos()).clamp(0.05, 1.0),
            Estado::Ouvindo => 0.25 + 0.15 * (t * 3.0).sin().abs(),
            Estado::Pensando => 0.18 + 0.12 * (t * 1.6).sin(),
            Estado::Agindo => 0.35,
            _ => 0.0,
        }
    }

    fn legenda(&self, max: usize) -> String {
        let total = self.texto.chars().count();
        cauda(&self.texto, letras_visiveis(total, self.texto_desde.elapsed()), max)
    }

    fn recado(&self) -> Option<&str> {
        if let Some((t, _)) = &self.aviso_local {
            return Some(t);
        }
        (!self.aviso.is_empty()).then_some(self.aviso.as_str())
    }

    /// Cor do traço: azul quando ouve ou age, branco quando fala, apagado parado.
    fn tinta_traco(&self) -> Color {
        if self.mudo {
            return com_alfa(CINZA, 0.6);
        }
        match self.estado {
            Estado::Parado => com_alfa(INK2, 0.45),
            Estado::Offline => com_alfa(CINZA, 0.5),
            e => e.destaque(),
        }
    }

    fn traco(&self, largura: f32, altura: f32) -> Element<'_, Message> {
        Canvas::new(Ondas { t: self.relogio(), nivel: self.nivel, cor: self.tinta_traco() })
            .width(Length::Fixed(largura))
            .height(Length::Fixed(altura))
            .into()
    }

    /// Linha de estado em palavras: o que o Muse está fazendo agora.
    fn situacao(&self) -> (String, Color) {
        if self.mudo && matches!(self.estado, Estado::Parado) {
            return ("No mudo · não ouve nem fala".into(), INK2);
        }
        match self.estado {
            Estado::Parado if self.direto => ("Conversa direta ligada".into(), INK2),
            Estado::Parado if self.hey_muse => ("Diga “Ei Muse”".into(), INK2),
            Estado::Parado => ("Pronto".into(), INK2),
            Estado::Ouvindo if self.direto => ("Ouvindo · conversa direta".into(), AZUL),
            Estado::Ouvindo => ("Ouvindo…".into(), AZUL),
            Estado::Pensando if !self.texto.is_empty() => (format!("{}…", primeira_maiuscula(&self.texto)), AZUL_SUAVE),
            Estado::Pensando => ("Pensando…".into(), AZUL_SUAVE),
            Estado::Falando => ("Falando".into(), INK),
            Estado::Agindo if !self.texto.is_empty() => (primeira_maiuscula(&self.texto), AZUL),
            Estado::Agindo => ("Usando o PC".into(), AZUL),
            Estado::Offline => ("Desconectado · a ponte não está rodando".into(), CINZA),
        }
    }

    fn capsula(&self) -> Element<'_, Message> {
        let (_, h) = self.core.applet.suggested_size(true);
        let (_, vpad) = self.core.applet.suggested_padding(true);
        let altura = (h + 2 * vpad) as f32;
        let pilula_h = (altura - 10.0).max(18.0);
        let tinta = self.estado.destaque();
        let nome = if self.nome.is_empty() { "MUSE".to_string() } else { cabeca(&self.nome.to_uppercase(), 14) };

        let pedindo = !self.aprovacoes.is_empty() && matches!(self.estado, Estado::Parado | Estado::Pensando);
        let meio: Element<'_, Message> = if pedindo {
            let n = self.aprovacoes.len();
            row![
                icone("dialog-question-symbolic", 14),
                rotulo(if n == 1 { "APROVAR".into() } else { format!("APROVAR · {n}") }, TURQUESA),
            ]
            .spacing(5)
            .align_y(Alignment::Center)
            .into()
        } else if self.mudo && matches!(self.estado, Estado::Parado) {
            row![icone("microphone-sensitivity-muted-symbolic", 14), rotulo("MUDO".into(), INK2)]
                .spacing(5)
                .align_y(Alignment::Center)
                .into()
        } else {
            match self.estado {
                Estado::Parado => rotulo(if self.hey_muse { "EI MUSE".into() } else { nome }, INK2),
                Estado::Ouvindo => row![self.traco(26.0, 14.0), rotulo("OUVINDO".into(), tinta)]
                    .spacing(6)
                    .align_y(Alignment::Center)
                    .into(),
                Estado::Pensando => rotulo(
                    if self.texto.is_empty() { "PENSANDO".into() } else { cabeca(&self.texto.to_uppercase(), LEGENDA_CAPSULA) },
                    tinta,
                ),
                Estado::Falando => {
                    let fala = if self.texto.is_empty() { "FALANDO".to_string() } else { self.legenda(LEGENDA_CAPSULA) };
                    row![self.traco(26.0, 14.0), rotulo(fala, tinta)].spacing(6).align_y(Alignment::Center).into()
                }
                Estado::Agindo => {
                    let acao = if self.texto.is_empty() {
                        "USANDO O PC".to_string()
                    } else {
                        cabeca(&self.texto.to_uppercase(), LEGENDA_CAPSULA)
                    };
                    rotulo(acao, tinta)
                }
                Estado::Offline => rotulo("MUSE OFF".into(), CINZA),
            }
        };

        let lado = (pilula_h - 2.0).min(22.0);
        let rosto = Image::new(self.avatar.rosto(self.estado, self.fase))
            .width(Length::Fixed(lado))
            .height(Length::Fixed(lado));
        let linha = row![rosto, meio].spacing(7).align_y(Alignment::Center);
        let aberta = self.popup.is_some();
        let ativo = !self.mudo && matches!(self.estado, Estado::Ouvindo | Estado::Falando | Estado::Agindo);
        let pilula = container(linha)
            .padding([0, 10])
            .center_y(Length::Fixed(pilula_h))
            .class(CaixaClasse::custom(move |_| widget::container::Style {
                background: Some(Background::Color(FUNDO)),
                text_color: Some(INK),
                icon_color: Some(INK2),
                border: Border {
                    radius: RAIO_PILULA.into(),
                    width: 1.0,
                    color: if pedindo {
                        com_alfa(TURQUESA, 0.8)
                    } else if ativo {
                        com_alfa(AZUL, 0.7)
                    } else if aberta {
                        Color::from_rgba(1.0, 1.0, 1.0, 0.26)
                    } else {
                        LINHA
                    },
                },
                ..Default::default()
            }));

        let (_, pad) = self.core.applet.suggested_padding(true);
        let popup = self.popup;
        let botao = button::custom(container(pilula).center_y(Length::Fill))
            .padding([0, pad.max(4)])
            .height(Length::Fill)
            .class(BotaoClasse::AppletIcon)
            .on_press_with_rectangle(move |offset, bounds| {
                if let Some(id) = popup {
                    Message::Surface(destroy_popup(id))
                } else {
                    Message::Surface(app_popup::<Ilha>(
                        |_| Default::default(),
                        move |state: &mut Ilha| {
                            let novo = Id::unique();
                            state.popup = Some(novo);
                            let mut s = state.core.applet.get_popup_settings(
                                state.core.main_window_id().unwrap(),
                                novo,
                                None,
                                None,
                                None,
                            );
                            s.positioner.anchor_rect = Rectangle {
                                x: (bounds.x - offset.x) as i32,
                                y: (bounds.y - offset.y) as i32,
                                width: bounds.width as i32,
                                height: bounds.height as i32,
                            };
                            s
                        },
                        Some(Box::new(|state: &Ilha| {
                            Element::from(state.core.applet.popup_container(state.ilha_aberta()).limits(
                                Limits::NONE.min_height(1.0).min_width(LARGURA).max_width(LARGURA).max_height(900.0),
                            ))
                            .map(cosmic::Action::App)
                        })),
                    ))
                }
            });

        Element::from(self.core.applet.autosize_window(container(botao).height(Length::Fixed(altura))))
    }

    fn cabecalho(&self) -> Element<'_, Message> {
        let mascote = Image::new(self.avatar.inteiro(self.estado, self.fase))
            .filter_method(cosmic::widget::image::FilterMethod::Nearest)
            .width(Length::Fixed(self.avatar.largura as f32))
            .height(Length::Fixed(self.avatar.altura as f32));
        let nome = if self.nome.is_empty() { "Muse".to_string() } else { self.nome.clone() };
        let (situacao, tinta) = self.situacao();
        let mudo_icone = if self.mudo { "microphone-sensitivity-muted-symbolic" } else { "audio-input-microphone-symbolic" };
        let mudo = button::custom(icone(mudo_icone, 16))
            .padding(8)
            .class(if self.mudo { botao_cheio(AMBAR, FUNDO) } else { botao_fantasma(INK2) })
            .on_press(Message::Alternar(Ajuste::Mudo));
        let engrenagem = button::custom(icone(if self.ajustes { "go-previous-symbolic" } else { "emblem-system-symbolic" }, 16))
            .padding(8)
            .class(botao_fantasma(if self.ajustes { INK } else { INK2 }))
            .on_press(Message::Ajustes);
        row![
            mascote,
            column![
                text::title4(nome).class(cor(INK)),
                text::caption(situacao).class(cor(tinta)).wrapping(cosmic::iced::widget::text::Wrapping::None),
            ]
            .spacing(2)
            .width(Length::Fill),
            widget::tooltip(
                mudo,
                text::caption(if self.mudo { "Tirar do mudo" } else { "Mudo: não ouve nem fala" }),
                widget::tooltip::Position::Bottom
            ),
            widget::tooltip(
                engrenagem,
                text::caption(if self.ajustes { "Voltar à conversa" } else { "Ajustes" }),
                widget::tooltip::Position::Bottom
            ),
        ]
        .spacing(10)
        .align_y(Alignment::Center)
        .into()
    }

    fn conversa_view(&self) -> Element<'_, Message> {
        if self.conversa.is_empty() {
            let dica = if self.mudo {
                "No mudo, escreva abaixo: a resposta aparece aqui, sem voz."
            } else if self.hey_muse {
                "Diga “Ei Muse” e o seu pedido, ou escreva abaixo."
            } else {
                "Toque no microfone para falar, ou escreva abaixo."
            };
            return container(
                column![
                    text::body(dica).class(cor(INK2)).align_x(Alignment::Center),
                    text::caption("Também dá para mandar a tela ou o que estiver copiado.")
                        .class(cor(INK2))
                        .align_x(Alignment::Center),
                ]
                .spacing(6)
                .align_x(Alignment::Center),
            )
            .center_x(Length::Fill)
            .padding([28, 12])
            .into();
        }

        let falando_agora = self.estado == Estado::Falando;
        let ultimo_muse = self.conversa.iter().rposition(|i| i.quem == "muse");
        let mut lista = column![].spacing(14).padding([4, 12, 4, 2]);
        for (n, item) in self.conversa.iter().enumerate() {
            let hora = if item.hora.is_empty() { String::new() } else { format!(" · {}", item.hora) };
            let bloco: Element<'_, Message> = match item.quem.as_str() {
                "voce" => {
                    let balao = container(text::body(item.texto.as_str()).size(14.0).class(cor(INK)))
                        .padding([8, 12])
                        .class(CaixaClasse::custom(|_| widget::container::Style {
                            background: Some(Background::Color(SUPERFICIE)),
                            border: Border { radius: RAIO_BALAO.into(), ..Default::default() },
                            ..Default::default()
                        }));
                    column![
                        container(text::caption(format!("você{hora}")).size(11.0).class(cor(INK2))).align_right(Length::Fill),
                        row![
                            Space::new().width(Length::FillPortion(1)),
                            container(balao).align_right(Length::FillPortion(5)),
                        ],
                    ]
                    .spacing(3)
                    .into()
                }
                "acao" => row![
                    text::caption("⌁").class(cor(AZUL)),
                    text::caption(cabeca(&item.texto, 80)).size(11.0).class(cor(INK2)),
                    text::caption(hora).size(11.0).class(cor(INK2)),
                ]
                .spacing(6)
                .into(),
                "muse" => {
                    let nome = if self.nome.is_empty() { "muse".to_string() } else { self.nome.to_lowercase() };
                    let agora = falando_agora && Some(n) == ultimo_muse;
                    let marca = if agora { format!("{nome} · falando") } else { format!("{nome}{hora}") };
                    column![
                        text::caption(marca).size(11.0).class(cor(if agora { AZUL } else { AZUL_SUAVE })),
                        text::body(item.texto.as_str()).size(14.0).class(cor(INK)).width(Length::Fill),
                    ]
                    .spacing(3)
                    .into()
                }
                _ => {
                    let tinta = if item.texto.starts_with("Aprova") || item.texto.starts_with("Precisa") { TURQUESA } else { INK2 };
                    row![
                        text::caption("◆").size(10.0).class(cor(tinta)),
                        text::caption(format!("{}{hora}", item.texto)).size(11.0).class(cor(INK2)).width(Length::Fill),
                    ]
                    .spacing(6)
                    .into()
                }
            };
            lista = lista.push(bloco);
        }
        widget::scrollable(lista).anchor_bottom().height(Length::Fixed(ALTURA_CONVERSA)).into()
    }

    fn ajustes_view(&self) -> Element<'_, Message> {
        let item = |a: Ajuste, titulo: &'static str, explica: &'static str| -> Element<'_, Message> {
            row![
                column![text::body(titulo).class(cor(INK)), text::caption(explica).class(cor(INK2))]
                    .spacing(2)
                    .width(Length::Fill),
                widget::toggler(self.ligado(a)).on_toggle(move |_| Message::Alternar(a)),
            ]
            .spacing(12)
            .align_y(Alignment::Center)
            .into()
        };
        let lista = column![
            text::caption_heading("OUVIR").class(cor(INK2)),
            item(Ajuste::HeyMuse, "Ei Muse", "Fica ouvindo até você chamar pelo nome."),
            item(Ajuste::Direta, "Conversa direta", "Ouve e responde sem parar, até você tocar em parar."),
            item(Ajuste::Mudo, "Mudo", "Não ouve nem fala. As respostas ficam só escritas."),
            filete(),
            text::caption_heading("FALAR").class(cor(INK2)),
            item(Ajuste::LerRespostas, "Ler o que eu escrevo aqui", "Fala as respostas das mensagens escritas na ilha."),
            item(
                Ajuste::LerApp,
                "Ler mensagens do app",
                "Lê em voz alta o que o Muse mandar no chat, como avisos e respostas pedidas no celular."
            ),
            item(Ajuste::Bipes, "Bipes", "Um som curto ao começar a ouvir e ao entender."),
            filete(),
            row![
                text::caption("Terminal: ilha-muse falar · parar · tela · mudo").class(cor(INK2)).width(Length::Fill),
                button::custom(text::caption("Limpar conversa"))
                    .padding([5, 10])
                    .class(botao_fantasma(INK2))
                    .on_press(Message::Ponte("limpar")),
            ]
            .align_y(Alignment::Center),
        ]
        .spacing(12)
        .padding([4, 12, 4, 2]);
        widget::scrollable(lista).height(Length::Fixed(ALTURA_CONVERSA)).into()
    }

    fn compositor(&self) -> Element<'_, Message> {
        let digitando = !self.rascunho.trim().is_empty();
        let em_chamada = self.em_chamada();
        // Um botão só: envia quando há texto, para quando está em conversa, senão abre o microfone.
        let (nome, fundo, tinta, dica) = if digitando {
            ("mail-send-symbolic", AZUL_FORTE, INK, "Enviar")
        } else if self.estado == Estado::Ouvindo {
            ("object-select-symbolic", AZUL_FORTE, INK, "Terminei: enviar agora")
        } else if em_chamada {
            ("media-playback-stop-symbolic", INK, FUNDO, "Parar")
        } else if self.mudo {
            ("microphone-sensitivity-muted-symbolic", SUPERFICIE, INK2, "No mudo")
        } else {
            ("audio-input-microphone-symbolic", AZUL_FORTE, INK, "Falar")
        };
        let principal = button::custom(container(icone(nome, 18)).center(Length::Fixed(40.0)))
            .padding(0)
            .width(Length::Fixed(40.0))
            .height(Length::Fixed(40.0))
            .class(botao_cheio(fundo, tinta))
            .on_press(Message::Principal);
        let entrada = widget::text_input(
            if self.mudo { "Escreva para o Muse (mudo)…" } else { "Escreva para o Muse…" },
            &self.rascunho,
        )
        .on_input(Message::Rascunho)
        .on_submit(|_| Message::Enviar)
        .width(Length::Fill);
        row![entrada, widget::tooltip(principal, text::caption(dica), widget::tooltip::Position::Top)]
            .spacing(8)
            .align_y(Alignment::Center)
            .into()
    }

    fn acoes(&self) -> Element<'_, Message> {
        let acao = |ic: &'static str, nome: &'static str, m: Message| {
            button::custom(row![icone(ic, 14), text::caption(nome)].spacing(6).align_y(Alignment::Center))
                .padding([6, 10])
                .class(botao_fantasma(INK2))
                .on_press(m)
        };
        let quarta = if self.estado == Estado::Ouvindo {
            acao("process-stop-symbolic", "Cancelar", Message::Ponte("parar"))
        } else if self.estado == Estado::Falando {
            acao("media-skip-forward-symbolic", "Pular", Message::Ponte("pular"))
        } else {
            acao("media-playlist-repeat-symbolic", "Repetir", Message::Ponte("repetir"))
        };
        row![
            acao("accessories-screenshot-symbolic", "Ver tela", Message::Ponte("tela")),
            acao("edit-paste-symbolic", "Colar", Message::Ponte("colar")),
            acao("edit-copy-symbolic", "Copiar", Message::Ponte("copiar")),
            quarta,
        ]
        .spacing(2)
        .into()
    }

    /// Cartão do pedido de aprovação. A decisão é no app do Muse: a ilha mostra o que
    /// ele quer fazer e leva até lá (o SDK do PC não tem como aprovar ou recusar).
    fn cartao_aprovacao<'a>(&'a self, a: &'a Aprovacao, total: usize) -> Element<'a, Message> {
        let selo = if total > 1 {
            format!("PRECISA DA SUA APROVAÇÃO · 1 DE {total}")
        } else {
            "PRECISA DA SUA APROVAÇÃO".to_string()
        };
        let mut corpo = column![
            row![
                icone("dialog-question-symbolic", 14),
                text::caption(selo).size(11.0).class(cor(TURQUESA)),
                Space::new().width(Length::Fill),
                text::caption(a.app.as_str()).size(11.0).class(cor(INK2)),
            ]
            .spacing(6)
            .align_y(Alignment::Center),
            text::body(a.titulo.as_str()).size(15.0).class(cor(INK)),
        ]
        .spacing(6);
        if !a.explicacao.is_empty() && a.explicacao != a.titulo {
            corpo = corpo.push(text::caption(a.explicacao.as_str()).size(12.0).class(cor(INK2)));
        }
        if !a.detalhes.is_empty() {
            let mut tabela = column![].spacing(3);
            for (rotulo_d, valor) in a.detalhes.iter().take(5) {
                tabela = tabela.push(
                    row![
                        text::caption(rotulo_d.as_str()).size(11.0).class(cor(INK2)).width(Length::FillPortion(2)),
                        text::caption(valor.as_str()).size(11.0).class(cor(INK)).width(Length::FillPortion(5)),
                    ]
                    .spacing(8),
                );
            }
            corpo = corpo.push(tabela);
        }
        let opcoes = if a.opcoes.is_empty() { String::new() } else { format!("Lá: {}", a.opcoes.join(" · ")) };
        corpo = corpo.push(
            row![
                text::caption(opcoes).size(11.0).class(cor(INK2)),
                Space::new().width(Length::Fill),
                button::custom(
                    row![text::body("Decidir no Muse").size(13.0), icone("go-next-symbolic", 14)]
                        .spacing(6)
                        .align_y(Alignment::Center),
                )
                .padding([6, 14])
                .class(botao_cheio(TURQUESA, FUNDO))
                .on_press(Message::Ponte("abrir")),
            ]
            .align_y(Alignment::Center),
        );
        container(corpo)
            .padding([12, 14])
            .width(Length::Fill)
            .class(CaixaClasse::custom(|_| widget::container::Style {
                background: Some(Background::Color(Color::from_rgba(0.24, 0.85, 0.79, 0.07))),
                border: Border { radius: 14.0.into(), width: 1.0, color: com_alfa(TURQUESA, 0.45) },
                ..Default::default()
            }))
            .into()
    }

    fn ilha_aberta(&self) -> Element<'_, Message> {
        let mut corpo = column![self.cabecalho(), self.traco(LARGURA - 32.0, 26.0)].spacing(10);

        if let Some(recado) = self.recado() {
            corpo = corpo.push(
                container(text::caption(recado.to_string()).class(cor(AMBAR)))
                    .padding([7, 12])
                    .width(Length::Fill)
                    .class(CaixaClasse::custom(|_| widget::container::Style {
                        background: Some(Background::Color(Color::from_rgba(1.0, 0.70, 0.25, 0.08))),
                        border: Border { radius: 10.0.into(), width: 1.0, color: Color::from_rgba(1.0, 0.70, 0.25, 0.35) },
                        ..Default::default()
                    })),
            );
        }

        if let Some(primeira) = self.aprovacoes.first() {
            corpo = corpo.push(self.cartao_aprovacao(primeira, self.aprovacoes.len()));
        }

        corpo = corpo
            .push(filete())
            .push(if self.ajustes { self.ajustes_view() } else { self.conversa_view() })
            .push(filete())
            .push(self.compositor())
            .push(self.acoes());

        container(corpo)
            .padding(16)
            .class(CaixaClasse::custom(|_| widget::container::Style {
                background: Some(Background::Color(FUNDO)),
                text_color: Some(INK),
                icon_color: Some(INK2),
                border: Border { radius: RAIO_JANELA.into(), width: 1.0, color: LINHA },
                ..Default::default()
            }))
            .into()
    }
}

impl cosmic::Application for Ilha {
    type Executor = cosmic::SingleThreadExecutor;
    type Flags = ();
    type Message = Message;
    const APP_ID: &'static str = ID;

    fn core(&self) -> &Core {
        &self.core
    }
    fn core_mut(&mut self) -> &mut Core {
        &mut self.core
    }

    fn init(core: Core, _flags: ()) -> (Self, Task<Message>) {
        let agora = Instant::now();
        let mut ilha = Ilha {
            core,
            popup: None,
            avatar: Avatar::carregar(),
            estado: Estado::Offline,
            texto: String::new(),
            texto_desde: agora,
            nivel_lido: None,
            nivel: 0.0,
            inicio: agora,
            fase: 0.0,
            ultimo_quadro: agora,
            modificado: None,
            conversa: Vec::new(),
            rev_conversa: 0,
            nome: String::new(),
            sons: true,
            falar_texto: true,
            ler_app: true,
            mudo: false,
            aprovacoes: Vec::new(),
            ponte: false,
            aviso: String::new(),
            aviso_local: None,
            hey_muse: false,
            direto: false,
            rascunho: String::new(),
            ajustes: false,
        };
        ilha.ler();
        (ilha, Task::none())
    }

    fn on_close_requested(&self, id: Id) -> Option<Message> {
        Some(Message::PopupFechou(id))
    }

    fn subscription(&self) -> Subscription<Message> {
        // Janela aberta: o traço respira mesmo parado, então anima em ritmo cheio.
        let ativo = self.popup.is_some() || !matches!(self.estado, Estado::Parado | Estado::Offline);
        let ms = if ativo { QUADRO_ATIVO } else { QUADRO_PARADO };
        cosmic::iced::time::every(Duration::from_millis(ms)).map(|_| Message::Quadro)
    }

    fn update(&mut self, message: Message) -> Task<Message> {
        match message {
            Message::Surface(a) => return cosmic::task::message(cosmic::Action::Surface(a)),
            Message::PopupFechou(id) => {
                if self.popup == Some(id) {
                    self.popup = None;
                    self.ajustes = false;
                }
            }
            Message::Quadro => {
                self.ler();
                self.nivel += (self.nivel_alvo() - self.nivel) * 0.35;
                let dt = self.ultimo_quadro.elapsed().as_secs_f32().min(0.5);
                self.ultimo_quadro = Instant::now();
                self.fase += dt * avatar::ritmo(self.estado, self.nivel);
                if self.aviso_local.as_ref().is_some_and(|(_, desde)| desde.elapsed() > AVISO_LOCAL) {
                    self.aviso_local = None;
                }
            }
            Message::Principal => {
                if !self.rascunho.trim().is_empty() {
                    return self.update(Message::Enviar);
                }
                if self.estado == Estado::Ouvindo {
                    self.pedir("pronto"); // terminou de falar: manda já, sem esperar a pausa
                } else if self.em_chamada() {
                    self.pedir("parar");
                } else {
                    self.pedir("falar");
                }
            }
            Message::Alternar(a) => {
                let ligado = self.ligado(a);
                if self.pedir(comando_do_ajuste(a, ligado)) {
                    // Mostra já; a ponte confirma no próximo estado publicado.
                    match a {
                        Ajuste::HeyMuse => self.hey_muse = !ligado,
                        Ajuste::Direta => self.direto = !ligado,
                        Ajuste::LerRespostas => self.falar_texto = !ligado,
                        Ajuste::LerApp => self.ler_app = !ligado,
                        Ajuste::Bipes => self.sons = !ligado,
                        Ajuste::Mudo => self.mudo = !ligado,
                    }
                }
            }
            Message::Ajustes => self.ajustes = !self.ajustes,
            Message::Rascunho(t) => self.rascunho = t,
            Message::Enviar => {
                // Quebras de linha viram espaço: o protocolo da ponte é uma linha por comando.
                let texto = self.rascunho.split_whitespace().collect::<Vec<_>>().join(" ");
                if !texto.is_empty() && self.pedir(&format!("msg {texto}")) {
                    self.rascunho.clear();
                    self.ajustes = false;
                }
            }
            Message::Ponte(comando) => {
                if comando == "limpar" {
                    self.ajustes = false;
                }
                self.pedir(comando);
            }
        }
        Task::none()
    }

    fn view(&self) -> Element<'_, Message> {
        self.capsula()
    }

    fn view_window(&self, _id: Id) -> Element<'_, Message> {
        self.ilha_aberta()
    }

    fn style(&self) -> Option<cosmic::iced::theme::Style> {
        Some(cosmic::applet::style())
    }
}

#[cfg(test)]
mod testes {
    use super::*;

    #[test]
    fn legenda_aparece_aos_poucos_e_para_no_fim() {
        assert_eq!(letras_visiveis(100, Duration::ZERO), 0);
        assert_eq!(letras_visiveis(100, Duration::from_secs(1)), 38);
        assert_eq!(letras_visiveis(10, Duration::from_secs(60)), 10);
    }

    #[test]
    fn cauda_mostra_o_fim_do_que_ja_foi_dito() {
        assert_eq!(cauda("olá mundo", 3, 28), "olá");
        assert_eq!(cauda("abcdefghij", 10, 5), "…ghij");
        assert_eq!(cauda("abcdefghij", 10, 5).chars().count(), 5);
        assert_eq!(cauda("", 0, 5), "");
    }

    #[test]
    fn cabeca_mantem_o_comeco_do_comando() {
        assert_eq!(cabeca("df -h", 28), "df -h");
        assert_eq!(cabeca("abcdefghij", 5), "abcd…");
    }

    #[test]
    fn legenda_que_so_cresce_nao_recomeca_a_digitacao() {
        assert!(continua("Oi, tudo", "Oi, tudo bem?"));
        assert!(!continua("Oi, tudo", "Outra fala"));
        assert!(!continua("", "Primeira fala"));
    }

    #[test]
    fn cada_ajuste_alterna_para_o_lado_certo() {
        assert_eq!(comando_do_ajuste(Ajuste::Mudo, false), "mudo on");
        assert_eq!(comando_do_ajuste(Ajuste::Mudo, true), "mudo off");
        assert_eq!(comando_do_ajuste(Ajuste::LerApp, true), "ler_app off");
        assert_eq!(comando_do_ajuste(Ajuste::HeyMuse, false), "hey on");
    }

    #[test]
    fn primeira_letra_maiuscula_sem_quebrar_acento() {
        assert_eq!(primeira_maiuscula("pesquisando"), "Pesquisando");
        assert_eq!(primeira_maiuscula("é isso"), "É isso");
        assert_eq!(primeira_maiuscula(""), "");
    }
}
