# Empresta Aí — Backend

Sistema web para controlar os objetos que você empresta (CDs, video games, livros etc.): acervo, contatos, empréstimos, renovações, devoluções e atrasos.

Este repositório tem a **API** (Python + FastAPI + PostgreSQL) e os documentos do projeto. A interface web está em outro repositório: [Projeto-IA-Frontend](https://github.com/DevVictorDantas/Projeto-IA-Frontend).

## Conteúdo

- `app/`, `db/`, `tests/` — API REST com autenticação JWT, senhas com bcrypt e banco PostgreSQL (SQL puro com psycopg2).
- `espec.md` — especificação do MVP (histórias de usuário, regras de negócio e decisões).
- `index.html` — protótipo funcional em HTML único (abre direto no navegador).
- `prompts.md` — registro dos prompts da fase de especificação.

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

