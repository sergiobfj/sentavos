// Ajustes: contas (e corrigir saldo), cartões, contas do mês e categorias.

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type ContaComSaldo } from "../api";
import { deCentavos, diaMes, hojeIso, lerCentavos, paraCampo, reais } from "../dinheiro";
import { Chip, Dia, Erro, Folha, Texto, ValorPequeno } from "../partes/comum";

type Aberto =
  | { tipo: "saldo"; conta: ContaComSaldo }
  | { tipo: "conta" } | { tipo: "cartao" } | { tipo: "fixa" } | { tipo: "categoria" } | null;

export function Ajustes({ contas, somenteLeitura, aoSair }: { contas: ContaComSaldo[]; somenteLeitura: boolean; aoSair: () => void }) {
  const qc = useQueryClient();
  const [aberto, setAberto] = useState<Aberto>(null);
  // Remover pede um segundo toque: o primeiro só pergunta.
  const [certeza, setCerteza] = useState<string | null>(null);
  const cartoes = useQuery({ queryKey: ["cartoes"], queryFn: api.cartoes });
  const fixas = useQuery({ queryKey: ["fixas"], queryFn: api.contasFixas });
  const categorias = useQuery({ queryKey: ["categorias"], queryFn: api.categorias });
  const fechar = () => setAberto(null);
  const tudoDeNovo = () => qc.invalidateQueries();

  const arquivar = useMutation({ mutationFn: api.arquivarCartao, onSuccess: tudoDeNovo });
  const removerFixa = useMutation({ mutationFn: api.removerContaFixa, onSuccess: tudoDeNovo });
  const ro = somenteLeitura;

  return (
    <>
      <header className="topo"><h1>Ajustes</h1></header>

      <section className="bloco">
        <h2>Suas contas</h2>
        {contas.length === 0 && <p className="vazio">Nenhuma conta.</p>}
        {contas.map((c) => (
          <div className="linha" key={c.id}>
            <span className="icone" aria-hidden>🏦</span>
            <span className="meio"><div className="titulo">{c.nome}</div><div className="info">{reais(c.saldo)}</div></span>
            {!ro && <button className="mini neutro" onClick={() => setAberto({ tipo: "saldo", conta: c })}>Corrigir saldo</button>}
          </div>
        ))}
        {!ro && <div className="linha"><button className="link" onClick={() => setAberto({ tipo: "conta" })}>+ Adicionar conta</button></div>}
      </section>

      <section className="bloco">
        <h2>Cartões de crédito</h2>
        {(cartoes.data ?? []).filter((c) => !c.archived).length === 0 && <p className="vazio">Nenhum cartão.</p>}
        {(cartoes.data ?? []).filter((c) => !c.archived).map((c) => (
          <div className="linha" key={c.id}>
            <span className="icone" aria-hidden>💳</span>
            <span className="meio"><div className="titulo">{c.name}</div><div className="info">fecha dia {c.closing_day} · vence dia {c.due_day}</div></span>
            {!ro && <Remover id={`k${c.id}`} certeza={certeza} setCerteza={setCerteza} ocupado={arquivar.isPending}
              aoConfirmar={() => arquivar.mutate(c.id)} />}
          </div>
        ))}
        <Erro erro={arquivar.error} />
        {!ro && <div className="linha"><button className="link" onClick={() => setAberto({ tipo: "cartao" })}>+ Adicionar cartão</button></div>}
      </section>

      <section className="bloco">
        <h2>Contas do mês</h2>
        {(fixas.data ?? []).filter((f) => f.status === "ativo").length === 0 && <p className="vazio">Nada que se repete todo mês.</p>}
        {(fixas.data ?? []).filter((f) => f.status === "ativo").map((f) => (
          <div className="linha" key={f.id}>
            <span className="icone" aria-hidden>{f.icon || "📅"}</span>
            <span className="meio">
              <div className="titulo">{f.description}</div>
              <div className="info">
                {f.direction === "entrada" ? "recebo" : "pago"} {reais(f.amount)}
                {f.next ? ` · próxima ${diaMes(f.next.due_date)}` : ""}
              </div>
            </span>
            {!ro && <Remover id={`f${f.id}`} certeza={certeza} setCerteza={setCerteza} ocupado={removerFixa.isPending}
              aoConfirmar={() => removerFixa.mutate(f.id)} />}
          </div>
        ))}
        <Erro erro={removerFixa.error} />
        {!ro && <div className="linha"><button className="link" onClick={() => setAberto({ tipo: "fixa" })}>+ Adicionar conta do mês</button></div>}
      </section>

      <section className="bloco">
        <h2>Categorias</h2>
        <div className="chips" style={{ padding: "6px 0 12px" }}>
          {(categorias.data ?? []).filter((c) => !c.archived && c.type !== "investment").map((c) => (
            <span key={c.id} className="chip" style={{ cursor: "default" }}>{c.icon} {c.name}</span>
          ))}
          {!ro && <Chip pontilhado onClick={() => setAberto({ tipo: "categoria" })}>+ Nova</Chip>}
        </div>
      </section>

      <button className="botao claro cheio" onClick={aoSair} style={{ marginTop: 6 }}>Sair</button>

      {aberto?.tipo === "saldo" && <CorrigirSaldo conta={aberto.conta} aoFechar={fechar} />}
      {aberto?.tipo === "conta" && <NovaConta aoFechar={fechar} />}
      {aberto?.tipo === "cartao" && <NovoCartao aoFechar={fechar} />}
      {aberto?.tipo === "fixa" && <NovaFixa aoFechar={fechar} />}
      {aberto?.tipo === "categoria" && <NovaCategoria aoFechar={fechar} />}
    </>
  );
}

function Remover({ id, certeza, setCerteza, ocupado, aoConfirmar }:
  { id: string; certeza: string | null; setCerteza: (v: string | null) => void; ocupado: boolean; aoConfirmar: () => void }) {
  if (certeza !== id) return <button className="mini neutro" onClick={() => setCerteza(id)}>Remover</button>;
  return (
    <button className="mini perigo" disabled={ocupado} onClick={() => { setCerteza(null); aoConfirmar(); }}>
      Remover mesmo?
    </button>
  );
}

function useGravar(fn: () => Promise<unknown>, aoFechar: () => void) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSuccess: () => { qc.invalidateQueries(); aoFechar(); } });
}

function CorrigirSaldo({ conta, aoFechar }: { conta: ContaComSaldo; aoFechar: () => void }) {
  const [valor, setValor] = useState(conta.saldo !== null ? paraCampo(conta.saldo) : "");
  const g = useGravar(async () => {
    const c = lerCentavos(valor);
    if (c === null) throw new Error("Digite o saldo que aparece no banco.");
    await api.informarSaldo(conta.id, deCentavos(c));
  }, aoFechar);
  return (
    <Folha titulo={`Saldo de ${conta.nome}`} aoFechar={aoFechar}>
      <p className="pequeno" style={{ marginBottom: 14 }}>Abra o app do banco e coloque o saldo de agora. Daqui pra frente o app soma o que você anotar.</p>
      <ValorPequeno rotulo="Saldo agora" valor={valor} mudar={setValor} />
      <Erro erro={g.error} />
      <button className="botao cheio verde" disabled={g.isPending} onClick={() => g.mutate()}>Salvar saldo</button>
    </Folha>
  );
}

function NovaConta({ aoFechar }: { aoFechar: () => void }) {
  const [nome, setNome] = useState("");
  const [saldo, setSaldo] = useState("");
  const g = useGravar(async () => {
    if (!nome.trim()) throw new Error("Dê um nome para a conta.");
    const c = lerCentavos(saldo || "0");
    if (c === null) throw new Error("O saldo não é um valor.");
    const conta = await api.criarConta(nome.trim());
    await api.informarSaldo(conta.id, deCentavos(c));
  }, aoFechar);
  return (
    <Folha titulo="Nova conta" aoFechar={aoFechar}>
      <Texto rotulo="Nome" valor={nome} mudar={setNome} placeholder="ex.: Itaú" autoFocus />
      <ValorPequeno rotulo="Quanto tem hoje?" valor={saldo} mudar={setSaldo} />
      <Erro erro={g.error} />
      <button className="botao cheio verde" disabled={g.isPending} onClick={() => g.mutate()}>Adicionar</button>
    </Folha>
  );
}

function NovoCartao({ aoFechar }: { aoFechar: () => void }) {
  const [nome, setNome] = useState("");
  const [fecha, setFecha] = useState("");
  const [vence, setVence] = useState("");
  const g = useGravar(async () => {
    if (!nome.trim()) throw new Error("Dê um nome para o cartão.");
    const f = Number(fecha), v = Number(vence);
    if (!(f >= 1 && f <= 31 && v >= 1 && v <= 31)) throw new Error("Os dias vão de 1 a 31.");
    await api.criarCartao(nome.trim(), f, v);
  }, aoFechar);
  return (
    <Folha titulo="Novo cartão" aoFechar={aoFechar}>
      <Texto rotulo="Nome" valor={nome} mudar={setNome} placeholder="ex.: Nubank" autoFocus />
      <div className="dupla">
        <Dia rotulo="Fecha no dia" valor={fecha} mudar={setFecha} />
        <Dia rotulo="Vence no dia" valor={vence} mudar={setVence} />
      </div>
      <Erro erro={g.error} />
      <button className="botao cheio verde" disabled={g.isPending} onClick={() => g.mutate()}>Adicionar</button>
    </Folha>
  );
}

/** O próximo dia `dia` a partir de hoje — a mesma regra do começo (app/rotas_simples.py). */
function proximo(dia: number): string {
  const h = new Date();
  const ultimo = (a: number, m: number) => new Date(a, m + 1, 0).getDate();
  let a = h.getFullYear(), m = h.getMonth();
  let d = Math.min(dia, ultimo(a, m));
  if (d < h.getDate()) {
    m += 1;
    if (m > 11) { m = 0; a += 1; }
    d = Math.min(dia, ultimo(a, m));
  }
  return `${a}-${String(m + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

function NovaFixa({ aoFechar }: { aoFechar: () => void }) {
  const qc = useQueryClient();
  const [tipo, setTipo] = useState<"pagar" | "receber">("pagar");
  const [descricao, setDescricao] = useState("");
  const [valor, setValor] = useState("");
  const [dia, setDia] = useState("");
  const g = useGravar(async () => {
    if (!descricao.trim()) throw new Error("Diga o que é.");
    const c = lerCentavos(valor);
    if (!c || c <= 0) throw new Error("Coloque o valor.");
    const d = Number(dia);
    if (!(d >= 1 && d <= 31)) throw new Error("Coloque o dia (1 a 31).");
    let cats = await qc.fetchQuery({ queryKey: ["categorias"], queryFn: api.categorias });
    const alvo = tipo === "pagar" ? "Contas da casa" : "Salário";
    if (!cats.some((x) => x.name === alvo && !x.archived)) {
      await api.categoriasPadrao();
      cats = await api.categorias();
    }
    const cat = cats.find((x) => x.name === alvo && !x.archived)
      ?? cats.find((x) => !x.archived && x.type === (tipo === "pagar" ? "expense" : "income"));
    if (!cat) throw new Error("Crie uma categoria primeiro.");
    await api.criarContaFixa({ descricao: descricao.trim(), valor: deCentavos(c), categoria: cat.id, primeiro: proximo(d) });
  }, aoFechar);
  return (
    <Folha titulo="Conta do mês" aoFechar={aoFechar}>
      <div className="alternar">
        <button className={tipo === "pagar" ? "sim" : ""} onClick={() => setTipo("pagar")}>Eu pago</button>
        <button className={tipo === "receber" ? "sim" : ""} onClick={() => setTipo("receber")}>Eu recebo</button>
      </div>
      <Texto rotulo="O que é" valor={descricao} mudar={setDescricao} placeholder={tipo === "pagar" ? "ex.: Aluguel" : "ex.: Salário"} autoFocus />
      <div className="trio">
        <ValorPequeno rotulo="Valor" valor={valor} mudar={setValor} />
        <Dia rotulo="Todo dia" valor={dia} mudar={setDia} />
      </div>
      <p className="pequeno" style={{ marginBottom: 14 }}>Começa no próximo dia {dia || "…"} a partir de hoje ({hojeIso().split("-").reverse().join("/")}).</p>
      <Erro erro={g.error} />
      <button className="botao cheio verde" disabled={g.isPending} onClick={() => g.mutate()}>Adicionar</button>
    </Folha>
  );
}

function NovaCategoria({ aoFechar }: { aoFechar: () => void }) {
  const [nome, setNome] = useState("");
  const [tipo, setTipo] = useState<"expense" | "income">("expense");
  const [icone, setIcone] = useState("🏷️");
  const g = useGravar(async () => {
    if (!nome.trim()) throw new Error("Dê um nome.");
    await api.criarCategoria(nome.trim(), tipo, icone);
  }, aoFechar);
  return (
    <Folha titulo="Nova categoria" aoFechar={aoFechar}>
      <div className="alternar">
        <button className={tipo === "expense" ? "sim" : ""} onClick={() => setTipo("expense")}>De gasto</button>
        <button className={tipo === "income" ? "sim" : ""} onClick={() => setTipo("income")}>De entrada</button>
      </div>
      <Texto rotulo="Nome" valor={nome} mudar={setNome} placeholder="ex.: Pet" autoFocus />
      <div className="campo">
        <span className="nome">Ícone</span>
        <div className="chips">
          {["🏷️", "🐶", "👶", "🎓", "✈️", "🎁", "⛽", "📱", "💼", "🏥", "🧾", "☕"].map((i) => (
            <Chip key={i} sim={icone === i} onClick={() => setIcone(i)}>{i}</Chip>
          ))}
        </div>
      </div>
      <Erro erro={g.error} />
      <button className="botao cheio verde" disabled={g.isPending} onClick={() => g.mutate()}>Criar</button>
    </Folha>
  );
}
