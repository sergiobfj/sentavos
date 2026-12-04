# Precisão monetária: auditoria do float e plano para Decimal (03/12/2026)

> **Estado:** etapas 1, 2, 3 (contas e saldos), 4 (faturas) e 5
> (planejamento, sobra e Meu mês) feitas no working tree, sem commit, com a
> política monetária única (seção 1.1) e a estabilização das faturas (seção 3,
> "Estabilização") aprovadas e aplicadas em 03/12. A etapa 5 aguarda revisão.
> As etapas 6 a 9 são plano. A migração 0017 (`Float → NUMERIC(14,2)`)
> **continua sem autorização para produção**, e mesmo com ela aplicada o Python
> segue em float. Este documento existe porque a 0017 sozinha não basta.
> Ela não faz parte da publicação das etapas 1–5: desde 04/12 fica local, em
> `migrations/pendentes/`, fora do caminho que o Alembic descobre (o startup do
> app roda `upgrade head`, que para na 0016), assim como os scripts que a
> ensaiam. Os testes que a simulam são pulados numa árvore sem ela.

## 1. A regra

Um centavo, uma regra: **meio centavo para cima** (`ROUND_HALF_UP`), aplicada
sobre o valor decimal que a pessoa digitou, e não sobre o binário do float.

| Onde | Regra hoje | 2,675 vira | 1,005 vira |
|---|---|---|---|
| `em_centavos` (entrada, desde antes) | `Decimal(str(x))` + HALF_UP | 2,68 | 1,01 |
| NUMERIC do PostgreSQL (com a 0017) | HALF_UP | 2,68 | 1,01 |
| `Intl.NumberFormat` (`formatMoney`) | meio para longe do zero | 2,68 | 1,01 |
| `round(x, 2)` do Python (**era usado em várias entradas**) | binário + meio para o par | **2,67** | **1,00** |

Os helpers ficam em `app/dominio/dinheiro.py`:

| Helper | O que faz |
|---|---|
| `em_centavos(v)` | Valida o valor (finito e até R$ 1 bilhão) e arredonda. É usado nos validadores de entrada. |
| `dec(v)` | Converte para `Decimal` sem herdar o binário do float; recusa NaN e infinito. |
| `arredondar(v)` | Arredonda ao centavo pela regra acima. Devolve float e nunca devolve `-0.0`, que apareceria como "-R$ 0,00". |
| `somar(valores)` | Soma exata em Decimal, ignora `None` e arredonda o resultado. |
| `centavos(v)` | Valor em centavos inteiros, para comparar valores. |

O contrato da API não mudou: o JSON continua com números (float) de no máximo 2
casas. O frontend não precisou de ajuste de tipo.

### 1.1 A política monetária única (aprovada em 03/12)

O problema que ela resolve: até aqui havia duas regras para o mesmo valor.

- a fatura (etapa 4) arredondava **cada valor** e depois somava;
- a conta (etapa 3) somava os valores **crus** e arredondava uma vez.

Com valores ao centavo as duas dão o mesmo número. Com um valor antigo com
fração (gravado antes da etapa 1, no `double precision` da produção em 0014),
não: dois pagamentos de 0,125 saindo do mesmo banco ficavam 0,26 pagos na
fatura e −0,25 no saldo. E a conta mudaria de valor no dia em que a 0017
rodasse, porque a 0017 arredonda **cada valor** (`round(col::text::numeric, 2)`)
e a soma crua deixaria de existir.

A regra, escrita em `app/dominio/dinheiro.py`:

1. **Cada valor de uma operação vale o seu centavo** (`ao_centavo`, meio
   centavo para longe do zero), também quando é lido do banco, **antes** de
   entrar numa soma. É como a entrada grava desde a etapa 1 (`em_centavos`),
   como a 0017 converte cada coluna e como a tela mostra.
2. **Somas e diferenças de valores registrados são exatas** (`Decimal`); como
   cada parcela já está em centavos, o resultado também está.
3. **Arredondar de novo só onde a conta cria fração** (divisão, percentual,
   juros), uma vez, no ponto em que o resultado vira valor registrado ou
   mostrado. Divisão em partes põe a sobra numa delas: as partes somam o todo.
4. **Comparar dinheiro em centavos inteiros** (`centavos`), sem tolerância.
5. **Saída `float` ao centavo** (`arredondar`): o contrato da API não muda.

Por que esta e não a soma exata com um arredondamento no fim:

- **o valor registrado é o valor usado depois.** O que a pessoa vê numa linha
  (R$ 80,09) é o que entra no saldo, na fatura e no planejamento; a soma do que
  a tela mostra é o total que a tela mostra;
- **a 0017 não muda nenhum número.** Antes ou depois dela, o cálculo lê o mesmo
  centavo. Isso está testado: o teste aplica a cada coluna da lista da própria
  migração o que ela faz e compara as respostas da API (seção 3,
  "Estabilização", testes);
- **SQLite e PostgreSQL dão o mesmo número.** O teste de reconciliação da
  etapa 4 tinha uma premissa por banco (919,92 no SQLite, 919,91 no
  PostgreSQL); agora é 919,91 nos dois;
- **compatível com Decimal e com NUMERIC(14,2):** quando a etapa 9 ligar
  `asdecimal=True`, o `ao_centavo` de um valor já ao centavo é ele mesmo.

Onde a regra foi aplicada nesta rodada (o resto já seguia a regra 1):

| Onde | Antes | Agora |
|---|---|---|
| `dominio/contas.py`, movimentos (lançamento, pagamento de fatura, transferência que sai e que entra) | valor cru | `arredondar(valor)` |
| `dominio/contas.py`, saldo atual e diferença (saldo observado anterior e informado) | `dec(balance)` | `ao_centavo(balance)` |
| `dominio/contas.py`, pendência (diferença aceita) | `dec(accepted_difference)` | `ao_centavo(...)` |
| `rotas_cartao.py`, reconciliação (o pagamento que substitui o lançamento) | copiava o valor cru | grava `arredondar(lancamento.amount_paid)` |
| `faturas.py`, `enriquecer` (`/transactions`) | `amount_planned`, `amount_paid` e `purchase_total` crus | `arredondar(...)` |

O último item é a regra 5: a lista de lançamentos devolvia 80,085 cru, e o
`Intl.NumberFormat` da tela, que arredonda o binário (80,08499…), mostraria
R$ 80,08 na lista e R$ 80,09 na conta.

**Efeito nos dados reais: nenhum.** O despejo das 171 rotas, o despejo amplo,
o de faturas e o de contas sobre a cópia anonimizada ficaram **idênticos byte a
byte** antes e depois da política. O ensaio da 0017 não achou valor com fração
nas 17 colunas.

## 2. Mapa: onde o dinheiro entra, é convertido, calculado, guardado e mostrado

### 2.1 Pontos comuns a todas as áreas

- **Entrada:** JSON → Pydantic (`float`). Desde esta etapa, todo modelo de
  criação e edição com dinheiro passa por `em_centavos`. São 23 modelos:
  - lançamento, compra, transferência e pagamento de fatura;
  - compromisso e pagamento de ocorrência;
  - reserva e hipótese de simulação;
  - meta e leitura de patrimônio;
  - movimento e plano de investimento;
  - item da conferência;
  - saldo informado e partes da distribuição.

  O `InvoiceManual.total` (valor informado da fatura) é `Decimal` com 2 casas e
  responde 422 para 3 casas. É a única exceção: veja o risco 4 da seção 4.
- **Persistência:**
  - Em produção, na 0014, as colunas ainda são `double precision`.
  - Com a 0017, viram `NUMERIC(14,2)` com `asdecimal=False`: o banco guarda o
    valor exato, mas devolve float ao Python.
  - Os ensaios da 0017 (fictício e com backup real anonimizado) não mostraram
    nenhuma diferença de valor.
- **Saída:** float no JSON, `formatMoney` (Intl pt-BR) na tela.

### 2.2 Por área

| Área | Entrada | Cálculo (onde) | Apresentação | Risco que sobra |
|---|---|---|---|---|
| Saldos e contas | `SaldoInformado`, `Parte` (rotas_contas) | `dominio/contas.py`: saldo por banco, "dinheiro agora", distribuição | Carteira › Contas, Meu mês | Soma da distribuição feita também no front (Contas.tsx:357) |
| Entradas e saídas | `TransactionCreate/Update` | `planejamento.py` (mês), `dominio/meu_mes.py`, `relatorios.py` | Meu mês, Lançamentos, Relatórios | `round()` ainda em relatorios (14×) e meu_mes (8×) |
| Transferências | `TransferCreate` | `dominio/contas.py` | Carteira › Contas | Nenhum novo |
| Compras e parcelas | `PurchaseCreate/Update` | `cartao.dividir_em_parcelas`, em centavos inteiros e com a sobra na 1ª parcela | Faturas, Lançamentos | Nenhum: fecha ao centavo (teste com 100/3, 0,10/3, 1000,01/7, 0,01/2) |
| Faturas e pagamentos | `InvoicePaymentCreate`, `InvoiceManual` (Decimal) | `faturas.totais_exatos` (Decimal, cada valor ao centavo), `rotas_cartao` (restante, valor manual, comparações em centavos) | Carteira › Cartões, A pagar | Nenhum desde a etapa 4 (seção 3); `totais()` ainda entrega float a planejamento, sobra, saúde e conferência |
| Compromissos e recorrências | `CommitmentCreate/Update`, `PagarOcorrencia` | `planejamento.py` (ocorrências, nominal, entrada) | Planejamento, A pagar | CompromissoForm.tsx:97 calcula o nominal no front |
| Investimentos e rendimentos | `InvestmentMovementCreate`, `InvestmentPlanData` | `dominio/investimentos.py`, `rendimento.py` (CDI) | Carteira › Investimentos | CDI em potência float com `round` final (rendimento.py:111) |
| Planejamento, simulações e relatórios | `ScenarioItemCreate`, hipóteses avulsas | `planejamento.py`, `dominio/sobra.py`, `relatorios.py`, `dominio/patrimonio.py` | Planejamento, Próximos meses, Relatórios, Patrimônio | `round()` restante em sobra (4×), relatorios, saude (7×) |

### 2.3 Inventário numérico (app/*.py e app/dominio/*.py, depois das etapas 1 e 2)

| O quê | Quantas | Leitura |
|---|---|---|
| `round(` | 110 | Ainda o modo antigo. A maior parte opera sobre somas de valores já em centavos, onde o meio centavo não aparece, mas é o alvo das etapas 3 a 6. |
| `arredondar(` / `somar(` | 78 | Já na regra única. |
| `sum(` em Python | 60 | Somas em float. As do cálculo do mês já viraram `somar`. |
| `func.sum` no SQL | 10 | Em `double precision` (produção hoje), 0,10 + 0,20 = 0,30000000000000004. Com a 0017 a soma é exata. |
| Contas no frontend | ~10 pontos | MeuMes:38-39, ContasAPagar:51, PlanejamentoProximos:12-15, Budget:254-255, Assets:255, Folhas:165/212, Compromissos:178-181, Contas:357-358, Invoices:416, BillActions:28 |

**Caminhos duplicados.** O mesmo número é calculado em mais de um lugar, e é
assim que duas telas passam a discordar:
- total da fatura e valor em aberto;
- "dinheiro agora";
- efeito no caixa;
- rendimento;
- provisionado;
- `to_pay`;
- totais de orçamento;
- parcelas.

A sobra do mês já foi unificada em `dominio/sobra.py` na etapa anterior.

## 3. O que foi feito

### Etapa 1: uma regra e entradas validadas

| Mudança | Antes | Agora |
|---|---|---|
| Validador `em_centavos` em BudgetCreate/Update, AssetSnapshotCreate/Update, CommitmentCreate/Update, PagarOcorrencia, ProvisionCreate/Update, ScenarioItemCreate/Update, ReconciliationItemCreate/Update, InvestmentMovementCreate, InvestmentPlanData, SaldoInformado e Parte | NaN passava por todo `<= 0` (`nan <= 0` é False) e chegava ao banco: 500 no SQLite (reproduzido); no PostgreSQL, `double precision` e `numeric` aceitam NaN como valor | 422 |
| Saldo informado (`rotas_contas`) | `round(2.675, 2)` = 2,67 | 2,68, igual ao lançamento |
| Movimento de investimento (`dominio/investimentos.py`) | `round()`: 2,675 virava 2,67 no movimento e 2,68 no lançamento; ligar os dois dava 400 por "valores diferentes" | 2,68 nos dois |
| Hipóteses de simulação (`planejamento.py`, 3 pontos) | `round()` | `arredondar` |
| Formulários (`valorParaCampo` em format.ts; MoneyCell, Cenarios, CompromissoForm, Compromissos, ReservaForm, Invoices, Organizar, TransactionForm) | `String(x).replace(".", ",")`: um resíduo como 66.72999999999999 aparecia no campo | Sempre ao centavo ("66,73"); "-0" vira "0" |

### Etapa 2: somas exatas onde se agrega

| Mudança | Antes | Agora |
|---|---|---|
| Cálculo do mês (`planejamento.py`, 33 linhas) | `sum()` em float, `round()` no fim; o saldo levado para o mês seguinte ia sem arredondar | `somar()` em todas as somas; projetado, confirmado e disponível ao centavo; saldo levado arredondado |
| `faturas.totais` | `float(SUM)` do SQL: 0.30000000000000004 | Exato na origem. O JSON já saía arredondado por `montar`; quem usa o valor cru (restante, comparação com pagamento) agora recebe 0,30 |
| Patrimônio (`dominio/patrimonio.py`) | Somas e variação em float no JSON | `somar`/`arredondar` em contas, total, classe, variação |
| Orçamento (`/budgets/summary`) | Totais em float no JSON (0.30000000000000004) | `somar` |
| Conferência (`_pontos_de_valor`) | `abs(abs(valor) - alvo) <= 0.01`: 0,29 × 0,30 não passava (0.010000000000000009), mas 10,00 × 10,01 passava | Comparação em centavos inteiros, igual em qualquer magnitude |

**Correção de um defeito antigo, encontrado no caminho:** uma fatura criada sem
valor ("informar depois") tem total `None`. A conferência fazia `None - pago`,
e criar ou listar um item de saída daquele mês dava **500** (conferencia.py,
já presente no HEAD). Agora essa fatura não entra na comparação por valor, já
que não há valor a comparar.

### Testes: `app/tests/test_precisao_monetaria.py` (22 casos)

- **Arredondamento:**
  - meio centavo para cima: 2,675 → 2,68; 1,005 → 1,01; -2,675 → -2,68;
  - nunca `-0.0`;
  - soma exata: 0,1 + 0,2 = 0,3, e dez vezes 0,1 = 1,0.
- **Entradas:** NaN ou Infinity → 422 em 8 rotas (compromisso, reserva, meta,
  leitura de patrimônio, hipótese de cenário, simulação avulsa, plano e
  movimento de investimento) e no saldo informado.
- **Uma regra entre caminhos:**
  - saldo 2,675 → 2,68;
  - movimento de investimento ligado a um lançamento de 2,675: os dois ficam em
    2,68;
  - hipótese de 0,125 → sobra 999,87.
- **Soma de parcelas:** 100/3, 0,10/3, 1000,01/7 e 0,01/2 gravam parcelas cuja
  soma em centavos é exatamente o total.
- **Fatura:** 0,10 + 0,20 dá 0,3, igual no resumo, no detalhe e no `totais()`
  cru.
- **Conferência:**
  - 0,29 × 0,30, 10,00 × 10,01 e 1000,00 × -1000,01 contam como "mesmo valor";
    10,00 × 10,02 não;
  - fatura sem valor não derruba a conferência.
- **Consistência entre telas:**
  - patrimônio e orçamento saem com 0,3 no JSON;
  - a sobra com centavos (1000,01 + 0,10 + 0,20 − 33,33 − 33,33 − 33,34, mais
    0,07 estimado) é igual em Meu mês e Planejamento: 900,31 confirmada e
    900,24 estimada.

**Os testes pegam o defeito.** Rodei o arquivo numa cópia isolada do `app/`
com o comportamento antigo reinstalado:

| Mutação | Testes que falham |
|---|---|
| `arredondar = round(x, 2)` e `somar = sum` | 4 |
| `arredondar = float` (sem arredondar, como o `float(SUM)` das faturas) | 5 |
| `em_centavos` desligado (sem validador de entrada) | 10 |
| Código do HEAD, para a fatura sem valor | 500 reproduzido |

Os demais casos são proteção de algo que já funcionava e deve continuar
funcionando:
- parcelas, que já fechavam;
- plano de investimento, que o `gt=0` já barrava;
- conferência, cujo comportamento antigo confirmei lendo o código.

### Etapa 3: contas e saldos em Decimal (03/12, noite)

Escopo: só `dominio/contas.py` e `rotas_contas.py`, mais dois apoios em
`dominio/dinheiro.py`. Faturas, planejamento e investimentos **não** foram
tocados.

- **Apoios novos em `dinheiro.py`:**
  - `ao_centavo(v) -> Decimal`: a regra única (meio centavo para cima), sem
    sair do Decimal;
  - `soma_exata(vs) -> Decimal`: soma sem arredondar, para quando o resultado
    ainda entra em outra conta.
  - `arredondar`, `somar` e `centavos` passaram a usar esses dois, sem mudar o
    que devolvem.
- **Caminho do dinheiro em contas e saldos:**

  | Fase | Antes | Agora |
  |---|---|---|
  | Entrada | Pydantic `float`, já validado e arredondado na etapa 1 | igual |
  | Leitura do banco | `float` (`Numeric(asdecimal=False)` ou `double precision`) | igual: `dec()` converte pelo texto (`Decimal(str(v))`), sem herdar o binário |
  | Saldo calculado | `round(s.balance + sum(movimentos), 2)` em float | `dec(saldo) + soma_exata(movimentos)`, um único `arredondar` no fim |
  | Total, livre, restrito, a distribuir | `round(sum(...))` | `soma_exata`, e `livre = total − restrito` ainda em Decimal |
  | Diferença e pendência | `round` mais tolerância de 0,005 | Decimal; pendência comparada em centavos inteiros |
  | Distribuição do agregado | soma `round` e tolerância | soma exata comparada em centavos; o novo saldo é `arredondar(dec(antes) + dec(valor))` |
  | Persistência | `float` ao centavo | `float` ao centavo, igual |
  | Resposta | `s.balance`, `m.valor` e `t.amount` crus | sempre `arredondar(...)`: o mesmo número, e nunca `-0.0` |

- **Contrato da API intacto:** os mesmos campos e tipos (número JSON com até 2
  casas).
  - O float de um valor com 2 casas e menos de 15 dígitos serializa
    exatamente como o decimal. Testado com cerca de 400 mil valores até
    999.999.999,99.
  - Despejo das 30 rotas de contas sobre o backup anonimizado (0017): **idêntico
    byte a byte** antes e depois. Despejo amplo (31.532 valores): 0 diferenças.
- **Onde muda de fato:** só em valor antigo com fração de centavo, que a
  etapa 1 já impede de entrar. Exemplo: um 2,675 gravado antes saía 2,67 pelo
  `round` e agora sai 2,68, como o NUMERIC da 0017 e o `formatMoney`
  arredondariam.
- **Fora desta etapa:** `TOLERANCIA = 0.005` continua só para ignorar
  lançamento de valor zero em `movimentos`. `Movimento.valor` segue `float`,
  porque é um valor só e é consumido por `planejamento.py` e `saude.py`, que
  são da etapa 5.
- **Mudado depois, com aprovação (política única, seção 1.1):** a linha "Saldo
  calculado" da tabela acima passou de `dec(saldo) + soma_exata(movimentos)`
  com os valores crus para cada movimento e cada saldo observado **ao
  centavo** antes de somar. `Movimento.valor` está sempre ao centavo. Com dados
  ao centavo, o número é o mesmo; com um valor antigo com fração, é o que a
  tela mostra.

**Testes:** `app/tests/test_contas_centavos.py` (12 casos), com relógio fixo e
JSON lido como Decimal (`parse_float=Decimal`), para que a comparação não passe
por float:
- saldo inicial, entradas e saídas que fecham exatamente;
- negativo que zera sem virar `-0`;
- total, livre, restrito e a distribuir;
- transferências que mudam o lugar e não o total;
- frações (10,125 → 10,13; 0,005 → 0,01; 0,004 recusado com HTTP 400), negativos, teto,
  texto, NaN e infinito;
- valor antigo com fração gravado direto no banco;
- diferença de um centavo, aceite e pendência;
- distribuição que fecha ou é recusada;
- o mesmo saldo no banco, nos snapshots, em `/accounts`, no resumo, em
  patrimônio, no Meu mês e no planejamento;
- o float ao centavo sai no JSON igual ao Decimal.

**Mutação:**
- com o código anterior, só o teste do valor antigo com fração falha (o
  comportamento novo só difere ali);
- sem o arredondamento final, 6 testes falham.

### Etapa 4: faturas em Decimal (03/12, noite)

Escopo: só `faturas.py`, `rotas_cartao.py` e `cartao.py`. Planejamento,
investimentos, rendimento, patrimônio, relatórios, compromissos e recorrências
**não** foram tocados, nem o frontend.

- **Auditoria antes da mudança** (o que havia de float no domínio das faturas):
  - `faturas.totais`: `func.sum` do SQL (com resíduo de float), arredondado
    só no fim;
  - `status_de`: "paga" era `total − pago ≤ 0,005` (tolerância de float);
  - `montar`: `round(total, 2)`, `round(pago, 2)` e `round(max(total − pago, 0), 2)`,
    que é meio para o par;
  - `resumo_de_caixa`: `float(SUM)` dos pagamentos e somas float das faturas
    do mês e do em aberto, com `round`;
  - `cartao.dividir_em_parcelas`: `round(total * 100)`, float e meio para o par;
  - `rotas_cartao`:
    - `open_total`, `due_this_month`, `paid_this_month` e `aberto_total` em
      soma float com `round`;
    - `_restante` com `round(total − pago, 2)`;
    - pagamento aceito se `valor ≤ restante + 0,005`;
    - `_valor_manual` com `Decimal(str(pago)) − 0,005` e `round(Decimal, 2)`
      (meio para o par);
    - no detalhe, `Decimal(str(item))` e `float(...)`;
    - devolvia crus `InvoiceItem.amount`, `purchase_total`,
      `PurchaseRead.total_amount`, o `amount` dos pagamentos e o dos
      candidatos a pagamento.
- **Caminho do dinheiro nas faturas:**

  | Fase | Antes | Agora |
  |---|---|---|
  | Entrada | `em_centavos` (etapa 1) em compra e pagamento; `InvoiceManual` em Decimal com 2 casas (3 casas dão 422) | igual |
  | Leitura do banco | `SUM` no SQL | linha a linha; cada valor entra com `ao_centavo`, como o NUMERIC(14,2) da 0017 o guarda |
  | Total, pago, restante | float com `round` | `Decimal` (`totais_exatos`, `em_aberto`); o total é sempre a soma do que a fatura mostra |
  | Status e limites | tolerância de 0,005 | centavos inteiros: pagar o restante exato passa, um centavo a mais não; total manual abaixo do pago dá 409 |
  | Parcelas | `round(total * 100)` | `parcelas_exatas`: `divmod` de `centavos(total)`, com a sobra na 1ª |
  | Persistência | `float` ao centavo | igual, e o total manual com `ao_centavo` (o `round` do Decimal era meio para o par) |
  | Resposta | crus ou `round` | sempre `arredondar(...)`: o mesmo número JSON com até 2 casas |

- **Reconciliação:** no fim da etapa 4, ela copiava para o pagamento o valor
  **gravado** do lançamento, sem arredondar, porque a conta somava os valores
  crus e trocar 80,085 por 80,09 mexeria um centavo no saldo. Com a política
  única (seção 1.1) a conta já lê 80,09, e a reconciliação grava 80,09: o
  saldo não muda (919,91 antes e depois) e o valor registrado é o que a fatura
  e a conta usam.
- **Contrato da API intacto.** Despejo das rotas de faturas, compras e caixa
  sobre a cópia anonimizada (0017), com o código antes e depois: **idêntico byte
  a byte**. Foram 171 rotas, 23.901 valores, entre elas `/invoices`, os resumos
  de 36 meses, `/budgets/summary`, `/transactions`, o detalhe e os candidatos de
  cada fatura e cada compra. O despejo amplo (31.532 valores) também ficou
  idêntico.
- **Onde muda de fato:** só em valor antigo com fração de centavo, que a etapa 1
  já impede de entrar e que os dados reais não têm (ensaio local da 0017:
  0 frações nas 17 colunas). Dois exemplos:
  - itens de 2,675 e 1,005: a fatura mostrava 2,675 e 1,005 com total 3,68;
    agora mostra 2,68 e 1,01 com total 3,69;
  - uma compra de 2,675: a parcela saía 2,67; agora sai 2,68.
- **Divergência entre fatura e conta (só para valores antigos com fração):**
  **resolvida** pela política única (seção 1.1). Dois pagamentos antigos de
  0,125 saindo do mesmo banco ficavam 0,26 pagos na fatura e −0,25 no saldo;
  agora são 0,26 e −0,26 (`test_politica_monetaria.py`).
- **Fora desta etapa:**
  - `totais()` continua devolvendo float, ao centavo, para `planejamento.py`,
    `sobra.py`, `saude.py` e `conferencia.py` (etapas 5 e 7);
  - `TOLERANCIA` fica em `faturas.py` porque o planejamento a importa;
  - os campos do `resumo_de_caixa` que vêm de `relatorios.saldo_do_mes` seguem
    com `round` (etapa 7).

**Testes:** `app/tests/test_faturas_centavos.py` (39 casos), com relógio fixo e
JSON lido como Decimal:
- compra à vista é gasto, sem mexer na conta;
- parcelada de 1000,01 em 7 (142,91 + 6 × 142,85), uma parcela por fatura;
- divisões que somam exatamente o total, da função, do banco e da API:
  100/3, 0,10/3, 0,01/2, 10/12, 1000,01/7, 999.999.999,99/12;
- 14 compras na mesma fatura (1,67, igual no detalhe, na lista, no resumo e no
  caixa);
- pagamento integral, e um centavo a mais recusado;
- parcial: 3 × 33,33 numa fatura de 100 deixam 0,01; 0,02 é recusado e 0,01
  quita;
- pagamento a partir do banco: 1000 − 300,30 = 699,70, o gasto não é contado de
  novo, e desfazer devolve o valor;
- reconciliação com saldo intacto, inclusive com valor antigo de 80,085; a
  segunda tentativa dá 404;
- total informado, estorno na composição (inclusive depois de paga, sem
  restante negativo), corte (`reset_on`), editar e apagar compra;
- prevista × confirmada: confirmar duas vezes não duplica e não é pagamento;
- frações (10,005 → 10,01; pagamento de 0,005 → 0,01; 0,004 recusado), teto,
  NaN, infinito, texto, negativos e data futura;
- nada se duplica (segundo clique, total repetido, fatura repetida);
- os mesmos números no banco, no detalhe, no resumo, na lista e no caixa.

**Mutação** (`scratchpad`, numa cópia; o código do repositório não foi
alterado para isso):
- com o código anterior, 35 dos 39 casos passam, porque as regras de negócio
  não mudaram. Falham 4 casos:
  - o do valor antigo com fração;
  - 2 casos de status com valores fracionários, que agora seguem o que a tela
    mostra;
  - 1 caso que falha só porque a função antiga não aceitava Decimal misturado
    com float;
- das 18 mutações, 14 foram pegas:
  - divisão antiga;
  - sobra na última parcela;
  - status com tolerância;
  - itens, pagamentos e caixa sem `ao_centavo`;
  - `em_aberto` sem piso zero;
  - `>=` no pagamento;
  - `<=` no total manual;
  - item, pagamento e compra crus;
  - resumo sem `ao_centavo`;
  - reconciliação arredondando.
- As 4 que sobrevivem são equivalentes por construção:
  - composição observada e total manual já chegam Decimal com 2 casas;
  - o item do detalhe já passou por `arredondar`;
  - o pagamento já entra ao centavo, então a tolerância antiga dá o mesmo
    resultado.

### Estabilização das faturas (03/12, antes da etapa 5)

Três pontos de integridade achados na revisão da etapa 4.

**A. Política de arredondamento única.** Seção 1.1.

**B. Pagamento parcial duplicado.**

- **Causa:** conferir o restante e gravar o pagamento aconteciam sem trava. Dois
  pedidos ao mesmo tempo liam o mesmo restante e os dois passavam: 60 + 60
  numa fatura de 100 ficavam 120 pagos. Um envio repetido (duplo clique, rede
  que caiu depois de o servidor gravar) virava dois pagamentos.
- **Correção no backend:**
  - `faturas.travar(session, faturas)`: um `UPDATE` sem efeito
    (`SET year = year`) na linha da fatura antes de conferir. No PostgreSQL
    (READ COMMITTED) é a trava da linha até o commit ou rollback; no SQLite, o
    pysqlite abre a transação antes do DML e o `UPDATE` pega a trava de escrita
    do banco. Quem chega depois espera, **relê** a fatura e confere o restante
    já com o pagamento do primeiro. Várias faturas são travadas em ordem de id,
    para não haver impasse. Se a fatura foi apagada enquanto esperava, a
    resposta é 404, e não 500;
  - a mesma trava em tudo que muda total ou pago da fatura: pagar, informar o
    total, reconciliar, editar e apagar compra (estas travam as faturas de
    todas as parcelas e relêem a compra);
  - **pedido** (idempotência): o pagamento aceita um campo opcional `pedido`
    (8 a 64 letras, números, `-` ou `_`) no corpo do JSON. Ele não vai no
    cabeçalho porque o CORS só libera `Authorization` e `Content-Type`. O
    pedido fica em `audit_events` (`pagamento_de_fatura`, com valor em
    centavos, data e conta). Repetido com os mesmos dados, devolve o estado
    atual (200) sem pagar de novo; com outro valor, data ou conta, dá 409;
    depois de o pagamento ser desfeito, dá 409;
  - sem `pedido`, o comportamento é o de antes: pagamentos parciais legítimos
    repetidos (3 × 33,33) continuam valendo, e a trava impede passar do
    restante. Uma janela de tempo foi descartada porque bloquearia esses
    pagamentos.
- **Frontend:** o formulário de pagamento gera um pedido por abertura
  (`crypto.randomUUID`) e o envia. Desabilitar o botão continua, mas não é a
  proteção.

**C. Parcela sem compra.**

- **Diagnóstico:**
  - nenhuma nas cópias locais (`e17_real`, `e4_despejo`, `sentavos_refino` e a
    cópia sintética da reconciliação);
  - a API não cria: `purchase_id` e `invoice_id` não estão em
    `TransactionCreate` nem em `TransactionUpdate`. Só `_gerar_parcelas` e o
    `semear_demo` preenchem `invoice_id`, e os dois preenchem `purchase_id`
    junto;
  - pode vir de script, de banco editado à mão, de SQLite sem foreign key ou
    de um `purchase_id` de outra conta;
  - entra no total porque `totais_exatos` soma todo lançamento com
    `invoice_id`.
  - Classificação: **inconsistência**, não histórico legítimo. Nenhum dado foi
    alterado ou apagado.
- **Correção:** o detalhe da fatura devolve esses lançamentos em
  `unlinked_items` (com `reason`: `sem_compra` ou `compra_nao_encontrada`) e o
  total deles em `unlinked_total`. A soma dos itens e as responsabilidades
  passam a contá-los, então a composição nunca fica menor que o total sem
  aviso. A tela mostra cada um como "Lançamento sem compra" e uma nota com o
  total, pedindo para conferir em Lançamentos. A correção dos dados, se
  aparecer algum, é manual e decidida pelo dono.

**Testes:**
- `app/tests/test_faturas_concorrencia.py` (23 casos, com banco em arquivo e
  uma sessão por pedido, como em produção; uma barreira de threads força os
  dois pedidos a conferirem ao mesmo tempo):
  - 60 + 60 numa fatura de 100: um passa, o outro dá 400 com "R$ 40.00 a
    pagar"; 40 + 40 passam; 100 duas vezes: um passa;
  - o mesmo pedido duas vezes ao mesmo tempo: um pagamento;
  - total informado, edição e exclusão de compra correndo com um pagamento:
    nunca fica pago > total; exclusão antes do pagamento dá 404, não 500;
  - repetição: mesmo pedido dá a mesma resposta e um pagamento só; outro valor
    dá 409; depois de desfeito, 409; pedidos diferentes são dois pagamentos;
    sem pedido, 3 × 33,33 continuam valendo; pedido inválido dá 422; o pedido
    é por fatura;
  - parcela sem compra: total = composição; compra de outra conta não vaza.
- `app/tests/test_politica_monetaria.py` (4 casos, com valores antigos de meio
  centavo gravados direto no banco):
  - saldo = saldo observado + soma dos movimentos que a tela mostra (1076,44;
    com os valores crus seria 1076,46); transferências que chegam somam o que
    saiu; saldo observado com fração numa conta que fica negativa;
  - diferença e pendência do saldo informado pela conta da tela;
  - fatura e conta veem o mesmo pagamento (0,26 e −0,26);
  - **a 0017 não muda nenhum número:** monta contas, transferências, compras,
    faturas vencida e aberta, pagamentos e saldos com fração, fotografa
    lançamentos, contas, movimentos, saldos, transferências, faturas, detalhes,
    compras e o caixa das faturas, aplica a cada coluna da lista `COLUNAS` da
    própria migração o que ela faz e fotografa de novo: nenhuma diferença.
    Desde 04/12 o saldo informado antigo ao centavo é um teste à parte
    (`test_saldo_informado_antigo_entra_ao_centavo`, roda sempre), e a
    simulação da 0017 é pulada numa árvore sem a migração.
- `test_faturas_centavos.py`, reconciliação de valor antigo: a premissa passou
  de `ao_centavo(1000 − 80,085)` (919,92 no SQLite, 919,91 no PostgreSQL) para
  `1000 − ao_centavo(80,085)` = 919,91 nos dois, e o pagamento gravado tem de
  ser 80,09. Justificativa: a política aprovada.

**Mutação** (numa cópia do código): as 5 mutações da estabilização (sem trava,
trava só no pagamento, pedido não conferido, pedido aceito com outro valor,
item sem compra escondido) são pegas em SQLite e em PostgreSQL; as 12 da
política (cada leitura crua em contas, faturas, reconciliação e
`/transactions`) são pegas em SQLite. No PostgreSQL o valor já está ao centavo
e ler cru ou ao centavo dá o mesmo — que é o que a política garante.

### Etapa 5: planejamento em Decimal (03/12, noite)

Escopo: `planejamento.py`, `dominio/sobra.py`, `dominio/meu_mes.py`,
`rotas_planejamento.py` e o "A investir" dos Próximos meses no frontend.
Investimentos, rendimento e relatórios ficaram fora (etapas 6 e 7).

**Auditoria (como estava).**

| Onde | O que havia | Efeito |
|---|---|---|
| Cronograma e detalhe do compromisso (`ler_compromisso`) | valor, total, entrada, provisionado, vencido e restante nominal lidos crus ou com `round()` | Um valor antigo de 33,345 aparecia como 33,345 e somava cru; o `round()` dava 33,34, e a política dá 33,35 |
| Baixa de compromisso (`pagar_ocorrencia`) | `amount_planned` e o valor pago padrão gravados com `c.amount` cru | 618,085 gravado quando a tela mostrava 618,09: o valor registrado diferia do mostrado |
| Fatura no plano | `max(total - pago, 0.0)` em float, com `TOLERANCIA` | O mesmo número da tela da fatura, mas por outro caminho |
| Previstos avulsos, planos de investimento, reservas, hipóteses de cenário | lidos crus | Frações entravam na soma |
| Laço do mês | saldo, entradas, saídas, grupos, certeza, origem, vencido, provisionado e reservas somados em float, com `round()` no fim | Arredondamento meio para o par, sobre o binário |
| Aviso do saldo | soma em float com `round()` no fim; a lista mostrava o valor cru | 100,005 aparecia como 100,005 na lista e 100,00 no total |
| Sobra (`sobra.py`) | linhas como diferença de floats | "-R$ 0,00" quando a linha era zero |
| Meu mês | 8 `round()` | — |
| "A investir" | calculado em três lugares: plano, sobra e Próximos meses no frontend | Risco de duas telas discordarem |
| Reservas e cenários na API | `amount` devolvido cru | — |

Ao todo havia 34 `round()` e 2 `float()` sobre dinheiro nesses quatro arquivos.
Depois da etapa, não sobra nenhum.

**O que mudou.**

- **Decimal de ponta a ponta no cálculo do mês.** Segue a política da seção
  1.1:
  - cada valor entra por `ao_centavo` (regra 1);
  - as somas são exatas, com `soma_ao_centavo` (regra 2);
  - as comparações são em centavos (regra 4);
  - a conversão para float acontece só ao montar `PlanoMes`, `PlanoItem` e
    `SobraDoMes` (regra 5).

  Não há divisão nem percentual no planejamento, então a regra 3 não aparece.
- **Fatura no plano.** Usa `totais_exatos` e `em_aberto` de `faturas.py`, os
  mesmos da tela da fatura. Uma fatura paga a mais continua com restante zero.
- **Baixa de compromisso.** Grava `arredondar(c.amount)` em `amount_planned` e,
  quando o valor pago não é informado, também em `amount_paid`. O valor
  registrado é o que a tela mostrava.
- **`PlanoMes.invest`** (campo novo, só acrescentado). O "A investir" vem
  pronto do plano, e três lugares leem dele:
  - a linha da sobra;
  - o `to_invest` do Meu mês;
  - os Próximos meses.

  O frontend usa `m.invest`. A soma antiga fica só como reserva, se o campo
  faltar.
- **Linhas da sobra.** Nunca saem como −0,00.
- **`faturas.TOLERANCIA`.** Removido, porque não tinha mais uso.

**Regras de negócio preservadas.** Cada uma tem um teste em
`test_planejamento_centavos.py`:

| Regra | Teste |
|---|---|
| Planejar e simular não mudam saldo real nem gravam nada | `test_planejar_e_simular_nao_mexem_em_saldo_nem_gravam`: saldo, movimentos e contagem de linhas de 8 tabelas antes e depois |
| Previsto não é pagamento | `test_previsto_nao_e_pagamento_nem_sai_da_conta` |
| A baixa não se duplica | `test_duas_baixas_ao_mesmo_tempo_viram_um_lancamento` (dois pedidos ao mesmo tempo: um 200, um 409 e um lançamento só), `test_baixa_repetida_e_recusada_e_a_parcela_antiga_paga_o_seu_centavo` e o índice único `uq_transactions_commitment_occurrence` |
| A sobra confirmada não leva o estimado | `test_outubro_a_mao`: confirmada de 2511,36, com a Internet de 99,99 à parte |
| A estimada diz o que leva | `estimated = confirmed + pending_impact`, e `pending_impact` = itens a conferir + reserva que os cobre (horizonte e Meu mês) |
| Meu mês e Planejamento iguais | `test_meu_mes_e_planejamento_dizem_o_mesmo`: a sobra inteira é igual nas duas rotas, e o "A investir" é um número só |
| O mês fecha | `test_horizonte_de_12_meses_fecha_ao_centavo`: em 12 meses, projetado = partida + entradas − saídas, mês a mês; o último projetado é 1000,01 + Σ entradas − Σ saídas; as parcelas do cartão, 142,91 + 6 × 142,85, somam a compra |
| Fatura paga a mais não vira dinheiro | `test_fatura_paga_a_mais_fica_zerada_e_nao_aumenta_a_sobra` |
| Valores antigos entram ao centavo | `test_valores_antigos_entram_ao_centavo` (roda sempre) |
| A 0017 não muda o plano | `test_a_0017_nao_muda_o_plano` (pulado numa árvore sem a 0017) |

**Testes.** `app/tests/test_planejamento_centavos.py` tem 11 casos (12 desde
04/12, quando os valores antigos e a 0017 viraram dois testes). Contra o
código de antes da etapa 5, 6 falham:

- 4 por dinheiro: valores antigos, baixa da parcela antiga, aviso do saldo e
  linha −0,00;
- 2 só porque o campo `invest` não existia.

Trocando o campo pela soma antiga, os invariantes do horizonte e do Meu mês já
valiam antes, sobre dados ao centavo. A etapa não mudou o que estava certo: ela
corrige os valores com fração, o −0,00 e o caminho triplicado do "A investir".
Os outros 5 testes valiam antes e continuam valendo: eles travam as regras que
não podiam mudar.

Os valores antigos dos testes ficam onde o `round()` do float erra: 33,345,
400,025, 1999,995, 100,005 e 10,045. Na primeira versão eles eram 33,335 e
10,005, onde o `round()` acerta por acaso, e três mutações passavam (ver
abaixo).

**Despejo.** Só leituras, nas duas cópias locais:

- `e4_despejo`, a cópia anonimizada;
- `e5_demo`, um banco descartável novo, com a semente do demo.

Foram 5 despejos por cópia: regressão, extra, faturas, contas e planejamento
(com `simulate` e os cenários). Na comparação valor a valor deram **0
diferenças**, ignorando só o campo novo `invest`. As −0,00 caíram de 148 para 4:
as 144 que saíram eram linhas da sobra. As 4 que ficam são de relatório
(`expense_sem_finalidade` da série mensal), escopo da etapa 7.

**Mutação** (numa cópia do código, em SQLite): as 20 mutações são pegas.

- Cada leitura crua ou com `round()`: ocorrência, parcela do plano,
  compromisso, reservado, reserva no item, previsto, hipótese e aviso; na API,
  baixa, reserva e cenário.
- A confirmada levando o estimado; a estimada sem o impacto; o saldo correndo só
  no confirmado.
- O "A investir" zerado, ou diferente no Meu mês; a linha −0,00.
- A fatura sem piso zero; a baixa sem o índice único.

Na primeira rodada, 4 passavam:

- três porque os valores antigos do teste arredondavam igual pelo `round()`.
  Corrigido trocando os valores;
- a da fatura sem piso zero, que não tinha teste. Criado
  `test_fatura_paga_a_mais_fica_zerada_e_nao_aumenta_a_sobra`.

No PostgreSQL rodei as 4 que dependem do banco ou da regra de negócio:
- a baixa sem o índice único, a fatura sem piso zero e a confirmada levando o
  estimado são pegas;
- a baixa gravando a parcela crua passa, como as 12 da política na etapa 4: o
  banco do teste é NUMERIC(14,2), então o valor antigo já chega ao centavo e
  ler cru ou ao centavo dá o mesmo. O valor antigo com fração só existe em
  `double precision` (produção em 0014), e é o SQLite que o reproduz.

**Frontend.**

- **Centralizado:** o "A investir" dos Próximos meses, que agora é `m.invest`.
- **Ficam como apresentação** (somam valores que o backend já manda ao
  centavo):
  - Meu mês: `total` e `due` das linhas listadas;
  - Contas a pagar: `paid` e `amount − remaining`;
  - Compromissos, Folhas e ReservaForm: "falta" = valor − provisionado;
  - Folhas: total das contas;
  - CompromissoForm: a prévia `Math.round(n × parcelas × 100) / 100`.
- **Ficam para a etapa 8** (risco 5): ContasAPagar:63 e BillActions:28, com
  `amount / installments`.

## 4. Riscos que continuam (ordem de prioridade)

1. **Produção em `double precision` (0014):** toda soma no SQL pode trazer
   resíduo.
   - Ele não aparece nas telas, porque as saídas arredondam.
   - Mas uma comparação com um valor cru ainda pode errar por 1e-15.
   - Só a 0017 resolve na origem, e ela segue sem autorização.
2. **44 `round()` restantes** depois da etapa 5, todos fora do planejamento:
   `relatorios.py` 14, `faturas.resumo_de_caixa` 10, `dominio/investimentos.py`
   8, `dominio/saude.py` 7, `conferencia.py` 4 e `rendimento.py` 1. Sobre
   somas de centavos, o meio centavo praticamente não aparece (só 0,005 exato,
   que a soma de centavos não produz). O risco real está onde há multiplicação
   ou divisão:
   - CDI;
   - percentuais em `saude.py` e `relatorios.py`;
   - a divisão de parcelas no frontend (risco 5).

   O planejamento não tem mais nenhum `round()`, nem divisão sobre dinheiro.
3. **CDI (`rendimento.py`):** potência float (`(1 + taxa) ** dias`) com
   `round` no fim. O erro é da ordem de 1e-10 por real, mas o arredondamento
   final é meio para o par.
4. **`InvoiceManual`:** resolvido na etapa 4. Mantive o 422 para 3 casas, e a
   gravação usa `ao_centavo` em vez de `round(Decimal, 2)`.
   - **Faturas:** os três pontos que ficavam foram resolvidos na
     estabilização (seção 3): trava e pedido no pagamento; parcela sem compra
     mostrada no detalhe; divergência fatura × conta resolvida pela política
     única. Fica: o pedido protege só quem o envia (o frontend envia); um
     cliente sem pedido que repete o envio de um parcial que cabe no restante
     ainda faz dois pagamentos, como antes.
5. **Contas no frontend** (lista em 2.3). Hoje elas reproduzem o que o backend
   já calcula. Se divergirem, duas telas passam a discordar.
   - O BillActions:28 mostra `amount / installments` sem levar a sobra para a
     1ª parcela. Por exemplo, 100/3 aparece como 33,33 × 3 = 99,99 em vez de
     33,34 + 33,33 + 33,33. O ContasAPagar:63 faz a mesma conta.
   - Depois da etapa 5, as outras contas do front no planejamento só somam ou
     subtraem valores que o backend já manda ao centavo (lista na seção 3,
     etapa 5). O "A investir" deixou de ser calculado no front.
6. **Caminhos duplicados** (lista em 2.3).

## 5. Plano das próximas etapas (as etapas 3, 4 e 5 estão feitas; as demais não)

Cada etapa é pequena, tem testes próprios e pode ser revisada sozinha. Os
critérios valem para todas:
- **contrato da API intacto:** os mesmos campos, números com até 2 casas, sem
  string no lugar de número;
- **despejo da API igual** antes e depois: `scripts.regressao despejar`,
  comparado valor a valor, como no ensaio da 0017;
- testes em SQLite **e** em PostgreSQL 18.

| Etapa | Escopo | Como | Teste novo |
|---|---|---|---|
| 3 ✅ (feita, ver seção 3) | Contas e transferências (`dominio/contas.py`, `rotas_contas.py`) | Decimal dentro das funções (`dec()` na entrada, `float(arredondar())` na saída); trocar os 9 `round()` | Distribuição de 1000,01 em 3 partes; saldo por banco × total agregado |
| 4 ✅ (feita, ver seção 3) | Faturas (`faturas.py`, `rotas_cartao.py`, `cartao.py`) | `totais_exatos` em Decimal com cada valor ao centavo; status e limites em centavos inteiros; `ao_centavo` no `InvoiceManual` (3 casas seguem 422); `parcelas_exatas` com `centavos()` | Fatura com pagamento parcial de 0,01; restante após 3 pagamentos de 33,33 numa fatura de 100 |
| 5 ✅ (feita, ver seção 3) | Planejamento, sobra e meu mês (`planejamento.py`, `dominio/sobra.py`, `dominio/meu_mes.py`) | O cálculo do mês passa a carregar `Decimal` de ponta a ponta e converte só no `PlanoMes` | Horizonte de 12 meses com centavos: o saldo final é igual à soma exata |
| 6 | Investimentos e rendimento (`dominio/investimentos.py`, `rendimento.py`) | CDI com `Decimal` e `getcontext().prec = 28`; potência com `Decimal.__pow__` ou o fator diário arredondado a 8 casas, como fazem os bancos; documentar a convenção | Rendimento de 1000 a 100% do CDI por 252 dias úteis = taxa anual, ao centavo |
| 7 | Relatórios, saúde e patrimônio (`relatorios.py`, `dominio/saude.py`) | Percentuais calculados sobre centavos inteiros | Roscas que somam 100% e totais que batem com o Meu mês |
| 8 | Frontend | Expor no backend os totais que o front calcula (por exemplo `installment_amounts` no item da conferência) e remover as contas do front; BillActions usando as parcelas do backend | Playwright: o valor da parcela mostrado bate com a fatura |
| 9 | Banco | Depois da 0017 autorizada e aplicada, considerar `asdecimal=True` com um serializador que converte Decimal em float no JSON (o `jsonable_encoder` já serializa Decimal como float) | Suíte inteira em PostgreSQL com o despejo idêntico |

A etapa 9 depende da 0017 em produção e de uma autorização explícita. As
etapas 3 a 8 não dependem: funcionam sobre float ou sobre NUMERIC.

## 6. Como conferir

```
.venv/Scripts/python -m pytest -q app/tests/test_precisao_monetaria.py
.venv/Scripts/python -m pytest -q app/tests/test_contas_centavos.py app/tests/test_faturas_centavos.py
.venv/Scripts/python -m pytest -q app/tests/test_faturas_concorrencia.py app/tests/test_politica_monetaria.py
.venv/Scripts/python -m pytest -q app/tests/test_planejamento_centavos.py app/tests/test_sobra_do_mes.py
# suíte inteira (SQLite)
.venv/Scripts/python -m pytest -q app/tests
# frontend
cd frontend && npx tsc --noEmit && npx playwright test --config playwright.essencial.config.ts
```

Resultados: cada etapa traz os seus testes, despejos e mutações na seção 3
deste documento.
