"""Sobra do mês: um cálculo só, consumido pelo Meu mês e pelo Planejamento.

Três números, nunca misturados em silêncio:

- **confirmada** — saldo de partida + entradas confirmadas − saídas
  confirmadas − reservas. Só entra item de certeza "confirmado" (conta fixa,
  fatura, previsto avulso, plano de investimento).
- **impacto a conferir** — o efeito líquido dos itens estimados (compromisso
  com `confirmed=False`): entrada soma, saída subtrai. Mostrado à parte.
- **estimada** — confirmada + impacto a conferir. É uma estimativa e é o mesmo
  número que o plano chama de `available`.

Os itens da conferência (`ReconciliationItem`) são lista de tarefas, não
dinheiro (ver o docstring do modelo): ficam fora das três e aparecem só como
contagem e valor declarado, "fora do cálculo".

Antes de 03/12/2026 o Meu mês mostrava `available + saídas estimadas` (sem as
saídas estimadas, mas COM as entradas estimadas) e o Planejamento mostrava
`available` (com tudo): os dois diferiam pelo valor dos itens estimados.

Quando a base não é confiável (sem saldo, saldo antigo, fatura sem valor,
obrigação confirmada sem vencimento...), confirmada e estimada são nulas — nas
duas telas, pelos mesmos motivos.
"""

from dataclasses import dataclass, field

from app.cartao import limites_do_mes
from app.dominio.dinheiro import arredondar, centavos, dec, soma_ao_centavo
from app.escopo import consulta
from app.faturas import totais
from app.models import CategoryType, Invoice, InvestmentPlan, InvoicePayment, ReconciliationItem, Transaction
from app.planejamento import ConferenciaFora, LinhaSobra, PlanoItem, PlanoMes, PlanoResposta, SobraDoMes


@dataclass
class Analise:
    """O que o Meu mês ainda usa além da sobra (listas, avisos de saldo)."""

    sobra: SobraDoMes
    devidas: list[PlanoItem] = field(default_factory=list)
    estimadas: list[PlanoItem] = field(default_factory=list)
    revisar: list = field(default_factory=list)
    valor_revisao: float = 0
    conhecidas: list = field(default_factory=list)
    sobreposto: bool = False
    pendente: bool = False
    old_observation: bool = False
    unknown: int = 0
    empty: bool = False


def _valor_revisao(r) -> float:
    p = r.prefill or {}
    if p.get("bill_visibility") == "quote" or p.get("confirmed") is False:
        return 0
    if int(p.get("installments", 0) or 0) > 1 and r.date is None:
        return 0
    return r.amount or 0


def analisar(session, dono, plano: PlanoResposta, mes: PlanoMes, passado: bool = False) -> Analise:
    from app.rotas_conferencia import _ler

    year, month = mes.year, mes.month
    inicio, fim = limites_do_mes(year, month)
    reset_active = bool(dono.operations_start and inicio >= dono.operations_start)

    abertas = [i for i in mes.items if i.direction == "saida" and centavos(i.remaining) > 0
               and i.category_type != CategoryType.INVESTMENT]
    devidas = [i for i in abertas if i.certainty != "estimado"]
    estimadas = [i for i in abertas if i.certainty == "estimado"]
    revisoes = [_ler(session, dono, r, False) for r in session.exec(consulta(ReconciliationItem, dono).where(
        ReconciliationItem.year == year, ReconciliationItem.month == month)).all()]
    revisar = [r for r in revisoes if r.kind == "obrigacao" and
               (r.status in ("pendente", "confirmar") or r.link_missing)]
    valor_revisao = arredondar(soma_ao_centavo(_valor_revisao(r) for r in revisar))

    contas = [c for c in plano.accounts if c.included]
    conhecidas = [c for c in contas if c.as_of is not None]
    base_conhecida = [c for c in conhecidas if not c.stale]
    aviso = plano.balance_warning
    motivos = []
    if not conhecidas:
        motivos.append("Informe o saldo das contas")
    if aviso.contas_sem_saldo or aviso.sem_dia or aviso.sem_contas:
        motivos.append("Saldo incompleto")
    if aviso.desatualizado:
        motivos.append("Atualize os saldos antigos")
    if aviso.quantidade:
        motivos.append("Há movimentos sem conta após o saldo")
    if revisar or mes.pending_items:
        motivos.append("Há contas a conferir")
    planos = list(session.exec(consulta(InvestmentPlan, dono).where(InvestmentPlan.status == "planned",
                  InvestmentPlan.date < fim)).all())
    if any(p.type == "redemption" for p in planos):
        motivos.append("Depende de resgate previsto")
    if any(p.asset_id is None or p.account_id is None or p.category_id is None for p in planos):
        motivos.append("Complete os planos de investimento")
    base_invalida = (not base_conhecida or aviso.sem_dia or aviso.sem_contas
                     or bool(aviso.contas_sem_saldo) or bool(aviso.quantidade))
    sobreposto = (any(c.account_type == "reconciliation" and centavos(c.value) != 0 for c in conhecidas)
                  and any(c.account_type and c.account_type != "reconciliation" and centavos(c.value) != 0
                          for c in conhecidas))
    if sobreposto:
        motivos.append("Confira a distribuição do saldo agregado antes de somar contas individuais")
    pendente = base_invalida or aviso.desatualizado or sobreposto
    if aviso.sem_dia:
        motivos.append("Confira a ordem dos movimentos e a abrangência dos saldos observados")
    month_transactions = session.exec(consulta(Transaction, dono).where(
        Transaction.date >= inicio, Transaction.date < fim)).all()
    month_payments = session.exec(consulta(InvoicePayment, dono).where(
        InvoicePayment.date >= inicio, InvoicePayment.date < fim)).all()
    empty = not month_transactions and not month_payments and not mes.items and not mes.reserves and not revisar
    agregados = totais(session, dono)
    unknown = sum(1 for f in session.exec(consulta(Invoice, dono).where(
        Invoice.year == year, Invoice.month == month)).all() if agregados[f.id][0] is None)
    old_observation = bool(reset_active and any(c.observed_on and c.observed_on < dono.operations_start
                                                for c in conhecidas))
    if unknown:
        motivos.append("Preencha os valores das faturas")
    if reset_active and empty:
        motivos.append("Aguardando informações")
    if any(i.due_unknown for i in devidas):
        motivos.insert(0, "Há obrigações sem vencimento informado")

    sem_numero = (base_invalida or sobreposto or passado or bool(unknown) or old_observation
                  or any(i.due_unknown for i in devidas) or (reset_active and empty))
    # O "a investir" vem pronto do plano (PlanoMes.invest); as linhas são
    # diferenças exatas de valores ao centavo, e nunca −0,00.
    a_investir = dec(mes.invest)
    linhas = [
        LinhaSobra(key="opening", label="Saldo de partida" if mes.is_current else "Começa o mês com",
                   amount=None if base_invalida or sobreposto else mes.confirmed_opening),
        LinhaSobra(key="income", label="A receber",
                   amount=arredondar(dec(mes.confirmed_income) - dec(mes.confirmed_redemptions))),
        LinhaSobra(key="redemptions", label="Resgates previstos", amount=mes.confirmed_redemptions),
        LinhaSobra(key="expense", label="A pagar", amount=arredondar(-dec(mes.confirmed_expense))),
        LinhaSobra(key="invest", label="A investir", amount=arredondar(-a_investir)),
        LinhaSobra(key="reserved", label="Reservas", amount=arredondar(a_investir - dec(mes.confirmed_reserved))),
    ]
    sobra = SobraDoMes(
        year=year, month=month,
        confirmed=None if sem_numero else mes.confirmed_available,
        pending_impact=mes.pending_impact,
        estimated=None if sem_numero else mes.available,
        lines=linhas,
        pending_items=mes.pending_items,
        pending_reserved=mes.pending_reserved,
        review_outside=ConferenciaFora(count=len(revisar), amount=valor_revisao),
        partial=bool(motivos),
        reasons=["Mês encerrado"] if passado else motivos,
    )
    return Analise(
        sobra=sobra, devidas=devidas, estimadas=estimadas, revisar=revisar, valor_revisao=valor_revisao,
        conhecidas=conhecidas, sobreposto=sobreposto, pendente=pendente, old_observation=old_observation,
        unknown=unknown, empty=empty,
    )


def do_mes(session, dono, plano: PlanoResposta, year: int, month: int) -> SobraDoMes | None:
    """A sobra do mês pedido de um plano já calculado (rota do planejamento)."""
    mes = next((m for m in plano.months if (m.year, m.month) == (year, month)), None)
    return analisar(session, dono, plano, mes).sobra if mes is not None else None
