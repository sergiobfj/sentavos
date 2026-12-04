import { useState, type FormEvent } from "react";
import { api } from "../api";
import { guardarSessao } from "../sessao";
import { Erro } from "../partes/comum";

export function Entrar({ aoEntrar, aviso }: { aoEntrar: () => void; aviso?: string }) {
  const [email, setEmail] = useState("");
  const [senha, setSenha] = useState("");
  const [erro, setErro] = useState<unknown>(null);
  const [enviando, setEnviando] = useState(false);

  async function entrar(e: FormEvent) {
    e.preventDefault();
    setErro(null);
    setEnviando(true);
    try {
      const { access_token } = await api.entrar(email.trim(), senha);
      guardarSessao(access_token);
      aoEntrar();
    } catch (err) {
      setErro(err);
    } finally {
      setEnviando(false);
    }
  }

  return (
    <div className="app">
      <form className="entrar" onSubmit={entrar}>
        <img className="logo" src="/icon-192-white-v1.png" alt="" />
        <h1>Sentavos</h1>
        <p>Seu dinheiro, simples: quanto tem, quanto falta pagar e quanto sobra.</p>
        {aviso && <div className="aviso">{aviso}</div>}
        <label className="campo">
          <span className="nome">E-mail</span>
          <input className="entrada-texto" type="email" autoComplete="username" value={email}
            onChange={(e) => setEmail(e.target.value)} required />
        </label>
        <label className="campo">
          <span className="nome">Senha</span>
          <input className="entrada-texto" type="password" autoComplete="current-password" value={senha}
            onChange={(e) => setSenha(e.target.value)} required />
        </label>
        <Erro erro={erro} />
        <button className="botao cheio" disabled={enviando}>{enviando ? "Entrando…" : "Entrar"}</button>
      </form>
    </div>
  );
}
