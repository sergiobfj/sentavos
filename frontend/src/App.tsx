// O app: entrar -> (começar, na primeira vez) -> Início, Extrato, Cartões, Ajustes.

import { useEffect, useState } from "react";
import { BrowserRouter, NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, SESSAO_CAIU } from "./api";
import { apagarSessao, lerSessao } from "./sessao";
import { Carregando, Erro } from "./partes/comum";
import { Anotar } from "./partes/Anotar";
import { Entrar } from "./telas/Entrar";
import { Comecar } from "./telas/Comecar";
import { Inicio } from "./telas/Inicio";
import { Extrato } from "./telas/Extrato";
import { Cartoes } from "./telas/Cartoes";
import { Ajustes } from "./telas/Ajustes";

export function App() {
  const qc = useQueryClient();
  const [sessao, setSessao] = useState(lerSessao);
  const [aviso, setAviso] = useState<string>();

  useEffect(() => {
    const caiu = () => {
      setAviso("Sua sessão terminou. Entre de novo.");
      setSessao(null);
      qc.clear();
    };
    window.addEventListener(SESSAO_CAIU, caiu);
    return () => window.removeEventListener(SESSAO_CAIU, caiu);
  }, [qc]);

  if (!sessao) return <Entrar aviso={aviso} aoEntrar={() => { setAviso(undefined); setSessao(lerSessao()); }} />;

  const sair = () => {
    apagarSessao();
    qc.clear();
    setSessao(null);
  };
  return (
    <BrowserRouter>
      <Dentro nome={sessao.nome} aoSair={sair} />
    </BrowserRouter>
  );
}

function Dentro({ nome, aoSair }: { nome: string; aoSair: () => void }) {
  const inicio = useQuery({ queryKey: ["inicio"], queryFn: () => api.inicio() });
  const [anotando, setAnotando] = useState(false);
  const local = useLocation();

  if (inicio.isLoading) return <div className="app"><Carregando /></div>;
  if (!inicio.data) {
    return (
      <div className="app" style={{ paddingTop: 40 }}>
        <Erro erro={inicio.error ?? "Não consegui carregar."} />
        <button className="botao cheio" onClick={() => inicio.refetch()}>Tentar de novo</button>
      </div>
    );
  }
  const d = inicio.data;
  if (d.precisa_comecar && !d.somente_leitura) return <Comecar nome={nome} existentes={d.contas.map((c) => c.nome)} />;
  const hoje = { ano: d.ano, mes: d.mes };

  return (
    <>
      <main className="app">
        <Routes>
          <Route path="/" element={<Inicio d={d} nome={nome} />} />
          <Route path="/extrato" element={<Extrato hoje={hoje} somenteLeitura={d.somente_leitura} />} />
          <Route path="/cartoes" element={<Cartoes hoje={hoje} contas={d.contas} somenteLeitura={d.somente_leitura} />} />
          <Route path="/ajustes" element={<Ajustes contas={d.contas} somenteLeitura={d.somente_leitura} aoSair={aoSair} />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>

      {!d.somente_leitura && local.pathname !== "/ajustes" && (
        <button className="anotar" onClick={() => setAnotando(true)}><span>+</span> Anotar</button>
      )}
      {anotando && <Anotar contas={d.contas} aoFechar={() => setAnotando(false)} />}

      <nav className="nav" aria-label="Navegação">
        <div>
          <NavLink to="/" end><span className="i" aria-hidden>🏠</span>Início</NavLink>
          <NavLink to="/extrato"><span className="i" aria-hidden>📄</span>Extrato</NavLink>
          <NavLink to="/cartoes"><span className="i" aria-hidden>💳</span>Cartões</NavLink>
          <NavLink to="/ajustes"><span className="i" aria-hidden>⚙️</span>Ajustes</NavLink>
        </div>
      </nav>
    </>
  );
}
