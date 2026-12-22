# Empresta Aí — Backend

Sistema web para controlar os objetos que você empresta (CDs, video games, livros etc.): acervo, contatos, empréstimos, renovações, devoluções e atrasos.

Este repositório tem a **API** (Python + FastAPI + PostgreSQL) e os documentos do projeto. A interface web está em outro repositório: [Projeto-IA-Frontend](https://github.com/DevVictorDantas/Projeto-IA-Frontend).

## Conteúdo

- `app/`, `db/`, `tests/` — API REST com autenticação JWT, senhas com bcrypt e banco PostgreSQL (SQL puro com psycopg2).
- `espec.md` — especificação do MVP (histórias de usuário, regras de negócio e decisões).
- `index.html` — protótipo funcional em HTML único (abre direto no navegador).
- `prompts.md` — registro dos prompts da fase de especificação.
- `prompts-whatsapp.md` — registro dos prompts da fase do canal de WhatsApp.
- `TESTE-WHATSAPP.md` — passo a passo de teste dos avisos, lembretes e menu pelo WhatsApp.
- `docker-compose.waha.yml` — o WAHA (WhatsApp não oficial), opcional.

## Como rodar a API

Requisitos: Python 3.14 e PostgreSQL, com o banco do `.env` (`DB_NAME`) já criado. Para os testes, o usuário do banco precisa da permissão `CREATEDB`.

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # preencha a senha do banco, o administrador inicial e o JWT_SECRET
uvicorn app.main:app --reload
```

Ao subir, a API cria no banco as tabelas que faltarem e o primeiro administrador da plataforma (definido no `.env`), se ainda não houver um. O que já existe, inclusive os dados, não é alterado: num banco vazio ela cria tudo; num banco em uso, só as tabelas novas. Num banco que já tinha dados (formato anterior às comunidades), a subida migra tudo para a **Comunidade inicial**, sem perda: as contas viram membros dela (as de administrador também viram administradoras da plataforma), e repetir a subida não muda nada. O isolamento entre comunidades (cabeçalho `X-Comunidade` + Row-Level Security) não exige configuração extra de setup, desde que o usuário do banco seja o dono das tabelas e não seja superusuário nem tenha `BYPASSRLS` (é o caso do usuário local e do Neon). A documentação interativa fica em http://localhost:8000/docs.

Só quatro rotas funcionam sem login: `POST /auth/entrar`, `POST /auth/criar-conta` (o visitante cria a própria conta escolhendo a comunidade, e o administrador dela aprova o cadastro), `GET /comunidades/busca` (a busca dessa escolha) e `GET /saude`. Todas as outras exigem o token (RN01); o teste `tests/test_rotas_protegidas.py` garante isso.

### Recomeçar o banco do zero

Apague as tabelas e os tipos do banco (por exemplo, `DROP SCHEMA public CASCADE; CREATE SCHEMA public;`) ou só as tabelas, e suba a API de novo: ela recria tudo a partir de `db/schema.sql`.

Testes (criam e apagam um banco descartável `<DB_NAME>_teste`):

```bash
source venv/bin/activate
python -m pytest
```

## WhatsApp (opcional)

O sistema avisa pelo WhatsApp quem pegou emprestado e o dono quando um empréstimo ou um pedido muda, manda sozinho um **lembrete 2 dias antes da data limite** e **avisos de atraso no 1º, no 4º e no 7º dia** (só das 9h às 20h de Brasília, sem repetir), e responde às palavras-chave **MENU**, **1** a **4**, **SAIR** e **VOLTAR**. As regras estão no `espec.md` (RN129–RN139 e RN145–RN153); o passo a passo completo de teste está em [TESTE-WHATSAPP.md](TESTE-WHATSAPP.md).

### Modos (`WHATSAPP_MODO` no `.env`)

| Modo | O que faz | Precisa de |
| --- | --- | --- |
| `desligado` (padrão; sempre nos testes automáticos) | Nada é enfileirado, gerado nem respondido | — |
| `simulador` | As mensagens ficam só no banco; a tela `/simulador` do frontend mostra as conversas de dois telefones lado a lado. Nada sai da máquina | Só a API e o frontend |
| `waha` | Envia e recebe por um número real ligado ao WAHA por QR code | Docker e o WAHA (`docker-compose.waha.yml`) |

Com o modo diferente de `desligado`, a API roda em segundo plano o envio da fila (a cada poucos segundos) e a rotina dos lembretes (logo na subida e depois a cada 10 minutos, nas comunidades ativas).

### Variáveis

Todas no `backend/.env` (modelo em `.env.example`; o `.env` não vai para o Git):

- `WHATSAPP_MODO` — `desligado`, `simulador` ou `waha`.
- `FRONTEND_URL` — base dos links das mensagens.
- `WHATSAPP_DESTINOS_PERMITIDOS` — **só no modo waha, e obrigatória**: os números que podem receber mensagem, separados por vírgula, com DDI e DDD (ex.: `55DDNNNNNNNNN,55DDNNNNNNNNN`; com ou sem o 9º dígito). Vazia = ninguém recebe (as mensagens ficam "Falhou" com "destino fora da lista de permitidos"); `*` libera todos. No simulador não vale.
- `WAHA_URL` (padrão `http://localhost:3000`), `WAHA_API_KEY`, `WAHA_SESSAO` (`default`), `WHATSAPP_WEBHOOK_SEGREDO` (chave HMAC do webhook) e `WAHA_DASHBOARD_PASSWORD` — só no modo waha. Gere as chaves com `python -c "import secrets; print(secrets.token_urlsafe(32))"`.

### Aviso: número pessoal

Não há chip de testes: no modo waha, o WAHA fica ligado ao **número pessoal** do dono do projeto. É uma API **não oficial**: o WhatsApp pode bloquear o número, e o WAHA enxerga todas as conversas dele. Para diminuir o risco, no modo waha o sistema só manda mensagem para números da lista de permitidos, cadastrados e com consentimento; manda uma por vez, com intervalo de 5 segundos, "digitando..." antes, no máximo 10 por número por hora (as seguintes esperam 10 minutos), e pausa 30 minutos se o WhatsApp bloquear (resposta 429 ou erros 463/475); ignora as conversas comuns; e o WAHA só escuta em `127.0.0.1`. No simulador nenhuma dessas travas se aplica (nada sai da máquina). As mensagens para o próprio número conectado não são enviadas: o dono vê os próprios avisos e lembretes no painel, no detalhe do empréstimo e em **Minha conta**. Para apresentações, prefira o simulador.

### Demonstração com o simulador

1. Banco descartável e API: `createdb empresta_ai_manual` e, em `backend/`,
   `DB_NAME=empresta_ai_manual WHATSAPP_MODO=simulador venv/bin/uvicorn app.main:app --port 8000`.
2. Frontend (`npm run dev` em `frontend/`) e dados de teste: `venv/bin/python scripts/semear_whatsapp.py` (com a API no ar).
3. Abra http://localhost:5173/simulador e escolha dois telefones (ex.: **victor** e **ana**).
4. **Aviso de uma ação:** em outra aba, entre como victor e registre um empréstimo para a Ana: a mensagem aparece nos dois aparelhos em poucos segundos.
5. **Lembrete:** a rotina roda sozinha a cada 10 minutos, mas o prazo de verdade só chega daqui a dias. Para forçar, chame a rotina com uma data escolhida (abaixo).
6. **Menu:** no aparelho da Ana, mande `MENU`, depois `4`; mande `oi` e veja que nada é respondido. `SAIR` para tudo para aquele número; `VOLTAR` desfaz.
7. **O que foi enviado:** em **Minha conta** (cartão da conta no rodapé do menu), "Últimos avisos para o seu número"; no detalhe do empréstimo, o cartão "Avisos pelo WhatsApp".

#### Forçar um lembrete

Com a API no mesmo banco e no mesmo modo, rode em `backend/` (troque a data: **2 dias antes da data limite** de um empréstimo em aberto, ou **1, 4 ou 7 dias depois** do vencimento para os avisos de atraso; a hora precisa estar entre 9h e 19h59):

```bash
DB_NAME=empresta_ai_manual WHATSAPP_MODO=simulador venv/bin/python -c "from datetime import datetime; from zoneinfo import ZoneInfo; from app.db import conectar; from app.whatsapp.lembretes import gerar_lembretes; c = conectar(); print(gerar_lembretes(c, datetime(2026, 12, 24, 9, 0, tzinfo=ZoneInfo('America/Sao_Paulo')))); c.close()"
```

O número impresso é quantas mensagens foram para a fila; o envio da API as entrega em seguida. Rodar de novo com a mesma data imprime `0`: o lembrete nunca se repete. Os avisos de atraso só saem nas faixas deles (1º a 3º dia, 4º a 6º, 7º a 9º); depois do 9º dia, nenhum. O empréstimo precisa ter sido registrado antes do dia escolhido (no próprio dia do registro não há lembrete, porque o aviso do registro já trouxe a data).

### Demonstração com o WAHA (número real)

1. No `backend/.env`: `WHATSAPP_MODO=waha`, `WAHA_API_KEY`, `WHATSAPP_WEBHOOK_SEGREDO`, `WAHA_DASHBOARD_PASSWORD` e `WHATSAPP_DESTINOS_PERMITIDOS` com o número de quem vai receber na demo.
2. Suba o WAHA (Docker): `docker compose -f docker-compose.waha.yml --env-file .env up -d`. Ele escuta só em `127.0.0.1:3000` e manda ao backend os eventos `message` e `session.status`, assinados com HMAC.
3. Abra http://localhost:3000/dashboard (usuário `waha`, senha `WAHA_DASHBOARD_PASSWORD`), informe a API key, inicie a sessão `default` e leia o QR code no celular (WhatsApp → Aparelhos conectados).
4. Suba a API ouvindo fora do localhost, para o contêiner alcançá-la: `DB_NAME=empresta_ai_manual WHATSAPP_MODO=waha venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000`.
5. Cadastre um contato com o número da lista (marcando "A pessoa concordou em receber avisos pelo WhatsApp" só depois de perguntar a ela) e registre um empréstimo: a mensagem chega no celular dela. Para o lembrete, use o comando acima com `WHATSAPP_MODO=waha`.
6. **Trava:** um contato com número fora da lista → no detalhe do empréstimo, o aviso aparece como "Não entregue" ("destino fora da lista de permitidos").
7. **Canal fora do ar:** pare o WAHA com `docker compose -f docker-compose.waha.yml stop` (ou pare só a sessão no dashboard, Stop). Registre um empréstimo: ele é salvo normalmente, a mensagem fica "Aguardando" (sem gastar tentativa) e **Minha conta** mostra "Os avisos pelo WhatsApp estão fora do ar no momento…". Suba de novo (`docker compose -f docker-compose.waha.yml --env-file .env up -d`, ou Start na sessão): a nota some e a fila é enviada. As 3 tentativas (com 30 segundos e 2 minutos de espera) só se gastam quando o WAHA está no ar e responde com erro (ex.: "WAHA respondeu 500").
8. Para encerrar: `docker compose -f docker-compose.waha.yml down` (a sessão fica em `backend/.waha/`, fora do Git; apague a pasta e remova o aparelho no celular para desconectar de vez).

Se algo não chegar: `docker logs empresta-ai-waha` e a tabela `mensagem_whatsapp` (coluna `erro`). Os logs da API, do uvicorn e do httpx não mostram telefones: um filtro os troca por `[telefone]` e `[chat]` (o httpx só registra avisos e erros).

## Frontend

Para rodar o sistema completo, clone os dois repositórios lado a lado numa mesma pasta e siga o README de cada um:

```bash
mkdir Projeto-IA && cd Projeto-IA
git clone https://github.com/DevVictorDantas/Projeto-IA-Backend.git backend
git clone https://github.com/DevVictorDantas/Projeto-IA-Frontend.git frontend
```

## Publicação (Neon + Render + Vercel)

O banco fica no **Neon**, a API no **Render** e o frontend na **Vercel** (README do Projeto-IA-Frontend). Antes, faça o push dos dois repositórios para o GitHub, na branch `main`.

### 1. Banco no Neon

1. Crie um projeto no [Neon](https://neon.tech) com Postgres 16 ou mais novo, na região **AWS US East 1 (N. Virginia)**, perto do Render.
2. O Neon já cria o banco (`neondb`). Não é preciso criar tabelas: a API cria todas na primeira subida.
3. Em **Connect**, desligue **Connection pooling** e copie a connection string. O host **não** pode ter `-pooler`, porque a API usa um parâmetro de conexão (`statement_timeout`) que o pooler não aceita. Ela tem esta forma:
   `postgresql://usuario:senha@ep-xxxx.us-east-1.aws.neon.tech/neondb?sslmode=require`

### 2. API no Render

1. No [Render](https://render.com): **New > Blueprint** e escolha o repositório Projeto-IA-Backend. O arquivo `render.yaml` já define tudo:
   - Python 3.14.4;
   - `pip install -r requirements.txt`;
   - `uvicorn app.main:app --host 0.0.0.0 --port $PORT`;
   - verificação de saúde em `/saude`;
   - `JWT_SECRET` gerado pelo Render;
   - documentação desligada (`API_DOCS=0`);
   - `API_ATRAS_DE_PROXY=1`: o IP do visitante vem do proxy do Render.
2. Preencha as variáveis pedidas:
   - `DATABASE_URL`: a connection string do Neon (passo 1).
   - `ADMIN_EMAIL`, `ADMIN_USERNAME`, `ADMIN_SENHA`: o primeiro administrador da plataforma. Use uma senha forte, de 8 a 72 caracteres, diferente da de desenvolvimento.
   - `FRONTEND_ORIGENS`: o endereço do frontend na Vercel, sem barra no fim (ex.: `https://empresta-ai.vercel.app`). Se ainda não souber, coloque um provisório e troque depois do passo 3. Mais de um endereço, separe por vírgula.
3. Depois do deploy, abra `https://<sua-api>.onrender.com/saude`. A resposta deve ser `{"api":"ok","banco":"ok"}`.

No plano gratuito, a API "dorme" após 15 minutos sem uso. O primeiro acesso depois disso demora até cerca de 1 minuto.

### 3. Frontend na Vercel

Siga o README do Projeto-IA-Frontend, com `VITE_API_URL` = endereço da API no Render. Depois, confira se o `FRONTEND_ORIGENS` do Render tem o endereço final da Vercel. Ao trocar essa variável, o Render reinicia a API sozinho.

