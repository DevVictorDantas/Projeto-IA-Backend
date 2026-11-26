# Empresta Aí — Backend

Sistema web para controlar os objetos que você empresta (CDs, video games, livros etc.): acervo, contatos, empréstimos, renovações, devoluções e atrasos.

Este repositório tem a **API** (Python + FastAPI + PostgreSQL) e os documentos do projeto. A interface web está em outro repositório: [Projeto-IA-Frontend](https://github.com/DevVictorDantas/Projeto-IA-Frontend).

## Conteúdo

- `app/`, `db/`, `tests/` — API REST com autenticação JWT, senhas com bcrypt e banco PostgreSQL (SQL puro com psycopg2).
- `espec.md` — especificação do MVP (histórias de usuário, regras de negócio e decisões).
- `index.html` — protótipo funcional em HTML único (abre direto no navegador).
- `prompts.md` — registro dos prompts da fase de especificação.

## Como rodar a API

Requisitos: Python 3.14 e PostgreSQL (o usuário do banco precisa da permissão `CREATEDB`).

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env      # preencha a senha do banco, o administrador inicial e o JWT_SECRET
uvicorn app.main:app --reload
```

Ao subir, a API cria sozinha o banco, as tabelas e o primeiro administrador (definido no `.env`), se ainda não existirem. A documentação interativa fica em http://localhost:8000/docs.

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
