# Empresta Aí — roteiro da apresentação

Demonstração de **cerca de 7 minutos**, com dados prontos e o WhatsApp no **simulador** (nada sai da
máquina, os dois lados da conversa aparecem na tela e nenhum número real corre risco).

**A história:** no Condomínio Jardim, o **Victor** empresta as coisas dele aos vizinhos. A **Ana**
(vizinha do 302) pegou *O Hobbit*, que vence em 2 dias, e pediu o *Catan*. O **Rafael** (sem conta no
sistema) está com a *Furadeira*, atrasada. O **Bruno** pediu para entrar no condomínio.

| Conta | Senha | Papel na história |
|---|---|---|
| `victor` | `demo-2026` | Administrador do Condomínio Jardim; empresta |
| `ana` | `demo-2026` | Membro; pegou *O Hobbit*, pediu o *Catan* e emprestou o *Duna* ao Victor |
| `bruno` | `demo-2026` | Cadastro aguardando aprovação |
| administrador da plataforma | a do `.env` | Cria comunidades e contas (não é preciso na demo) |

---

## 1. Preparação (no dia, antes de começar)

As datas são relativas a **hoje**: monte o banco **no dia** da apresentação.

1. **Monte o banco da demo** (apaga e recria `empresta_ai_demo`):

        cd ~/Projeto-IA/backend && source venv/bin/activate
        python scripts/montar_demo.py

2. **Suba a API no banco da demo, modo simulador** (derrube antes qualquer API que esteja na porta 8000):

        DB_NAME=empresta_ai_demo WHATSAPP_MODO=simulador uvicorn app.main:app --port 8000

    Entre **9h e 20h**, os lembretes saem sozinhos na subida da API (aparecem no simulador em poucos
    segundos). Fora desse horário, use o comando do **Plano B**.

3. **Suba o frontend:** `cd ~/Projeto-IA/frontend && npm run dev`.

4. **Abra três janelas lado a lado:**
    - **Janela 1 (normal):** <http://localhost:5173> — entre como `victor`.
    - **Janela 2 (anônima):** <http://localhost:5173> — entre como `ana`.
    - **Janela 3:** <http://localhost:5173/simulador> — aparelho da esquerda em **ana**, da direita em **victor**.

5. **Tenha uma foto qualquer** (JPG ou PNG) no computador, para a devolução da Ana.

6. **Confira:** o Início do Victor mostra *O Hobbit* em "Vencem em breve", a *Furadeira* em
    "Atrasados", 1 cadastro pendente e o pedido do *Catan*.

---

## 2. Roteiro

### 0:00 — Abertura (45 s)

- **Faça:** na janela do Victor, abra **Sobre** no menu.
- **Diga:** "Quem empresta coisas esquece o que está com quem e até quando. O Empresta Aí controla o
  que você empresta e o que pega emprestado, dentro de uma comunidade — pode ser só você, a família ou
  o condomínio. Esta tela resume tudo o que dá para fazer e tem um guia rápido."

### 0:45 — O painel do dono (1 min)

- **Faça:** volte ao **Início** do Victor.
- **Mostre:** "Vencem em breve" (*O Hobbit* com a Ana, vence em 2 dias), "Atrasados" (*Furadeira* com
  o Rafael), o destaque do **cadastro pendente** e **Pedidos para os seus objetos** (*Catan*, da Ana,
  por 7 dias, com o recado "Posso buscar no sábado?").
- **Diga:** "O atraso considera feriados, fins de semana e as datas que o dono marca como não úteis."

### 1:45 — Um pedido vira empréstimo (1 min 15 s)

- **Faça:** no pedido do *Catan*, toque **Aprovar** → janela "Aprovar e emprestar — Catan" (prazo de
  7 dias já preenchido, com a data limite calculada) → **Aprovar e emprestar** → **Ver empréstimo**.
- **Faça:** na janela da Ana, abra **Peguei emprestado**: o *Catan* já está lá.
- **Faça:** no simulador, aparelho da Ana: "Seu pedido para pegar Catan foi aprovado por victor. O
  empréstimo começa hoje: devolver até …".
- **Diga:** "Aprovar já empresta: o contato da Ana é criado e ligado à conta dela sem código de
  convite, e as regras valem — não dá para aprovar um objeto que já está emprestado."

### 3:00 — Lembretes automáticos pelo WhatsApp (1 min 15 s)

- **Mostre** no simulador:
    - aparelho da Ana: "Lembrete: O Hobbit, que victor te emprestou, vence em 2 dias (…)";
    - aparelho do Victor: o lembrete do *Hobbit* e "Furadeira Bosch com Rafael Gomes está atrasado há …";
    - troque um aparelho para **Rafael Gomes**: ele recebe o aviso de atraso mesmo sem conta, porque
      **concordou** em receber (caixa marcada no contato).
- **Faça:** na janela do Victor, abra o empréstimo da *Furadeira*: o cartão **Avisos pelo WhatsApp**
  mostra o que foi enviado, para quem e se chegou — sem mostrar telefone.
- **Diga:** "Lembrete 2 dias antes; atraso no 1º, 4º e 7º dia, no máximo 3; só entre 9h e 20h; nunca
  repete. A fila é gravada junto com a ação: se o WhatsApp falhar, o empréstimo não é afetado."

### 4:15 — Menu por palavras-chave (45 s)

- **Faça:** no aparelho da Ana, toque **MENU**, depois **2** ("Quero pegar emprestado"): a resposta
  lista os objetos disponíveis com o link. Depois **SAIR** e **VOLTAR**.
- **Diga:** "Sem IA, de propósito: só números cadastrados e só palavras-chave. SAIR para tudo na hora."

### 5:00 — Quem pegou informa a devolução (1 min)

- **Faça:** janela da Ana → **Peguei emprestado** → *O Hobbit* → **Informar devolução** com a foto.
- **Faça:** janela do Victor → o empréstimo do *Hobbit* mostra "Devolução informada" → **Confirmar
  devolução**.
- **Mostre:** no simulador, o Victor recebeu o aviso da devolução informada e a Ana, "Devolução de
  O Hobbit confirmada. Obrigado!".

### 6:00 — Administração e isolamento (45 s)

- **Faça:** janela do Victor → **Membros** → aprove o **Bruno**. Abra **Permissões** (papéis ×
  módulos).
- **Diga:** "Cada comunidade só vê os próprios dados — garantido duas vezes: no código e no banco,
  com Row-Level Security. Há testes que tentam ler dados de outra comunidade."

### 6:45 — Fechamento (45 s)

- **Diga:**
    - "A especificação tem 43 histórias, 153 regras e 91 decisões, com as alternativas recusadas e o
      motivo; o código e os testes apontam para elas."
    - "São 935 testes no backend e 368 no frontend, todos sem depender do WhatsApp."
    - "O WhatsApp roda pelo WAHA na própria máquina; para demonstrar, o simulador mostra os dois lados
      sem número real."

---

## 3. Plano B

| Problema | O que fazer |
|---|---|
| Os lembretes não apareceram (fora das 9h–20h, ou a API subiu antes do banco) | Rode o **comando dos lembretes** abaixo. Ele imprime quantas mensagens gerou (`4`; `0` se já tinham saído) |
| Simulador diz "Simulador desligado" | A API não está com `WHATSAPP_MODO=simulador`: derrube e suba de novo com o comando da preparação |
| Algo saiu errado no meio | Derrube a API, rode `python scripts/montar_demo.py` de novo e suba a API (30 s) |
| Sessão expirou | Entre de novo (a sessão acaba após 60 min sem uso) |

**Comando dos lembretes** (com o venv ativo, em `backend/`):

```bash
DB_NAME=empresta_ai_demo WHATSAPP_MODO=simulador python -c "
from datetime import datetime
from app.db import conectar
from app.nucleo.datas import FUSO_BRASILIA
from app.whatsapp.lembretes import gerar_lembretes
print(gerar_lembretes(conectar(), datetime.now(FUSO_BRASILIA).replace(hour=10)))"
```

---

## 4. Perguntas prováveis da banca

- **Por que não a API oficial do WhatsApp?** Exige conta de desenvolvedor, modelos de mensagem
  aprovados e endereço público. Para um projeto acadêmico, o WAHA local é mais simples; o risco de
  bloqueio está aceito e reduzido pelas travas (D72).
- **Por que não MCP ou IA no bot?** Os avisos são regras fixas: as travas ficam no nosso transporte e
  na nossa fila, testáveis sem rede. Um agente não acrescentaria nada e seria mais difícil de
  controlar (D74).
- **E se o WhatsApp cair?** A ação na tela nunca falha por causa dele. A fila espera o canal voltar,
  sem gastar tentativas, e "Minha conta" avisa que o canal está fora do ar (RN138, RN149).
- **Quais travas de envio existem?** Lista de números permitidos, uma mensagem por vez com intervalo e
  "digitando", no máximo 10 por número por hora e pausa automática se o WhatsApp sinalizar bloqueio
  (RN148).
- **E a LGPD?** Só recebe quem consentiu (a conta liga os avisos; o contato só com a caixa "A pessoa
  concordou…"); SAIR para tudo; mensagens apagadas em 90 dias; telefone nunca aparece nos logs nem
  para quem não deve (RN151, RN152).
- **Por que o seu número pessoal e não um chip de testes?** Decisão do dono, com o risco aceito e
  documentado (D73, D75). Por isso a demonstração usa o simulador.
- **Como uma comunidade não vê a outra?** Filtro por comunidade em toda consulta e RLS no PostgreSQL;
  uma camada não depende da outra.
- **Como testam sem WhatsApp?** Os testes rodam com o canal desligado ou com um transporte falso que
  simula o WAHA (sem rede).

---

## 5. Opcional: WhatsApp real (WAHA)

Só se houver tempo e um **segundo celular** cujo número esteja cadastrado num contato ou numa conta:
suba o WAHA (`docker compose -f docker-compose.waha.yml --env-file .env up -d`), a API com
`WHATSAPP_MODO=waha` e `WHATSAPP_DESTINOS_PERMITIDOS=<número do segundo celular>`, e registre um
empréstimo para ele. Nunca ponha os telefones fictícios da demo na lista. Mensagens para o seu próprio
número (o conectado ao WAHA) não são enviadas.
