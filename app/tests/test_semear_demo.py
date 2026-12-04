"""O demo público continua coerente com as regras: o que ele mostra no mês
corrente é o que o app diria de uma conta de verdade com os mesmos dados.

Roda o gerador de verdade (sem subprocess) num SQLite de teste, com o relógio
FIXO num dia 20 (gerador e app leem o mesmo `tempo.hoje_local`).

Por que fixo: o gerador põe o aporte no dia 6 e o resgate no dia 8 do mês
corrente, limitados a hoje, e o saldo do ativo observado hoje. Nos dias 1 a 8
o movimento cai no MESMO dia da observação, e a regra "mesmo dia é ambíguo"
(app/dominio/investimentos.py) deixa o rendimento "não apurado" — com razão:
sem hora, não dá para saber se o saldo já inclui o movimento. No dia 1 nem
existe dia anterior no mês. Com o relógio solto, o teste falhava na primeira
semana de cada mês (visto em 02 e 03/12/2026). Efeito real, achado G.3 da
auditoria de 02/12/2026: o demo semeado nos dias 1 a 8 mostra o rendimento do
mês como "não apurado".
"""

import datetime as dt

import pytest

from app.dominio import tempo
from scripts.semear_demo import semear

HOJE = dt.date(2026, 11, 20)


@pytest.fixture(autouse=True)
def relogio(monkeypatch):
    monkeypatch.setattr("app.dominio.tempo.hoje_local", lambda: HOJE)
    monkeypatch.setattr("scripts.semear_demo.hoje_local", lambda: HOJE)


def hoje_local():
    return tempo.hoje_local()


def test_demo_mes_corrente(session, criar_usuario, cliente_de):
    demo = criar_usuario("demo@exemplo.com", "Demo", "senha-do-demo-12345", read_only=True)
    semear(demo, session)
    c = cliente_de(demo)
    hoje = hoje_local()
    mes = {"year": hoje.year, "month": hoje.month}

    contas = c.get("/accounts/summary").json()
    assert sorted(a["name"] for a in contas["accounts"]) == ["Carteira digital", "Conta corrente"]
    assert contas["unassigned_movements"] == 0
    # A transferência não cria nem some com dinheiro.
    saldos = {a["name"]: a["balance"] for a in contas["accounts"]}
    assert round(sum(saldos.values()), 2) == contas["total"]

    inv = c.get("/investments/summary", params=mes).json()
    assert (inv["contributed"], inv["redeemed"], inv["unlinked"]) == (600.0, 300.0, 0)
    rendeu = {i["name"]: (i["yield_status"], i["yield_amount"]) for i in inv["items"]}
    assert rendeu["Reserva de emergência"] == ("apurado", 52.0)
    assert rendeu["Tesouro Selic"] == ("apurado", 95.0)

    caixa = c.get("/budgets/summary", params=mes).json()["caixa"]
    assert caixa["aquisicoes"] == 1850.0
    assert round(caixa["custo_de_vida"] + caixa["aquisicoes"] + caixa["financeiro"], 2) == caixa["gasto_total"]

    codigos = {i["code"] for i in c.get(f"/months/{hoje:%Y-%m}/health").json()["issues"]}
    assert not codigos & {"MISSING_ACCOUNT", "UNLINKED_INVESTMENT", "BALANCE_DIFFERENCE"}

    # O ativo antigo saiu do mês corrente: o patrimônio não conta a conta duas vezes.
    pat = c.get("/assets/summary", params=mes).json()
    assert "Conta corrente" not in {i["name"] for i in pat["items"]}
    assert {a["name"] for a in pat["accounts"]} == {"Conta corrente", "Carteira digital"}

    # E continua somente-leitura.
    assert c.post("/accounts", json={"name": "X", "type": "cash"}).status_code == 403
