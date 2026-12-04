// Peças pequenas usadas em várias telas.

import { useEffect, type ReactNode } from "react";

/** Janela que sobe de baixo. Fecha no ✕, no Esc e tocando fora. */
export function Folha({ titulo, aoFechar, children }: { titulo: string; aoFechar: () => void; children: ReactNode }) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && aoFechar();
    window.addEventListener("keydown", esc);
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", esc);
      document.body.style.overflow = "";
    };
  }, [aoFechar]);
  return (
    <div className="fundo-folha" onClick={aoFechar}>
      <div className="folha" role="dialog" aria-modal="true" aria-label={titulo} onClick={(e) => e.stopPropagation()}>
        <div className="alca" />
        <div className="cab">
          <h2>{titulo}</h2>
          <button className="fechar" onClick={aoFechar} aria-label="Fechar">✕</button>
        </div>
        {children}
      </div>
    </div>
  );
}

/** Campo de dinheiro grande: "R$ 0,00", teclado numérico no celular. */
export function CampoValor({ valor, mudar, rotulo = "Valor", autoFocus = false }:
  { valor: string; mudar: (v: string) => void; rotulo?: string; autoFocus?: boolean }) {
  return (
    <label className="campo">
      <span className="nome">{rotulo}</span>
      <div className="valor-grande">
        <span>R$</span>
        <input inputMode="decimal" placeholder="0,00" value={valor} autoFocus={autoFocus}
          onChange={(e) => mudar(e.target.value.replace(/[^\d.,]/g, ""))} aria-label={rotulo} />
      </div>
    </label>
  );
}

/** Campo de dinheiro compacto, pra listas (começo, ajustes). */
export function ValorPequeno({ valor, mudar, rotulo, placeholder = "0,00" }:
  { valor: string; mudar: (v: string) => void; rotulo: string; placeholder?: string }) {
  return (
    <label className="campo">
      <span className="nome">{rotulo}</span>
      <input className="entrada-texto" inputMode="decimal" placeholder={`R$ ${placeholder}`} value={valor}
        onChange={(e) => mudar(e.target.value.replace(/[^\d.,-]/g, ""))} />
    </label>
  );
}

export function Texto({ valor, mudar, rotulo, placeholder, ajuda, autoFocus }:
  { valor: string; mudar: (v: string) => void; rotulo: string; placeholder?: string; ajuda?: string; autoFocus?: boolean }) {
  return (
    <label className="campo">
      <span className="nome">{rotulo}</span>
      {ajuda && <span className="ajuda">{ajuda}</span>}
      <input className="entrada-texto" value={valor} placeholder={placeholder} autoFocus={autoFocus}
        onChange={(e) => mudar(e.target.value)} />
    </label>
  );
}

/** Dia do mês (1 a 31). */
export function Dia({ valor, mudar, rotulo }: { valor: string; mudar: (v: string) => void; rotulo: string }) {
  return (
    <label className="campo">
      <span className="nome">{rotulo}</span>
      <input className="entrada-texto" inputMode="numeric" placeholder="dia" value={valor}
        onChange={(e) => mudar(e.target.value.replace(/\D/g, "").slice(0, 2))} />
    </label>
  );
}

export function Chip({ sim, onClick, children, pontilhado }:
  { sim?: boolean; onClick: () => void; children: ReactNode; pontilhado?: boolean }) {
  return (
    <button type="button" className={`chip${sim ? " sim" : ""}${pontilhado ? " pontilhado" : ""}`} onClick={onClick} aria-pressed={!!sim}>
      {children}
    </button>
  );
}

export function Erro({ erro }: { erro: unknown }) {
  if (!erro) return null;
  const msg = erro instanceof Error ? erro.message : String(erro);
  return <div className="erro" role="alert">{msg}</div>;
}

export function Carregando() {
  return <div className="carregando">Carregando…</div>;
}
