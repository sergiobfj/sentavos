"""A fatura montada a partir do banco: totais, status e o resumo de caixa do mês.

`app/cartao.py` responde "que fatura cobra esta compra" com aritmética de datas.
Aqui é o outro lado: dado o que está gravado, quanto cada fatura soma, quanto já
foi pago e quanto de dinheiro de verdade saiu da conta no mês.

## Valor da obrigação

Sem valor manual, o total vem dos itens. Sem itens, o valor é desconhecido e
a fatura fica "A preencher". Um total informado manualmente substitui a soma
dos itens, sem criar despesa. Pago, restante e status continuam derivados.
O corte explícito de uma fatura preserva itens/pagamentos históricos sem
reutilizá-los como valores da nova obrigação.

O status tem ainda um segundo motivo pra ser derivado: "atrasada" depende da data
de hoje. Gravado, ele exigiria alguém passando todo dia só pra virar a chave na
data certa — e uma fatura vencida apareceria como aberta até esse alguém passar.

## Dinheiro em Decimal (etapa 4 de docs/precisao-monetaria.md)

Total, pago e restante são somados em `Decimal`. Cada valor lido do banco entra
ao centavo (`ao_centavo`), que é como o NUMERIC(14,2) da 0017 o guarda: assim o
total da fatura é sempre a soma dos itens que a tela mostra, antes e depois da
migração. Comparações (paga? parcial? cabe o pagamento?) são em centavos
inteiros, sem tolerância de float. O `float` só aparece na saída (`totais`,
`montar`), que é o contrato com a API e com planejamento, sobra, saúde e
conferência — esses domínios são de etapas seguintes.

## O cuidado com NULL em SQL

`payment_method != 'credit'` **não** traz as linhas com `payment_method` nulo:
em SQL, `NULL != 'credit'` é NULL, que não é verdadeiro. E nulo é justamente o
estado dos 269 lançamentos anteriores ao cartão. Por isso a soma por forma de
pagamento é agrupada e resolvida em Python, onde nulo é uma chave como outra
qualquer.
"""

import datetime as dt
from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import update
from sqlmodel import Session, func, select, or_

from app.cartao import ciclo_da_parcela, referencia
from app.dominio.dinheiro import ao_centavo, arredondar, centavos, dec
from app.dominio import natureza
from app.escopo import consulta
from app.relatorios import saldo_do_mes, somas_por_mes
from app.models import (
    Caixa,
    Card,
    Category,
    CategoryType,
    Commitment,
    FinancialAccount,
    Invoice,
    InvoiceStatementItem,
    InvoicePayment,
    InvoiceRead,
    InvoiceStatus,
    Purchase,
    Transaction,
    TransactionRead,
    User,
)

ZERO = Decimal(0)

# {invoice_id: (total ou None, pago, quantidade de itens)}
Agregados = dict[int, tuple[Decimal | None, Decimal, int]]


def fatura_da_parcela(
    session: Session, dono: User, card: Card, compra: dt.date, numero: int
) -> Invoice:
    """A fatura que cobra a parcela `numero`, criando-a se ainda não existir.

    Find-or-create pelo mesmo motivo do PUT de metas e de saldos: quem chama
    conhece (cartão, período), nunca o id da fatura. A fatura passa a existir
    quando a primeira compra cai nela — não há gerador de faturas vazias.
    """
    fechamento, vencimento = ciclo_da_parcela(
        compra, card.closing_day, card.due_day, numero
    )
    ano, mes = referencia(vencimento)

    existente = session.exec(
        consulta(Invoice, dono).where(
            Invoice.card_id == card.id, Invoice.year == ano, Invoice.month == mes
        )
    ).first()
    if existente:
        return existente

    nova = Invoice(
        user_id=dono.id,
        card_id=card.id,
        year=ano,
        month=mes,
        closing_date=fechamento,
        due_date=vencimento,
    )
    session.add(nova)
    # Sem o flush a fatura não tem id, e é o id que vai na parcela.
    session.flush()
    return nova


def totais_exatos(session: Session, dono: User) -> Agregados:
    """{invoice_id: (total, pago, quantidade de itens)} em `Decimal`, para todas as faturas.

    Três consultas para a conta inteira, em vez de duas por fatura. A tela de
    Faturas mostra todos os cartões de uma vez, e a de Início precisa do total
    em aberto — N+1 aqui viraria dezenas de idas ao banco por abertura.

    Os valores vêm linha a linha e são somados aqui, e não com SUM no banco:
    o SUM de float traz resíduo (0.1 + 0.2 = 0.30000000000000004), e cada valor
    precisa entrar ao centavo antes da soma para o total ser a soma do que a
    fatura mostra.
    """
    itens: dict[int, tuple[Decimal, int]] = {}
    for invoice_id, valor in session.exec(
        select(Transaction.invoice_id, func.coalesce(Transaction.amount_paid, Transaction.amount_planned))
        .join(Invoice, Transaction.invoice_id == Invoice.id)
        .where(Transaction.user_id == dono.id,
               or_(Invoice.reset_on.is_(None), Transaction.date >= Invoice.reset_on))
    ).all():
        soma, qtd = itens.get(invoice_id, (ZERO, 0))
        # Item sem valor nenhum conta na quantidade e não na soma (como o SUM fazia).
        itens[invoice_id] = (soma + (ao_centavo(valor) if valor is not None else ZERO), qtd + 1)

    for invoice_id, valor in session.exec(
        select(InvoiceStatementItem.invoice_id, InvoiceStatementItem.amount)
        .where(InvoiceStatementItem.user_id == dono.id)
    ).all():
        soma, qtd = itens.get(invoice_id, (ZERO, 0))
        itens[invoice_id] = (soma + ao_centavo(valor), qtd + 1)

    pagos: dict[int, Decimal] = {}
    for invoice_id, valor in session.exec(
        select(InvoicePayment.invoice_id, InvoicePayment.amount)
        .join(Invoice, InvoicePayment.invoice_id == Invoice.id)
        .where(InvoicePayment.user_id == dono.id,
               or_(Invoice.reset_on.is_(None), InvoicePayment.date >= Invoice.reset_on))
    ).all():
        pagos[invoice_id] = pagos.get(invoice_id, ZERO) + ao_centavo(valor)

    resultado: Agregados = {}
    for f in session.exec(consulta(Invoice, dono)).all():
        soma, qtd = itens.get(f.id, (None, 0))
        # Total manual SUBSTITUI a soma dos itens; sem os dois, é desconhecido.
        total = ao_centavo(f.manual_total) if f.manual_total is not None else soma
        resultado[f.id] = (total, pagos.get(f.id, ZERO), qtd)
    return resultado


def totais(session: Session, dono: User) -> dict[int, tuple[float | None, float, int]]:
    """`totais_exatos` em `float` ao centavo: o contrato com planejamento, sobra,
    saúde e conferência, que ainda trabalham em float (etapas seguintes)."""
    return {
        invoice_id: (None if total is None else arredondar(total), arredondar(pago), qtd)
        for invoice_id, (total, pago, qtd) in totais_exatos(session, dono).items()
    }


def travar(session: Session, faturas: list[Invoice]) -> None:
    """Segura estas faturas até o fim da transação (commit ou rollback).

    Conferir o restante e gravar o pagamento precisam acontecer sem ninguém
    pagar a mesma fatura no meio. Sem a trava, dois pagamentos de 60 numa
    fatura de 100 passavam os dois: cada um tinha visto 100 a pagar.

    Um UPDATE que não muda nada é a trava que funciona igual nos dois bancos:
      - PostgreSQL: trava a linha. A outra transação espera o commit e, quando
        segue, as consultas seguintes já veem o pagamento novo (READ COMMITTED);
      - SQLite: o driver só abre transação antes de um comando de escrita; o
        UPDATE a abre e pega a trava de escrita do banco. O outro escritor
        espera (timeout do driver) e lê depois do commit.
    `SELECT ... FOR UPDATE` sozinho não serviria: o SQLite o ignora.

    Em ordem de id, para duas operações que travam as mesmas faturas não se
    esperarem em círculo. Depois da trava as faturas são relidas, porque o que
    estava na sessão pode ter mudado durante a espera — inclusive deixado de
    existir (apagar a última compra apaga a fatura vazia): aí é 404, como se a
    requisição tivesse chegado depois.
    """
    conexao = session.connection()
    for f in sorted(faturas, key=lambda f: f.id):
        travadas = conexao.execute(
            update(Invoice).where(Invoice.id == f.id, Invoice.user_id == f.user_id).values(year=Invoice.year)
        ).rowcount
        if travadas == 0 or session.get(Invoice, f.id, populate_existing=True) is None:
            raise HTTPException(404, "Fatura não encontrada: ela foi apagada enquanto esta operação esperava.")


def em_aberto(total: Decimal | float | None, pago: Decimal | float) -> Decimal:
    """O que falta pagar, nunca negativo. Fatura sem valor conhecido não soma."""
    if total is None:
        return ZERO
    return max(dec(total) - dec(pago), ZERO)


def status_de(total: Decimal | float | None, pago: Decimal | float, vencimento: dt.date | None,
              hoje: dt.date) -> InvoiceStatus:
    """Precedência: paga → atrasada → parcial → aberta.

    Vencida com saldo aparece como atrasada mesmo tendo recebido parte: é a
    informação que pede ação. Quanto já foi pago continua na tela ao lado.

    Em centavos inteiros: "paga" é pago ≥ total, ao centavo, sem tolerância.
    """
    if total is None:
        return InvoiceStatus.A_PREENCHER
    total_c, pago_c = centavos(total), centavos(pago)
    if total_c <= 0:
        return InvoiceStatus.ABERTA
    if pago_c >= total_c:
        return InvoiceStatus.PAGA
    if vencimento is not None and hoje > vencimento:
        return InvoiceStatus.ATRASADA
    if pago_c > 0:
        return InvoiceStatus.PARCIAL
    return InvoiceStatus.ABERTA


def montar(
    fatura: Invoice,
    nome_do_cartao: str,
    agregados: Agregados,
    hoje: dt.date,
) -> InvoiceRead:
    total, pago, qtd = agregados.get(fatura.id, (ZERO, ZERO, 0))
    total = None if total is None else dec(total)
    pago = dec(pago)
    return InvoiceRead(
        id=fatura.id,
        card_id=fatura.card_id,
        card_name=nome_do_cartao,
        year=fatura.year,
        month=fatura.month,
        closing_date=fatura.closing_date,
        due_date=fatura.due_date,
        total=arredondar(total) if total is not None else None,
        paid=arredondar(pago),
        remaining=arredondar(em_aberto(total, pago)) if total is not None else None,
        status=status_de(total, pago, None if fatura.due_unknown else fatura.due_date, hoje),
        item_count=qtd,
        manual=fatura.manual_total is not None,
        due_unknown=fatura.due_unknown,
    )


def enriquecer(
    session: Session, dono: User, lancamentos: list[Transaction]
) -> list[TransactionRead]:
    """Junta a cada lançamento o que a tela mostra: cartão e "2 de 10".

    Esses dados moram em `purchases` e `cards`. Resolvê-los linha a linha daria
    uma consulta por parcela; aqui são duas consultas para a lista inteira,
    independentemente do tamanho dela.
    """
    ids_de_compra = {t.purchase_id for t in lancamentos if t.purchase_id}
    ids_de_compromisso = {t.commitment_id for t in lancamentos if t.commitment_id}
    ids_de_conta = {t.account_id for t in lancamentos if t.account_id}
    nomes_de_conta = {
        c.id: c.name
        for c in session.exec(
            consulta(FinancialAccount, dono).where(FinancialAccount.id.in_(ids_de_conta))
        ).all()
    } if ids_de_conta else {}
    compromissos = {
        c.id: c
        for c in session.exec(
            consulta(Commitment, dono).where(Commitment.id.in_(ids_de_compromisso))
        ).all()
    } if ids_de_compromisso else {}
    ids_de_categoria = {t.category_id for t in lancamentos}
    categorias = {
        c.id: c
        for c in session.exec(consulta(Category, dono).where(Category.id.in_(ids_de_categoria))).all()
    } if ids_de_categoria else {}

    def com_compromisso(linha: TransactionRead, t: Transaction) -> TransactionRead:
        # O valor registrado sai ao centavo (política única, dominio/dinheiro.py):
        # é o que a conta e a fatura somam e o que a 0017 guardará. Um 80,085
        # antigo sairia cru e a tela (Intl, sobre o binário 80,0849…) mostraria
        # R$ 80,08 na lista e R$ 80,09 na conta.
        linha.amount_planned = None if t.amount_planned is None else arredondar(t.amount_planned)
        linha.amount_paid = None if t.amount_paid is None else arredondar(t.amount_paid)
        c = compromissos.get(t.commitment_id) if t.commitment_id else None
        if c is not None:
            linha.commitment_description = c.description
            linha.commitment_installments = c.installments
        linha.account_name = nomes_de_conta.get(t.account_id) if t.account_id else None
        cat = categorias.get(t.category_id)
        linha.effective_nature = natureza.efetiva(cat.type, t.nature, cat.default_nature) if cat else None
        from app.dominio import classificacao
        linha.effective_expense_class = classificacao.efetiva(t, c) if cat and cat.type == CategoryType.EXPENSE else None
        return linha

    if not ids_de_compra:
        return [
            com_compromisso(TransactionRead.model_validate(t, from_attributes=True), t)
            for t in lancamentos
        ]

    compras = {
        c.id: c
        for c in session.exec(
            consulta(Purchase, dono).where(Purchase.id.in_(ids_de_compra))
        ).all()
    }
    cartoes = {
        c.id: c
        for c in session.exec(
            consulta(Card, dono).where(
                Card.id.in_({p.card_id for p in compras.values()})
            )
        ).all()
    }

    saida = []
    for t in lancamentos:
        linha = TransactionRead.model_validate(t, from_attributes=True)
        compra = compras.get(t.purchase_id) if t.purchase_id else None
        if compra:
            linha.installments = compra.installments
            linha.purchase_total = arredondar(compra.total_amount)
            linha.purchase_date = compra.purchase_date
            linha.card_id = compra.card_id
            cartao = cartoes.get(compra.card_id)
            linha.card_name = cartao.name if cartao else None
            linha.card_finalidade = cartao.finalidade if cartao else None
        saida.append(com_compromisso(linha, t))
    return saida


def resumo_de_caixa(
    session: Session, dono: User, ano: int, mes: int, inicio: dt.date, fim: dt.date
) -> Caixa:
    """Os dois eixos do mês: o que foi gasto e o que saiu da conta.

    Eram o mesmo número até o cartão existir. A diferença entre eles é
    exatamente o que foi comprado no cartão e ainda não foi pago.
    """
    # A soma agrupada e a conta do saldo moram em `app/relatorios.py`, e a série
    # mensal usa as mesmas duas funções. Um mês lido aqui e o mesmo mês lido na
    # série não têm como discordar — é a regra que não pode ter duas cópias.
    somas = somas_por_mes(session, dono, inicio, fim).get((ano, mes), {})

    sem_forma_qtd = session.exec(
        select(func.count(Transaction.id))
        .join(
            Category,
            Transaction.category_id
            == Category.id,
        )
        .where(
            Transaction.user_id == dono.id,
            Transaction.date >= inicio,
            Transaction.date < fim,
            Transaction.payment_method.is_(None),
            Category.type
            == CategoryType.EXPENSE,
        )
    ).one()

    # Pagamentos de fatura do mês, cada um ao centavo e somados em Decimal.
    faturas_pagas = sum(
        (ao_centavo(v) for v in session.exec(
            select(InvoicePayment.amount).where(
                InvoicePayment.user_id == dono.id,
                InvoicePayment.date >= inicio,
                InvoicePayment.date < fim,
            )
        ).all()),
        ZERO,
    )

    agregados = totais_exatos(session, dono)
    faturas = session.exec(consulta(Invoice, dono)).all()

    faturas_do_mes = sum(
        (agregados[f.id][0] or ZERO for f in faturas if (f.year, f.month) == (ano, mes)),
        ZERO,
    )
    # Tudo que já está comprometido, de qualquer mês — inclusive as parcelas de
    # meses futuros. É esse o sentido de "após faturas": o dinheiro que ainda
    # está na conta mas já tem destino.
    aberto = sum((em_aberto(*agregados[f.id][:2]) for f in faturas), ZERO)

    # O saldo do mês é conta de relatórios (etapa 7) e ainda é float; recebe o
    # total pago já ao centavo.
    conta = saldo_do_mes(somas, arredondar(faturas_pagas))
    carteira = conta["saldo"]

    # Os campos que vêm de `saldo_do_mes` (entrou, à vista, gasto...) são de
    # relatórios e continuam com `round` até a etapa 7; os de fatura já saem
    # de Decimal.
    return Caixa(
        entrou=round(conta["entrou"], 2),
        saiu_a_vista=round(conta["a_vista"], 2),
        investido=round(conta["investido"], 2),
        faturas_pagas=arredondar(faturas_pagas),
        carteira=round(carteira, 2),
        gasto_total=round(conta["gasto_total"], 2),
        no_cartao=round(conta["no_cartao"], 2),
        custo_de_vida=round(conta["custo_de_vida"], 2),
        aquisicoes=round(conta["aquisicoes"], 2),
        financeiro=round(conta["financeiro"], 2),
        sem_forma_definida=round(conta["sem_forma"], 2),
        sem_forma_definida_qtd=int(sem_forma_qtd or 0),
        faturas_do_mes=arredondar(faturas_do_mes),
        faturas_em_aberto=arredondar(aberto),
        apos_faturas=arredondar(dec(carteira) - aberto),
    )
