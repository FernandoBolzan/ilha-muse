// Estado do Muse e o arquivo que o carrega entre a ponte e os applets.
//
// Formato (uma linha JSON):
//   {"estado":"falando","nivel":0.6,"texto":"Oi, tudo certo?"}
// estado: parado | ouvindo | pensando | falando | agindo | offline
// nivel:  0 a 1, volume da voz (opcional; sem ele o applet anima sozinho)
// texto:  legenda da fala ou o comando em execução (opcional)
// aviso:  recado da ponte para mostrar na ilha, como um erro (opcional)
// hey_muse: se a ponte está ouvindo a palavra de ativação (opcional)
// direto: se a conversa direta (ouve e responde sem parar) está ligada (opcional)
// voce:   a última fala sua que a ponte transcreveu (opcional)
// nome:   o nome que a pessoa deu ao Muse (opcional)
// rev:    versão da conversa em ilha-muse-conversa.json; mudou, a ilha relê (opcional)
// sons, falar_texto: preferências da ponte, para os botões mostrarem o estado (opcional)
// aprovacoes: pedidos do Muse esperando aprovação no app, já resumidos pela ponte (opcional)
//   [{"id":"…","app":"GitHub","titulo":"…","explicacao":"…","detalhes":[["Repositório","x"]],"opcoes":["Allow","Deny"]}]
//
// A conversa vai num arquivo à parte, com os textos inteiros (mensagens longas):
//   {"rev":3,"itens":[{"quem":"voce","texto":"…","hora":"14:02"}, …]}
// quem: voce | muse | acao | nota

use std::path::PathBuf;

use cosmic::iced::Color;
use serde::Deserialize;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Estado {
    Parado,
    Ouvindo,
    Pensando,
    Falando,
    Agindo,
    Offline,
}

// Direção "Traço": grafite, branco quente e um único azul elétrico, como o "M" azul do logo
// do Muse. A Meta não publica os códigos de cor; estes são escolhas próprias, medidas no
// contraste: AZUL sobre FUNDO dá 5,6:1 e INK2 sobre FUNDO dá 7,4:1.
pub const FUNDO: Color = Color::from_rgb(0x11 as f32 / 255.0, 0x11 as f32 / 255.0, 0x12 as f32 / 255.0);
pub const AZUL: Color = Color::from_rgb(0x2E as f32 / 255.0, 0x8B as f32 / 255.0, 1.0);
pub const AZUL_FORTE: Color = Color::from_rgb(0x02 as f32 / 255.0, 0x75 as f32 / 255.0, 0xEF as f32 / 255.0);
pub const AZUL_SUAVE: Color = Color::from_rgb(0x8F as f32 / 255.0, 0xBC as f32 / 255.0, 1.0);
// Turquesa: a cor que o Muse usa para "precisa da sua aprovação".
pub const TURQUESA: Color = Color::from_rgb(0x3D as f32 / 255.0, 0xD9 as f32 / 255.0, 0xC9 as f32 / 255.0);
pub const AMBAR: Color = Color::from_rgb(1.0, 0.70, 0.25);
pub const CINZA: Color = Color::from_rgb(0x6E as f32 / 255.0, 0x6E as f32 / 255.0, 0x78 as f32 / 255.0);
pub const INK: Color = Color::from_rgb(0xFA as f32 / 255.0, 0xFA as f32 / 255.0, 0xFA as f32 / 255.0);
pub const INK2: Color = Color::from_rgb(0xA6 as f32 / 255.0, 0xA6 as f32 / 255.0, 0xB0 as f32 / 255.0);

impl Estado {
    pub fn de(s: &str) -> Option<Self> {
        Some(match s.trim().to_lowercase().as_str() {
            "parado" | "idle" => Self::Parado,
            "ouvindo" | "listening" => Self::Ouvindo,
            "pensando" | "thinking" => Self::Pensando,
            "falando" | "speaking" => Self::Falando,
            "agindo" | "acting" => Self::Agindo,
            "offline" => Self::Offline,
            _ => return None,
        })
    }

    #[cfg(test)]
    pub fn chave(self) -> &'static str {
        match self {
            Self::Parado => "parado",
            Self::Ouvindo => "ouvindo",
            Self::Pensando => "pensando",
            Self::Falando => "falando",
            Self::Agindo => "agindo",
            Self::Offline => "offline",
        }
    }

    /// Cor do rótulo e das barrinhas de áudio de cada estado.
    pub fn destaque(self) -> Color {
        match self {
            Self::Parado => INK2,
            Self::Falando => INK,
            Self::Ouvindo | Self::Agindo => AZUL,
            Self::Pensando => AZUL_SUAVE,
            Self::Offline => CINZA,
        }
    }
}

#[derive(Debug, PartialEq)]
pub struct Leitura {
    pub estado: Estado,
    pub nivel: Option<f32>,
    pub texto: String,
    pub aviso: String,
    pub hey_muse: bool,
    pub direto: bool,
    pub voce: String,
    pub nome: String,
    pub rev: u64,
    pub sons: bool,
    pub falar_texto: bool,
    pub ler_app: bool,
    pub mudo: bool,
    pub aprovacoes: Vec<Aprovacao>,
}

#[derive(Clone, Debug, Default, PartialEq, Deserialize)]
#[serde(default)]
pub struct Aprovacao {
    pub id: String,
    pub app: String,
    pub titulo: String,
    pub explicacao: String,
    pub detalhes: Vec<(String, String)>,
    pub opcoes: Vec<String>,
}

#[derive(Clone, Debug, PartialEq, Deserialize)]
pub struct Item {
    pub quem: String,
    pub texto: String,
    #[serde(default)]
    pub hora: String,
}

#[derive(Deserialize)]
struct Conversa {
    #[serde(default)]
    rev: u64,
    #[serde(default)]
    itens: Vec<Item>,
}

pub fn interpretar_conversa(json: &str) -> Option<(u64, Vec<Item>)> {
    let c: Conversa = serde_json::from_str(json.trim()).ok()?;
    Some((c.rev, c.itens))
}

pub fn caminho_conversa() -> PathBuf {
    pasta().join("ilha-muse-conversa.json")
}

#[derive(Deserialize)]
struct Cru {
    estado: String,
    nivel: Option<f32>,
    texto: Option<String>,
    aviso: Option<String>,
    hey_muse: Option<bool>,
    direto: Option<bool>,
    voce: Option<String>,
    nome: Option<String>,
    rev: Option<u64>,
    sons: Option<bool>,
    falar_texto: Option<bool>,
    ler_app: Option<bool>,
    mudo: Option<bool>,
    #[serde(default)]
    aprovacoes: Vec<Aprovacao>,
}

pub fn interpretar(json: &str) -> Option<Leitura> {
    let cru: Cru = serde_json::from_str(json.trim()).ok()?;
    Some(Leitura {
        estado: Estado::de(&cru.estado)?,
        nivel: cru.nivel.filter(|n| n.is_finite()).map(|n| n.clamp(0.0, 1.0)),
        texto: cru.texto.unwrap_or_default(),
        aviso: cru.aviso.unwrap_or_default(),
        hey_muse: cru.hey_muse.unwrap_or(false),
        direto: cru.direto.unwrap_or(false),
        voce: cru.voce.unwrap_or_default(),
        nome: cru.nome.unwrap_or_default(),
        rev: cru.rev.unwrap_or(0),
        sons: cru.sons.unwrap_or(true),
        falar_texto: cru.falar_texto.unwrap_or(true),
        ler_app: cru.ler_app.unwrap_or(true),
        mudo: cru.mudo.unwrap_or(false),
        aprovacoes: cru.aprovacoes,
    })
}

fn pasta() -> PathBuf {
    std::env::var_os("XDG_RUNTIME_DIR").map(PathBuf::from).unwrap_or_else(std::env::temp_dir)
}

pub fn caminho() -> PathBuf {
    pasta().join("ilha-muse.json")
}

/// Socket da ponte do Muse: o applet manda os comandos (falar, parar, msg…) por ele.
pub fn caminho_ponte() -> PathBuf {
    pasta().join("muse-ponte.sock")
}

/// Manda um comando de uma linha para a ponte. Falha (sem ponte) é resposta normal.
pub fn pedir_a_ponte(comando: &str) -> bool {
    use std::io::Write;
    let Ok(mut s) = std::os::unix::net::UnixStream::connect(caminho_ponte()) else {
        return false;
    };
    let _ = s.set_write_timeout(Some(std::time::Duration::from_millis(300)));
    s.write_all(format!("{comando}\n").as_bytes()).is_ok()
}

#[cfg(test)]
mod testes {
    use super::*;

    #[test]
    fn le_estado_com_nivel_e_texto() {
        let l = interpretar(r#"{"estado":"falando","nivel":0.6,"texto":"oi"}"#).unwrap();
        assert_eq!((l.estado, l.nivel, l.texto.as_str()), (Estado::Falando, Some(0.6), "oi"));
    }

    #[test]
    fn le_pedidos_de_aprovacao() {
        let l = interpretar(r#"{"estado":"parado","aprovacoes":[{"id":"a1","app":"GitHub","titulo":"Criar PR","detalhes":[["Repositório","GreenHub"]],"opcoes":["Allow","Deny"],"campo_novo":1}]}"#).unwrap();
        assert_eq!(l.aprovacoes.len(), 1);
        assert_eq!(l.aprovacoes[0].detalhes[0], ("Repositório".to_string(), "GreenHub".to_string()));
        assert!(interpretar(r#"{"estado":"parado"}"#).unwrap().aprovacoes.is_empty());
    }

    #[test]
    fn nivel_e_texto_sao_opcionais() {
        let l = interpretar(r#"{"estado":"ouvindo"}"#).unwrap();
        assert_eq!((l.estado, l.nivel, l.texto.as_str(), l.aviso.as_str(), l.hey_muse), (Estado::Ouvindo, None, "", "", false));
    }

    #[test]
    fn le_aviso_e_hey_muse() {
        let l = interpretar(r#"{"estado":"parado","aviso":"sem microfone","hey_muse":true}"#).unwrap();
        assert_eq!((l.aviso.as_str(), l.hey_muse), ("sem microfone", true));
    }

    #[test]
    fn le_conversa_direta_e_a_fala_transcrita() {
        let l = interpretar(r#"{"estado":"ouvindo","direto":true,"voce":"que horas são?"}"#).unwrap();
        assert_eq!((l.direto, l.voce.as_str()), (true, "que horas são?"));
        assert!(!interpretar(r#"{"estado":"ouvindo"}"#).unwrap().direto);
    }

    #[test]
    fn le_a_conversa_com_textos_inteiros() {
        let longo = "x".repeat(5000);
        let json = format!(r#"{{"rev":7,"itens":[{{"quem":"voce","texto":"oi","hora":"10:00"}},{{"quem":"muse","texto":"{longo}"}}]}}"#);
        let (rev, itens) = interpretar_conversa(&json).unwrap();
        assert_eq!(rev, 7);
        assert_eq!(itens[1].texto.len(), 5000);
        assert_eq!(itens[1].hora, "");
        assert!(interpretar_conversa("{quebrado").is_none());
    }

    #[test]
    fn le_nome_rev_e_preferencias() {
        let l = interpretar(r#"{"estado":"parado","nome":"Jolly","rev":4,"sons":false}"#).unwrap();
        assert_eq!((l.nome.as_str(), l.rev, l.sons, l.falar_texto), ("Jolly", 4, false, true));
    }

    #[test]
    fn nivel_fora_da_faixa_e_limitado() {
        assert_eq!(interpretar(r#"{"estado":"falando","nivel":7}"#).unwrap().nivel, Some(1.0));
        assert_eq!(interpretar(r#"{"estado":"falando","nivel":-2}"#).unwrap().nivel, Some(0.0));
    }

    #[test]
    fn estado_desconhecido_ou_json_quebrado_e_ignorado() {
        assert!(interpretar(r#"{"estado":"dançando"}"#).is_none());
        assert!(interpretar(r#"{"estado":"fal"#).is_none());
        assert!(interpretar("").is_none());
    }

    #[test]
    fn aceita_nomes_em_ingles_e_toda_chave_volta_ao_mesmo_estado() {
        assert_eq!(Estado::de("Speaking"), Some(Estado::Falando));
        for e in [Estado::Parado, Estado::Ouvindo, Estado::Pensando, Estado::Falando, Estado::Agindo, Estado::Offline] {
            assert_eq!(Estado::de(e.chave()), Some(e));
        }
    }
}
