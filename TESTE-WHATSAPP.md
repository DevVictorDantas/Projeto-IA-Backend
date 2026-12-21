# Passo a passo de teste — avisos e menu pelo WhatsApp

Duas partes: **A. Simulador** (sem número nenhum; é o modo da apresentação) e **B. WhatsApp real com o WAHA**
(opcional, com o seu número). Senha de todas as contas de teste: `senha-forte-10`.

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
| Rafael Gomes (só contato do victor, sem conta) | (11) 96666-3333 | — |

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
| A9 | Como ana, em Explorar comunidade, **Quero pegar** no Catan | victor recebe "ana quer pegar Catan." Aprovando (detalhe do objeto → Pedidos), ana recebe "Seu pedido para pegar Catan foi aprovado por victor." |
| A10 | ana: **3** | Explica a reserva e lista os pedidos pendentes dela. |
| A11 | victor: **1** | Quantos objetos dele estão disponíveis + links de Emprestei e Meus objetos. |
| A12 | Rafael: **MENU** | "Empresta Aí — o que você pegou emprestado:" com "Condomínio Jardim:" e "- O Hobbit, de victor, devolver até …", depois "fale com quem emprestou", o link de criar conta e o SAIR. Sem links de tela (ele não tem conta). Se ele não tivesse nada em aberto, viria "O menu do Empresta Aí é para quem tem conta…". |
| A13 | Rafael: **SAIR** | Confirmação. Como victor, abra Contatos → Rafael: "Este contato pediu para não receber avisos" e a opção travada. Renove o empréstimo do O Hobbit: Rafael **não** recebe nada. |
| A14 | Rafael: **VOLTAR** | Confirmação; renove de novo: agora ele recebe "victor renovou o empréstimo de O Hobbit…". |
| A15 | Como victor, cancele um empréstimo | Quem pegou recebe "O empréstimo de … foi cancelado por victor." |
| A16 | Como ana, abra **Minha conta** (cartão da conta no rodapé do menu) e desligue os avisos | Novos eventos para a ana deixam de aparecer no aparelho dela. Tente colocar o telefone do victor: "Este telefone já está em uso por outra conta". |

## B. WhatsApp real com o WAHA (opcional)

Precisa de **Docker** no WSL (`sudo apt-get install docker.io docker-compose-v2` e o usuário no grupo `docker`; o grupo vale em terminais abertos depois disso). Use o seu número sabendo do risco
(API não oficial: o WhatsApp pode bloquear o número; com pouco volume o risco é baixo, mas não é zero).

1. No `backend/.env`: `WAHA_API_KEY=<chave longa>`, `WHATSAPP_WEBHOOK_SEGREDO=<outra chave>` e `WAHA_DASHBOARD_PASSWORD=<senha do painel>` (o WAHA recusa a senha padrão `waha` e gera uma nova a cada subida)
   (gere com `python -c "import secrets; print(secrets.token_urlsafe(32))"`).
2. Em `backend/`: `docker compose -f docker-compose.waha.yml --env-file .env up -d`.
3. Abra **http://localhost:3000/dashboard** (usuário `waha`, senha = `WAHA_DASHBOARD_PASSWORD`), informe a API key, inicie a sessão
   **default** e leia o QR code no celular: WhatsApp → Aparelhos conectados → Conectar um aparelho.
4. Suba a API ouvindo fora do localhost (para o contêiner alcançá-la):
   `DB_NAME=empresta_ai_manual WHATSAPP_MODO=waha venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000`.
5. **Antes de tudo, tire os telefones inventados do semeador** (podem ser de pessoas reais). Em Minha conta / Contatos, coloque como telefone de quem **pega emprestado** o número de outra pessoa (ou um
   segundo celular seu). O seu próprio número (o conectado) não recebe avisos — o lado do dono você vê no sistema.
6. Registre um empréstimo para esse contato: a mensagem chega no celular dele. Peça para ele responder **MENU** e **4**.
7. Para parar: `docker compose -f docker-compose.waha.yml down` (a sessão fica salva em `backend/.waha/`, que não vai
   para o Git; apague a pasta para desconectar de vez, e remova o aparelho no celular).

Se algo não chegar: `docker logs empresta-ai-waha` (webhook e envio) e a tabela `mensagem_whatsapp` (situação
`Falhou` mostra o erro em `erro`).
