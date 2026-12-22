# Passo a passo de teste — avisos, lembretes e menu pelo WhatsApp

Três partes: **A. Simulador** (sem número nenhum; é o modo da apresentação), **C. Lembretes, consentimento e o que o dono vê**
(também no simulador) e **B. WhatsApp real com o WAHA** (opcional, com o seu número: travas e canal fora do ar). Senha de todas as contas de teste: `senha-forte-10`.

## Preparação (modo simulador)

1. Banco descartável: `createdb empresta_ai_manual` (ou pelo psql: `CREATE DATABASE empresta_ai_manual;`).
2. API, em `backend/`:
   `DB_NAME=empresta_ai_manual WHATSAPP_MODO=simulador venv/bin/uvicorn app.main:app --port 8000`
3. Frontend, em `frontend/`: `npm run dev`.
4. Dados de teste (cria tudo abaixo pela API; rode uma vez, com a API no ar): em `backend/`, `venv/bin/python scripts/semear_whatsapp.py`.

Dados criados pelo semeador:

| Quem | Telefone | O que tem |
|---|---|---|
| victor (administrador do Condomínio Jardim) | (11) 98888-1111, avisos ligados | Furadeira Bosch (emprestada à Ana), O Hobbit (emprestado ao Rafael), Catan e Zelda disponíveis |
| ana (membro, ligada ao contato "Ana Souza" do victor) | (11) 97777-2222, avisos ligados | Escada de alumínio e Duna |
| Rafael Gomes (só contato do victor, sem conta; "A pessoa concordou em receber avisos pelo WhatsApp" marcada pelo semeador) | (11) 96666-3333 | — |

## A. Simulador

Abra **http://localhost:5173/simulador** (não precisa entrar). Escolha **victor** no aparelho da esquerda e **ana** no da direita.

| # | Faça | Resultado esperado |
|---|---|---|
| A1 | Olhe as conversas | victor: "Empréstimo registrado: Furadeira Bosch com Ana Souza…" e o do O Hobbit. ana: "victor registrou no Empresta Aí que te emprestou Furadeira Bosch…" com link. Rafael (troque um aparelho para ele): aviso do O Hobbit, **sem** link (não tem conta). |
| A2 | No aparelho da ana, mande **oi** | Nada acontece (só palavras-chave são respondidas). |
| A3 | ana: **MENU** | Menu com as opções 1 a 4. |
| A4 | ana: **4** | "Você está com: Furadeira Bosch, de victor, devolver até …" e o link. |
| A5 | Clique no link da A4 (sem estar logado) | Abre a tela de entrar; ao entrar como **ana**, cai direto no detalhe da Furadeira em "Peguei emprestado". |
| A6 | Ainda como ana, **Informar devolução** (com uma foto qualquer) | No simulador, o victor recebe "Ana Souza informou que devolveu Furadeira Bosch. Confirme em …". |
| A7 | Entre como **victor** em outra janela anônima e confirme a devolução | A ana recebe "Devolução de Furadeira Bosch confirmada. Obrigado!". |
| A8 | ana: **2** | Quantos objetos de outros membros estão disponíveis + link de Explorar comunidade. |
| A9 | Como ana, em Explorar comunidade, **Quero pegar** no Catan | victor recebe "ana quer pegar Catan." Aprovando (detalhe do objeto → Pedidos → "Aprovar e emprestar"), ana recebe uma mensagem só: "Seu pedido para pegar Catan foi aprovado por victor. O empréstimo começa hoje: devolver até DD/MM/AAAA.", com o link do empréstimo em "Peguei emprestado"; victor recebe "Empréstimo registrado: Catan com ana, até DD/MM/AAAA." |
| A10 | ana: **3** | Explica a reserva e lista os pedidos pendentes dela. |
| A11 | victor: **1** | Quantos objetos dele estão disponíveis + links de Emprestei e Meus objetos. |
| A12 | Rafael: **MENU** | "Empresta Aí — o que você pegou emprestado:" com "Condomínio Jardim:" e "- O Hobbit, de victor, devolver até …", depois "fale com quem emprestou", o link de criar conta e o SAIR. Sem links de tela (ele não tem conta). Se ele não tivesse nada em aberto, viria "O menu do Empresta Aí é para quem tem conta…". |
| A13 | Rafael: **SAIR** | Confirmação. Como victor, abra Contatos → Rafael: "Este contato pediu para não receber avisos" e a opção travada. Renove o empréstimo do O Hobbit: Rafael **não** recebe nada. |
| A14 | Rafael: **VOLTAR** | Confirmação; renove de novo: agora ele recebe "victor renovou o empréstimo de O Hobbit…". |
| A15 | Como victor, cancele um empréstimo | Quem pegou recebe "O empréstimo de … foi cancelado por victor." |
| A16 | Como ana, abra **Minha conta** (cartão da conta no rodapé do menu) e desligue os avisos | Novos eventos para a ana deixam de aparecer no aparelho dela. Tente colocar o telefone do victor: "Este telefone já está em uso por outra conta". |

## C. Lembretes, consentimento e o que o dono vê (simulador)

Continue com a API no modo simulador e os dois aparelhos abertos (victor e ana; troque um para o Rafael quando pedir).
Para **forçar um lembrete** sem esperar o prazo, rode em `backend/` (com a API no ar, no mesmo banco), trocando a data e a hora:

```bash
DB_NAME=empresta_ai_manual WHATSAPP_MODO=simulador venv/bin/python -c "from datetime import datetime; from zoneinfo import ZoneInfo; from app.db import conectar; from app.whatsapp.lembretes import gerar_lembretes; c = conectar(); print(gerar_lembretes(c, datetime(2026, 12, 24, 9, 0, tzinfo=ZoneInfo('America/Sao_Paulo')))); c.close()"
```

O número impresso é quantas mensagens foram para a fila. Veja a data limite de cada empréstimo em **Emprestei** (como victor).

| # | Faça | Resultado esperado |
|---|---|---|
| C1 | Rode o comando com a data = **2 dias antes** da data limite da Furadeira (ou do O Hobbit), às **09:00** | Imprime um número maior que 0. victor recebe "Lembrete: o empréstimo de … para … vence em 2 dias (DD/MM/AAAA)." com o link; quem pegou recebe "Lembrete: …, que victor te emprestou, vence em 2 dias (DD/MM/AAAA)." (a ana com link; o Rafael sem). |
| C2 | Rode **o mesmo comando de novo** | Imprime `0`: o lembrete nunca se repete. |
| C3 | Rode com a mesma data, às **08:59**, e depois às **20:00** | Imprime `0` nas duas: fora da janela das 9h às 20h. |
| C4 | Rode com a data = **1 dia depois** do vencimento (se a data limite cair em fim de semana ou feriado, conte a partir do primeiro dia útil seguinte), às 10:00 | "… está atrasado há 1 dia. Combine a devolução com victor." para quem pegou e "… com … está atrasado há 1 dia." para o victor. |
| C5 | Rode com 4 dias e com 7 dias de atraso; depois com 10 dias | Avisos com "há 4 dias" e "há 7 dias"; com 10 dias, `0` (no máximo 3 avisos, cada um só na sua faixa: 1º–3º dia, 4º–6º, 7º–9º; depois do 9º, nenhum). |
| C6 | Como victor, **renove** um empréstimo e rode o comando com 2 dias antes da **nova** data limite | Sai um lembrete novo, com a nova data. |
| C7 | Como victor, registre a devolução de um empréstimo e rode o comando com uma data de atraso dele | Nada para esse empréstimo: os avisos param quando ele é encerrado. |
| C8 | Como victor, cadastre um contato novo com telefone, sem mexer na caixa | "A pessoa concordou em receber avisos pelo WhatsApp" vem **desmarcada**, com "Pergunte antes de marcar. Ela pode parar quando quiser respondendo SAIR."; um empréstimo para ele não gera mensagem (ele nem aparece nos aparelhos). Marque a caixa, salve e renove: agora ele recebe. Um lembrete já gerado enquanto a caixa estava desmarcada não é mandado depois. |
| C9 | Como victor, abra o **detalhe de um empréstimo** que já teve avisos | Cartão "Avisos pelo WhatsApp": data e hora, "Você" ou "Quem pegou", a primeira linha de cada mensagem e a etiqueta "Enviada". Sem telefone nenhum. |
| C10 | Como victor (ou ana), abra **Minha conta** | "Últimos avisos para o seu número" com as mensagens mais recentes e a etiqueta de cada uma. No simulador não aparece nota sobre o canal. |
| C11 | Pare a API e suba de novo **sem** `WHATSAPP_MODO` (modo desligado); abra Minha conta | Nota "Os avisos pelo WhatsApp não estão ligados neste servidor."; o comando de lembrete com `WHATSAPP_MODO=desligado` imprime `0`. Volte ao modo simulador. |

## B. WhatsApp real com o WAHA (opcional)

Precisa de **Docker** no WSL (`sudo apt-get install docker.io docker-compose-v2` e o usuário no grupo `docker`; o grupo vale em terminais abertos depois disso). Use o seu número sabendo do risco
(API não oficial: o WhatsApp pode bloquear o número; com pouco volume o risco é baixo, mas não é zero).

1. No `backend/.env`: `WHATSAPP_DESTINOS_PERMITIDOS=<números que podem receber, com 55 e DDD, separados por vírgula>` (obrigatória no modo waha: vazia, nada sai; `*` libera todos), `WAHA_API_KEY=<chave longa>`, `WHATSAPP_WEBHOOK_SEGREDO=<outra chave>` e `WAHA_DASHBOARD_PASSWORD=<senha do painel>` (o WAHA recusa a senha padrão `waha` e gera uma nova a cada subida)
   (gere com `python -c "import secrets; print(secrets.token_urlsafe(32))"`).
2. Em `backend/`: `docker compose -f docker-compose.waha.yml --env-file .env up -d` (o WAHA escuta só em `127.0.0.1:3000` e avisa a API dos eventos `message` e `session.status`).
3. Abra **http://localhost:3000/dashboard** (usuário `waha`, senha = `WAHA_DASHBOARD_PASSWORD`), informe a API key, inicie a sessão
   **default** e leia o QR code no celular: WhatsApp → Aparelhos conectados → Conectar um aparelho.
4. Suba a API ouvindo fora do localhost (para o contêiner alcançá-la):
   `DB_NAME=empresta_ai_manual WHATSAPP_MODO=waha venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000`.
5. **Antes de tudo, tire os telefones inventados do semeador** (podem ser de pessoas reais). Em Minha conta / Contatos, coloque como telefone de quem **pega emprestado** o número de outra pessoa (ou um
   segundo celular seu). O seu próprio número (o conectado) não recebe avisos — o lado do dono você vê no sistema.
6. Registre um empréstimo para esse contato (com o número dele na lista de permitidos e "A pessoa concordou em receber avisos pelo WhatsApp" marcada **depois de perguntar**): a mensagem chega no celular dele, depois de alguns segundos de "digitando...". Peça para ele responder **MENU** e **4**.
   - **Lembrete:** rode o comando da parte C com `WHATSAPP_MODO=waha` e a data 2 dias antes da data limite: o lembrete chega no celular.
   - **Lista de permitidos:** cadastre outro contato (consentimento marcado) com um número **fora** da lista e registre um empréstimo para ele. No detalhe do empréstimo, o aviso aparece "Não entregue" (passe o mouse: "destino fora da lista de permitidos"); nada sai.
   - **Canal fora do ar:** pare o WAHA (`docker compose -f docker-compose.waha.yml stop`) e registre um empréstimo: ele é salvo normalmente e o aviso fica "Aguardando", sem gastar tentativa. Em Minha conta aparece "Os avisos pelo WhatsApp estão fora do ar no momento. As mensagens ficam guardadas e saem quando o canal voltar.". Suba o WAHA de novo (`docker compose -f docker-compose.waha.yml --env-file .env up -d`): a nota some e a mensagem é enviada. Parar só a sessão no dashboard (**Stop** / **Start**) dá o mesmo resultado.
   - **Erro do WAHA com o canal no ar** (ex.: "WAHA respondeu 500"): só nesse caso a mensagem gasta tentativas (3, com 30 s e 2 min de espera) e fica "Não entregue".
   - **Seu próprio número:** os avisos e lembretes para o número conectado ficam "Não entregue" ("destino é o número conectado"); você os vê no painel, no detalhe do empréstimo e em Minha conta.
7. Para parar: `docker compose -f docker-compose.waha.yml down` (a sessão fica salva em `backend/.waha/`, que não vai
   para o Git; apague a pasta para desconectar de vez, e remova o aparelho no celular).

Se algo não chegar: `docker logs empresta-ai-waha` (webhook e envio) e a tabela `mensagem_whatsapp` (situação
`Falhou` mostra o erro em `erro`). Os logs da API não mostram telefones (aparecem como `[telefone]` e `[chat]`).
