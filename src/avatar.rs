// O mascote oficial do Muse (Jollybot), vindo do SDK aberto da Meta:
// esp32/avatar/happy_anim.c em github.com/facebookincubator/muse-gadget-sdk (Apache 2.0).
// tools/gerar_avatar.py converte aquele arquivo em assets/jollybot.bin; aqui só lemos os quadros.
// O SDK traz uma única animação (parado → feliz → parado, com uma piscada no fim),
// então cada estado da ilha usa um trecho dela.

use cosmic::iced::Color;
use cosmic::widget::canvas::{self, Frame, Path};
use cosmic::widget::image::Handle;
use cosmic::iced::{mouse, Point, Rectangle};

use crate::estado::Estado;

static BIN: &[u8] = include_bytes!("../assets/jollybot.bin");

// Recorte do rosto para a cápsula: o corpo inteiro em 20 px vira um borrão.
const ROSTO: (usize, usize, usize) = (9, 5, 38); // x, y, lado

pub struct Avatar {
    pub largura: u32,
    pub altura: u32,
    inteiro: Vec<Handle>,
    rosto: Vec<Handle>,
    inteiro_off: Handle,
    rosto_off: Handle,
}

fn u16_em(b: &[u8], i: usize) -> usize {
    u16::from_le_bytes([b[i], b[i + 1]]) as usize
}

fn cinza(p: &mut [u8]) {
    for px in p.chunks_exact_mut(4) {
        let l = (px[0] as u32 * 30 + px[1] as u32 * 59 + px[2] as u32 * 11) / 100;
        let l = (l * 7 / 10) as u8;
        px[0] = l;
        px[1] = l;
        px[2] = l;
        px[3] = (px[3] as u32 * 7 / 10) as u8;
    }
}

fn recortar(rgba: &[u8], largura: usize) -> Vec<u8> {
    let (x0, y0, lado) = ROSTO;
    let mut saida = Vec::with_capacity(lado * lado * 4);
    for y in y0..y0 + lado {
        let ini = (y * largura + x0) * 4;
        saida.extend_from_slice(&rgba[ini..ini + lado * 4]);
    }
    saida
}

impl Avatar {
    pub fn carregar() -> Self {
        let (w, h, n, cores) = (u16_em(BIN, 0), u16_em(BIN, 2), u16_em(BIN, 4), u16_em(BIN, 6));
        let paleta = &BIN[8..8 + cores * 4];
        let quadros = &BIN[8 + cores * 4..];
        let pintar = |q: usize| -> Vec<u8> {
            let mut rgba = Vec::with_capacity(w * h * 4);
            for &i in &quadros[q * w * h..(q + 1) * w * h] {
                rgba.extend_from_slice(&paleta[i as usize * 4..i as usize * 4 + 4]);
            }
            rgba
        };
        let lado = ROSTO.2 as u32;
        let (mut inteiro, mut rosto) = (Vec::with_capacity(n), Vec::with_capacity(n));
        for q in 0..n {
            let rgba = pintar(q);
            rosto.push(Handle::from_rgba(lado, lado, recortar(&rgba, w)));
            inteiro.push(Handle::from_rgba(w as u32, h as u32, rgba));
        }
        let mut apagado = pintar(QUADRO_OFF);
        cinza(&mut apagado);
        Avatar {
            largura: w as u32,
            altura: h as u32,
            rosto_off: Handle::from_rgba(lado, lado, recortar(&apagado, w)),
            inteiro_off: Handle::from_rgba(w as u32, h as u32, apagado),
            inteiro,
            rosto,
        }
    }

    pub fn inteiro(&self, estado: Estado, fase: f32) -> Handle {
        if estado == Estado::Offline {
            return self.inteiro_off.clone();
        }
        self.inteiro[quadro(estado, fase) % self.inteiro.len()].clone()
    }

    pub fn rosto(&self, estado: Estado, fase: f32) -> Handle {
        if estado == Estado::Offline {
            return self.rosto_off.clone();
        }
        self.rosto[quadro(estado, fase) % self.rosto.len()].clone()
    }
}

const QUADRO_OFF: usize = 56;

// Trechos da animação (0 a 74): 0–12 parado, 13–50 feliz de braços erguidos e boca aberta,
// 51–74 parado de novo, piscando por volta de 66–71.
const PARADO: (usize, usize) = (52, 87); // 52..74 e depois 0..12 (módulo 75)
const FELIZ: (usize, usize) = (14, 48);
const PISCA: [usize; 10] = [66, 67, 68, 69, 70, 71, 70, 69, 68, 67];
const ACENO: [usize; 6] = [12, 13, 14, 15, 14, 13];

/// Quadros por segundo de cada estado; falando acelera com o volume da voz.
pub fn ritmo(estado: Estado, nivel: f32) -> f32 {
    match estado {
        Estado::Parado => 8.0,
        Estado::Ouvindo => 12.0,
        Estado::Pensando => 7.0,
        Estado::Falando => 25.0 * (0.35 + nivel.clamp(0.0, 1.0)),
        Estado::Agindo => 11.0,
        Estado::Offline => 0.0,
    }
}

/// Qual quadro mostrar: `fase` é a contagem de quadros desde que o estado começou.
pub fn quadro(estado: Estado, fase: f32) -> usize {
    let i = fase.max(0.0) as usize;
    match estado {
        Estado::Parado | Estado::Ouvindo => (PARADO.0 + i % (PARADO.1 - PARADO.0 + 1)) % 75,
        Estado::Pensando => PISCA[i % PISCA.len()],
        Estado::Falando => {
            // Vai e volta dentro do trecho feliz, sem o salto do fim para o começo.
            let n = FELIZ.1 - FELIZ.0;
            let p = i % (2 * n);
            FELIZ.0 + if p <= n { p } else { 2 * n - p }
        }
        Estado::Agindo => ACENO[i % ACENO.len()],
        Estado::Offline => QUADRO_OFF,
    }
}

/// A voz como um traço de caneta, no espírito do "M" do logo do Muse: uma linha contínua
/// que ondula com o volume e afina nas pontas. Parado, quase reta, respirando devagar.
pub struct Ondas {
    pub t: f32,
    pub nivel: f32,
    pub cor: Color,
}

/// Altura do traço (−1 a 1) em `x` de 0 a 1, para o volume `nivel` e o tempo `t`.
pub fn traco(x: f32, t: f32, nivel: f32) -> f32 {
    let nivel = nivel.clamp(0.0, 1.0);
    // Envelope de pena: zero nas pontas, cheio no meio.
    let pena = (std::f32::consts::PI * x).sin().max(0.0).powf(1.4);
    let onda = 0.62 * (x * 11.0 - t * 6.5).sin() + 0.38 * (x * 23.0 + t * 4.1).sin();
    let amplitude = 0.10 + 0.90 * nivel;
    (pena * onda * amplitude).clamp(-1.0, 1.0)
}

impl<M> canvas::Program<M, cosmic::Theme, cosmic::Renderer> for Ondas {
    type State = ();

    fn draw(
        &self,
        _state: &(),
        renderer: &cosmic::Renderer,
        _theme: &cosmic::Theme,
        bounds: Rectangle,
        _cursor: mouse::Cursor,
    ) -> Vec<canvas::Geometry<cosmic::Renderer>> {
        let mut f = Frame::new(renderer, bounds.size());
        let espessura = if bounds.height > 20.0 { 2.4 } else { 1.8 };
        let meio = bounds.height / 2.0;
        let alto = (meio - espessura).max(1.0);
        let pontos = ((bounds.width / 2.0) as usize).clamp(16, 160);
        let caminho = Path::new(|b| {
            for i in 0..=pontos {
                let x = i as f32 / pontos as f32;
                let p = Point::new(x * bounds.width, meio - traco(x, self.t, self.nivel) * alto);
                if i == 0 {
                    b.move_to(p);
                } else {
                    b.line_to(p);
                }
            }
        });
        f.stroke(
            &caminho,
            canvas::Stroke::default()
                .with_width(espessura)
                .with_color(self.cor)
                .with_line_cap(canvas::LineCap::Round)
                .with_line_join(canvas::LineJoin::Round),
        );
        vec![f.into_geometry()]
    }
}

#[cfg(test)]
mod testes {
    use super::*;

    #[test]
    fn binario_do_mascote_tem_o_tamanho_que_o_cabecalho_diz() {
        let (w, h, n, cores) = (u16_em(BIN, 0), u16_em(BIN, 2), u16_em(BIN, 4), u16_em(BIN, 6));
        assert_eq!((w, h, n), (56, 59, 75));
        assert_eq!(BIN.len(), 8 + cores * 4 + w * h * n);
        assert!(BIN[8 + cores * 4..].iter().all(|&i| (i as usize) < cores));
        assert_eq!(BIN[8 + 3], 0, "o fundo (índice 0) é transparente");
    }

    #[test]
    fn todo_estado_fica_dentro_da_animacao() {
        for e in [Estado::Parado, Estado::Ouvindo, Estado::Pensando, Estado::Falando, Estado::Agindo, Estado::Offline] {
            for i in 0..400 {
                assert!(quadro(e, i as f32) < 75, "{e:?} fase {i}");
            }
        }
    }

    #[test]
    fn parado_passa_pelo_fim_e_volta_ao_comeco() {
        assert_eq!(quadro(Estado::Parado, 0.0), 52);
        assert_eq!(quadro(Estado::Parado, 22.0), 74);
        assert_eq!(quadro(Estado::Parado, 23.0), 0);
        assert_eq!(quadro(Estado::Parado, 35.0), 12);
        assert_eq!(quadro(Estado::Parado, 36.0), 52);
    }

    #[test]
    fn falando_vai_e_volta_so_no_trecho_feliz() {
        assert_eq!(quadro(Estado::Falando, 0.0), 14);
        assert_eq!(quadro(Estado::Falando, 34.0), 48);
        assert_eq!(quadro(Estado::Falando, 35.0), 47);
        assert_eq!(quadro(Estado::Falando, 68.0), 14);
        for i in 0..200 {
            let q = quadro(Estado::Falando, i as f32);
            assert!((14..=48).contains(&q));
        }
    }

    #[test]
    fn recorte_do_rosto_cabe_no_quadro() {
        let (x, y, lado) = ROSTO;
        assert!(x + lado <= 56 && y + lado <= 59);
    }

    #[test]
    fn traco_afina_nas_pontas_e_cresce_com_a_voz() {
        assert!(traco(0.0, 1.3, 1.0).abs() < 1e-3);
        assert!(traco(1.0, 1.3, 1.0).abs() < 1e-3);
        let pico = |n: f32| (0..100).map(|i| traco(i as f32 / 100.0, 0.7, n).abs()).fold(0.0, f32::max);
        assert!(pico(1.0) > 3.0 * pico(0.0));
        assert!(pico(1.0) <= 1.0);
    }

    #[test]
    fn voz_mais_alta_anima_mais_rapido() {
        assert!(ritmo(Estado::Falando, 1.0) > ritmo(Estado::Falando, 0.1));
        assert_eq!(ritmo(Estado::Offline, 1.0), 0.0);
    }
}
