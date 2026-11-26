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

Ao subir, a API cria no banco as tabelas que faltarem e o primeiro administrador (definido no `.env`), se ainda não houver um. O que já existe, inclusive os dados, não é alterado: num banco vazio ela cria tudo; num banco em uso, só as tabelas novas. A documentação interativa fica em http://localhost:8000/docs.

Só três rotas funcionam sem login: `POST /auth/entrar`, `POST /auth/criar-conta` (o visitante cria a própria conta, sempre com perfil Dono) e `GET /saude`. Todas as outras exigem o token (RN01); o teste `tests/test_rotas_protegidas.py` garante isso.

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
