"""Migração para comunidades: um banco no formato antigo (tests/legado/, cópia congelada do schema
de antes das comunidades) sobe com o schema novo e vai inteiro para a "Comunidade inicial";
rodar o schema de novo não muda nada; e o RLS fica ligado e forçado nas tabelas de dados.

Usa um banco próprio, <DB_NAME>_migracao, criado e apagado aqui (pula sem PostgreSQL)."""

from pathlib import Path

import psycopg2
import pytest
from psycopg2 import sql

from app import db

LEGADO = Path(__file__).resolve().parent / "legado"

TABELAS_DE_DADOS = (
    "objeto", "objeto_foto", "contato", "convite_contato", "emprestimo", "renovacao", "aviso_devolucao",
    "emprestimo_foto_devolucao", "data_nao_util", "ponto_facultativo_ajuste", "ponto_facultativo_data",
    "tentativa_convite", "permissao_papel", "pedido_emprestimo",
)


@pytest.fixture
def banco_vazio(monkeypatch):
    """Banco novo e vazio, apontado pelo CONFIG durante o teste; apagado no fim."""
    nome = f"{db.CONFIG['database']}_migracao"
    try:
        admin = db.conectar(db.DB_ADMIN_NAME)
    except psycopg2.OperationalError as erro:
        pytest.skip(f"PostgreSQL indisponível: {erro}")
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(nome)))
        cur.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(nome)))
    monkeypatch.setitem(db.CONFIG, "database", nome)
    try:
        yield nome
    finally:
        with admin.cursor() as cur:
            cur.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(nome)))
        admin.close()


def _aplicar_legado():
    con = db.conectar()
    con.autocommit = True
    with con.cursor() as cur:
        cur.execute((LEGADO / "tipos.sql").read_text(encoding="utf-8"))
        cur.execute((LEGADO / "schema.sql").read_text(encoding="utf-8"))
    con.close()


def _popular_legado() -> dict:
    """Contas Administrador, Dono e Contato e dados do dono, como estariam num banco em uso."""
    con = db.conectar()
    with con, con.cursor() as cur:
        def conta(email, username, perfil, cinzas=False):
            cur.execute(
                "INSERT INTO conta (email, username, senha_hash, perfil, cinzas_nao_util)"
                " VALUES (%s, %s, 'x', %s, %s) RETURNING id",
                (email, username, perfil, cinzas),
            )
            return cur.fetchone()["id"]

        ids = {
            "admin": conta("admin@ex.com", "admin", "Administrador"),
            "victor": conta("victor@ex.com", "victor", "Dono", cinzas=True),
            "amigo": conta("amigo@ex.com", "amigo", "Contato"),
        }
        cur.execute(
            "INSERT INTO objeto (conta_id, nome, categoria, estado_conservacao) VALUES (%s, 'Livro A', 'Livro', 'Bom') RETURNING id",
            (ids["victor"],),
        )
        objeto = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO contato (conta_id, nome, conta_ligada_id) VALUES (%s, 'Amigo', %s) RETURNING id",
            (ids["victor"], ids["amigo"]),
        )
        contato = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO emprestimo (conta_id, objeto_id, contato_id, data_emprestimo, prazo_dias, data_limite,"
            " estado_conservacao_saida) VALUES (%s, %s, %s, '2026-11-01', 10, '2026-11-16', 'Bom') RETURNING id",
            (ids["victor"], objeto, contato),
        )
        emprestimo = cur.fetchone()["id"]
        cur.execute(
            "INSERT INTO renovacao (emprestimo_id, data_renovacao, dias_adicionais, data_limite_anterior, data_limite_nova)"
            " VALUES (%s, '2026-11-05', 5, '2026-11-11', '2026-11-16')",
            (emprestimo,),
        )
        cur.execute(
            "INSERT INTO data_nao_util (conta_id, data, nome) VALUES (%s, '2026-12-24', 'Véspera')", (ids["victor"],)
        )
        cur.execute(
            "INSERT INTO objeto_foto (objeto_id, conteudo, largura, altura) VALUES (%s, 'foto', 1, 1)", (objeto,)
        )
        cur.execute(
            "INSERT INTO convite_contato (contato_id, codigo, expira_em) VALUES (%s, 'ABCDEFGH', '2026-12-08')", (contato,)
        )
        cur.execute(
            "INSERT INTO aviso_devolucao (emprestimo_id, data_devolucao, foto, informado_por, informado_em)"
            " VALUES (%s, '2026-11-10', 'foto', %s, '2026-11-10 10:00')",
            (emprestimo, ids["amigo"]),
        )
        cur.execute(
            "INSERT INTO emprestimo_foto_devolucao (emprestimo_id, conteudo) VALUES (%s, 'foto')", (emprestimo,)
        )
        cur.execute(
            "INSERT INTO ponto_facultativo_ajuste (conta_id, chave, nome) VALUES (%s, 'carnaval', 'Carnaval')",
            (ids["victor"],),
        )
        cur.execute(
            "INSERT INTO ponto_facultativo_data (conta_id, chave, ano, datas) VALUES (%s, 'carnaval', 2026, '{2026-02-16}')",
            (ids["victor"],),
        )
        cur.execute("INSERT INTO tentativa_convite (conta_id, em) VALUES (%s, now())", (ids["amigo"],))
        cur.execute("INSERT INTO tentativa_convite (ip, em) VALUES ('203.0.113.9', now())")  # só IP, sem conta
        cur.execute("UPDATE permissao_perfil SET excluir = false WHERE perfil = 'Dono' AND modulo = 'objetos'")
    con.close()
    ids["contato"] = contato
    return ids


def test_banco_antigo_vai_para_a_comunidade_inicial(banco_vazio):
    from db.criar_banco import criar_tabelas_que_faltam

    _aplicar_legado()
    ids = _popular_legado()
    criar_tabelas_que_faltam()

    con = db.conectar()
    with con, con.cursor() as cur:
        cur.execute("SELECT id, nome, ativa FROM comunidade")
        comunidades = cur.fetchall()
        assert [(c["nome"], c["ativa"]) for c in comunidades] == [("Comunidade inicial", True)]
        inicial = comunidades[0]["id"]

        cur.execute(
            "SELECT c.username, p.comunidade_id, p.papel, p.situacao, p.cinzas_nao_util, c.administrador_plataforma"
            " FROM participacao p JOIN conta c ON c.id = p.conta_id"
        )
        part = {l["username"]: l for l in cur.fetchall()}
        assert set(part) == {"admin", "victor", "amigo"}
        assert all(l["situacao"] == "Aprovada" and l["comunidade_id"] == inicial for l in part.values())
        assert part["admin"]["papel"] == "Administrador" and part["admin"]["administrador_plataforma"] is True
        assert part["victor"]["papel"] == "Membro" and part["amigo"]["papel"] == "Membro"
        assert part["victor"]["administrador_plataforma"] is False
        assert part["victor"]["cinzas_nao_util"] is True and part["amigo"]["cinzas_nao_util"] is False

        # Sem a comunidade definida, o RLS não mostra nada.
        cur.execute("SELECT count(*) AS n FROM objeto")
        assert cur.fetchone()["n"] == 0

        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(inicial),))
        esperado = {
            "objeto": 1, "objeto_foto": 1, "contato": 1, "convite_contato": 1, "emprestimo": 1, "renovacao": 1,
            "aviso_devolucao": 1, "emprestimo_foto_devolucao": 1, "data_nao_util": 1, "ponto_facultativo_ajuste": 1,
            "ponto_facultativo_data": 1, "tentativa_convite": 2,
        }
        for tabela, quantos in esperado.items():
            cur.execute(
                sql.SQL("SELECT count(*) AS n, count(*) FILTER (WHERE comunidade_id = %s) AS na_inicial FROM {}").format(
                    sql.Identifier(tabela)
                ),
                (inicial,),
            )
            linha = cur.fetchone()
            assert (linha["n"], linha["na_inicial"]) == (quantos, quantos), tabela

        cur.execute(
            "SELECT papel::text, cadastrar, consultar, editar, excluir, exclusivo_dono FROM permissao_papel"
            " WHERE comunidade_id = %s AND modulo = 'objetos'",
            (inicial,),
        )
        perm = {l["papel"]: l for l in cur.fetchall()}
        assert perm["Membro"]["excluir"] is False  # copiado do Dono
        assert perm["Membro"]["exclusivo_dono"] is False and perm["Membro"]["consultar"] is True
        assert perm["Administrador"]["excluir"] is True and perm["Administrador"]["exclusivo_dono"] is True
        cur.execute("SELECT count(*) AS n FROM permissao_papel WHERE comunidade_id = %s", (inicial,))
        assert cur.fetchone()["n"] == 10  # 2 papéis x 5 módulos

        cur.execute("SELECT conta_ligada_id FROM contato WHERE id = %s", (ids["contato"],))
        assert cur.fetchone()["conta_ligada_id"] == ids["amigo"]

        cur.execute(
            "SELECT table_name FROM information_schema.columns WHERE column_name = 'comunidade_id'"
            " AND table_schema = 'public' AND is_nullable = 'YES'"
        )
        assert cur.fetchall() == []
    con.close()


def test_schema_roda_duas_vezes_sem_mudar_nada(banco_vazio):
    """Depois da migração, o que a comunidade decidiu (recusa, suspensão, permissões) sobrevive a
    uma nova subida: nada é recriado nem desfeito."""
    from db.criar_banco import criar_tabelas_que_faltam

    _aplicar_legado()
    ids = _popular_legado()

    def contagens():
        con = db.conectar()
        with con, con.cursor() as cur:
            cur.execute(
                "SELECT (SELECT count(*) FROM comunidade) AS comunidades,"
                " (SELECT count(*) FROM participacao) AS participacoes"
            )
            linha = dict(cur.fetchone())
            cur.execute("SELECT conta_id, situacao::text, papel::text FROM participacao ORDER BY conta_id")
            linha["situacoes"] = [dict(l) for l in cur.fetchall()]
            cur.execute("SELECT id FROM comunidade")
            for c in cur.fetchall():
                cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(c["id"]),))
                cur.execute(
                    "SELECT papel::text, modulo::text, cadastrar, consultar, editar, excluir, exclusivo_dono"
                    " FROM permissao_papel ORDER BY papel, modulo"
                )
                linha[str(c["id"])] = [dict(l) for l in cur.fetchall()]
        con.close()
        return linha

    criar_tabelas_que_faltam()
    con = db.conectar()
    with con, con.cursor() as cur:
        cur.execute("DELETE FROM participacao WHERE conta_id = %s", (ids["amigo"],))  # recusada
        cur.execute("UPDATE participacao SET situacao = 'Suspensa' WHERE conta_id = %s", (ids["victor"],))
        cur.execute("SELECT set_config('app.comunidade_id', (SELECT id FROM comunidade)::text, true)")
        cur.execute("UPDATE permissao_papel SET editar = false WHERE papel = 'Membro' AND modulo = 'contatos'")
        assert cur.rowcount == 1
    con.close()
    primeira = contagens()
    criar_tabelas_que_faltam()
    segunda = contagens()
    assert segunda == primeira
    assert primeira["comunidades"] == 1 and primeira["participacoes"] == 2
    situacoes = {l["conta_id"]: l["situacao"] for l in segunda["situacoes"]}
    assert ids["amigo"] not in situacoes and situacoes[ids["victor"]] == "Suspensa"
    inicial = next(k for k in segunda if k not in ("comunidades", "participacoes", "situacoes"))
    membro_contatos = next(l for l in segunda[inicial] if l["papel"] == "Membro" and l["modulo"] == "contatos")
    assert membro_contatos["editar"] is False


def test_banco_migrado_sem_comunidades_nao_recria(banco_vazio):
    """Se todas as comunidades forem apagadas, a próxima subida não cria outra nem aprova ninguém."""
    from db.criar_banco import criar_tabelas_que_faltam

    _aplicar_legado()
    _popular_legado()
    criar_tabelas_que_faltam()
    con = db.conectar()
    with con, con.cursor() as cur:
        cur.execute("DELETE FROM comunidade")
    con.close()
    criar_tabelas_que_faltam()
    con = db.conectar()
    with con, con.cursor() as cur:
        cur.execute("SELECT (SELECT count(*) FROM comunidade) AS c, (SELECT count(*) FROM participacao) AS p")
        assert dict(cur.fetchone()) == {"c": 0, "p": 0}
    con.close()


def test_banco_novo_nunca_cria_comunidade_sozinho(banco_vazio, monkeypatch):
    """Instalação nova: schema, administrador do .env, schema de novo -> nenhuma comunidade; o
    administrador da plataforma fica sem participação (a plataforma cria as comunidades)."""
    from db.criar_banco import criar_admin_se_faltar, criar_tabelas_que_faltam

    monkeypatch.setenv("ADMIN_EMAIL", "plataforma@ex.com")
    monkeypatch.setenv("ADMIN_USERNAME", "plataforma")
    monkeypatch.setenv("ADMIN_SENHA", "senha-forte-10")
    criar_tabelas_que_faltam()
    assert criar_admin_se_faltar() is True
    criar_tabelas_que_faltam()
    assert criar_admin_se_faltar() is False
    con = db.conectar()
    with con, con.cursor() as cur:
        cur.execute(
            "SELECT (SELECT count(*) FROM comunidade) AS c, (SELECT count(*) FROM participacao) AS p,"
            " (SELECT count(*) FROM conta WHERE administrador_plataforma) AS plataforma"
        )
        assert dict(cur.fetchone()) == {"c": 0, "p": 0, "plataforma": 1}
    con.close()


def test_rls_ligado_e_forcado(banco_vazio):
    from db.criar_banco import criar_tabelas_que_faltam

    criar_tabelas_que_faltam()
    con = db.conectar()
    with con, con.cursor() as cur:
        cur.execute(
            "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class"
            " WHERE relkind = 'r' AND relnamespace = 'public'::regnamespace AND relname = ANY(%s)",
            (list(TABELAS_DE_DADOS),),
        )
        linhas = {l["relname"]: (l["relrowsecurity"], l["relforcerowsecurity"]) for l in cur.fetchall()}
        assert linhas == {t: (True, True) for t in TABELAS_DE_DADOS}
        cur.execute("SELECT tablename FROM pg_policies WHERE policyname = 'isolamento_comunidade'")
        assert {l["tablename"] for l in cur.fetchall()} == set(TABELAS_DE_DADOS)
        for tabela in ("conta", "comunidade", "participacao"):  # tabelas de plataforma ficam fora do RLS
            cur.execute("SELECT relrowsecurity FROM pg_class WHERE oid = %s::regclass", (tabela,))
            assert cur.fetchone()["relrowsecurity"] is False
    con.close()


def test_composicao_por_comunidade_e_admin_inicial(banco_vazio, monkeypatch):
    """FK composta impede filho em outra comunidade; permissões padrão de comunidade nova;
    no banco migrado o administrador do .env não é recriado."""
    from db.criar_banco import criar_admin_se_faltar, criar_tabelas_que_faltam

    _aplicar_legado()
    ids = _popular_legado()
    criar_tabelas_que_faltam()

    con = db.conectar()
    with con, con.cursor() as cur:
        cur.execute("INSERT INTO comunidade (nome) VALUES ('Outra') RETURNING id")
        outra = cur.fetchone()["id"]
        cur.execute("SELECT criar_permissoes_padrao(%s)", (outra,))
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(outra),))
        cur.execute("SELECT papel::text, modulo::text, cadastrar, consultar, editar, excluir, exclusivo_dono FROM permissao_papel")
        perm = {(l["papel"], l["modulo"]): l for l in cur.fetchall()}
        assert len(perm) == 10
        assert all(l["exclusivo_dono"] and l["excluir"] for (p, _), l in perm.items() if p == "Administrador")
        membro_pe = perm[("Membro", "peguei_emprestado")]
        assert (membro_pe["cadastrar"], membro_pe["consultar"], membro_pe["editar"], membro_pe["excluir"]) == (True, True, False, False)
        assert perm[("Membro", "objetos")]["excluir"] is True and perm[("Membro", "objetos")]["exclusivo_dono"] is False
    con.close()

    # Objeto da "Outra" não pode ir num empréstimo da inicial (FK composta) e o RLS barra o INSERT alheio.
    con = db.conectar()
    with con.cursor() as cur:
        cur.execute("SELECT set_config('app.comunidade_id', %s, false)", (str(outra),))
        cur.execute(
            "INSERT INTO objeto (conta_id, nome, categoria, estado_conservacao) VALUES (%s, 'Na outra', 'Livro', 'Bom') RETURNING id, comunidade_id",
            (ids["victor"],),
        )
        objeto_outra = cur.fetchone()
        assert objeto_outra["comunidade_id"] == outra  # DEFAULT pela variável
        con.commit()
        cur.execute("SELECT set_config('app.comunidade_id', %s, false)", (str(_inicial(cur)),))
        with pytest.raises(psycopg2.errors.ForeignKeyViolation):  # o RLS deixa (inicial), a FK composta não
            cur.execute(
                "INSERT INTO objeto_foto (objeto_id, conteudo, largura, altura) VALUES (%s, 'x', 1, 1)",
                (objeto_outra["id"],),
            )
        con.rollback()
        cur.execute("SELECT set_config('app.comunidade_id', %s, false)", (str(outra),))
        with pytest.raises(psycopg2.errors.InsufficientPrivilege):  # RLS: comunidade_id diferente da variável
            cur.execute(
                "INSERT INTO objeto (conta_id, comunidade_id, nome, categoria, estado_conservacao) VALUES (%s, %s, 'X', 'Livro', 'Bom')",
                (ids["victor"], _inicial(cur)),
            )
        con.rollback()
    con.close()

    monkeypatch.setenv("ADMIN_EMAIL", "plataforma@ex.com")
    monkeypatch.setenv("ADMIN_USERNAME", "plataforma")
    monkeypatch.setenv("ADMIN_SENHA", "senha-forte-10")
    assert criar_admin_se_faltar() is False  # a migração já fez o "admin" virar administrador da plataforma


def _inicial(cur):
    cur.execute("SELECT id FROM comunidade WHERE nome = 'Comunidade inicial'")
    return cur.fetchone()["id"]


# --- uso pessoal e convidado: tabelas espelho (ligacao_convidado, convite_indice) ------------------------


def _espelhos():
    con = db.conectar()
    with con, con.cursor() as cur:
        cur.execute("SELECT contato_id, conta_id, comunidade_id FROM ligacao_convidado")
        ligacoes = [dict(l) for l in cur.fetchall()]
        cur.execute("SELECT codigo, comunidade_id, contato_id FROM convite_indice")
        convites = [dict(l) for l in cur.fetchall()]
        cur.execute("SELECT id, pessoal, dono_pessoal_id FROM comunidade")
        comunidades = [dict(l) for l in cur.fetchall()]
    con.close()
    return ligacoes, convites, comunidades


def test_migracao_preenche_ligacoes_e_indice_de_convites(banco_vazio):
    """Banco antigo com contato ligado e convite pendente: depois da migração (RLS forçado), as duas
    tabelas fora do RLS já trazem a ligação e o código; rodar de novo não duplica nem muda nada."""
    from db.criar_banco import criar_tabelas_que_faltam

    _aplicar_legado()
    ids = _popular_legado()
    criar_tabelas_que_faltam()
    ligacoes, convites, comunidades = _espelhos()
    inicial = comunidades[0]["id"]
    assert ligacoes == [{"contato_id": ids["contato"], "conta_id": ids["amigo"], "comunidade_id": inicial}]
    assert convites == [{"codigo": "ABCDEFGH", "comunidade_id": inicial, "contato_id": ids["contato"]}]
    assert [(c["pessoal"], c["dono_pessoal_id"]) for c in comunidades] == [(False, None)]
    criar_tabelas_que_faltam()
    assert _espelhos() == (ligacoes, convites, comunidades)


def test_banco_ja_migrado_com_dados_ganha_as_tabelas_novas(banco_vazio):
    """Banco no formato anterior a esta mudança (comunidades e RLS forçado, mas sem as tabelas e
    colunas novas): a subida cria tudo e preenche a partir dos contatos e convites existentes, de
    mais de uma comunidade."""
    from db.criar_banco import criar_tabelas_que_faltam

    _aplicar_legado()
    ids = _popular_legado()
    criar_tabelas_que_faltam()
    con = db.conectar()
    with con, con.cursor() as cur:  # uma segunda comunidade com contato ligado e convite
        cur.execute("INSERT INTO comunidade (nome) VALUES ('Segunda') RETURNING id")
        segunda = cur.fetchone()["id"]
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(segunda),))
        cur.execute("INSERT INTO contato (conta_id, nome, conta_ligada_id) VALUES (%s, 'Outro', %s) RETURNING id",
                    (ids["victor"], ids["admin"]))
        outro = cur.fetchone()["id"]
        cur.execute("INSERT INTO contato (conta_id, nome) VALUES (%s, 'Sem ligação') RETURNING id", (ids["victor"],))
        sem = cur.fetchone()["id"]
        cur.execute("INSERT INTO convite_contato (contato_id, codigo, expira_em) VALUES (%s, 'QRSTUVWX', '2026-12-08')", (sem,))
        # volta ao formato anterior: sem as tabelas, gatilhos e colunas novos
        cur.execute("DROP TRIGGER contato_espelha_ligacao ON contato")
        cur.execute("DROP TRIGGER convite_espelha_indice ON convite_contato")
        cur.execute("DROP TABLE ligacao_convidado, convite_indice, tentativa_codigo")
        cur.execute("DROP INDEX comunidade_pessoal_unica")
        cur.execute("ALTER TABLE comunidade DROP COLUMN dono_pessoal_id, DROP COLUMN pessoal")
    con.close()
    criar_tabelas_que_faltam()
    ligacoes, convites, comunidades = _espelhos()
    assert {(l["contato_id"], l["conta_id"], l["comunidade_id"]) for l in ligacoes} == {
        (ids["contato"], ids["amigo"], next(c["id"] for c in comunidades if c["id"] != segunda)),
        (outro, ids["admin"], segunda),
    }
    assert {(c["codigo"], c["comunidade_id"], c["contato_id"]) for c in convites} == {
        ("ABCDEFGH", next(c["id"] for c in comunidades if c["id"] != segunda), ids["contato"]),
        ("QRSTUVWX", segunda, sem),
    }
    assert all(c["pessoal"] is False for c in comunidades)
    criar_tabelas_que_faltam()  # idempotente
    assert len(_espelhos()[0]) == 2 and len(_espelhos()[1]) == 2
    con = db.conectar()  # e os gatilhos voltaram: desfazer a ligação limpa o espelho
    with con, con.cursor() as cur:
        cur.execute("SELECT set_config('app.comunidade_id', %s, true)", (str(segunda),))
        cur.execute("UPDATE contato SET conta_ligada_id = NULL WHERE id = %s", (outro,))
        cur.execute("DELETE FROM contato WHERE id = %s", (sem,))
        cur.execute("SELECT count(*) AS n FROM ligacao_convidado WHERE comunidade_id = %s", (segunda,))
        assert cur.fetchone()["n"] == 0
        cur.execute("SELECT count(*) AS n FROM convite_indice WHERE comunidade_id = %s", (segunda,))
        assert cur.fetchone()["n"] == 0
    con.close()
