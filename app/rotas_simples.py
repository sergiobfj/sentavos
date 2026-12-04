"""O app simples: a tela de Início numa chamada só, e o "começar" em um passo.

Por que existe: o app antigo mostrava o motor inteiro (saldo observado x
calculado, reserva, cenário, conferência, sobra confirmada x estimada) e o dono
não sabia por onde começar. O app novo tem quatro ideias só:

  - **conta**: onde o dinheiro está; tem saldo;
  - **cartão**: a compra vai pra fatura, a fatura sai de uma conta;
  - **lançamento**: "gastei" ou "recebi";
  - **conta fixa**: o que se repete todo mês (aluguel, internet, salário).

Esta rota NÃO tem regra financeira própria. Ela lê o mesmo motor de sempre e
devolve o recorte que a tela usa:

  - saldo de cada conta: `dominio/contas.py` (último saldo informado +
    movimentos depois dele);
  - o que falta pagar/receber no mês: `planejamento.planejar`, só faturas e
    contas fixas confirmadas (cenário, reserva, previsto avulso e estimado
    ficam de fora — o app simples não cria nenhum deles);
  - gasto e recebido do mês: lançamentos realizados do mês, por competência
    (parcela de cartão conta no mês dela; pagamento de fatura não é gasto).

A sobra é a conta que a tela mostra, e só ela: `saldo - a pagar + a receber`.
Todo valor é somado em Decimal e arredondado uma vez (dominio/dinheiro.py).
"""

import datetime as dt

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import field_validator
from sqlmodel import Session, SQLModel

from app import planejamento
from app.auth import exigir_escrita, require_user
from app.database import get_session
from app.dominio import contas as dominio_contas
from app.dominio.auditoria import ator_api, registrar
from app.dominio.dinheiro import arredondar, centavos, dec, em_centavos, soma_ao_centavo
from app.escopo import consulta
from app.models import (
    AccountBalanceSnapshot,
    AccountType,
    Card,
    Category,
    CategoryType,
    CommitmentCreate,
    FinancialAccount,
    Finalidade,
    SnapshotSource,
    Transaction,
    User,
)

router_simples = APIRouter(prefix="/simples", dependencies=[Depends(require_user)])

# O que o app simples mostra como "a pagar" e "a receber". Cenário (simulação),
# reserva e previsto avulso são do app antigo; quem não os criou não os tem.
FONTES = {"cartao", "parcelado", "recorrente"}

# Categorias de quem começa do zero. Poucas e de nome óbvio: a pessoa precisa
# reconhecer onde o gasto cai sem pensar. Dá pra criar mais depois.
CATEGORIAS_PADRAO = [
    ("Mercado", CategoryType.EXPENSE, "🛒", "#2f9e44"),
    ("Casa", CategoryType.EXPENSE, "🏠", "#1971c2"),
    ("Contas da casa", CategoryType.EXPENSE, "💡", "#f08c00"),
    ("Transporte", CategoryType.EXPENSE, "🚗", "#5f3dc4"),
    ("Comer fora", CategoryType.EXPENSE, "🍔", "#e8590c"),
    ("Saúde", CategoryType.EXPENSE, "💊", "#c2255c"),
    ("Lazer", CategoryType.EXPENSE, "🎉", "#0c8599"),
    ("Compras", CategoryType.EXPENSE, "🛍️", "#9c36b5"),
    ("Outros gastos", CategoryType.EXPENSE, "📦", "#868e96"),
    ("Salário", CategoryType.INCOME, "💰", "#2b8a3e"),
    ("Outras entradas", CategoryType.INCOME, "➕", "#37b24d"),
]
# Para onde vai a conta fixa criada no começo, pela direção.
CATEGORIA_FIXA = {"pagar": "Contas da casa", "receber": "Salário"}


# ---------------------------------------------------------------------------
# Início
# ---------------------------------------------------------------------------


def _item(i: planejamento.PlanoItem, hoje: dt.date) -> dict:
    return {
        "chave": i.key,
        "tipo": "fatura" if i.source == "cartao" else "conta_fixa",
        "descricao": i.description,
        "valor": arredondar(i.remaining),
        "vence": i.date,
        "atrasada": i.date < hoje,
        "icone": i.icon,
        "invoice_id": i.invoice_id,
        "commitment_id": i.commitment_id,
        "commitment_no": i.commitment_no,
    }


@router_simples.get("/inicio")
def inicio(
    year: int | None = Query(default=None, ge=1900, le=2999),
    month: int | None = Query(default=None, ge=1, le=12),
    session: Session = Depends(get_session),
    dono: User = Depends(require_user),
):
    if (year is None) != (month is None):
        raise HTTPException(status_code=400, detail="Informe ano e mês juntos.")
    hoje = planejamento.hoje()
    ano, mes = (year, month) if year is not None else (hoje.year, hoje.month)

    # Contas e saldos: a regra de sempre, sem os avisos de qualidade do app antigo.
    resumo = dominio_contas.resumo(session, dono)
    contas = [
        {"id": s.conta.id, "nome": s.conta.name, "saldo": s.saldo,
         "informado_em": dominio_contas.dia_local(s.observado_em) if s.observado_em else None}
        for s in resumo.contas if not s.conta.archived
    ]
    com_saldo = [c for c in contas if c["saldo"] is not None]
    saldo = arredondar(soma_ao_centavo(c["saldo"] for c in com_saldo)) if com_saldo else None

    # O que falta: só o mês corrente tem "falta" (o motor carrega o vencido pra ele).
    a_pagar: list[dict] = []
    a_receber: list[dict] = []
    if (ano, mes) == (hoje.year, hoje.month):
        plano = planejamento.planejar(session, dono, (ano, mes), agora=hoje)
        for i in plano.months[-1].items:
            if (i.source not in FONTES or i.certainty != "confirmado" or centavos(i.remaining) <= 0
                    or i.category_type == CategoryType.INVESTMENT):
                continue
            (a_pagar if i.direction == "saida" else a_receber).append(_item(i, hoje))
    a_pagar.sort(key=lambda x: (x["vence"], x["descricao"]))
    a_receber.sort(key=lambda x: (x["vence"], x["descricao"]))
    total_pagar = soma_ao_centavo(i["valor"] for i in a_pagar)
    total_receber = soma_ao_centavo(i["valor"] for i in a_receber)

    # Gasto e recebido do mês, realizados, por competência.
    inicio_mes = dt.date(ano, mes, 1)
    fim_mes = dt.date(ano + (mes == 12), mes % 12 + 1, 1)
    tipos = {c.id: c.type for c in session.exec(consulta(Category, dono)).all()}
    realizados = session.exec(consulta(Transaction, dono).where(
        Transaction.date >= inicio_mes, Transaction.date < fim_mes, Transaction.amount_paid.is_not(None))).all()
    gasto = soma_ao_centavo(t.amount_paid for t in realizados if tipos.get(t.category_id) == CategoryType.EXPENSE)
    recebido = soma_ao_centavo(t.amount_paid for t in realizados if tipos.get(t.category_id) == CategoryType.INCOME)

    return {
        "ano": ano,
        "mes": mes,
        "hoje": hoje,
        # Sem nenhum saldo informado não há "quanto tenho": o começo pede os saldos,
        # inclusive de contas criadas antes (no app antigo) sem saldo.
        "precisa_comecar": not com_saldo,
        "somente_leitura": bool(dono.read_only),
        "saldo": saldo,
        "contas": contas,
        "a_pagar": a_pagar,
        "a_receber": a_receber,
        "total_a_pagar": arredondar(total_pagar),
        "total_a_receber": arredondar(total_receber),
        "sobra": arredondar(dec(saldo) - total_pagar + total_receber) if saldo is not None else None,
        "gasto_no_mes": arredondar(gasto),
        "recebido_no_mes": arredondar(recebido),
    }


# ---------------------------------------------------------------------------
# Começar
# ---------------------------------------------------------------------------


class ContaInicial(SQLModel):
    nome: str
    saldo: float

    @field_validator("saldo")
    @classmethod
    def ao_centavo(cls, v):
        return em_centavos(v)


class CartaoInicial(SQLModel):
    nome: str
    fecha: int
    vence: int


class FixaInicial(SQLModel):
    descricao: str
    valor: float
    dia: int
    tipo: str  # pagar | receber

    @field_validator("valor")
    @classmethod
    def ao_centavo(cls, v):
        return em_centavos(v)


class Comecar(SQLModel):
    contas: list[ContaInicial]
    cartoes: list[CartaoInicial] = []
    fixas: list[FixaInicial] = []


def garantir_categorias(session: Session, dono: User) -> dict[str, Category]:
    """Cria as categorias padrão que faltam (pelo nome) e devolve as ativas por nome."""
    existentes = {c.name.strip().lower(): c for c in session.exec(consulta(Category, dono)).all()}
    for nome, tipo, icone, cor in CATEGORIAS_PADRAO:
        if nome.lower() not in existentes:
            c = Category(user_id=dono.id, name=nome, type=tipo, icon=icone, color=cor)
            session.add(c)
            existentes[nome.lower()] = c
    session.flush()
    return {c.name: c for c in existentes.values() if not c.archived}


def _primeiro_vencimento(dia: int, hoje: dt.date) -> dt.date:
    """O próximo dia `dia` a partir de hoje (inclusive), achatado no fim do mês curto.

    Não marca nada como atrasado no primeiro dia de uso: se o dia já passou neste
    mês, a pessoa provavelmente já pagou — e se não pagou, ela anota.
    """
    from app.cartao import avancar_meses, dia_do_mes

    este = dia_do_mes(hoje.year, hoje.month, dia)
    if este >= hoje:
        return este
    return dia_do_mes(*avancar_meses(hoje.year, hoje.month, 1), dia)


@router_simples.post("/comecar")
def comecar(dados: Comecar, session: Session = Depends(get_session), dono: User = Depends(require_user)):
    """Contas com saldo, cartões e contas fixas de uma vez, numa transação só.

    Só para quem ainda não informou saldo nenhum: o começo acontece uma vez.
    Conta que já existe sem saldo (criada no app antigo) é reaproveitada pelo
    nome — recebe o saldo, não ganha uma gêmea. Depois, tudo se faz em Ajustes.
    """
    from app.rotas_contas import _nome, _nome_livre
    from app.rotas_planejamento import novo_compromisso

    exigir_escrita(dono)
    if session.exec(consulta(AccountBalanceSnapshot, dono)).first() is not None:
        raise HTTPException(status_code=409, detail="Você já começou. Adicione contas em Ajustes.")
    existentes = {c.name.strip().lower(): c for c in session.exec(consulta(FinancialAccount, dono)).all()
                  if not c.archived}
    if not dados.contas:
        raise HTTPException(status_code=400, detail="Informe pelo menos uma conta.")

    hoje = planejamento.hoje()
    agora = dominio_contas.agora()
    categorias = garantir_categorias(session, dono)

    vistos: set[str] = set()
    for c in dados.contas:
        nome = _nome(c.nome)
        if nome.lower() in vistos:
            raise HTTPException(status_code=400, detail=f"A conta {nome} aparece duas vezes.")
        vistos.add(nome.lower())
        conta = existentes.get(nome.lower())
        if conta is None:
            _nome_livre(session, dono, nome)
            conta = FinancialAccount(user_id=dono.id, name=nome, type=AccountType.CHECKING,
                                     restricted=False, include_in_planning=True)
            session.add(conta)
            session.flush()
        session.add(AccountBalanceSnapshot(user_id=dono.id, account_id=conta.id, observed_at=agora,
                                           balance=arredondar(c.saldo), source=SnapshotSource.MANUAL))

    for k in dados.cartoes:
        nome = k.nome.strip()
        if not nome:
            raise HTTPException(status_code=400, detail="O cartão precisa de um nome.")
        if not (1 <= k.fecha <= 31 and 1 <= k.vence <= 31):
            raise HTTPException(status_code=400, detail="Os dias do cartão vão de 1 a 31.")
        session.add(Card(user_id=dono.id, name=nome, closing_day=k.fecha, due_day=k.vence,
                         finalidade=Finalidade.PESSOAL))

    for f in dados.fixas:
        if f.tipo not in CATEGORIA_FIXA:
            raise HTTPException(status_code=400, detail="Conta fixa é 'pagar' ou 'receber'.")
        if not 1 <= f.dia <= 31:
            raise HTTPException(status_code=400, detail="O dia vai de 1 a 31.")
        if f.valor is None or centavos(f.valor) <= 0:
            raise HTTPException(status_code=400, detail="O valor da conta fixa precisa ser maior que zero.")
        categoria = categorias[CATEGORIA_FIXA[f.tipo]]
        novo_compromisso(session, dono, CommitmentCreate(
            description=f.descricao, category_id=categoria.id, amount=f.valor,
            first_due=_primeiro_vencimento(f.dia, hoje), installments=None, interval_months=1, confirmed=True,
        ))

    registrar(session, acao="simples.comecou", ator=ator_api(dono.email), user_id=dono.id,
              detalhes={"contas": len(dados.contas), "cartoes": len(dados.cartoes), "fixas": len(dados.fixas)})
    session.commit()
    return {"ok": True}


@router_simples.post("/categorias-padrao")
def categorias_padrao(session: Session = Depends(get_session), dono: User = Depends(require_user)):
    """Garante as categorias padrão (sem duplicar pelo nome). Idempotente."""
    exigir_escrita(dono)
    garantir_categorias(session, dono)
    session.commit()
    return {"ok": True}
