// Ilha do Muse: applet do painel COSMIC com o mascote do Muse.
// Cápsula: o rosto do mascote e o que ele está fazendo (ouvindo, pensando, falando, agindo).
// Clique: abre a ilha com o mascote inteiro, a legenda, a caixa de mensagem e os botões.
// O estado vem de $XDG_RUNTIME_DIR/ilha-muse.json, escrito pela ponte (ponte/muse_ponte.py).
// Arquivo, e não socket, porque o painel roda um processo do applet por monitor e todos
// precisam ver o mesmo estado. Os comandos vão para a ponte por $XDG_RUNTIME_DIR/muse-ponte.sock.

mod avatar;
mod estado;
mod ilha;

fn main() -> cosmic::iced::Result {
    cosmic::applet::run::<ilha::Ilha>(())
}
