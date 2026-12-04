// "Anotar": o único formulário do dia a dia. Gastei ou recebi, quanto, com o quê,
// de onde saiu. Se saiu do cartão, vai pra fatura (e pode ser parcelado).

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type ContaComSaldo } from "../api";
import { deCentavos, hojeIso, lerCentavos } from "../dinheiro";
import { CampoValor, Chip, Erro, Folha } from "./comum";

type Origem = { tipo: "conta" | "cartao"; id: number } | null;

export function Anotar({ contas, aoFechar, inicial = "gasto" }:
  { contas: ContaComSaldo[]; aoFechar: () => void; inicial?: "gasto" | "entrada" }) {
  const qc = useQueryClient();
  const categorias = useQuery({ queryKey: ["categorias"], queryFn: api.categorias });
  const cartoes = useQuery({ queryKey: ["cartoes"], queryFn: api.cartoes });

  const [tipo, setTipo] = useState<"gasto" | "entrada">(inicial);
  const [valor, setValor] = useState("");
  const [descricao, setDescricao] = useState("");
  const [categoria, setCategoria] = useState<number | null>(null);
  const [origem, setOrigem] = useState<Origem>(contas[0] ? { tipo: "conta", id: contas[0].id } : null);
  const [parcelas, setParcelas] = useState(1);
  const [quando, setQuando] = useState<"hoje" | "ontem" | "outro">("hoje");
  const [outroDia, setOutroDia] = useState(hojeIso());
  const [novaCat, setNovaCat] = useState<string | null>(null);

  const doTipo = (categorias.data ?? []).filter((c) => !c.archived && c.type === (tipo === "gasto" ? "expense" : "income"));
  const ativos = (cartoes.data ?? []).filter((c) => !c.archived);
  const data = quando === "hoje" ? hojeIso() : quando === "ontem" ? hojeIso(-1) : outroDia;

  const trocarTipo = (t: "gasto" | "entrada") => {
    setTipo(t);
    setCategoria(null);
    if (t === "entrada" && origem?.tipo === "cartao") setOrigem(contas[0] ? { tipo: "conta", id: contas[0].id } : null);
  };

  const criarCat = useMutation({
    mutationFn: (nome: string) => api.criarCategoria(nome, tipo === "gasto" ? "expense" : "income", "🏷️"),
    onSuccess: (c) => {
      qc.invalidateQueries({ queryKey: ["categorias"] });
      setCategoria(c.id);
      setNovaCat(null);
    },
  });
  const padrao = useMutation({
    mutationFn: api.categoriasPadrao,
    onSuccess: () => qc.invalidateQueries({ queryKey: ["categorias"] }),
  });

  const salvar = useMutation({
    mutationFn: async () => {
      const centavos = lerCentavos(valor);
      if (!centavos || centavos <= 0) throw new Error("Digite quanto foi.");
      if (!categoria) throw new Error(tipo === "gasto" ? "Escolha com o que gastou." : "Escolha o que é essa entrada.");
      if (!origem) throw new Error(tipo === "gasto" ? "Escolha de onde saiu o dinheiro." : "Escolha onde o dinheiro caiu.");
      if (data > hojeIso()) throw new Error("A data não pode ser no futuro.");
      const nomeCat = doTipo.find((c) => c.id === categoria)?.name ?? "";
      const d = { data, descricao: descricao.trim() || nomeCat, valor: deCentavos(centavos), categoria };
      if (origem.tipo === "cartao") await api.comprarNoCartao({ ...d, cartao: origem.id, parcelas });
      else await api.gastarOuReceber({ ...d, conta: origem.id });
    },
    onSuccess: () => {
      qc.invalidateQueries();
      aoFechar();
    },
  });

  return (
    <Folha titulo="Anotar" aoFechar={aoFechar}>
      <div className="alternar" role="tablist">
        <button className={tipo === "gasto" ? "sim" : ""} onClick={() => trocarTipo("gasto")}>Gastei</button>
        <button className={tipo === "entrada" ? "sim" : ""} onClick={() => trocarTipo("entrada")}>Recebi</button>
      </div>

      <CampoValor valor={valor} mudar={setValor} rotulo={tipo === "gasto" ? "Quanto gastou?" : "Quanto recebeu?"} autoFocus />

      <div className="campo">
        <span className="nome">{tipo === "gasto" ? "Com o quê?" : "O que é?"}</span>
        {doTipo.length === 0 && !categorias.isLoading ? (
          <button className="mini" onClick={() => padrao.mutate()} disabled={padrao.isPending}>Criar categorias básicas</button>
        ) : (
          <div className="chips">
            {doTipo.map((c) => (
              <Chip key={c.id} sim={categoria === c.id} onClick={() => setCategoria(c.id)}>
                <span aria-hidden>{c.icon}</span> {c.name}
              </Chip>
            ))}
            {novaCat === null ? (
              <Chip pontilhado onClick={() => setNovaCat("")}>+ Nova</Chip>
            ) : (
              <span className="chips">
                <input className="entrada-texto" style={{ width: 160, minHeight: 42 }} autoFocus placeholder="Nome"
                  value={novaCat} onChange={(e) => setNovaCat(e.target.value)} />
                <button className="mini" disabled={!novaCat.trim() || criarCat.isPending}
                  onClick={() => criarCat.mutate(novaCat.trim())}>Criar</button>
              </span>
            )}
          </div>
        )}
        <Erro erro={criarCat.error || padrao.error} />
      </div>

      <div className="campo">
        <span className="nome">{tipo === "gasto" ? "Pagou com" : "Caiu em"}</span>
        <div className="chips">
          {contas.map((c) => (
            <Chip key={`c${c.id}`} sim={origem?.tipo === "conta" && origem.id === c.id}
              onClick={() => setOrigem({ tipo: "conta", id: c.id })}>🏦 {c.nome}</Chip>
          ))}
          {tipo === "gasto" && ativos.map((c) => (
            <Chip key={`k${c.id}`} sim={origem?.tipo === "cartao" && origem.id === c.id}
              onClick={() => setOrigem({ tipo: "cartao", id: c.id })}>💳 {c.name}</Chip>
          ))}
        </div>
        {contas.length === 0 && <p className="pequeno">Cadastre uma conta em Ajustes primeiro.</p>}
      </div>

      {origem?.tipo === "cartao" && (
        <div className="campo">
          <span className="nome">Em quantas vezes?</span>
          <div className="chips">
            {[1, 2, 3, 4, 5, 6, 10, 12].map((n) => (
              <Chip key={n} sim={parcelas === n} onClick={() => setParcelas(n)}>{n === 1 ? "À vista" : `${n}x`}</Chip>
            ))}
          </div>
        </div>
      )}

      <label className="campo">
        <span className="nome">Descrição <span className="pequeno">(se quiser)</span></span>
        <input className="entrada-texto" value={descricao} onChange={(e) => setDescricao(e.target.value)}
          placeholder={tipo === "gasto" ? "ex.: mercado do mês" : "ex.: salário de dezembro"} maxLength={120} />
      </label>

      <div className="campo">
        <span className="nome">Quando?</span>
        <div className="chips">
          <Chip sim={quando === "hoje"} onClick={() => setQuando("hoje")}>Hoje</Chip>
          <Chip sim={quando === "ontem"} onClick={() => setQuando("ontem")}>Ontem</Chip>
          <Chip sim={quando === "outro"} onClick={() => setQuando("outro")}>Outro dia</Chip>
        </div>
        {quando === "outro" && (
          <input type="date" className="entrada-texto" style={{ marginTop: 10 }} value={outroDia} max={hojeIso()}
            onChange={(e) => setOutroDia(e.target.value)} />
        )}
      </div>

      <Erro erro={salvar.error} />
      <button className="botao cheio verde" disabled={salvar.isPending} onClick={() => salvar.mutate()}>
        {salvar.isPending ? "Salvando…" : "Salvar"}
      </button>
    </Folha>
  );
}
