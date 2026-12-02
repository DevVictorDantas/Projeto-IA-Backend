"""Uso pessoal e "Tenho um código" sem comunidade (logado, sem X-Comunidade).

- POST /uso-pessoal: a conta cria (ou já tem) o seu uso pessoal, uma comunidade de uma conta só.
- POST /convites/usar: usa o código de um convite sem saber a comunidade (achada pelo índice
  convite_indice); a conta passa a ter acesso de convidado à área "Peguei emprestado" dela.
"""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response, status
from psycopg2.extensions import connection as Conexao
from pydantic import BaseModel

from app.db import get_conexao
from app.rotas.auth import comunidade_da_sessao
from app.rotas.peguei_emprestado import conferir_codigo, ip_de, ligar
from app.seguranca import ContaAtual
from app.servicos import NOME_USO_PESSOAL, criar_uso_pessoal, momento_atual

router = APIRouter(tags=["uso pessoal e convidado"])


@router.post("/uso-pessoal", status_code=status.HTTP_201_CREATED)
def usar_so_para_os_meus_emprestimos(
    conta: ContaAtual, conexao: Annotated[Conexao, Depends(get_conexao)], resposta: Response
) -> dict:
    """201 ao criar o uso pessoal; 200 com o mesmo se a conta já o tem. Vale para qualquer conta,
    inclusive a da plataforma."""
    uso = criar_uso_pessoal(conexao, conta["id"], conta["username"])
    if not uso["criada"]:
        resposta.status_code = status.HTTP_200_OK
    return {"comunidade": {"id": uso["id"], "nome": NOME_USO_PESSOAL}}


class PedidoUsarCodigo(BaseModel):
    codigo: Any = None


@router.post("/convites/usar")
def usar_codigo(
    pedido: PedidoUsarCodigo,
    request: Request,
    conta: ContaAtual,
    conexao: Annotated[Conexao, Depends(get_conexao)],
    agora: Annotated[datetime, Depends(momento_atual)],
) -> dict:
    """Mesmas regras e mensagens de POST /peguei-emprestado/ligacoes, mas sem X-Comunidade: o código
    diz a comunidade. Já sendo membro aprovado dela, vira só a ligação (o acesso segue de membro)."""
    with conexao.cursor() as cur:
        convite = conferir_codigo(cur, pedido.codigo, agora, conta_id=conta["id"], ip=ip_de(request))
        ligacao = ligar(cur, convite, conta["id"])
    return {"comunidade": comunidade_da_sessao(conexao, convite["comunidade_id"], conta["id"]), **ligacao}
